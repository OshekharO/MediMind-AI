"""Phase 4.28 hosted multi-jurisdiction publication governance service.

Publication is the final, separate publisher decision. A medicine may be
published only after every gate passes: medicine identity verified,
sources verified, at least one clinically verified claim, no undecided
claims, complete document-version provenance, claim jurisdictions matching
the medicine's own jurisdiction, `publish` licence scope permitted for
every registered source relied on, regulatory status recorded as approved
for that jurisdiction, and the acting administrator holding
`review.publish`. The pure evaluator (`evaluate_eligibility`) mirrors the
repository publication gates (`MedicineRepository._assert_publishable` /
`_assert_publish_licence` / `publish_medicine`) gate for gate, and the
transactional publish path re-checks them under a row lock at publication
time -- exactly like the repository re-checks evidence so a correction
after verification stops publication.

Jurisdictions are extensible (`KNOWN_JURISDICTIONS`: IN, US, GB, EU,
GLOBAL). Evidence never crosses jurisdictions implicitly: a US claim does
not make a medicine approved in IN, an IN claim does not approve US, an EU
claim does not approve GB, and GLOBAL guidance (for example a WHO listing)
is never presented as national approval. Unknown regulatory status blocks
publication -- unknown is represented honestly, never upgraded by
inference. Publisher identity always comes from the authenticated session
actor -- never from request bodies -- and every publication appends to
both `medicine_audit_log` and `admin_audit_logs` in one transaction.
Clients cannot override gates: the publish payload carries only a
rationale (and an optional jurisdiction assertion that must match the
record), and all gate state is re-derived server-side.

Phase 4.34 (owner-directed relaxation): an acting administrator holding
the `Super Admin` role (session-derived, never client-supplied) may
publish despite blocked gates. This is an explicit, audited bypass --
never silent: every bypassed gate id is written to both
`medicine_audit_log.details` (`super_admin_bypass`, `bypassed_gates`)
and the admin audit reason, and returned to the caller. All other
actors remain blocked by any failed gate. Already-published
idempotency (409), the mandatory rationale, and jurisdiction-match
validation are request invariants, not gates, and still apply to
Super Admin bypasses.
"""

from collections.abc import Iterable

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Json

from app.admin.service import SUPER_ADMIN, Actor, pooled_connection
from app.ingestion.staging_gate import KNOWN_JURISDICTIONS

PUBLISH_PERMISSION = "review.publish"

# Gate ids, in evaluation order. Each gate reports passed / blocked /
# not_applicable with a human explanation, machine-readable outstanding
# items, and the record references it checked.
GATE_IDS = (
    "medicine_identity",
    "source_verification",
    "clinical_verification",
    "conflict_resolution",
    "provenance_metadata",
    "jurisdiction_consistency",
    "licence_scopes",
    "regulatory_status",
    "publisher_authorization",
    "repository_gates",
)

_UNDECIDED_STATUSES = ("pending_review", "needs_correction")


class PublicationNotFound(LookupError):
    pass


class PublicationValidationFailed(ValueError):
    pass


class PublicationConflict(RuntimeError):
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


def _gate(gate_id: str, status: str, explanation: str,
          outstanding: list | None = None, references: list | None = None) -> dict:
    return {
        "id": gate_id,
        "status": status,
        "explanation": explanation,
        "outstanding": outstanding or [],
        "references": references or [],
    }


def _is_verified_claim(claim: dict) -> bool:
    # Mirrors the repository predicate exactly: BOTH the status and the
    # flag must say verified.
    return claim.get("verification_status") == "verified" and bool(claim.get("is_verified"))


def _is_verified_source(source: dict) -> bool:
    return bool(source.get("is_verified")) or source.get("verification_status") == "verified"


def _strict_verified_source(source: dict | None) -> bool:
    # Repository `_assert_publishable` predicate (is_verified flag only);
    # used by the repository_gates mirror so the hosted path is never
    # looser than the repository path.
    return bool(source) and bool(source.get("is_verified"))


def evaluate_eligibility(medicine: dict, sources: list, claims: list,
                         licence_publish_by_source: dict,
                         actor_permissions: Iterable[str]) -> dict:
    """Pure publication-eligibility evaluation (Phase 4.28).

    Inputs are plain row dicts (medicine, its sources, its claims, the
    latest `publish` licence decision per registered source id, and the
    acting administrator's permission names). No database access, no
    mutation: identical inputs always produce identical gates, and no
    client-supplied field can enter the inputs. Jurisdiction is derived
    from the medicine record (`country_code`) -- never from the caller.
    """
    medicine_id = str(medicine.get("id"))
    country = str(medicine.get("country_code") or "").strip().upper()
    permissions = set(actor_permissions or ())
    sources_by_id = {str(s.get("id")): s for s in sources}
    verified_claims = [c for c in claims if _is_verified_claim(c)]
    relied_source_ids = [str(c.get("source_id")) for c in verified_claims]
    gates: list[dict] = []

    # -- medicine identity -------------------------------------------------
    status = medicine.get("verification_status") or "pending_review"
    if status == "verified" and str(medicine.get("generic_name") or "").strip():
        gates.append(_gate(
            "medicine_identity", "passed",
            "Medicine identity is verified (verification_status=verified). "
            "Identity verification is distinct from regulatory approval and "
            "from clinical-claim verification.",
            references=[f"medicine:{medicine_id}"],
        ))
    elif status == "rejected":
        gates.append(_gate(
            "medicine_identity", "blocked",
            "Medicine was rejected; a rejected medicine cannot be published.",
            outstanding=[f"medicine {medicine_id} is rejected"],
            references=[f"medicine:{medicine_id}"],
        ))
    else:
        gates.append(_gate(
            "medicine_identity", "blocked",
            f"Medicine identity is not verified (verification_status={status}). "
            "Identity review must complete first; this says nothing about "
            "regulatory approval in any jurisdiction.",
            outstanding=[f"medicine verification_status is {status}, not verified"],
            references=[f"medicine:{medicine_id}"],
        ))

    # -- source verification -----------------------------------------------
    unverified_relied = sorted({
        sid for sid in relied_source_ids
        if not _is_verified_source(sources_by_id.get(sid) or {})
    })
    if not sources:
        gates.append(_gate(
            "source_verification", "blocked",
            "Medicine has no sources; there is no evidence chain to verify.",
            outstanding=["no medicine_sources rows"],
            references=[f"medicine:{medicine_id}"],
        ))
    elif not any(_is_verified_source(s) for s in sources):
        gates.append(_gate(
            "source_verification", "blocked",
            "Medicine has no verified source. Source authenticity is assessed "
            "separately from licence permission and from claim verification.",
            outstanding=["no verified source"],
            references=[f"medicine:{medicine_id}"],
        ))
    elif unverified_relied:
        gates.append(_gate(
            "source_verification", "blocked",
            "Verified claim(s) rely on unverified source(s); every source a "
            "verified claim rests on must itself be verified.",
            outstanding=[f"unverified source {sid}" for sid in unverified_relied],
            references=[f"medicine_source:{sid}" for sid in unverified_relied],
        ))
    else:
        gates.append(_gate(
            "source_verification", "passed",
            "At least one source is verified and every source relied on by a "
            "verified claim is verified.",
            references=[f"medicine_source:{s.get('id')}" for s in sources if _is_verified_source(s)],
        ))

    # -- clinical verification ---------------------------------------------
    if not verified_claims:
        gates.append(_gate(
            "clinical_verification", "blocked",
            "Medicine has no verified claim. One verified claim is the minimum; "
            "extraction fidelity checks must not masquerade as clinical verification.",
            outstanding=["no verified claim"],
            references=[f"medicine:{medicine_id}"],
        ))
    else:
        gates.append(_gate(
            "clinical_verification", "passed",
            f"{len(verified_claims)} verified claim(s) present "
            f"({', '.join(sorted({str(c.get('claim_type')) for c in verified_claims}))}).",
            references=[f"claim:{c.get('id')}" for c in verified_claims],
        ))

    # -- conflict resolution -------------------------------------------------
    undecided = [
        c for c in claims
        if (c.get("verification_status") or "pending_review") in _UNDECIDED_STATUSES
    ]
    if undecided:
        gates.append(_gate(
            "conflict_resolution", "blocked",
            f"Medicine has {len(undecided)} undecided claim(s) awaiting review; "
            "conflicting passages are adjudicated by reviewers, never "
            "auto-resolved or silently dropped.",
            outstanding=[
                f"undecided {c.get('claim_type')} claim {c.get('id')} ({c.get('verification_status') or 'pending_review'})"
                for c in undecided
            ],
            references=[f"claim:{c.get('id')}" for c in undecided],
        ))
    else:
        gates.append(_gate(
            "conflict_resolution", "passed",
            "No undecided claims remain (rejected/superseded claims do not block).",
            references=[f"medicine:{medicine_id}"],
        ))

    # -- provenance metadata -------------------------------------------------
    incomplete_sources = sorted({
        str((sources_by_id.get(str(c.get("source_id"))) or {}).get("id"))
        for c in verified_claims
        if (sources_by_id.get(str(c.get("source_id"))) or {}).get("source_id")
        and not (
            (sources_by_id.get(str(c.get("source_id"))) or {}).get("source_hash")
            and (sources_by_id.get(str(c.get("source_id"))) or {}).get("reference_identifier")
            and (sources_by_id.get(str(c.get("source_id"))) or {}).get("data_version") is not None
        )
    })
    registered_relied_ids = {
        str((sources_by_id.get(str(c.get("source_id"))) or {}).get("source_id"))
        for c in verified_claims
        if (sources_by_id.get(str(c.get("source_id"))) or {}).get("source_id")
    }
    if not registered_relied_ids:
        gates.append(_gate(
            "provenance_metadata", "not_applicable",
            "No verified claim relies on a registered source; legacy "
            "unregistered rows are exempt, matching the repository gate.",
            references=[f"medicine:{medicine_id}"],
        ))
    elif incomplete_sources:
        gates.append(_gate(
            "provenance_metadata", "blocked",
            "Verified claim(s) rely on registered sources with incomplete "
            "document-version metadata (hash/reference/version); they cannot "
            "be tied to an exact document version.",
            outstanding=[f"incomplete version metadata on source {sid}" for sid in incomplete_sources],
            references=[f"medicine_source:{sid}" for sid in incomplete_sources],
        ))
    else:
        gates.append(_gate(
            "provenance_metadata", "passed",
            "Every registered source relied on carries a document hash, "
            "reference identifier and data version.",
            references=[f"medicine_source:{sid}" for sid in incomplete_sources] or [f"medicine:{medicine_id}"],
        ))

    # -- jurisdiction consistency ---------------------------------------------
    if country not in KNOWN_JURISDICTIONS:
        gates.append(_gate(
            "jurisdiction_consistency", "blocked",
            f"Medicine jurisdiction {country or '(missing)'!r} is not a supported "
            f"jurisdiction ({', '.join(KNOWN_JURISDICTIONS)}); unknown jurisdictions "
            "fail closed and are never rewritten to force a match.",
            outstanding=[f"unsupported medicine jurisdiction {country or '(missing)'}"],
            references=[f"medicine:{medicine_id}"],
        ))
    else:
        mismatched = [
            c for c in verified_claims
            if c.get("jurisdiction") and str(c["jurisdiction"]).strip().upper() != country
        ]
        if mismatched:
            gates.append(_gate(
                "jurisdiction_consistency", "blocked",
                f"Verified claim(s) were sourced in a different jurisdiction than "
                f"the medicine's {country}. Evidence in one jurisdiction never "
                "implies approval or applicability in another (US is not IN, "
                "EU is not GB, and GLOBAL guidance is not national approval).",
                outstanding=[
                    f"claim {c.get('id')} jurisdiction {str(c.get('jurisdiction')).upper()} != medicine {country}"
                    for c in mismatched
                ],
                references=[f"claim:{c.get('id')}" for c in mismatched],
            ))
        else:
            gates.append(_gate(
                "jurisdiction_consistency", "passed",
                f"Every verified claim with a recorded jurisdiction matches the "
                f"medicine's {country} jurisdiction.",
                references=[f"medicine:{medicine_id}"],
            ))

    # -- licence scopes ---------------------------------------------------------
    if not registered_relied_ids:
        gates.append(_gate(
            "licence_scopes", "not_applicable",
            "No verified claim relies on a registered source, so no publish "
            "licence scope is required (legacy rows exempt, as before). "
            "Licence permission never verifies a source or a claim.",
            references=[f"medicine:{medicine_id}"],
        ))
    else:
        licence_outstanding = []
        for sid in sorted(registered_relied_ids):
            latest = licence_publish_by_source.get(sid)
            if latest != "permitted":
                licence_outstanding.append(
                    f"source {sid}: latest publish licence is {latest or 'missing'} (must be permitted)"
                )
        if licence_outstanding:
            gates.append(_gate(
                "licence_scopes", "blocked",
                "Publication requires the `publish` licence scope to be exactly "
                "`permitted` for every registered source relied on. Private "
                "store/extract/display permission never implies publication rights.",
                outstanding=licence_outstanding,
                references=[f"source:{sid}" for sid in sorted(registered_relied_ids)],
            ))
        else:
            gates.append(_gate(
                "licence_scopes", "passed",
                "Latest publish licence decision is permitted for every "
                "registered source relied on.",
                references=[f"source:{sid}" for sid in sorted(registered_relied_ids)],
            ))

    # -- regulatory status --------------------------------------------------------
    regulatory = str(medicine.get("regulatory_status") or "unknown").strip().lower()
    if regulatory == "approved":
        gates.append(_gate(
            "regulatory_status", "passed",
            f"Regulatory status is recorded as approved for {country}. Approval "
            "is jurisdiction-specific and is never inferred from another "
            "jurisdiction's evidence or listings.",
            references=[f"medicine:{medicine_id}"],
        ))
    elif regulatory == "unknown":
        gates.append(_gate(
            "regulatory_status", "blocked",
            f"Regulatory approval in {country} is unknown. Unknown status is "
            "represented honestly and blocks publication; it must never be "
            "presented as, or upgraded to, approval.",
            outstanding=[f"regulatory_status unknown for {country}"],
            references=[f"medicine:{medicine_id}"],
        ))
    elif regulatory in ("withdrawn", "restricted"):
        gates.append(_gate(
            "regulatory_status", "blocked",
            f"Regulatory status is {regulatory} for {country}; such a medicine "
            "cannot be published as approved information.",
            outstanding=[f"regulatory_status {regulatory} for {country}"],
            references=[f"medicine:{medicine_id}"],
        ))
    else:
        gates.append(_gate(
            "regulatory_status", "blocked",
            f"Unrecognized regulatory status {regulatory!r}; fails closed.",
            outstanding=[f"regulatory_status {regulatory!r} unrecognized"],
            references=[f"medicine:{medicine_id}"],
        ))

    # -- publisher authorization ----------------------------------------------------
    if PUBLISH_PERMISSION in permissions:
        gates.append(_gate(
            "publisher_authorization", "passed",
            "Acting administrator holds review.publish. Publisher approval is "
            "separate from identity review, source verification and clinical "
            "verification; holding those never implies publish rights.",
            references=[f"medicine:{medicine_id}"],
        ))
    else:
        gates.append(_gate(
            "publisher_authorization", "blocked",
            "Acting administrator does not hold review.publish; only Super "
            "Admin / Publisher roles may publish.",
            outstanding=["missing permission review.publish"],
            references=[f"medicine:{medicine_id}"],
        ))

    # -- repository gates mirror ------------------------------------------------------
    repo_outstanding: list[str] = []
    if not any(_strict_verified_source(s) for s in sources):
        repo_outstanding.append("medicine has no verified source")
    if not verified_claims:
        repo_outstanding.append("medicine has no verified claim")
    if undecided:
        repo_outstanding.append(f"medicine has {len(undecided)} undecided claim(s) awaiting review")
    unverified_source_claims = [
        str(c.get("id")) for c in verified_claims
        if not _strict_verified_source(sources_by_id.get(str(c.get("source_id") or "")))
    ]
    if unverified_source_claims:
        repo_outstanding.append(
            "verified claim(s) rely on unverified sources: " + ", ".join(unverified_source_claims)
        )
    mismatched_repo = [
        str(c.get("id")) for c in verified_claims
        if c.get("jurisdiction") and str(c["jurisdiction"]).strip().upper() != country
    ]
    if mismatched_repo:
        repo_outstanding.append(
            f"verified claim(s) jurisdiction does not match medicine country {country}: "
            + ", ".join(mismatched_repo)
        )
    if incomplete_sources:
        repo_outstanding.append(
            "verified claim(s) rely on registered sources with incomplete "
            "document version metadata: " + ", ".join(incomplete_sources)
        )
    for sid in sorted(registered_relied_ids):
        latest = licence_publish_by_source.get(sid)
        if latest != "permitted":
            repo_outstanding.append(
                f"missing required licence scope publish for source {sid} (latest: {latest or 'missing'})"
            )
    if repo_outstanding:
        gates.append(_gate(
            "repository_gates", "blocked",
            "Repository publication gates (MedicineRepository._assert_publishable "
            "+ _assert_publish_licence) do not all pass; the hosted publisher "
            "cannot be looser than the repository.",
            outstanding=repo_outstanding,
            references=[f"medicine:{medicine_id}"],
        ))
    else:
        gates.append(_gate(
            "repository_gates", "passed",
            "All repository publication gates pass on re-check (verified "
            "source + verified claim, no undecided claims, verified claims on "
            "verified sources, jurisdiction match, version metadata, publish licence).",
            references=[f"medicine:{medicine_id}"],
        ))

    already_published = bool(medicine.get("is_published"))
    blocked_ids = [g["id"] for g in gates if g["status"] == "blocked"]
    eligible = not blocked_ids and not already_published
    return {
        "medicine_id": medicine_id,
        "jurisdiction": country or None,
        "eligible": eligible,
        "already_published": already_published,
        "gates": gates,
        "blocked_gate_ids": blocked_ids,
        "outstanding_items": [item for g in gates for item in g["outstanding"]],
    }


_MEDICINE_COLUMNS = (
    "id, generic_name, normalized_name, manufacturer, strength_text,"
    " dosage_form, route_of_admin, country_code, regulatory_status,"
    " requires_prescription, verification_status, is_published,"
    " verified_by, verified_at, data_version, created_at, updated_at"
)
_SOURCE_COLUMNS = (
    "id, medicine_id, title, url, source_type, publisher, jurisdiction,"
    " source_hash, licence_status, verification_status, is_verified,"
    " source_id, reference_identifier, data_version, parser_name,"
    " parser_version, submitted_by, reviewer, verified_at"
)
_CLAIM_COLUMNS = (
    "id, medicine_id, source_id, claim_type, claim_text, jurisdiction,"
    " verification_status, is_verified, reviewer, reviewed_at,"
    " evidence_locator, document_sha256, parser_name, parser_version"
)


class PublicationService:
    def __init__(self, database_url: str) -> None:
        self._url = database_url

    def _connect(self):
        return pooled_connection(self._url)

    # -- helpers ---------------------------------------------------------------

    @staticmethod
    def _licence_publish_map(cur, registered_source_ids: list) -> dict:
        """Latest `publish` licence decision per registered source id."""
        if not registered_source_ids:
            return {}
        cur.execute(
            "select distinct on (source_id) source_id, decision"
            " from public.source_licence_decisions"
            " where scope = 'publish' and source_id = any(%s)"
            " order by source_id, created_at desc, id desc",
            (registered_source_ids,),
        )
        return {str(r["source_id"]): r["decision"] for r in cur.fetchall()}

    @staticmethod
    def _licence_by_scope(cur, registered_source_ids: list) -> dict:
        """Latest decision per (source, scope) for display."""
        if not registered_source_ids:
            return {}
        cur.execute(
            "select distinct on (source_id, scope) source_id, scope, decision,"
            " evidence_reference, reason, restrictions, reviewer_id, created_at"
            " from public.source_licence_decisions"
            " where source_id = any(%s)"
            " order by source_id, scope, created_at desc, id desc",
            (registered_source_ids,),
        )
        grouped: dict = {}
        for row in cur.fetchall():
            grouped.setdefault(str(row["source_id"]), {})[row["scope"]] = _clean_row(dict(row))
        return grouped

    @staticmethod
    def _registered_ids(sources: list) -> list:
        return sorted({str(s["source_id"]) for s in sources if s.get("source_id")})

    # -- reads -----------------------------------------------------------------

    def list_medicines(self, *, actor_permissions: Iterable[str],
                       actor_roles: Iterable[str] = (),
                       jurisdiction: str | None = None,
                       verification_status: str | None = None,
                       published: bool | None = None,
                       source_id: str | None = None,
                       search: str | None = None,
                       limit: int = 50, offset: int = 0) -> dict:
        limit = max(1, min(int(limit or 50), 200))
        offset = max(0, int(offset or 0))
        clauses: list[str] = []
        params: list = []
        if jurisdiction:
            clauses.append("country_code = %s")
            params.append(jurisdiction.strip().upper())
        if verification_status:
            clauses.append("verification_status = %s")
            params.append(verification_status)
        if published is not None:
            clauses.append("is_published = %s")
            params.append(published)
        if source_id:
            clauses.append(
                "exists (select 1 from public.medicine_sources msf"
                " where msf.medicine_id = medicines.id and msf.source_id = %s)"
            )
            params.append(source_id.strip())
        if search:
            clauses.append("generic_name ilike %s")
            params.append(f"%{search.strip()}%")
        joiner = " where " + " and ".join(clauses) if clauses else ""
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(f"select count(*) as n from public.medicines{joiner}", params)
            total = int(cur.fetchone()["n"])
            cur.execute(
                f"select {_MEDICINE_COLUMNS} from public.medicines{joiner}"
                " order by generic_name, country_code limit %s offset %s",
                [*params, limit, offset],
            )
            medicines = [_clean_row(dict(r)) for r in cur.fetchall()]
            ids = [m["id"] for m in medicines]
            sources_by_medicine: dict = {}
            claims_by_medicine: dict = {}
            if ids:
                cur.execute(
                    f"select {_SOURCE_COLUMNS} from public.medicine_sources"
                    " where medicine_id = any(%s) order by created_at, id",
                    (ids,),
                )
                for row in cur.fetchall():
                    sources_by_medicine.setdefault(str(row["medicine_id"]), []).append(
                        _clean_row(dict(row))
                    )
                cur.execute(
                    f"select {_CLAIM_COLUMNS} from public.medicine_claims"
                    " where medicine_id = any(%s) order by created_at, id",
                    (ids,),
                )
                for row in cur.fetchall():
                    claims_by_medicine.setdefault(str(row["medicine_id"]), []).append(
                        _clean_row(dict(row))
                    )
            all_sources = [s for rows in sources_by_medicine.values() for s in rows]
            licence_map = self._licence_publish_map(cur, self._registered_ids(all_sources))
            items = []
            for medicine in medicines:
                mid = str(medicine["id"])
                evaluation = evaluate_eligibility(
                    medicine,
                    sources_by_medicine.get(mid, []),
                    claims_by_medicine.get(mid, []),
                    licence_map,
                    actor_permissions,
                )
                items.append({
                    **medicine,
                    "jurisdiction": evaluation["jurisdiction"],
                    "eligible": evaluation["eligible"],
                    "already_published": evaluation["already_published"],
                    "super_admin_bypass": SUPER_ADMIN in set(actor_roles or ()),
                    "blocked_gate_ids": evaluation["blocked_gate_ids"],
                })
        return {"total": total, "limit": limit, "offset": offset, "items": items}

    def get_eligibility(self, medicine_id: str, *, actor_permissions: Iterable[str],
                        actor_roles: Iterable[str] = ()) -> dict:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"select {_MEDICINE_COLUMNS} from public.medicines where id = %s",
                (medicine_id,),
            )
            medicine = _clean_row(cur.fetchone())
            if medicine is None:
                raise PublicationNotFound(medicine_id)
            cur.execute(
                f"select {_SOURCE_COLUMNS} from public.medicine_sources"
                " where medicine_id = %s order by created_at, id",
                (medicine_id,),
            )
            sources = [_clean_row(dict(r)) for r in cur.fetchall()]
            cur.execute(
                f"select {_CLAIM_COLUMNS} from public.medicine_claims"
                " where medicine_id = %s order by claim_type, created_at, id",
                (medicine_id,),
            )
            claims = [_clean_row(dict(r)) for r in cur.fetchall()]
            registered = self._registered_ids(sources)
            licence_map = self._licence_publish_map(cur, registered)
            licence_by_scope = self._licence_by_scope(cur, registered)
        evaluation = evaluate_eligibility(medicine, sources, claims, licence_map, actor_permissions)
        claims_summary: dict = {}
        for claim in claims:
            claims_summary[claim.get("claim_type")] = claims_summary.get(claim.get("claim_type"), {})
            bucket = claims_summary[claim.get("claim_type")]
            status_key = claim.get("verification_status") or "pending_review"
            bucket[status_key] = bucket.get(status_key, 0) + 1
        claim_previews = [
            {
                "id": c["id"],
                "claim_type": c.get("claim_type"),
                "jurisdiction": c.get("jurisdiction"),
                "verification_status": c.get("verification_status"),
                "is_verified": bool(c.get("is_verified")),
                "claim_text_preview": (c.get("claim_text") or "")[:240],
            }
            for c in claims
        ]
        return {
            "medicine": medicine,
            "jurisdiction": evaluation["jurisdiction"],
            "eligible": evaluation["eligible"],
            "already_published": evaluation["already_published"],
            "super_admin_bypass": SUPER_ADMIN in set(actor_roles or ()),
            "blocked_gate_ids": evaluation["blocked_gate_ids"],
            "outstanding_items": evaluation["outstanding_items"],
            "gates": evaluation["gates"],
            "sources": sources,
            "claims": claim_previews,
            "claims_summary": claims_summary,
            "licence_by_source": licence_by_scope,
        }

    # -- publication -------------------------------------------------------------

    def publish(self, actor: Actor, medicine_id: str, *, rationale: str | None,
                jurisdiction: str | None, correlation_id: str | None) -> dict:
        """Transactionally publish one medicine after full gate re-check.

        The medicine row is locked (`SELECT ... FOR UPDATE`), every gate is
        re-derived from stored rows (client-supplied gate state is ignored
        by construction), and the update is conditional on the medicine
        still being verified and unpublished -- concurrent or duplicate
        publication conflicts instead of double-publishing. Blocked gates
        abort with 422 for non-Super-Admin actors and leave
        `is_published` untouched; a session-derived Super Admin instead
        publishes via the Phase 4.34 audited bypass (blocked gate ids
        recorded in both audit trails). An optional
        jurisdiction assertion must equal the medicine's own jurisdiction.
        """
        rationale_clean = (rationale or "").strip()
        if not rationale_clean:
            raise PublicationValidationFailed("publication requires a rationale")
        if len(rationale_clean) > 2000:
            raise PublicationValidationFailed("rationale is too long")

        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"select {_MEDICINE_COLUMNS} from public.medicines"
                " where id = %s for update",
                (medicine_id,),
            )
            medicine_raw = cur.fetchone()
            if medicine_raw is None:
                raise PublicationNotFound(medicine_id)
            medicine = _clean_row(dict(medicine_raw))
            if medicine.get("is_published"):
                raise PublicationConflict("medicine is already published")
            derived = str(medicine.get("country_code") or "").strip().upper()
            if jurisdiction is not None:
                asserted = str(jurisdiction).strip().upper()
                if asserted != derived:
                    raise PublicationValidationFailed(
                        f"jurisdiction {asserted} does not match the medicine's "
                        f"jurisdiction {derived}; jurisdiction is derived from "
                        "the medicine record and cannot be overridden"
                    )
            # Lock the medicine's source/claim rows too (after the medicine
            # row lock): a concurrent clinical decision then either commits
            # before this read (and is seen by the gates) or waits until
            # publication commits -- no stale-snapshot publication. Clinical
            # decisions lock only claim rows, never the medicine row, so this
            # ordering cannot deadlock.
            cur.execute(
                f"select {_SOURCE_COLUMNS} from public.medicine_sources"
                " where medicine_id = %s order by created_at, id for update",
                (medicine_id,),
            )
            sources = [_clean_row(dict(r)) for r in cur.fetchall()]
            cur.execute(
                f"select {_CLAIM_COLUMNS} from public.medicine_claims"
                " where medicine_id = %s order by claim_type, created_at, id for update",
                (medicine_id,),
            )
            claims = [_clean_row(dict(r)) for r in cur.fetchall()]
            licence_map = self._licence_publish_map(cur, self._registered_ids(sources))

            evaluation = evaluate_eligibility(medicine, sources, claims, licence_map, actor.permissions)
            # Phase 4.34 owner-directed relaxation: a session-derived
            # Super Admin may bypass every blocked gate. The bypass is
            # explicit and audited (both audit trails below record the
            # bypassed gate ids); every other actor stays blocked.
            is_super_admin = SUPER_ADMIN in set(actor.roles or ())
            bypassed_gates = (
                list(evaluation["blocked_gate_ids"]) if is_super_admin else []
            )
            if evaluation["blocked_gate_ids"] and not is_super_admin:
                details = []
                for gate in evaluation["gates"]:
                    if gate["status"] == "blocked":
                        first = gate["outstanding"][0] if gate["outstanding"] else gate["explanation"]
                        details.append(f"{gate['id']}: {first}")
                raise PublicationValidationFailed(
                    "medicine is not eligible for publication: " + "; ".join(details)
                )
            if evaluation["already_published"]:
                raise PublicationConflict("medicine is already published")

            if bypassed_gates:
                cur.execute(
                    "update public.medicines set is_published = true"
                    " where id = %s and is_published = false"
                    " returning id, is_published, verification_status, country_code",
                    (medicine_id,),
                )
            else:
                cur.execute(
                    "update public.medicines set is_published = true"
                    " where id = %s and verification_status = 'verified'"
                    " and is_published = false"
                    " returning id, is_published, verification_status, country_code",
                    (medicine_id,),
                )
            updated = cur.fetchone()
            if updated is None:
                raise PublicationConflict(
                    "medicine state changed concurrently; publication aborted"
                )
            updated = _clean_row(dict(updated))

            passed_gates = [g["id"] for g in evaluation["gates"] if g["status"] == "passed"]
            cur.execute(
                "insert into public.medicine_audit_log"
                " (medicine_id, action, actor, details)"
                " values (%s, 'published', %s, %s)",
                (
                    medicine_id,
                    actor.email,
                    Json({
                        "jurisdiction": derived,
                        "rationale": rationale_clean,
                        "publisher": actor.email,
                        "gates_passed": passed_gates,
                        "super_admin_bypass": bool(bypassed_gates),
                        "bypassed_gates": bypassed_gates,
                        "gates_not_applicable": [
                            g["id"] for g in evaluation["gates"] if g["status"] == "not_applicable"
                        ],
                    }),
                ),
            )
            admin_reason = f"jurisdiction={derived};{rationale_clean}"
            if bypassed_gates:
                admin_reason += (
                    ";super_admin_bypass=bypassed_gates:"
                    + ",".join(bypassed_gates)
                )
            cur.execute(
                "insert into public.admin_audit_logs"
                " (actor_id, event_type, outcome, target_type, target_id, reason, correlation_id)"
                " values (%s, 'medicine_publication', 'success', 'medicine', %s, %s, %s)",
                (
                    actor.user_id, medicine_id,
                    admin_reason[:1000],
                    correlation_id,
                ),
            )
            conn.commit()
        return {
            "medicine_id": medicine_id,
            "status": "published",
            "jurisdiction": derived,
            "is_published": True,
            "verification_status": updated["verification_status"],
            "publisher": actor.email,
            "gates_passed": passed_gates,
            "super_admin_bypass": bool(bypassed_gates),
            "bypassed_gate_ids": bypassed_gates,
            "blocked_gate_ids": [],
        }

    def publish_batch(self, actor: Actor, medicine_ids, *, rationale: str | None,
                      correlation_id: str | None) -> dict:
        """Phase 4.49: safe bulk publication with per-record results.

        Every item goes through the single-record `publish` path (full
        gate re-derivation under row locks, mandatory rationale, dual
        audit, session-derived Super Admin bypass semantics). Failures
        are per-record and never abort the batch; the summary never
        claims success for skipped items."""
        rationale_clean = (rationale or "").strip()
        if not rationale_clean:
            raise PublicationValidationFailed("publication requires a rationale")
        if len(rationale_clean) > 2000:
            raise PublicationValidationFailed("rationale is too long")
        if not medicine_ids or len(medicine_ids) > 100:
            raise PublicationValidationFailed(
                "medicine_ids must contain between 1 and 100 items")
        seen: list[str] = []
        for raw in medicine_ids:
            if raw not in seen:
                seen.append(raw)
        published, skipped = [], []
        for raw in seen:
            try:
                result = self.publish(actor, str(raw), rationale=rationale_clean,
                                      jurisdiction=None, correlation_id=correlation_id)
            except PublicationNotFound:
                skipped.append({"medicine_id": str(raw), "reason": "medicine not found"})
                continue
            except PublicationConflict as exc:
                skipped.append({"medicine_id": str(raw), "reason": str(exc)})
                continue
            except PublicationValidationFailed as exc:
                skipped.append({"medicine_id": str(raw), "reason": str(exc)})
                continue
            published.append(result)
        return {
            "published_count": len(published),
            "skipped_count": len(skipped),
            "published": published,
            "skipped": skipped,
        }

    def unpublish(self, actor: Actor, medicine_id: str, *, rationale: str | None,
                  jurisdiction: str | None, correlation_id: str | None) -> dict:
        """Reverse a publication (Phase 4.37 reversibility).

        Super Admin only (session-derived role; the `review.publish`
        permission is additionally enforced by the router). Requires a
        rationale like publication. Flips `is_published` back to false
        under a row lock and appends to both audit trails in the same
        transaction; append-only history is never rewritten or deleted,
        so a later re-publication remains attributable end to end.
        Unpublishing a medicine that is not published conflicts (409).
        """
        if SUPER_ADMIN not in set(actor.roles or ()):
            raise PublicationValidationFailed(
                "only a Super Admin may unpublish a medicine"
            )
        rationale_clean = (rationale or "").strip()
        if not rationale_clean:
            raise PublicationValidationFailed("unpublication requires a rationale")
        if len(rationale_clean) > 2000:
            raise PublicationValidationFailed("rationale is too long")

        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"select {_MEDICINE_COLUMNS} from public.medicines"
                " where id = %s for update",
                (medicine_id,),
            )
            medicine_raw = cur.fetchone()
            if medicine_raw is None:
                raise PublicationNotFound(medicine_id)
            medicine = _clean_row(dict(medicine_raw))
            if not medicine.get("is_published"):
                raise PublicationConflict("medicine is not published")
            derived = str(medicine.get("country_code") or "").strip().upper()
            if jurisdiction is not None:
                asserted = str(jurisdiction).strip().upper()
                if asserted != derived:
                    raise PublicationValidationFailed(
                        f"jurisdiction {asserted} does not match the medicine's "
                        f"jurisdiction {derived}; jurisdiction is derived from "
                        "the medicine record and cannot be overridden"
                    )
            cur.execute(
                "update public.medicines set is_published = false"
                " where id = %s and is_published = true"
                " returning id, is_published, verification_status, country_code",
                (medicine_id,),
            )
            updated = cur.fetchone()
            if updated is None:
                raise PublicationConflict(
                    "medicine state changed concurrently; unpublication aborted"
                )
            cur.execute(
                "insert into public.medicine_audit_log"
                " (medicine_id, action, actor, details)"
                " values (%s, 'unpublished', %s, %s)",
                (
                    medicine_id,
                    actor.email,
                    Json({
                        "jurisdiction": derived,
                        "rationale": rationale_clean,
                        "publisher": actor.email,
                        "previous_is_published": True,
                    }),
                ),
            )
            admin_reason = f"jurisdiction={derived};{rationale_clean}"
            cur.execute(
                "insert into public.admin_audit_logs"
                " (actor_id, event_type, outcome, target_type, target_id, reason, correlation_id)"
                " values (%s, 'medicine_unpublication', 'success', 'medicine', %s, %s, %s)",
                (
                    actor.user_id, medicine_id,
                    admin_reason[:1000],
                    correlation_id,
                ),
            )
            conn.commit()
        return {
            "medicine_id": medicine_id,
            "status": "unpublished",
            "jurisdiction": derived,
            "is_published": False,
            "verification_status": medicine.get("verification_status"),
            "publisher": actor.email,
        }
