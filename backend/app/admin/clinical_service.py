"""Phase 4.23 hosted clinical evidence review service.

Reviewers inspect staged medicine claims together with their full
evidence chain -- medicine/jurisdiction, source document and version,
licence metadata, the original passage (claim text as extracted),
locator, parser identity and ingestion run, supporting/conflicting
claims on the same medicine, and audit history -- then record one of
four decisions:

- ``verify``: claim becomes verified (still unpublished; publication is
  a separate publisher decision in the repository layer). Blocked unless
  the claim carries a persistent evidence locator, document SHA-256 and
  parser identity, its source licence is not restricted, and the actor is
  not the source submitter (self-approval blocked, Phase 4.27).
- ``reject``: claim becomes rejected (reason mandatory).
- ``defer``: claim stays pending with the deferral reason recorded in
  review notes and audit history (reason mandatory). Deferral is how a
  fidelity check that must not masquerade as clinical verification is
  recorded honestly.
- ``request_correction``: claim becomes ``needs_correction``
  (reason mandatory); corrections supersede, never rewrite.

Phase 4.27: a rationale is mandatory for every decision, verify included.

Reviewer identity always comes from the authenticated session actor --
never from request bodies. Verified claims are immutable here: any
further decision conflicts (correction/supersession is a separate path).
Every decision appends to both `medicine_audit_log` and
`admin_audit_logs` in one transaction.
"""

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Json

from app.admin.service import Actor, pooled_connection
from app.ingestion.normalizer import normalize_claim_text

CLINICAL_DECISIONS = ("verify", "reject", "defer", "request_correction")
# Phase 4.49: per-source-row decisions, independent of identity and claim
# verification. verify delegates to the Phase 4.26 path; reject records a
# terminal source rejection (never verifiable afterwards through this
# workflow); request_evidence leaves the row pending with the request
# preserved in review_notes and both audit trails.
SOURCE_DECISIONS = ("verify", "reject", "request_evidence")
CLAIM_STATUSES = (
    "pending_review", "needs_correction", "verified", "rejected", "superseded",
)
_AUDIT_ACTION = {
    "verify": "claim_verified",
    "reject": "claim_rejected",
    "defer": "claim_deferred",
    "request_correction": "claim_correction_requested",
}


class ClinicalNotFound(LookupError):
    pass


class ClinicalValidationFailed(ValueError):
    pass


class ClinicalConflict(RuntimeError):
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


# Phase 4.24: extraction text caps over time (2000 pre-4.24, 8000 now). A
# stored claim whose length lands EXACTLY on a cap may have been cut off
# mid-section; that is a warning for the reviewer, never proof either way.
_EXTRACTION_CAPS = (2000, 8000)


def _truncation_flags(text) -> dict:
    length = len(text or "")
    return {
        "claim_text_length": length,
        "possibly_truncated": length in _EXTRACTION_CAPS,
    }


def _relation_to_selected(selected: dict, related: dict) -> str:
    """Classify a same-medicine claim against the selected claim.

    ``supporting``: same type and same normalized text (independent
    corroboration). ``conflicting``: same type, different text.
    ``other_claim_type``: a different claim aspect entirely.
    """
    if related.get("claim_type") != selected.get("claim_type"):
        return "other_claim_type"
    if normalize_claim_text(str(related.get("claim_text") or "")) == normalize_claim_text(
        str(selected.get("claim_text") or "")
    ):
        return "supporting"
    return "conflicting"


def _version_metadata_complete(source_row: dict) -> bool | None:
    """Publish-gate version metadata for one medicine_sources row.

    Registered sources (``source_id`` set) need document hash, reference
    identifier and data version. Legacy unregistered rows are exempt
    (``None``); the repository publish gate enforces the same rule.
    """
    if not source_row.get("source_id"):
        return None
    return bool(
        source_row.get("source_hash")
        and source_row.get("reference_identifier")
        and source_row.get("data_version") is not None
    )


# Phase 4.26 review queue buckets. A pending candidate belongs to exactly
# one bucket: it either faces an already-verified claim of the same type on
# the same medicine ("conflicting_with_verified" — the reviewer adjudicates
# between preserved passages; nothing is auto-replaced or auto-rejected), or
# its claim type has no verified counterpart yet ("new_claim_type" — needs
# independent clinical assessment; extraction correctness is not clinical
# correctness).
QUEUE_BUCKETS = ("conflicting_with_verified", "new_claim_type")


def _queue_bucket(has_verified_same_type: bool) -> str:
    return "conflicting_with_verified" if has_verified_same_type else "new_claim_type"


def _source_verification_blockers(source_row: dict, actor_email: str) -> list[str]:
    """Fail-closed blockers for hosted source verification (Phase 4.26).

    Pure row-level checks, separate from state checks (already verified /
    rejected are conflicts handled by the caller):
    - a restricted-licence source can never serve as verified evidence;
    - a registered source with incomplete version metadata (hash /
      reference / data version) cannot be tied to an exact document, so
      suitability cannot be assessed — fail closed;
    - the reviewer who submitted the source cannot verify it
      (separation of duties / no self-approval).

    Licence permission alone never verifies a source: these checks say
    nothing about authenticity, which remains the reviewer's assessed
    rationale recorded with the decision.
    """
    blockers: list[str] = []
    if source_row.get("licence_status") == "restricted":
        blockers.append("source licence is restricted; it cannot be verified as evidence")
    if _version_metadata_complete(source_row) is False:
        blockers.append(
            "registered source has incomplete document version metadata "
            "(hash/reference/version); suitability cannot be assessed"
        )
    submitted_by = source_row.get("submitted_by")
    if submitted_by and actor_email and str(submitted_by) == actor_email:
        blockers.append("the reviewer who submitted this source cannot verify it (self-approval blocked)")
    return blockers


class ClinicalReviewService:
    def __init__(self, database_url: str) -> None:
        self._url = database_url

    def _connect(self):
        return pooled_connection(self._url)

    # -- reads ---------------------------------------------------------------

    _CLAIM_SELECT = (
        "select c.id, c.medicine_id, c.source_id, c.claim_type, c.claim_text,"
        " c.jurisdiction, c.is_verified, c.verification_status, c.reviewer,"
        " c.reviewed_at, c.review_notes, c.data_version, c.supersedes_claim_id,"
        " c.superseded_by_claim_id, c.evidence_locator, c.document_sha256,"
        " c.parser_name, c.parser_version, c.extraction_run_id,"
        " c.evidence_classification, c.created_at, c.updated_at,"
        # Phase 4.26: review-queue classification input — an already-verified
        # claim of the same type on the same medicine (pending candidates
        # facing one are the conflicting bucket; the rest are new claim types).
        " exists (select 1 from public.medicine_claims v"
        " where v.medicine_id = c.medicine_id and v.claim_type = c.claim_type"
        " and v.id <> c.id and v.verification_status = 'verified' and v.is_verified)"
        " as has_verified_same_type,"
        " m.generic_name as medicine_generic_name, m.country_code as medicine_country_code,"
        " m.verification_status as medicine_verification_status,"
        " m.is_published as medicine_is_published,"
        " m.regulatory_status as medicine_regulatory_status,"
        " ms.title as source_title, ms.url as source_url,"
        " ms.source_type as source_type, ms.publisher as source_publisher,"
        " ms.reference_identifier as source_reference_identifier,"
        " ms.data_version as source_data_version, ms.source_hash as source_hash,"
        " ms.effective_at as source_effective_at,"
        " ms.jurisdiction as source_jurisdiction, ms.licence_status as source_licence_status,"
        " ms.source_id as registered_source_id, ms.artifact_id as artifact_id,"
        " ms.parser_name as source_parser_name,"
        " ms.parser_version as source_parser_version,"
        " ms.extraction_run_id as source_extraction_run_id,"
        " ms.ingestion_run_id as source_ingestion_run_id,"
        " ms.source_row_hash as source_row_hash,"
        " ms.original_text as source_original_text,"
        " ms.licence_decision_id as licence_decision_id,"
        " ms.provenance_schema_version as provenance_schema_version,"
        " ms.provenance_status as provenance_status,"
        " ms.submitted_by as source_submitted_by,"
        " ms.verification_status as source_verification_status"
        " from public.medicine_claims c"
        " join public.medicines m on m.id = c.medicine_id"
        " left join public.medicine_sources ms on ms.id = c.source_id"
    )

    def list_claims(
        self, *, status: str | None = None, jurisdiction: str | None = None,
        medicine_id: str | None = None, search: str | None = None,
        queue: str | None = None,
        limit: int = 50, offset: int = 0,
    ) -> dict:
        limit = max(1, min(int(limit or 50), 200))
        offset = max(0, int(offset or 0))
        clauses: list[str] = []
        params: list = []
        if status:
            clauses.append("c.verification_status = %s")
            params.append(status)
        if queue:
            # Phase 4.26 review queue separation (see _queue_bucket). The
            # EXISTS/NOT EXISTS mirrors the annotated has_verified_same_type.
            exists_sql = (
                "exists (select 1 from public.medicine_claims v"
                " where v.medicine_id = c.medicine_id and v.claim_type = c.claim_type"
                " and v.id <> c.id and v.verification_status = 'verified' and v.is_verified)"
            )
            clauses.append(exists_sql if queue == "conflicting_with_verified" else f"not {exists_sql}")
        if jurisdiction:
            clauses.append("c.jurisdiction = %s")
            params.append(jurisdiction.strip().upper())
        if medicine_id:
            clauses.append("c.medicine_id = %s")
            params.append(medicine_id)
        if search:
            clauses.append(
                "(m.generic_name ilike %s or c.claim_text ilike %s or c.claim_type = %s)"
            )
            term = f"%{search.strip()}%"
            params.extend([term, term, search.strip()])
        joiner = " where " + " and ".join(clauses) if clauses else ""
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"select count(*) as n from public.medicine_claims c"
                f" join public.medicines m on m.id = c.medicine_id{joiner}",
                params,
            )
            total = int(cur.fetchone()["n"])
            cur.execute(
                self._CLAIM_SELECT + joiner
                + " order by c.created_at desc, c.id desc limit %s offset %s",
                [*params, limit, offset],
            )
            items = [_clean_row(dict(r)) for r in cur.fetchall()]
            # List view: claim text preview only, full text in detail.
            for item in items:
                text = item.get("claim_text") or ""
                item["claim_text_preview"] = text[:240]
                item.update(_truncation_flags(text))
                item["queue_bucket"] = _queue_bucket(bool(item.get("has_verified_same_type")))
                item.pop("claim_text", None)
        return {"total": total, "limit": limit, "offset": offset, "items": items}

    def get_claim(self, claim_id: str) -> dict:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(self._CLAIM_SELECT + " where c.id = %s", (claim_id,))
            claim = cur.fetchone()
            if claim is None:
                raise ClinicalNotFound(claim_id)
            claim = _clean_row(dict(claim))
            claim.update(_truncation_flags(claim.get("claim_text")))
            claim["queue_bucket"] = _queue_bucket(bool(claim.get("has_verified_same_type")))
            medicine_id = claim["medicine_id"]

            cur.execute(
                "select id, claim_type, claim_text, jurisdiction, is_verified,"
                " verification_status, reviewer, reviewed_at, evidence_locator,"
                " document_sha256, parser_name, parser_version, extraction_run_id,"
                " evidence_classification, source_id, created_at"
                " from public.medicine_claims where medicine_id = %s"
                " and id <> %s order by claim_type, created_at",
                (medicine_id, claim_id),
            )
            related = [_clean_row(dict(r)) for r in cur.fetchall()]
            for rel in related:
                rel["relation_to_selected"] = _relation_to_selected(claim, rel)
                rel.update(_truncation_flags(rel.get("claim_text")))
            same_type = [
                r for r in related if r.get("claim_type") == claim.get("claim_type")
            ]

            cur.execute(
                "select id, title, url, source_type, publisher,"
                " reference_identifier, data_version, source_hash, effective_at,"
                " jurisdiction, licence_status, source_id, artifact_id,"
                " parser_name, parser_version, extraction_run_id, ingestion_run_id,"
                " source_row_hash, licence_decision_id, provenance_schema_version,"
                " provenance_status, verification_status, is_verified,"
                " submitted_by, reviewer as source_reviewer, verified_at"
                " from public.medicine_sources where medicine_id = %s"
                " order by created_at, id",
                (medicine_id,),
            )
            medicine_sources = [_clean_row(dict(r)) for r in cur.fetchall()]
            for src in medicine_sources:
                src["version_metadata_complete"] = _version_metadata_complete(src)

            artifact = None
            if claim.get("artifact_id"):
                cur.execute(
                    "select id, original_filename, document_title, source_url,"
                    " mime_type, file_size_bytes, sha256, status, lifecycle_status,"
                    " jurisdiction, source_id, publication_date, retrieved_at"
                    " from public.evidence_artifacts where id = %s",
                    (claim["artifact_id"],),
                )
                artifact = _clean_row(cur.fetchone())

            licence_by_scope: dict = {}
            if claim.get("registered_source_id"):
                cur.execute(
                    "select distinct on (scope) scope, decision, evidence_reference,"
                    " reason, restrictions, reviewer_id, created_at"
                    " from public.source_licence_decisions where source_id = %s"
                    " order by scope, created_at desc, id desc",
                    (claim["registered_source_id"],),
                )
                licence_by_scope = {
                    r["scope"]: _clean_row(dict(r)) for r in cur.fetchall()
                }

            cur.execute(
                "select id, action, actor, details, ingestion_run_id, created_at"
                " from public.medicine_audit_log where medicine_id = %s"
                " order by created_at desc, id desc limit 100",
                (medicine_id,),
            )
            audit_history = [_clean_row(dict(r)) for r in cur.fetchall()]

        return {
            "claim": claim,
            "medicine_id": medicine_id,
            "same_type_claims": same_type,
            "related_claims": related,
            "medicine_sources": medicine_sources,
            "artifact": artifact,
            "licence_by_scope": licence_by_scope,
            "audit_history": audit_history,
        }

    # -- decisions -------------------------------------------------------------

    def decide(
        self, actor: Actor, claim_id: str, *, decision: str,
        reason: str | None, correlation_id: str | None,
    ) -> dict:
        if decision not in CLINICAL_DECISIONS:
            raise ClinicalValidationFailed(
                f"decision must be one of {', '.join(CLINICAL_DECISIONS)}"
            )
        reason_clean = (reason or "").strip()
        # Phase 4.27: every clinical decision — verify included — requires a
        # meaningful rationale, so the audit trail always captures which
        # evidence supports the outcome. (The hosted UI already enforced
        # this for adjudication; the service now enforces it for direct
        # API callers too.)
        if not reason_clean:
            raise ClinicalValidationFailed(f"decision {decision} requires a reason")
        if len(reason_clean) > 2000:
            raise ClinicalValidationFailed("reason is too long")

        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "select c.id, c.medicine_id, c.verification_status,"
                " c.evidence_locator, c.document_sha256, c.parser_name,"
                " c.parser_version, ms.licence_status as source_licence_status,"
                " ms.source_id as registered_source_id,"
                " ms.submitted_by as source_submitted_by"
                " from public.medicine_claims c"
                " left join public.medicine_sources ms on ms.id = c.source_id"
                " where c.id = %s for update of c",
                (claim_id,),
            )
            claim = cur.fetchone()
            if claim is None:
                raise ClinicalNotFound(claim_id)
            current = claim["verification_status"]
            if current == "verified":
                raise ClinicalConflict(
                    "verified claims are immutable; use the correction workflow"
                )
            if current == "superseded":
                raise ClinicalConflict("superseded claims cannot be decided")
            if current == "rejected" and decision != "reject":
                raise ClinicalConflict("rejected claims cannot be re-decided")
            if decision == "verify":
                missing = [
                    label for label, value in (
                        ("evidence_locator", claim.get("evidence_locator")),
                        ("document_sha256", claim.get("document_sha256")),
                        ("parser_name", claim.get("parser_name")),
                    ) if not value
                ]
                if missing:
                    raise ClinicalValidationFailed(
                        "claim lacks persistent evidence traceability "
                        f"({', '.join(missing)}); it cannot be verified"
                    )
                if claim.get("source_licence_status") == "restricted":
                    raise ClinicalValidationFailed(
                        "claim source licence is restricted; it cannot be verified"
                    )
                # Phase 4.27: separation of duties — the reviewer who
                # submitted the source cannot verify its claims.
                submitted_by = claim.get("source_submitted_by")
                if submitted_by and str(submitted_by) == actor.email:
                    raise ClinicalValidationFailed(
                        "the reviewer who submitted this source cannot verify its claims "
                        "(self-approval blocked)"
                    )

            if decision == "verify":
                new_status, is_verified = "verified", True
            elif decision == "reject":
                new_status, is_verified = "rejected", False
            elif decision == "request_correction":
                new_status, is_verified = "needs_correction", False
            else:  # defer: status unchanged, decision recorded on the row
                new_status, is_verified = current, bool(
                    claim.get("is_verified")
                )

            notes_prefix = {
                "verify": "Verified",
                "reject": "Rejected",
                "defer": "Deferred",
                "request_correction": "Correction requested",
            }[decision]
            notes = f"{notes_prefix}: {reason_clean}" if reason_clean else notes_prefix
            cur.execute(
                "update public.medicine_claims"
                " set verification_status = %s, is_verified = %s, reviewer = %s,"
                " reviewed_at = now(), review_notes = %s, updated_at = now()"
                " where id = %s returning id, verification_status, is_verified,"
                " reviewer, reviewed_at, review_notes",
                (new_status, is_verified, actor.email, notes, claim_id),
            )
            updated = _clean_row(dict(cur.fetchone()))

            cur.execute(
                "insert into public.medicine_audit_log"
                " (medicine_id, action, actor, details)"
                " values (%s, %s, %s, %s)",
                (
                    claim["medicine_id"],
                    _AUDIT_ACTION[decision],
                    actor.email,
                    Json({
                        "claim_id": claim_id,
                        "decision": decision,
                        "reason": reason_clean or None,
                        "previous_status": current,
                        "reviewer": actor.email,
                    }),
                ),
            )
            cur.execute(
                "insert into public.admin_audit_logs"
                " (actor_id, event_type, outcome, target_type, target_id, reason, correlation_id)"
                " values (%s, 'clinical_claim_decision', 'success', 'medicine_claim', %s, %s, %s)",
                (
                    actor.user_id, claim_id,
                    f"decision={decision};{reason_clean}"[:1000],
                    correlation_id,
                ),
            )
            conn.commit()
        return {
            "claim_id": claim_id,
            "decision": decision,
            "previous_status": current,
            "status": updated["verification_status"],
            "is_verified": bool(updated["is_verified"]),
            "reviewer": updated["reviewer"],
            "reviewed_at": updated["reviewed_at"],
            "review_notes": updated["review_notes"],
        }

    # -- source verification (Phase 4.26) ------------------------------------
    #
    # Hosted medicine-source verification, deliberately separate from claim
    # verification and from publisher approval: verifying a source attests
    # the reviewer's assessed suitability of that document (identity,
    # provenance, authenticity/version, jurisdiction, licence) for clinical
    # use. It verifies no claim and publishes nothing. A permitted licence
    # or a matching document hash alone never verifies a source — a
    # meaningful rationale is mandatory and every decision is dual-audited
    # with previous/new state.

    def verify_source(
        self, actor: Actor, source_row_id: str, *, rationale: str | None,
        correlation_id: str | None,
    ) -> dict:
        rationale_clean = (rationale or "").strip()
        if not rationale_clean:
            raise ClinicalValidationFailed("source verification requires a rationale")
        if len(rationale_clean) > 2000:
            raise ClinicalValidationFailed("rationale is too long")

        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "select id, medicine_id, source_id, licence_status, source_hash,"
                " reference_identifier, data_version, verification_status, is_verified,"
                " submitted_by from public.medicine_sources where id = %s for update",
                (source_row_id,),
            )
            source = cur.fetchone()
            if source is None:
                raise ClinicalNotFound(source_row_id)
            current = source.get("verification_status") or "pending_review"
            if current == "verified" or source.get("is_verified"):
                raise ClinicalConflict(
                    "source is already verified; verification is not re-recorded"
                )
            if current == "rejected":
                raise ClinicalConflict(
                    "rejected sources cannot be verified in this workflow"
                )
            blockers = _source_verification_blockers(source, actor.email)
            if blockers:
                raise ClinicalValidationFailed("; ".join(blockers))

            cur.execute(
                "update public.medicine_sources"
                " set is_verified = true, verification_status = 'verified',"
                " verified_at = now(), reviewer = %s, review_notes = %s, updated_at = now()"
                " where id = %s"
                " returning id, verification_status, is_verified, reviewer,"
                " verified_at, review_notes",
                (actor.email, f"Verified: {rationale_clean}", source_row_id),
            )
            updated = _clean_row(dict(cur.fetchone()))

            cur.execute(
                "insert into public.medicine_audit_log"
                " (medicine_id, action, actor, details)"
                " values (%s, %s, %s, %s)",
                (
                    source["medicine_id"],
                    "source_verified",
                    actor.email,
                    Json({
                        "source_row_id": source_row_id,
                        "registered_source_id": source.get("source_id"),
                        "decision": "verify",
                        "reason": rationale_clean,
                        "previous_status": current,
                        "reviewer": actor.email,
                    }),
                ),
            )
            cur.execute(
                "insert into public.admin_audit_logs"
                " (actor_id, event_type, outcome, target_type, target_id, reason, correlation_id)"
                " values (%s, 'clinical_source_verification', 'success', 'medicine_source', %s, %s, %s)",
                (
                    actor.user_id, source_row_id,
                    f"decision=verify;{rationale_clean}"[:1000],
                    correlation_id,
                ),
            )
            conn.commit()
        return {
            "source_row_id": source_row_id,
            "registered_source_id": source.get("source_id"),
            "decision": "verify",
            "previous_status": current,
            "status": updated["verification_status"],
            "is_verified": bool(updated["is_verified"]),
            "reviewer": updated["reviewer"],
            "verified_at": updated["verified_at"],
            "review_notes": updated["review_notes"],
        }

    def decide_source(
        self, actor: Actor, source_row_id: str, *, decision: str,
        rationale: str | None, correlation_id: str | None,
    ) -> dict:
        """Phase 4.49: verify / reject / request-evidence for one source row.

        ``verify`` is exactly the Phase 4.26 behaviour (same blockers,
        same state, delegating to `verify_source`). ``reject`` moves the
        row to the existing `rejected` status with is_verified staying
        false and verified_at staying NULL (schema invariants). 
        ``request_evidence`` keeps `pending_review` and records the
        request in review_notes + dual audit. Already verified/rejected
        rows are terminal here and conflict for every decision."""
        if decision not in SOURCE_DECISIONS:
            raise ClinicalValidationFailed(
                f"decision must be one of {', '.join(SOURCE_DECISIONS)}")
        if decision == "verify":
            return self.verify_source(
                actor, source_row_id, rationale=rationale,
                correlation_id=correlation_id)
        rationale_clean = (rationale or "").strip()
        if not rationale_clean:
            raise ClinicalValidationFailed(
                f"source decision {decision} requires a rationale")
        if len(rationale_clean) > 2000:
            raise ClinicalValidationFailed("rationale is too long")

        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "select id, medicine_id, source_id, verification_status,"
                " is_verified, reviewer, review_notes"
                " from public.medicine_sources where id = %s for update",
                (source_row_id,),
            )
            source = cur.fetchone()
            if source is None:
                raise ClinicalNotFound(source_row_id)
            current = source.get("verification_status") or "pending_review"
            if current == "verified" or source.get("is_verified"):
                raise ClinicalConflict(
                    "source is already verified; decisions are not re-recorded")
            if current == "rejected":
                raise ClinicalConflict(
                    "rejected sources cannot be re-decided in this workflow")
            if decision == "reject":
                new_status = "rejected"
                notes = f"Rejected: {rationale_clean}"
                audit_action = "source_rejected"
            else:  # request_evidence: row stays pending, request preserved
                new_status = "pending_review"
                notes = f"Evidence requested: {rationale_clean}"
                audit_action = "source_evidence_requested"
            cur.execute(
                "update public.medicine_sources"
                " set verification_status = %s, reviewer = %s, review_notes = %s,"
                " updated_at = now() where id = %s"
                " returning id, verification_status, is_verified, reviewer",
                (new_status, actor.email, notes, source_row_id),
            )
            updated = _clean_row(dict(cur.fetchone()))
            cur.execute(
                "insert into public.medicine_audit_log"
                " (medicine_id, action, actor, details)"
                " values (%s, %s, %s, %s)",
                (
                    source["medicine_id"],
                    audit_action,
                    actor.email,
                    Json({
                        "source_row_id": source_row_id,
                        "registered_source_id": source.get("source_id"),
                        "decision": decision,
                        "reason": rationale_clean,
                        "previous_status": current,
                        "new_status": new_status,
                        "reviewer": actor.email,
                    }),
                ),
            )
            cur.execute(
                "insert into public.admin_audit_logs"
                " (actor_id, event_type, outcome, target_type, target_id, reason, correlation_id)"
                " values (%s, 'clinical_source_decision', 'success', 'medicine_source', %s, %s, %s)",
                (
                    actor.user_id, source_row_id,
                    f"decision={decision};{rationale_clean}"[:1000],
                    correlation_id,
                ),
            )
            conn.commit()
        return {
            "source_row_id": source_row_id,
            "registered_source_id": source.get("source_id"),
            "decision": decision,
            "previous_status": current,
            "status": updated["verification_status"],
            "is_verified": bool(updated["is_verified"]),
            "reviewer": updated["reviewer"],
            "review_notes": notes,
        }
