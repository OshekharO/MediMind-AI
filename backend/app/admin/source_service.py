"""Phase 4.12 hosted source service: registry reads, licence workflow, staging readiness.

Single source of truth for source classifications remains
`app.ingestion.source_registry` (mirrored into the DB-backed
`public.sources` table by migration 18). This service adds:

- Enriched registry reads: DB rows (or the code registry pre-migration)
  joined with the latest human licence decision per scope and artifact
  counts. Sources with no recorded decision report every scope as
  `pending` -- unresolved is explicit, never silently permitted.
- Licence decisions (R3): append-only rows in
  `source_licence_decisions`, actor taken from the Phase 4.7 session
  only. The uploader of a source's artifacts (or its registrar) can
  never approve it: self-approval fails closed with a conflict. In
  production the Super Admin uploaded the corpus artifacts, so licence
  decisions for those sources require the independent second
  `sources.licence.review` holder: the Data Reviewer (Phase 4.16
  migration 20 grants that dedicated permission to the role, plus
  Super Admin; the broader source-management permission stays
  Super-Admin-only).
- Identity-staging readiness (R7): loads the context for the pure
  evaluator in `app.ingestion.staging_gate` and reports blockers.
  Readiness is informational only; it stages nothing.

Nothing here fetches URLs, uploads, verifies, or publishes anything.
"""

import psycopg
from psycopg.rows import dict_row

from app.db_pool import pooled_connection
from app.ingestion.source_registry import DOCUMENT_SHA256_TO_SOURCE, get_source, list_sources
from app.ingestion.staging_gate import (
    SUPPORTED_PARSER_FORMATS,
    StagingContext,
    StagingRequest,
    evaluate_identity_staging,
)

LICENCE_SCOPES = (
    "store", "extract", "reproduce", "display", "publish",
    "identity_only", "clinical_claims",
)
LICENCE_DECISIONS = ("permitted", "permitted_with_restrictions", "not_permitted", "deferred")


class SourceNotFound(LookupError):
    pass


class SourceValidationFailed(ValueError):
    pass


class SourceConflict(RuntimeError):
    """Self-approval or another fail-closed workflow conflict."""


def _iso(value):
    return value.isoformat() if value is not None else None


class SourceService:
    def __init__(self, database_url: str) -> None:
        self._url = database_url

    def _connect(self):
        return pooled_connection(self._url)

    # -- registry reads -------------------------------------------------------

    def _db_sources(self, conn, cur) -> list[dict] | None:
        """DB-backed registry rows, or None when the table is absent
        (pre-migration deploy): callers fall back to the code registry."""
        try:
            cur.execute(
                "select source_id, display_name, publisher, jurisdiction,"
                " source_type, usage, licence_basis, formats, homepage,"
                " canonical_url, publication_date, notes"
                " from public.sources order by source_id"
            )
            rows = cur.fetchall()
        except psycopg.errors.UndefinedTable:
            conn.rollback()  # clear the aborted transaction before reuse
            return None
        out = []
        for r in rows:
            entry = {
                "source_id": r["source_id"],
                "display_name": r["display_name"],
                "publisher": r["publisher"],
                "jurisdiction": r["jurisdiction"],
                "source_type": r["source_type"],
                "usage": r["usage"],
                "licence_basis": r["licence_basis"],
                "formats": list(r["formats"] or []),
                "homepage": r["homepage"],
                "canonical_url": r["canonical_url"],
                "publication_date": _iso(r["publication_date"]),
                "notes": r["notes"],
                "registry_origin": "database",
            }
            out.append(entry)
        return out or None

    def list_sources_enriched(self, actor_id: str | None = None) -> dict:
        with self._connect() as conn:
            with conn.cursor() as cur:
                db_rows = self._db_sources(conn, cur)
                entries = db_rows
                if entries is None:
                    entries = [
                        {**d.to_dict(), "canonical_url": d.homepage,
                         "publication_date": None, "registry_origin": "code_fallback"}
                        for d in list_sources()
                    ]
                # Latest licence decision per (source, scope). The
                # `restrictions` column arrives with Phase 4.16
                # migration 20; fall back to the pre-20 column list on
                # databases where it is not applied yet.
                latest: dict[tuple[str, str], dict] = {}
                licence_query = (
                    "select distinct on (d.source_id, d.scope)"
                    " d.source_id, d.scope, d.decision, d.evidence_reference,"
                    " d.reason, d.created_at, u.email as reviewer_email{restrictions}"
                    " from public.source_licence_decisions d"
                    " left join public.admin_users u on u.id = d.reviewer_id"
                    " order by d.source_id, d.scope, d.created_at desc, d.id desc"
                )
                try:
                    cur.execute(licence_query.format(restrictions=", d.restrictions"))
                    latest_rows = cur.fetchall()
                except psycopg.errors.UndefinedColumn:
                    conn.rollback()
                    cur.execute(licence_query.format(restrictions=""))
                    latest_rows = cur.fetchall()
                except psycopg.errors.UndefinedTable:
                    conn.rollback()
                    latest_rows = []
                for r in latest_rows:
                    latest[(r["source_id"], r["scope"])] = {
                        "decision": r["decision"],
                        "evidence_reference": r["evidence_reference"],
                        "reason": r["reason"],
                        "restrictions": r.get("restrictions"),
                        "reviewer_email": r["reviewer_email"],
                        "decided_at": _iso(r["created_at"]),
                    }
                counts: dict[str, int] = {}
                unresolved = 0
                try:
                    cur.execute(
                        "select source_id, count(*) as n from public.evidence_artifacts"
                        " where lifecycle_status <> 'removed' group by source_id"
                    )
                    for r in cur.fetchall():
                        if r["source_id"] is None:
                            unresolved = int(r["n"])
                        else:
                            counts[r["source_id"]] = int(r["n"])
                except psycopg.errors.UndefinedTable:
                    conn.rollback()
                    pass
                # Phase 4.16 source-review detail: the active artifacts
                # behind each source (filename/MIME/SHA-256/publication
                # date) so reviewers inspect provenance without leaving
                # the page. Removed tombstones are excluded, matching
                # the counts above.
                artifacts_by_source: dict[str, list[dict]] = {}
                try:
                    cur.execute(
                        "select source_id, id, original_filename, mime_type, sha256,"
                        " file_size_bytes, publication_date, document_title,"
                        " source_url, status, lifecycle_status"
                        " from public.evidence_artifacts"
                        " where source_id is not null and lifecycle_status <> 'removed'"
                        " order by source_id, original_filename"
                    )
                    for r in cur.fetchall():
                        artifacts_by_source.setdefault(r["source_id"], []).append({
                            "id": str(r["id"]),
                            "original_filename": r["original_filename"],
                            "mime_type": r["mime_type"],
                            "sha256": r["sha256"],
                            "file_size_bytes": int(r["file_size_bytes"]),
                            "publication_date": _iso(r["publication_date"]),
                            "document_title": r["document_title"],
                            "source_url": r["source_url"],
                            "status": r["status"],
                            "lifecycle_status": r["lifecycle_status"],
                        })
                except psycopg.errors.UndefinedTable:
                    conn.rollback()
                    artifacts_by_source = {}
                # Phase 4.16 independence flag for the calling actor:
                # True when the actor registered the source or uploaded
                # any of its artifacts (exact-SHA corpus map included),
                # i.e. the service will refuse their licence decisions.
                blocked_sources: set[str] = set()
                if actor_id:
                    try:
                        cur.execute(
                            "select source_id from public.sources where registered_by = %s",
                            (actor_id,),
                        )
                        blocked_sources.update(r["source_id"] for r in cur.fetchall())
                        cur.execute(
                            "select distinct source_id from public.evidence_artifacts"
                            " where uploaded_by = %s and source_id is not null",
                            (actor_id,),
                        )
                        blocked_sources.update(r["source_id"] for r in cur.fetchall())
                        cur.execute(
                            "select sha256 from public.evidence_artifacts"
                            " where uploaded_by = %s",
                            (actor_id,),
                        )
                        for r in cur.fetchall():
                            sid = DOCUMENT_SHA256_TO_SOURCE.get((r["sha256"] or "").lower())
                            if sid:
                                blocked_sources.add(sid)
                    except psycopg.errors.UndefinedTable:
                        conn.rollback()
                        blocked_sources = set()
        enriched = []
        for entry in entries:
            sid = entry["source_id"]
            by_scope = {}
            for scope in LICENCE_SCOPES:
                by_scope[scope] = latest.get((sid, scope), {"decision": "pending"})
            enriched.append({
                **entry,
                "artifact_count": counts.get(sid, 0),
                "artifacts": artifacts_by_source.get(sid, []),
                "licence_self_approval_blocked": (
                    sid in blocked_sources if actor_id else None),
                "licence_by_scope": by_scope,
                "identity_licence_status": by_scope["identity_only"]["decision"],
            })
        blockers = [e for e in enriched if e["usage"] != "supported"]
        licence_blockers = [
            e for e in enriched if e["identity_licence_status"] != "permitted"
        ]
        return {
            "sources": enriched,
            "total": len(enriched),
            "eligibility_blockers": blockers,
            "licence_blockers": licence_blockers,
            "unresolved_artifact_count": unresolved,
        }

    # -- licence decisions ------------------------------------------------------

    def _definition_or_raise(self, source_id: str):
        try:
            return get_source(source_id)
        except KeyError as exc:
            raise SourceNotFound(source_id) from exc

    def licence_history(self, source_id: str) -> dict:
        self._definition_or_raise(source_id)
        with self._connect() as conn:
            with conn.cursor() as cur:
                # `restrictions` needs Phase 4.16 migration 20; fall back
                # to the pre-20 column list where it is absent.
                history_query = (
                    "select d.id, d.scope, d.decision, d.evidence_reference,"
                    " d.reason, d.created_at, u.email as reviewer_email{restrictions}"
                    " from public.source_licence_decisions d"
                    " left join public.admin_users u on u.id = d.reviewer_id"
                    " where d.source_id = %s order by d.created_at desc, d.id desc"
                )
                try:
                    cur.execute(history_query.format(restrictions=", d.restrictions"), (source_id,))
                    rows = cur.fetchall()
                except psycopg.errors.UndefinedColumn:
                    conn.rollback()
                    cur.execute(history_query.format(restrictions=""), (source_id,))
                    rows = cur.fetchall()
                except psycopg.errors.UndefinedTable:
                    rows = []
        return {
            "source_id": source_id,
            "decisions": [
                {"id": str(r["id"]), "scope": r["scope"], "decision": r["decision"],
                 "evidence_reference": r["evidence_reference"], "reason": r["reason"],
                 "restrictions": r.get("restrictions"),
                 "reviewer_email": r["reviewer_email"], "decided_at": _iso(r["created_at"])}
                for r in rows
            ],
        }

    def record_licence_decision(self, actor, source_id: str, scope: str,
                                decision: str, evidence_reference: str,
                                reason: str, correlation_id: str | None = None,
                                restrictions: str | None = None) -> dict:
        self._definition_or_raise(source_id)
        scope = (scope or "").strip().lower()
        decision = (decision or "").strip().lower()
        evidence = (evidence_reference or "").strip()
        reason_clean = (reason or "").strip()
        restrictions_clean = (restrictions or "").strip() or None
        if scope not in LICENCE_SCOPES:
            raise SourceValidationFailed(f"scope must be one of {', '.join(LICENCE_SCOPES)}")
        if decision not in LICENCE_DECISIONS:
            raise SourceValidationFailed(
                f"decision must be one of {', '.join(LICENCE_DECISIONS)}")
        if not evidence:
            raise SourceValidationFailed("evidence_reference is required")
        if not reason_clean:
            raise SourceValidationFailed("reason is required")
        if decision == "permitted_with_restrictions" and not restrictions_clean:
            raise SourceValidationFailed(
                "restrictions are required for permitted_with_restrictions decisions")
        if decision != "permitted_with_restrictions" and restrictions_clean:
            raise SourceValidationFailed(
                "restrictions may only be recorded with permitted_with_restrictions decisions")
        actor_id = str(actor.user_id)
        with self._connect() as conn:
            with conn.cursor() as cur:
                # Self-approval blocks (fail closed): the source registrar
                # and anyone who uploaded an artifact of this source may
                # not record its licence decisions.
                try:
                    cur.execute(
                        "select registered_by from public.sources where source_id=%s",
                        (source_id,),
                    )
                    row = cur.fetchone()
                    if row is not None and row["registered_by"] is not None \
                            and str(row["registered_by"]) == actor_id:
                        raise SourceConflict(
                            "the source registrar cannot record its own licence decisions")
                except psycopg.errors.UndefinedTable:
                    conn.rollback()
                    pass
                shas = [sha for sha, sid in DOCUMENT_SHA256_TO_SOURCE.items() if sid == source_id]
                cur.execute(
                    "select count(*) as n from public.evidence_artifacts"
                    " where uploaded_by = %s and (source_id = %s or sha256 = any(%s))",
                    (actor_id, source_id, shas),
                )
                if int(cur.fetchone()["n"]) > 0:
                    raise SourceConflict(
                        "the uploader of this source's artifacts cannot record "
                        "its licence decisions; a second authorized reviewer is required")
                try:
                    cur.execute(
                        "insert into public.source_licence_decisions"
                        " (source_id, scope, decision, evidence_reference, reason,"
                        "  restrictions, reviewer_id)"
                        " values (%s,%s,%s,%s,%s,%s,%s) returning id, created_at",
                        (source_id, scope, decision, evidence, reason_clean,
                         restrictions_clean, actor_id),
                    )
                    inserted = cur.fetchone()
                except psycopg.errors.UndefinedColumn:
                    # Pre-migration-20 database: restricted approvals are
                    # impossible (fail closed); other decisions retry
                    # with the legacy column list.
                    conn.rollback()
                    if decision == "permitted_with_restrictions":
                        raise SourceConflict(
                            "permitted_with_restrictions decisions require the "
                            "Phase 4.16 schema (migration 20)") from None
                    cur.execute(
                        "insert into public.source_licence_decisions"
                        " (source_id, scope, decision, evidence_reference, reason, reviewer_id)"
                        " values (%s,%s,%s,%s,%s,%s) returning id, created_at",
                        (source_id, scope, decision, evidence, reason_clean, actor_id),
                    )
                    inserted = cur.fetchone()
                cur.execute(
                    "insert into public.admin_audit_logs"
                    " (actor_id, event_type, outcome, target_type, target_id, reason, correlation_id)"
                    " values (%s,'source_licence_decision','success','source',%s,%s,%s)",
                    (actor_id, f"scope={scope};decision={decision}", source_id,
                     correlation_id),
                )
                conn.commit()
        return {
            "id": str(inserted["id"]), "source_id": source_id, "scope": scope,
            "decision": decision, "evidence_reference": evidence,
            "reason": reason_clean, "restrictions": restrictions_clean,
            "reviewer_email": actor.email,
            "decided_at": _iso(inserted["created_at"]),
        }

    # -- staging readiness (R7) ---------------------------------------------------

    def staging_readiness(self, source_id: str, artifact_id: str | None = None,
                          operator_action: str = "",
                          provenance_complete: bool = False) -> dict:
        definition = self._definition_or_raise(source_id)
        artifact = None
        identity_decision = None
        with self._connect() as conn:
            with conn.cursor() as cur:
                try:
                    cur.execute(
                        "select decision from public.source_licence_decisions"
                        " where source_id=%s and scope='identity_only'"
                        " order by created_at desc, id desc limit 1",
                        (source_id,),
                    )
                    row = cur.fetchone()
                    identity_decision = row["decision"] if row else None
                except psycopg.errors.UndefinedTable:
                    conn.rollback()
                    identity_decision = None
                if artifact_id:
                    try:
                        cur.execute(
                            "select id, source_id, status, lifecycle_status, mime_type"
                            " from public.evidence_artifacts where id=%s",
                            (artifact_id,),
                        )
                        artifact = cur.fetchone()
                    except psycopg.errors.UndefinedTable:
                        conn.rollback()
                        artifact = None
        fmt = None
        if artifact is not None:
            mime = artifact.get("mime_type") or ""
            fmt = {
                "application/pdf": "pdf",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
                "application/json": "json",
                "text/csv": "csv",
                "text/plain": "txt",
            }.get(mime)
        parser_supported = bool(
            fmt and fmt in SUPPORTED_PARSER_FORMATS and fmt in definition.formats)
        context = StagingContext(
            source_registered=True,
            source_usage=definition.usage,
            source_jurisdiction=definition.jurisdiction,
            artifact_linked_source_id=artifact["source_id"] if artifact else None,
            artifact_status=artifact["status"] if artifact else None,
            artifact_lifecycle=artifact["lifecycle_status"] if artifact else None,
            identity_only_licence=identity_decision,
            parser_supported=parser_supported,
            provenance_complete=provenance_complete,
            blocking_issues=[],
        )
        request = StagingRequest(
            source_id=source_id,
            artifact_id=str(artifact["id"]) if artifact else artifact_id,
            artifact_format=fmt,
            operator_action=operator_action or "",
        )
        result = evaluate_identity_staging(request, context)
        return {
            "source_id": source_id,
            "artifact_id": request.artifact_id,
            "jurisdiction": definition.jurisdiction,
            "identity_licence_status": identity_decision or "pending",
            **result.to_dict(),
            "note": ("Readiness only: passing stages nothing. Identity staging "
                     "requires a separate explicit operator action; medicine "
                     "verification and clinical claims are separate gates."),
        }
