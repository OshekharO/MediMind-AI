"""Phase 4.49 hosted medicine-review workspace service.

Medicine-centric read/write layer over the existing Phase 4.7-4.48 domain:
the review queue and detail compose `medicines`, `medicine_sources`,
`medicine_claims`, `medicine_brands` and `medicine_ingredients` with the
authoritative `PublicationService.evaluate_eligibility` gates (never a
parallel evaluator). New writes reuse the established patterns:

- identity rejection: `pending_review -> rejected` on `medicines` with
  dual audit (mirrors `ReviewService.verify_medicine_identity`);
- review workflow state: the Phase 4.49 `medicine_review_state` table
  (assignment / in_review / needs_evidence / blocked) -- independent of
  verification, regulatory and publication state;
- regulatory verification: append-only rows in
  `medicine_regulatory_verifications` carrying the reviewer's exact
  decision vocabulary, mapped onto the existing
  `medicines.regulatory_status` gate vocabulary (no constraint widening,
  approval is never inferred from another jurisdiction);
- bulk assignment: per-medicine transactions with per-record audit rows
  and partial-success results (mirrors Phase 4.32 batch verification).

Actor identity always comes from the authenticated session. Nothing here
publishes, verifies claims, or upgrades regulatory status by inference.
"""

import uuid
from collections.abc import Iterable

from psycopg.rows import dict_row
from psycopg.types.json import Json

from app.admin.publication_service import (
    PublicationNotFound,
    PublicationService,
)
from app.admin.regulatory_evidence import (
    EVIDENCE_CASE_SQL,
    classify_regulatory_evidence,
)
from app.admin.service import Actor, pooled_connection

REGULATORY_DECISIONS = (
    "approved", "not_approved", "withdrawn", "suspended", "unknown", "needs_review",
)
# Exact reviewer decision -> existing medicines.regulatory_status gate value.
# not_approved/suspended map to 'restricted' ("cannot be published as
# approved information"); needs_review/unknown map to 'unknown'. The exact
# decision is preserved verbatim in medicine_regulatory_verifications.
_REGULATORY_COLUMN_MAP = {
    "approved": "approved",
    "not_approved": "restricted",
    "withdrawn": "withdrawn",
    "suspended": "restricted",
    "unknown": "unknown",
    "needs_review": "unknown",
}
_REGULATORY_EVIDENCE_REQUIRED = ("approved", "not_approved", "withdrawn", "suspended")

REVIEW_STATES = ("unassigned", "assigned", "in_review", "needs_evidence", "blocked")

_MEDICINE_COLUMNS = (
    "id, generic_name, normalized_name, manufacturer, strength_text,"
    " strength_normalized, dosage_form, dosage_form_normalized,"
    " route_of_admin, route_normalized, country_code, regulatory_status,"
    " requires_prescription, verification_status, is_published,"
    " verified_by, verified_at, data_version, created_at, updated_at"
)


class WorkspaceNotFound(LookupError):
    pass


class WorkspaceValidationFailed(ValueError):
    pass


class WorkspaceConflict(RuntimeError):
    pass


def _iso(value):
    return value.isoformat() if value is not None else None


def _clean_row(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {
        key: (_iso(value) if hasattr(value, "isoformat") else value)
        for key, value in row.items()
    }


def regulatory_column_status(decision: str) -> str:
    """Map an exact regulatory decision onto the existing gate vocabulary."""
    return _REGULATORY_COLUMN_MAP[decision]


def priority_components(row: dict) -> tuple[int, list[str]]:
    """Transparent review-priority score (Phase 4.49 §17).

    Computed from stored completeness/evidence fields only. Corroboration
    counts DISTINCT registered source systems (copies of the same source
    share one source_id and therefore count once); caps keep breadth from
    dominating. A high score never implies clinical confidence and never
    changes any verification state. The SQL queue ordering mirrors this
    exact formula; keep the two in sync.
    """
    score = 0
    reasons: list[str] = []
    if str(row.get("strength_text") or "").strip():
        score += 2
        reasons.append("strength recorded")
    if str(row.get("dosage_form") or "").strip():
        score += 2
        reasons.append("dosage form recorded")
    if str(row.get("manufacturer") or "").strip():
        score += 1
        reasons.append("manufacturer recorded")
    if int(row.get("brand_count") or 0) > 0:
        score += 1
        reasons.append("brand evidence present")
    if int(row.get("ingredient_count") or 0) > 0:
        score += 1
        reasons.append("ingredients recorded")
    systems = int(row.get("distinct_source_systems") or 0)
    if systems:
        score += min(systems, 3)
        reasons.append(f"{systems} distinct source system(s)")
    if int(row.get("verified_source_count") or 0) > 0:
        score += 2
        reasons.append("has a verified source")
    if int(row.get("undecided_claim_count") or 0) > 0:
        score -= 2
        reasons.append("undecided claims need adjudication")
    if row.get("verification_status") == "rejected":
        score -= 5
        reasons.append("identity rejected")
    return score, reasons


# SQL mirror of priority_components (keep in sync).
_SCORE_SQL = (
    "(case when nullif(btrim(m.strength_text), '') is not null then 2 else 0 end"
    " + case when nullif(btrim(m.dosage_form), '') is not null then 2 else 0 end"
    " + case when nullif(btrim(m.manufacturer), '') is not null then 1 else 0 end"
    " + case when coalesce(b.brand_count, 0) > 0 then 1 else 0 end"
    " + case when coalesce(ing.ingredient_count, 0) > 0 then 1 else 0 end"
    " + least(coalesce(src.distinct_source_systems, 0), 3)"
    " + case when coalesce(src.verified_source_count, 0) > 0 then 2 else 0 end"
    " - case when coalesce(cl.undecided_claim_count, 0) > 0 then 2 else 0 end"
    " - case when m.verification_status = 'rejected' then 5 else 0 end)"
)

_QUEUE_AGGREGATES = (
    "left join lateral (select count(*)::int as brand_count,"
    " array_agg(mb.brand_name order by mb.brand_name) as brands"
    " from public.medicine_brands mb where mb.medicine_id = m.id) b on true"
    " left join lateral (select count(*)::int as ingredient_count,"
    " array_agg(i.name order by i.name) as ingredients"
    " from public.medicine_ingredients mi join public.ingredients i"
    " on i.id = mi.ingredient_id where mi.medicine_id = m.id) ing on true"
    " left join lateral (select count(*)::int as source_count,"
    " count(*) filter (where ms.is_verified)::int as verified_source_count,"
    " count(distinct ms.source_id)::int as distinct_source_systems,"
    " count(distinct ms.source_type)::int as distinct_source_types"
    " from public.medicine_sources ms where ms.medicine_id = m.id) src on true"
    " left join lateral (select count(*)::int as claim_count,"
    " count(*) filter (where mc.verification_status = 'verified' and mc.is_verified)::int"
    " as verified_claim_count,"
    " count(*) filter (where mc.verification_status in"
    " ('pending_review','needs_correction'))::int as undecided_claim_count"
    " from public.medicine_claims mc where mc.medicine_id = m.id) cl on true"
    " left join public.medicine_review_state rs on rs.medicine_id = m.id"
    " left join public.admin_users au on au.id = rs.assignee_id"
)


def _parse_uuid(value, *, label="medicine") -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        raise WorkspaceNotFound(f"{label} not found") from None


class MedicineReviewService:
    def __init__(self, database_url: str) -> None:
        self._url = database_url
        self._publication = PublicationService(database_url)

    def _connect(self):
        return pooled_connection(self._url)

    # -- overview ------------------------------------------------------------

    def overview(self, *, actor_permissions: Iterable[str],
                 actor_roles: Iterable[str] = ()) -> dict:
        """Real-count dashboard aggregates (Phase 4.49 §5). Eligibility is
        computed with the authoritative evaluator over gate-prefiltered
        candidates only (capped), never estimated."""
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "select count(*)::int as total,"
                " count(*) filter (where is_published)::int as published,"
                " count(*) filter (where verification_status = 'verified')::int"
                " as identity_verified,"
                " count(*) filter (where verification_status = 'rejected')::int as rejected,"
                " count(*) filter (where verification_status = 'pending_review')::int"
                " as pending_identity,"
                " count(*) filter (where regulatory_status = 'approved')::int"
                " as regulatory_approved,"
                " count(distinct manufacturer)::int as manufacturers"
                " from public.medicines"
            )
            totals = _clean_row(dict(cur.fetchone()))
            cur.execute(
                "select country_code, count(*)::int as total,"
                " count(*) filter (where is_published)::int as published,"
                " count(*) filter (where verification_status = 'pending_review')::int as pending,"
                " count(*) filter (where verification_status = 'verified')::int as verified,"
                " count(*) filter (where verification_status = 'rejected')::int as rejected,"
                " count(*) filter (where regulatory_status = 'approved')::int as reg_approved"
                " from public.medicines group by country_code order by country_code"
            )
            by_jurisdiction = [_clean_row(dict(r)) for r in cur.fetchall()]
            cur.execute(
                "select coalesce(nullif(source_id, ''), '(unregistered)') as source_key,"
                " count(*)::int as source_rows,"
                " count(distinct medicine_id)::int as medicines,"
                " count(*) filter (where is_verified)::int as verified_rows"
                " from public.medicine_sources"
                " group by coalesce(nullif(source_id, ''), '(unregistered)')"
                " order by source_rows desc, source_key"
            )
            by_source = [_clean_row(dict(r)) for r in cur.fetchall()]
            cur.execute(
                "select verification_status, count(*)::int as n,"
                " count(*) filter (where is_verified)::int as verified_flagged"
                " from public.medicine_claims group by verification_status"
                " order by verification_status"
            )
            claims_by_status = [_clean_row(dict(r)) for r in cur.fetchall()]
            cur.execute(
                "select count(distinct medicine_id)::int as medicines_with_brands,"
                " count(*)::int as brand_rows from public.medicine_brands"
            )
            brands = _clean_row(dict(cur.fetchone()))
            cur.execute(
                "select coalesce(rs.review_state, 'unassigned') as state,"
                " count(*)::int as n from public.medicines m"
                " left join public.medicine_review_state rs"
                " on rs.medicine_id = m.id"
                " where not m.is_published"
                " group by coalesce(rs.review_state, 'unassigned')"
                " order by state"
            )
            review_workload = {r["state"]: r["n"] for r in cur.fetchall()}
            cur.execute(
                "select count(*)::int as n from public.medicines m"
                " where m.verification_status = 'verified' and not m.is_published"
                " and exists (select 1 from public.medicine_claims mc"
                "   where mc.medicine_id = m.id and mc.verification_status = 'verified'"
                "   and mc.is_verified)"
                " and exists (select 1 from public.medicine_sources ms"
                "   where ms.medicine_id = m.id and ms.is_verified)"
            )
            candidate_total = int(cur.fetchone()["n"])
            cur.execute(
                "select a.actor_id, u.email as actor_email, a.event_type, a.outcome,"
                " a.target_type, a.target_id, a.created_at"
                " from public.admin_audit_logs a"
                " left join public.admin_users u on u.id = a.actor_id"
                " order by a.created_at desc, a.id desc limit 15"
            )
            recent_activity = [_clean_row(dict(r)) for r in cur.fetchall()]
            # Phase 4.50: regulatory-evidence coverage from stored source
            # rows (evidence classification only; recorded decisions are
            # counted separately and remain zero until reviewers act).
            cur.execute(
                f"select m.country_code, {EVIDENCE_CASE_SQL} as evidence_state,"
                " count(*)::int as n from public.medicines m"
                " group by m.country_code, evidence_state order by 1, 2"
            )
            evidence_rows = [(r["country_code"], r["evidence_state"], int(r["n"]))
                             for r in cur.fetchall()]
        eligible = 0
        evaluated = 0
        if candidate_total:
            with self._connect() as conn, conn.cursor() as cur:
                cur.execute(
                    "select m.id from public.medicines m"
                    " where m.verification_status = 'verified' and not m.is_published"
                    " and exists (select 1 from public.medicine_claims mc"
                    "   where mc.medicine_id = m.id and mc.verification_status = 'verified'"
                    "   and mc.is_verified)"
                    " and exists (select 1 from public.medicine_sources ms"
                    "   where ms.medicine_id = m.id and ms.is_verified)"
                    " order by m.id limit 500"
                )
                candidate_ids = [str(r["id"]) for r in cur.fetchall()]
            for cid in candidate_ids:
                try:
                    evaluation = self._publication.get_eligibility(
                        cid, actor_permissions=actor_permissions,
                        actor_roles=actor_roles)
                except PublicationNotFound:
                    continue
                evaluated += 1
                if evaluation["eligible"]:
                    eligible += 1
        return {
            "totals": totals,
            "by_jurisdiction": by_jurisdiction,
            "by_source": by_source,
            "claims_by_status": claims_by_status,
            "brands": brands,
            "review_workload": review_workload,
            "regulatory_evidence": {
                "by_jurisdiction_state": [
                    {"country_code": cc, "evidence_state": st, "n": n}
                    for cc, st, n in evidence_rows
                ],
                "approval_evidence_candidates": sum(
                    n for _cc, st, n in evidence_rows
                    if st == "official_approval_evidence"),
                "note": "Evidence classification from stored source rows "
                        "(Phase 4.50); not a recorded regulatory decision. "
                        "Decisions require an authenticated reviewer.",
            },
            "publication": {
                "gate_prefilter_candidates": candidate_total,
                "evaluated": evaluated,
                "eligible": eligible,
                "truncated": candidate_total > evaluated,
                "note": "Eligibility computed by evaluate_eligibility over "
                        "gate-prefiltered candidates only; a Super Admin "
                        "bypass is not counted as gate-eligible.",
            },
            "recent_activity": recent_activity,
        }

    # -- queue -----------------------------------------------------------------

    def list_review_medicines(
        self, *, jurisdiction=None, source_id=None, manufacturer=None,
        search=None, dosage_form=None, strength=None, verification_status=None,
        regulatory_status=None, published=None, review_state=None,
        assignee_id=None, missing=None, clinical=None,
        has_verified_source=None, regulatory_evidence=None,
        sort="priority", limit=50, offset=0,
    ) -> dict:
        clauses: list[str] = []
        params: list = []
        if jurisdiction:
            clauses.append("m.country_code = %s")
            params.append(jurisdiction.strip().upper())
        if source_id:
            clauses.append(
                "exists (select 1 from public.medicine_sources msf"
                " where msf.medicine_id = m.id and msf.source_id = %s)")
            params.append(source_id.strip())
        if manufacturer:
            clauses.append("m.manufacturer ilike %s")
            params.append(f"%{manufacturer.strip()}%")
        if dosage_form:
            clauses.append(
                "(m.dosage_form_normalized = lower(%s) or m.dosage_form ilike %s)")
            term = dosage_form.strip()
            params.extend([term, f"%{term}%"])
        if strength:
            clauses.append("m.strength_text ilike %s")
            params.append(f"%{strength.strip()}%")
        if verification_status:
            clauses.append("m.verification_status = %s")
            params.append(verification_status)
        if regulatory_status:
            clauses.append("m.regulatory_status = %s")
            params.append(regulatory_status)
        if published is not None:
            clauses.append("m.is_published = %s")
            params.append(bool(published))
        if review_state:
            if review_state == "unassigned":
                clauses.append(
                    "(rs.medicine_id is null or rs.review_state = 'unassigned')")
            else:
                clauses.append("rs.review_state = %s")
                params.append(review_state)
        if assignee_id:
            clauses.append("rs.assignee_id = %s")
            params.append(assignee_id)
        if missing:
            blank = "nullif(btrim(coalesce(m.{col}, '')), '') is null"
            if missing == "strength":
                clauses.append(" " + blank.format(col="strength_text"))
            elif missing == "dosage_form":
                clauses.append(" " + blank.format(col="dosage_form"))
            elif missing == "manufacturer":
                clauses.append(" " + blank.format(col="manufacturer"))
            elif missing == "route":
                clauses.append(" " + blank.format(col="route_of_admin"))
            elif missing == "brands":
                clauses.append("not exists (select 1 from public.medicine_brands mb2"
                               " where mb2.medicine_id = m.id)")
            elif missing == "ingredients":
                clauses.append("not exists (select 1 from public.medicine_ingredients mi2"
                               " where mi2.medicine_id = m.id)")
            elif missing == "verified_source":
                clauses.append("not exists (select 1 from public.medicine_sources ms2"
                               " where ms2.medicine_id = m.id and ms2.is_verified)")
            elif missing == "sources":
                clauses.append("not exists (select 1 from public.medicine_sources ms3"
                               " where ms3.medicine_id = m.id)")
        if clinical == "no_claims":
            clauses.append(
                "not exists (select 1 from public.medicine_claims mc2"
                " where mc2.medicine_id = m.id)")
        elif clinical == "has_verified_claim":
            clauses.append(
                "exists (select 1 from public.medicine_claims mc3"
                " where mc3.medicine_id = m.id"
                " and mc3.verification_status = 'verified' and mc3.is_verified)")
        elif clinical == "has_undecided_claim":
            clauses.append(
                "exists (select 1 from public.medicine_claims mc4"
                " where mc4.medicine_id = m.id and mc4.verification_status in"
                " ('pending_review', 'needs_correction'))")
        if has_verified_source is not None:
            exists_sql = (
                "exists (select 1 from public.medicine_sources ms4"
                " where ms4.medicine_id = m.id and ms4.is_verified)")
            clauses.append(exists_sql if has_verified_source else f"not {exists_sql}")
        if regulatory_evidence:
            clauses.append(f"({EVIDENCE_CASE_SQL}) = %s")
            params.append(regulatory_evidence)
        if search:
            clauses.append(
                "(m.generic_name ilike %s or coalesce(m.manufacturer, '') ilike %s"
                " or exists (select 1 from public.medicine_brands mb3"
                " where mb3.medicine_id = m.id and mb3.brand_name ilike %s)"
                " or exists (select 1 from public.medicine_ingredients mi3"
                " join public.ingredients i3 on i3.id = mi3.ingredient_id"
                " where mi3.medicine_id = m.id and i3.name ilike %s))")
            term = f"%{search.strip()}%"
            params.extend([term, term, term, term])
        where = (" where " + " and ".join(clauses)) if clauses else ""
        orders = {
            "priority": f"{_SCORE_SQL} desc, m.updated_at desc, m.id desc",
            "updated": "m.updated_at desc, m.id desc",
            "generic": "lower(m.generic_name), m.country_code, m.id",
            "created": "m.created_at desc, m.id desc",
        }
        order_by = orders.get(sort or "priority", orders["priority"])
        limit = max(1, min(int(limit or 50), 200))
        offset = max(0, int(offset or 0))
        # _MEDICINE_COLUMNS is unqualified; qualify each column with m.
        plain_cols = _MEDICINE_COLUMNS.split(", ")
        select_cols = (
            "select " + ", ".join(f"m.{c}" for c in plain_cols) + ","
            " coalesce(b.brands, '{}') as brands, b.brand_count,"
            " coalesce(ing.ingredients, '{}') as ingredients, ing.ingredient_count,"
            " src.source_count, src.verified_source_count,"
            " src.distinct_source_systems, src.distinct_source_types,"
            " cl.claim_count, cl.verified_claim_count, cl.undecided_claim_count,"
            " coalesce(rs.review_state, 'unassigned') as review_state,"
            " rs.assignee_id, au.email as assignee_email,"
            f" {EVIDENCE_CASE_SQL} as regulatory_evidence_state,"
            f" {_SCORE_SQL} as priority_score"
        )
        from_sql = f" from public.medicines m {_QUEUE_AGGREGATES}"
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(f"select count(*) as n{from_sql}{where}", params)
            total = int(cur.fetchone()["n"])
            cur.execute(
                f"{select_cols}{from_sql}{where} order by {order_by}"
                " limit %s offset %s",
                [*params, limit, offset],
            )
            items = []
            for raw in cur.fetchall():
                row = _clean_row(dict(raw))
                row["id"] = str(row["id"])
                row["assignee_id"] = str(row["assignee_id"]) if row.get("assignee_id") else None
                row["brands"] = list(row.get("brands") or [])
                row["ingredients"] = list(row.get("ingredients") or [])
                score, reasons = priority_components(row)
                row["priority_score"] = score
                row["priority_reasons"] = reasons
                items.append(row)
        return {"total": total, "limit": limit, "offset": offset, "items": items}

    # -- detail ------------------------------------------------------------------

    def get_review_detail(self, medicine_id: str, *, actor_permissions: Iterable[str],
                          actor_roles: Iterable[str] = ()) -> dict:
        medicine_uuid = _parse_uuid(medicine_id)
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"select {_MEDICINE_COLUMNS} from public.medicines where id = %s",
                (medicine_uuid,),
            )
            medicine = _clean_row(cur.fetchone())
            if medicine is None:
                raise WorkspaceNotFound(medicine_id)
            medicine["id"] = str(medicine["id"])
            cur.execute(
                "select brand_name, normalized_brand_name, manufacturer, country_code"
                " from public.medicine_brands where medicine_id = %s"
                " order by brand_name",
                (medicine_uuid,),
            )
            brands = [_clean_row(dict(r)) for r in cur.fetchall()]
            cur.execute(
                "select i.name, i.normalized_name, mi.strength_text"
                " from public.medicine_ingredients mi"
                " join public.ingredients i on i.id = mi.ingredient_id"
                " where mi.medicine_id = %s order by i.name",
                (medicine_uuid,),
            )
            ingredients = [_clean_row(dict(r)) for r in cur.fetchall()]
            cur.execute(
                "select id, source_id, title, url, source_type, publisher,"
                " jurisdiction, licence_status, licence_notes, verification_status,"
                " is_verified, reviewer, review_notes, verified_at, submitted_by,"
                " source_hash, source_row_hash, reference_identifier, data_version,"
                " parser_name, parser_version, extraction_run_id, ingestion_run_id,"
                " extraction_meta, artifact_id, licence_decision_id,"
                " provenance_status, effective_at, accessed_at, created_at"
                " from public.medicine_sources where medicine_id = %s"
                " order by created_at, id",
                (medicine_uuid,),
            )
            sources = []
            for r in cur.fetchall():
                row = _clean_row(dict(r))
                row["id"] = str(row["id"])
                row["artifact_id"] = str(row["artifact_id"]) if row.get("artifact_id") else None
                sources.append(row)
            cur.execute(
                "select id, claim_type, jurisdiction, verification_status, is_verified,"
                " reviewer, reviewed_at, evidence_locator, document_sha256,"
                " parser_name, parser_version, extraction_run_id, created_at,"
                " left(claim_text, 240) as claim_text_preview"
                " from public.medicine_claims where medicine_id = %s"
                " order by claim_type, created_at, id",
                (medicine_uuid,),
            )
            claims = []
            for r in cur.fetchall():
                row = _clean_row(dict(r))
                row["id"] = str(row["id"])
                claims.append(row)
            cur.execute(
                "select rs.review_state, rs.assignee_id, au.email as assignee_email,"
                " rs.notes, rs.updated_by_email, rs.created_at, rs.updated_at"
                " from public.medicine_review_state rs"
                " left join public.admin_users au on au.id = rs.assignee_id"
                " where rs.medicine_id = %s",
                (medicine_uuid,),
            )
            state_row = _clean_row(cur.fetchone())
            if state_row:
                state_row["assignee_id"] = (
                    str(state_row["assignee_id"]) if state_row.get("assignee_id") else None)
            cur.execute(
                "select id, decision, jurisdiction, regulatory_authority,"
                " reference_identifier, effective_on, expires_on,"
                " evidence_reference, rationale, previous_regulatory_status,"
                " recorded_regulatory_status, reviewer_email, created_at"
                " from public.medicine_regulatory_verifications"
                " where medicine_id = %s order by created_at desc, id desc",
                (medicine_uuid,),
            )
            regulatory_history = [_clean_row(dict(r)) for r in cur.fetchall()]
            for row in regulatory_history:
                row["id"] = str(row["id"])
            cur.execute(
                "select action, actor, details, created_at"
                " from public.medicine_audit_log where medicine_id = %s"
                " order by created_at desc, id desc limit 50",
                (medicine_uuid,),
            )
            medicine_audit = [_clean_row(dict(r)) for r in cur.fetchall()]
            cur.execute(
                "select a.event_type, a.outcome, a.reason, a.created_at,"
                " u.email as actor_email"
                " from public.admin_audit_logs a"
                " left join public.admin_users u on u.id = a.actor_id"
                " where a.target_type = 'medicine' and a.target_id = %s"
                " order by a.created_at desc, a.id desc limit 30",
                (str(medicine_uuid),),
            )
            admin_audit = [_clean_row(dict(r)) for r in cur.fetchall()]
            cur.execute(
                "select id, generic_name, country_code, verification_status,"
                " is_published from public.medicines"
                " where normalized_name = %s and id <> %s"
                " order by country_code, generic_name limit 10",
                (medicine.get("normalized_name"), medicine_uuid),
            )
            same_name = [_clean_row(dict(r)) for r in cur.fetchall()]
            for row in same_name:
                row["id"] = str(row["id"])
            cur.execute(
                "select count(*)::int as n from public.medicines"
                " where normalized_name = %s and id <> %s"
                " and country_code <> %s",
                (medicine.get("normalized_name"), medicine_uuid,
                 medicine.get("country_code")),
            )
            cross_jurisdiction_count = int(cur.fetchone()["n"])
        eligibility = None
        try:
            eligibility = self._publication.get_eligibility(
                str(medicine_uuid), actor_permissions=actor_permissions,
                actor_roles=actor_roles)
        except PublicationNotFound:
            eligibility = None
        return {
            "medicine": medicine,
            "brands": brands,
            "ingredients": ingredients,
            "sources": sources,
            "claims": claims,
            "review_state": state_row or {
                "review_state": "unassigned", "assignee_id": None,
                "assignee_email": None, "notes": None,
            },
            "regulatory_history": regulatory_history,
            "regulatory_evidence": classify_regulatory_evidence(
                str(medicine.get("country_code") or ""), sources),
            "eligibility": eligibility,
            "audit_history": {
                "medicine_audit_log": medicine_audit,
                "admin_audit_logs": admin_audit,
            },
            "related": {
                "same_normalized_name": same_name,
                "same_name_other_jurisdictions": cross_jurisdiction_count,
                "note": "Name-level candidates only; never merged and never "
                        "treated as approval in another jurisdiction.",
            },
        }

    # -- source observation explorer (Phase 4.51) --------------------------------

    def list_source_observations(
        self, *, source_id=None, jurisdiction=None, search=None,
        manufacturer=None, licence_status=None, verification_status=None,
        extraction_run_id=None, evidence=None, sort="created_desc",
        limit=50, offset=0,
    ) -> dict:
        """Paginated browsing of `medicine_sources` rows (observations),
        joined to their medicine identity. Read-only; pagination and
        filtering happen in SQL on the observation table itself."""
        clauses: list[str] = []
        params: list = []
        if source_id:
            clauses.append("ms.source_id = %s")
            params.append(source_id.strip())
        if jurisdiction:
            clauses.append("ms.jurisdiction = %s")
            params.append(jurisdiction.strip().upper())
        if licence_status:
            clauses.append("ms.licence_status = %s")
            params.append(licence_status)
        if verification_status:
            clauses.append("coalesce(ms.verification_status, 'pending_review') = %s")
            params.append(verification_status)
        if extraction_run_id:
            clauses.append("ms.extraction_run_id ilike %s")
            params.append(f"%{extraction_run_id.strip()}%")
        if evidence == "with_artifact":
            clauses.append("ms.artifact_id is not null")
        elif evidence == "without_artifact":
            clauses.append("ms.artifact_id is null")
        elif evidence == "with_extraction_meta":
            clauses.append("ms.extraction_meta is not null")
        if manufacturer:
            clauses.append(
                "(m.manufacturer ilike %s or ms.publisher ilike %s)")
            term = f"%{manufacturer.strip()}%"
            params.extend([term, term])
        if search:
            clauses.append(
                "(m.generic_name ilike %s or coalesce(m.manufacturer, '') ilike %s"
                " or exists (select 1 from public.medicine_brands mb"
                " where mb.medicine_id = m.id and mb.brand_name ilike %s)"
                " or ms.title ilike %s or coalesce(ms.reference_identifier, '') ilike %s)")
            term = f"%{search.strip()}%"
            params.extend([term, term, term, term, term])
        where = (" where " + " and ".join(clauses)) if clauses else ""
        orders = {
            "created_desc": "ms.created_at desc, ms.id desc",
            "created_asc": "ms.created_at asc, ms.id asc",
            "medicine_asc": "lower(m.generic_name), ms.created_at asc, ms.id asc",
        }
        order_by = orders.get(sort or "created_desc", orders["created_desc"])
        limit = max(1, min(int(limit or 50), 200))
        offset = max(0, int(offset or 0))
        from_sql = (
            " from public.medicine_sources ms"
            " join public.medicines m on m.id = ms.medicine_id"
        )
        select_cols = (
            "select ms.id, ms.medicine_id, ms.source_id, ms.title, ms.url,"
            " ms.source_type, ms.publisher, ms.jurisdiction,"
            " ms.licence_status, ms.verification_status, ms.is_verified,"
            " ms.reviewer, ms.verified_at, ms.source_hash, ms.source_row_hash,"
            " ms.reference_identifier, ms.data_version, ms.parser_name,"
            " ms.parser_version, ms.extraction_run_id, ms.ingestion_run_id,"
            " ms.extraction_meta, ms.artifact_id, ms.licence_decision_id,"
            " ms.provenance_status, ms.effective_at, ms.accessed_at, ms.created_at,"
            " m.generic_name, m.country_code, m.manufacturer as medicine_manufacturer,"
            " m.verification_status as medicine_verification_status,"
            " m.is_published as medicine_is_published"
        )
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(f"select count(*) as n{from_sql}{where}", params)
            total = int(cur.fetchone()["n"])
            cur.execute(
                f"{select_cols}{from_sql}{where} order by {order_by}"
                " limit %s offset %s",
                [*params, limit, offset],
            )
            items = []
            for raw in cur.fetchall():
                row = _clean_row(dict(raw))
                row["id"] = str(row["id"])
                row["medicine_id"] = str(row["medicine_id"])
                row["artifact_id"] = str(row["artifact_id"]) if row.get("artifact_id") else None
                row["licence_decision_id"] = (
                    str(row["licence_decision_id"]) if row.get("licence_decision_id") else None)
                items.append(row)
        return {"total": total, "limit": limit, "offset": offset, "items": items}

    # -- identity rejection --------------------------------------------------------

    def reject_medicine_identity(self, actor: Actor, medicine_id: str, *,
                                 rationale: str, correlation_id: str | None) -> dict:
        """Record an explicit identity rejection (pending_review -> rejected).

        Identity only: rejection never publishes, never verifies sources or
        claims, and never changes regulatory status. Verified medicines
        cannot be rejected through this path (supersession/unpublish flows
        remain separate); already-rejected records conflict."""
        clean = (rationale or "").strip()
        if len(clean) < 3:
            raise WorkspaceValidationFailed(
                "a rationale is required to reject a medicine identity")
        if len(clean) > 2000:
            raise WorkspaceValidationFailed("rationale is too long (max 2000 characters)")
        medicine_uuid = _parse_uuid(medicine_id)
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "select id, verification_status, country_code, is_published"
                " from public.medicines where id = %s for update",
                (medicine_uuid,),
            )
            row = cur.fetchone()
            if row is None:
                raise WorkspaceNotFound(medicine_id)
            status = row["verification_status"]
            if status == "rejected":
                raise WorkspaceConflict("medicine identity is already rejected")
            if status != "pending_review":
                raise WorkspaceConflict(
                    f"medicine identity is {status!r}; only pending_review "
                    "medicines can be rejected through this workflow")
            cur.execute(
                "update public.medicines set verification_status = 'rejected',"
                " updated_at = now() where id = %s"
                " and verification_status = 'pending_review'"
                " returning id",
                (medicine_uuid,),
            )
            if cur.fetchone() is None:
                raise WorkspaceConflict(
                    "medicine state changed concurrently; rejection aborted")
            cur.execute(
                "insert into public.admin_audit_logs"
                " (actor_id, event_type, outcome, target_type, target_id, reason, correlation_id)"
                " values (%s, 'medicine_identity_rejected', 'success', 'medicine', %s, %s, %s)",
                (actor.user_id, str(medicine_uuid),
                 f"previous_status={status};rationale={clean[:400]}", correlation_id),
            )
            cur.execute(
                "insert into public.medicine_audit_log"
                " (medicine_id, action, actor, details)"
                " values (%s, 'identity_rejected', %s, %s)",
                (medicine_uuid, actor.email, Json({
                    "reviewer": actor.email,
                    "rationale": clean[:500],
                    "previous_status": status,
                    "new_status": "rejected",
                    "via": "hosted_review_workspace",
                })),
            )
            conn.commit()
        return {
            "medicine_id": str(medicine_uuid),
            "verification_status": "rejected",
            "previous_status": status,
            "rejected_by": actor.email,
            "jurisdiction": row["country_code"],
        }

    # -- review state / assignment -------------------------------------------------

    def _upsert_review_state(self, cur, actor: Actor, medicine_uuid: uuid.UUID, *,
                             state: str, assignee_id: str | None,
                             assignee_sentinel: str, notes: str | None) -> dict:
        """assignee_sentinel: 'keep' | 'set' (assignee_id may be null=unassign)."""
        cur.execute(
            "select review_state, assignee_id from public.medicine_review_state"
            " where medicine_id = %s for update",
            (medicine_uuid,),
        )
        prior = cur.fetchone()
        previous_state = prior["review_state"] if prior else "unassigned"
        previous_assignee = str(prior["assignee_id"]) if prior and prior.get("assignee_id") else None
        if assignee_sentinel == "set":
            effective_assignee = assignee_id
        else:
            effective_assignee = previous_assignee
        effective_state = state
        if effective_state == "assigned" and not effective_assignee:
            effective_state = "unassigned"
        if effective_state == "unassigned":
            effective_assignee = None
        cur.execute(
            "insert into public.medicine_review_state"
            " (medicine_id, assignee_id, review_state, notes, updated_by_id,"
            "  updated_by_email, updated_at)"
            " values (%s, %s, %s, %s, %s, %s, now())"
            " on conflict (medicine_id) do update set"
            " assignee_id = excluded.assignee_id,"
            " review_state = excluded.review_state,"
            " notes = coalesce(excluded.notes, public.medicine_review_state.notes),"
            " updated_by_id = excluded.updated_by_id,"
            " updated_by_email = excluded.updated_by_email,"
            " updated_at = now()"
            " returning assignee_id, review_state",
            (medicine_uuid, effective_assignee, effective_state, notes,
             actor.user_id, actor.email),
        )
        saved = cur.fetchone()
        return {
            "previous_state": previous_state,
            "previous_assignee_id": previous_assignee,
            "review_state": saved["review_state"],
            "assignee_id": str(saved["assignee_id"]) if saved.get("assignee_id") else None,
        }

    def _validate_assignee(self, cur, assignee_id: str | None) -> str | None:
        if assignee_id is None:
            return None
        try:
            assignee_uuid = uuid.UUID(str(assignee_id))
        except (ValueError, TypeError):
            raise WorkspaceValidationFailed("malformed assignee_id") from None
        cur.execute(
            "select is_active from public.admin_users where id = %s",
            (assignee_uuid,),
        )
        row = cur.fetchone()
        if row is None:
            raise WorkspaceValidationFailed("assignee administrator not found")
        if not row["is_active"]:
            raise WorkspaceValidationFailed("assignee administrator is deactivated")
        return str(assignee_uuid)

    def set_review_state(self, actor: Actor, medicine_id: str, *, state: str,
                         rationale: str | None = None,
                         assignee_id: str | None = None,
                         assignee_provided: bool = False,
                         correlation_id: str | None = None) -> dict:
        if state not in REVIEW_STATES:
            raise WorkspaceValidationFailed(
                f"state must be one of {', '.join(REVIEW_STATES)}")
        clean = (rationale or "").strip()
        if len(clean) > 2000:
            raise WorkspaceValidationFailed("rationale is too long (max 2000 characters)")
        medicine_uuid = _parse_uuid(medicine_id)
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "select id from public.medicines where id = %s for update",
                (medicine_uuid,),
            )
            if cur.fetchone() is None:
                raise WorkspaceNotFound(medicine_id)
            effective_assignee = (
                self._validate_assignee(cur, assignee_id) if assignee_provided else None)
            saved = self._upsert_review_state(
                cur, actor, medicine_uuid, state=state,
                assignee_id=effective_assignee,
                assignee_sentinel="set" if assignee_provided else "keep",
                notes=clean or None)
            cur.execute(
                "insert into public.admin_audit_logs"
                " (actor_id, event_type, outcome, target_type, target_id, reason, correlation_id)"
                " values (%s, 'medicine_review_state', 'success', 'medicine', %s, %s, %s)",
                (actor.user_id, str(medicine_uuid),
                 (f"previous={saved['previous_state']};new={saved['review_state']}"
                  f";assignee={saved['assignee_id'] or 'none'}"
                  + (f";rationale={clean[:300]}" if clean else ""))[:1000],
                 correlation_id),
            )
            cur.execute(
                "insert into public.medicine_audit_log"
                " (medicine_id, action, actor, details)"
                " values (%s, 'review_state_changed', %s, %s)",
                (medicine_uuid, actor.email, Json({
                    "reviewer": actor.email,
                    "previous_state": saved["previous_state"],
                    "new_state": saved["review_state"],
                    "previous_assignee_id": saved["previous_assignee_id"],
                    "assignee_id": saved["assignee_id"],
                    "rationale": clean[:500] or None,
                })),
            )
            conn.commit()
        return {"medicine_id": str(medicine_uuid), **saved}

    def bulk_assign(self, actor: Actor, medicine_ids, *, assignee_id: str | None,
                    rationale: str | None = None,
                    correlation_id: str | None = None) -> dict:
        """Per-medicine assignment transactions with partial success."""
        clean = (rationale or "").strip()
        if len(clean) > 2000:
            raise WorkspaceValidationFailed("rationale is too long (max 2000 characters)")
        if not medicine_ids or len(medicine_ids) > 100:
            raise WorkspaceValidationFailed(
                "medicine_ids must contain between 1 and 100 items")
        with self._connect() as conn, conn.cursor() as cur:
            validated_assignee = self._validate_assignee(cur, assignee_id)
        seen: list[str] = []
        for raw in medicine_ids:
            if raw not in seen:
                seen.append(raw)
        updated, skipped = [], []
        target_state = "assigned" if validated_assignee else "unassigned"
        for raw in seen:
            try:
                medicine_uuid = uuid.UUID(str(raw))
            except (ValueError, TypeError):
                skipped.append({"medicine_id": str(raw), "reason": "malformed medicine id"})
                continue
            try:
                result = self.set_review_state(
                    actor, str(medicine_uuid), state=target_state,
                    rationale=clean or None, assignee_id=validated_assignee,
                    assignee_provided=True, correlation_id=correlation_id)
            except WorkspaceNotFound:
                skipped.append({"medicine_id": str(raw), "reason": "medicine not found"})
                continue
            except WorkspaceValidationFailed as exc:
                skipped.append({"medicine_id": str(raw), "reason": str(exc)})
                continue
            updated.append({"medicine_id": str(medicine_uuid), **result})
        return {
            "updated_count": len(updated),
            "skipped_count": len(skipped),
            "assignee_id": validated_assignee,
            "updated": updated,
            "skipped": skipped,
        }

    # -- regulatory verification -----------------------------------------------------

    def record_regulatory_verification(
        self, actor: Actor, medicine_id: str, *, decision: str,
        authority: str | None, reference_identifier: str | None,
        effective_on: str | None, expires_on: str | None,
        evidence_reference: str | None, rationale: str,
        correlation_id: str | None = None,
    ) -> dict:
        """Append one jurisdiction-specific regulatory decision.

        Jurisdiction is derived from the medicine record. Approval is
        recorded only with authority + reference + evidence; foreign
        listings or name matches are never inserted here. The medicine's
        gate status is updated to the mapped value in the same
        transaction; the append-only history row preserves the exact
        decision. Published medicines cannot be downgraded through this
        path (unpublish first, audited)."""
        if decision not in REGULATORY_DECISIONS:
            raise WorkspaceValidationFailed(
                f"decision must be one of {', '.join(REGULATORY_DECISIONS)}")
        clean_rationale = (rationale or "").strip()
        if len(clean_rationale) < 3:
            raise WorkspaceValidationFailed(
                "a rationale is required to record a regulatory decision")
        if len(clean_rationale) > 2000:
            raise WorkspaceValidationFailed("rationale is too long (max 2000 characters)")
        authority_clean = (authority or "").strip() or None
        reference_clean = (reference_identifier or "").strip() or None
        evidence_clean = (evidence_reference or "").strip() or None
        for label, value, limit in (
                ("authority", authority_clean, 200),
                ("reference_identifier", reference_clean, 200),
                ("evidence_reference", evidence_clean, 500)):
            if value is not None and len(value) > limit:
                raise WorkspaceValidationFailed(f"{label} is too long (max {limit} characters)")
        if decision in _REGULATORY_EVIDENCE_REQUIRED:
            if not authority_clean:
                raise WorkspaceValidationFailed(
                    f"decision {decision} requires the regulatory authority")
            if not reference_clean:
                raise WorkspaceValidationFailed(
                    f"decision {decision} requires a reference identifier "
                    "(application/registration number as recorded by the authority)")
            if not evidence_clean:
                raise WorkspaceValidationFailed(
                    f"decision {decision} requires an evidence reference")
        if effective_on and expires_on and str(expires_on) < str(effective_on):
            raise WorkspaceValidationFailed("expires_on must not precede effective_on")
        mapped = regulatory_column_status(decision)
        medicine_uuid = _parse_uuid(medicine_id)
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "select id, country_code, regulatory_status, is_published"
                " from public.medicines where id = %s for update",
                (medicine_uuid,),
            )
            row = cur.fetchone()
            if row is None:
                raise WorkspaceNotFound(medicine_id)
            previous = row["regulatory_status"]
            if row["is_published"] and mapped != "approved":
                raise WorkspaceConflict(
                    "medicine is published; unpublish it (audited) before "
                    "recording a non-approved regulatory status")
            jurisdiction = str(row["country_code"] or "").strip().upper()
            cur.execute(
                "insert into public.medicine_regulatory_verifications"
                " (medicine_id, jurisdiction, decision, regulatory_authority,"
                "  reference_identifier, effective_on, expires_on,"
                "  evidence_reference, rationale, previous_regulatory_status,"
                "  recorded_regulatory_status, reviewer_id, reviewer_email)"
                " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
                " returning id, created_at",
                (medicine_uuid, jurisdiction, decision, authority_clean,
                 reference_clean, effective_on or None, expires_on or None,
                 evidence_clean, clean_rationale[:2000], previous, mapped,
                 actor.user_id, actor.email),
            )
            inserted = cur.fetchone()
            cur.execute(
                "update public.medicines set regulatory_status = %s,"
                " updated_at = now() where id = %s returning regulatory_status",
                (mapped, medicine_uuid),
            )
            new_status = cur.fetchone()["regulatory_status"]
            cur.execute(
                "insert into public.admin_audit_logs"
                " (actor_id, event_type, outcome, target_type, target_id, reason, correlation_id)"
                " values (%s, 'medicine_regulatory_verification', 'success', 'medicine', %s, %s, %s)",
                (actor.user_id, str(medicine_uuid),
                 (f"jurisdiction={jurisdiction};decision={decision}"
                  f";recorded={new_status};authority={authority_clean or 'none'}"
                  f";reference={reference_clean or 'none'}")[:1000],
                 correlation_id),
            )
            cur.execute(
                "insert into public.medicine_audit_log"
                " (medicine_id, action, actor, details)"
                " values (%s, 'regulatory_verified', %s, %s)",
                (medicine_uuid, actor.email, Json({
                    "reviewer": actor.email,
                    "jurisdiction": jurisdiction,
                    "decision": decision,
                    "previous_regulatory_status": previous,
                    "recorded_regulatory_status": new_status,
                    "regulatory_authority": authority_clean,
                    "reference_identifier": reference_clean,
                    "evidence_reference": evidence_clean,
                    "rationale": clean_rationale[:500],
                })),
            )
            conn.commit()
        return {
            "medicine_id": str(medicine_uuid),
            "verification_id": str(inserted["id"]),
            "jurisdiction": jurisdiction,
            "decision": decision,
            "previous_regulatory_status": previous,
            "recorded_regulatory_status": new_status,
            "reviewer": actor.email,
            "created_at": _iso(inserted["created_at"]),
        }
