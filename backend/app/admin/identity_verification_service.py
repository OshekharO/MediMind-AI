"""Automated identity-verification batch service (Phase 4.54).

DB orchestration around the pure deterministic rules in
``app.services.identity``. Runs are resumable: a run snapshots its
scope (all medicines, optionally one jurisdiction), and each request
processes the next ``max_records`` unprocessed identities in
``batch_size`` chunks, committing one outcome row per record per run
(append-only; reruns never duplicate outcomes or audit events).

Execution truthfulness:
- Only a genuine session actor can execute. This service never
  fabricates one: the initiating Super Admin (enforced at the router)
  is the recorded actor, and every automated rationale says so.
- ``dry_run`` mode writes only run/outcome accounting rows; medicine
  statuses, claims, regulatory state and publication are untouched.
- ``execute`` mode verifies identity ONLY for records the rules mark
  auto-verified, through ``ReviewService.verify_medicine_identity``
  (dual audit, pending_review guard), optionally after deterministic
  missing-field completion through the existing governed path.
  Published records are assessed and preserved, never mutated.
"""

import uuid

from psycopg.types.json import Json

from app.admin.identity_matching import ALGORITHM_VERSION
from app.admin.review_service import (
    IdentityVerificationConflict,
    ReviewService,
    ReviewValidationFailed,
)
from app.admin.service import Actor
from app.db_pool import pooled_connection
from app.services.identity.batch_verifier import bucket_outcome, plan_chunk
from app.services.identity.verification_report import build_report
from app.services.identity.verification_rules import (
    OUT_ALREADY,
    OUT_AUTO_VERIFIED,
    RULE_SET_VERSION,
    classify_identity,
)

_TABLES = ("medicine_identity_verification_runs",
           "medicine_identity_verification_outcomes")

_MEDICINE_COLS = (
    "id, generic_name, normalized_name, strength_text, strength_normalized,"
    " dosage_form, dosage_form_normalized, route_of_admin, manufacturer,"
    " country_code, regulatory_status, verification_status, is_published"
)
_SOURCE_COLS = (
    "id, medicine_id, source_id, title, publisher, jurisdiction,"
    " licence_status, verification_status, submitted_by,"
    " reference_identifier, source_hash, source_row_hash, data_version,"
    " extraction_meta, original_text, created_at"
)


class IdentityVerificationUnavailable(Exception):
    """Run tables missing (migration not applied) or DB unavailable."""


class IdentityVerificationValidationFailed(Exception):
    pass


def _iso(value) -> str | None:
    return value.isoformat() if value is not None and hasattr(value, "isoformat") else (
        str(value) if value is not None else None)


class IdentityVerificationService:
    def __init__(self, database_url: str, review: ReviewService | None = None) -> None:
        self._url = database_url
        self._review = review or ReviewService(database_url)

    def _connect(self):
        return pooled_connection(self._url)

    # -- schema / summary ----------------------------------------------------------

    def _tables_present(self, cur) -> bool:
        cur.execute(
            "select count(*) as n from information_schema.tables"
            " where table_schema = 'public' and table_name = any(%s)",
            (list(_TABLES),))
        return int(cur.fetchone()["n"]) == 2

    def summary(self) -> dict:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("select count(*) as n from public.medicines")
            total = int(cur.fetchone()["n"])
            cur.execute(
                "select country_code, verification_status, is_published, count(*) as n"
                " from public.medicines group by 1, 2, 3 order by 1, 2, 3")
            by_status = [{
                "jurisdiction": r["country_code"],
                "verification_status": r["verification_status"],
                "is_published": bool(r["is_published"]),
                "count": int(r["n"]),
            } for r in cur.fetchall()]
            cur.execute(
                "select"
                " count(*) filter (where strength_text is null or strength_text='') as no_strength,"
                " count(*) filter (where dosage_form is null or dosage_form='') as no_form,"
                " count(*) filter (where manufacturer is null or manufacturer='') as no_manufacturer"
                " from public.medicines where verification_status='pending_review'")
            missing = {k: int(v) for k, v in cur.fetchone().items()}
            cur.execute(
                "select count(*) as n from public.medicines m where exists"
                " (select 1 from public.medicine_sources s where s.medicine_id = m.id"
                "  and s.licence_status = 'permitted')")
            with_permitted = int(cur.fetchone()["n"])
            cur.execute(
                "select count(*) as n from (select 1 from public.medicines"
                " group by country_code, coalesce(normalized_name,''),"
                " coalesce(strength_normalized,''), coalesce(dosage_form_normalized,'')"
                " having count(*) > 1) g")
            dup_groups = int(cur.fetchone()["n"])
            # Stored reference-identifier coverage by source family.
            # Rows without a stored column can still carry a structured
            # meta identifier (Drugs@FDA application_number, DailyMed
            # SETID) or a document locator; the derivation actually used
            # per record is recorded on each outcome's evidence.
            cur.execute(
                "select source_id, count(*) as n,"
                " count(*) filter (where reference_identifier is not null"
                "   and reference_identifier <> '') as stored_ref,"
                " count(*) filter (where extraction_meta->>'application_number' is not null) as meta_application,"
                " count(*) filter (where coalesce(extraction_meta->>'setid','')"
                "   <> '' or coalesce(extraction_meta->>'spl_set_id','') <> '') as meta_setid,"
                " count(*) filter (where title like '% - %.pdf' or title like '% - %.html'"
                "   or title like '% - %.htm' or title like '% - %.csv'"
                "   or title like '% - %.xlsx' or title like '% - %.json'"
                "   or title like '% - %.xml' or title like '% - %.txt') as title_filename"
                " from public.medicine_sources group by 1 order by 1")
            reference_coverage = [{
                "source_id": r["source_id"],
                "total": int(r["n"]),
                "stored_reference_identifier": int(r["stored_ref"]),
                "meta_application_number": int(r["meta_application"]),
                "meta_setid": int(r["meta_setid"]),
                "title_document_locator": int(r["title_filename"]),
            } for r in cur.fetchall()]
            present = self._tables_present(cur)
            recent_runs: list[dict] = []
            if present:
                cur.execute(
                    "select * from public.medicine_identity_verification_runs"
                    " order by created_at desc, id desc limit 10")
                recent_runs = [self._run_dict(r) for r in cur.fetchall()]
        conn.rollback()
        return {
            "tables_present": present,
            "total_identities": total,
            "by_jurisdiction_status": by_status,
            "pending_missing_fields": missing,
            "identities_with_permitted_source": with_permitted,
            "duplicate_identity_groups": dup_groups,
            "reference_coverage_by_source": reference_coverage,
            "rule_set_version": RULE_SET_VERSION,
            "algorithm_version": ALGORITHM_VERSION,
            "recent_runs": recent_runs,
        }

    @staticmethod
    def _run_dict(row: dict) -> dict:
        return {
            "id": str(row["id"]),
            "mode": row["mode"],
            "status": row["status"],
            "jurisdiction": row.get("jurisdiction"),
            "batch_size": row["batch_size"],
            "rule_set_version": row["rule_set_version"],
            "algorithm_version": row["algorithm_version"],
            "initiated_by_email": row["initiated_by_email"],
            "total_records": int(row["total_records"] or 0),
            "processed_records": int(row["processed_records"] or 0),
            "counts": row.get("counts") or {},
            "created_at": _iso(row.get("created_at")),
            "started_at": _iso(row.get("started_at")),
            "finished_at": _iso(row.get("finished_at")),
        }

    # -- chunk loading ---------------------------------------------------------------

    def _load_records(self, cur, medicine_ids: list) -> list[dict]:
        cur.execute(
            f"select {_MEDICINE_COLS} from public.medicines where id = any(%s)",
            (medicine_ids,))
        medicines = {str(r["id"]): dict(r) for r in cur.fetchall()}
        cur.execute(
            f"select {_SOURCE_COLS} from public.medicine_sources"
            " where medicine_id = any(%s) order by created_at, id",
            (medicine_ids,))
        sources_by_med: dict[str, list[dict]] = {}
        for row in cur.fetchall():
            sources_by_med.setdefault(str(row["medicine_id"]), []).append(dict(row))
        cur.execute(
            "select medicine_id, review_state from public.medicine_review_state"
            " where medicine_id = any(%s)", (medicine_ids,))
        states = {str(r["medicine_id"]): r["review_state"] for r in cur.fetchall()}
        # Claims inventory (accounting only): loaded read-only so each
        # outcome records which label claims exist for the medicine.
        # Claims are never identity evidence and are never verified,
        # altered or published by this pipeline.
        cur.execute(
            "select medicine_id, claim_type, count(*) as n,"
            " count(*) filter (where is_verified) as verified_n"
            " from public.medicine_claims where medicine_id = any(%s)"
            " group by 1, 2 order by 1, 2", (medicine_ids,))
        claims_by_med: dict[str, dict] = {}
        for r in cur.fetchall():
            bucket = claims_by_med.setdefault(str(r["medicine_id"]), {
                "by_type": {}, "total": 0, "verified": 0,
                "used_for_identity": False, "action": "untouched_identity_only"})
            bucket["by_type"][r["claim_type"]] = {
                "total": int(r["n"]), "verified": int(r["verified_n"])}
            bucket["total"] += int(r["n"])
            bucket["verified"] += int(r["verified_n"])
        cur.execute(
            "select m.id, (select count(*) from public.medicines x"
            " where x.country_code = m.country_code"
            " and coalesce(x.normalized_name,'') = coalesce(m.normalized_name,'')"
            " and coalesce(x.strength_normalized,'') = coalesce(m.strength_normalized,'')"
            " and coalesce(x.dosage_form_normalized,'') = coalesce(m.dosage_form_normalized,''))"
            " as grp from public.medicines m where m.id = any(%s)",
            (medicine_ids,))
        dup_sizes = {str(r["id"]): int(r["grp"]) for r in cur.fetchall()}
        records = []
        for mid in medicine_ids:
            medicine = medicines.get(str(mid))
            if medicine is None:
                continue
            records.append({
                "medicine": medicine,
                "sources": sources_by_med.get(str(mid), []),
                "duplicate_group_size": dup_sizes.get(str(mid), 1),
                "review_state": states.get(str(mid)),
                "claims_inventory": claims_by_med.get(str(mid), {
                    "by_type": {}, "total": 0, "verified": 0,
                    "used_for_identity": False,
                    "action": "untouched_identity_only"}),
            })
        return records

    # -- run lifecycle -----------------------------------------------------------------

    def _audit(self, cur, actor: Actor, event_type: str, run_id, reason: str,
               correlation_id: str | None) -> None:
        cur.execute(
            "insert into public.admin_audit_logs"
            " (actor_id, event_type, outcome, target_type, target_id, reason, correlation_id)"
            " values (%s, %s, 'success', 'identity_verification_run', %s, %s, %s)",
            (actor.user_id, event_type, str(run_id), reason[:1000], correlation_id))

    def _get_or_create_run(self, cur, actor: Actor, *, mode: str,
                           jurisdiction: str | None, batch_size: int,
                           rationale: str, correlation_id: str | None) -> dict:
        cur.execute(
            "select * from public.medicine_identity_verification_runs"
            " where status = 'running' order by created_at desc limit 1")
        running = cur.fetchone()
        if running is not None:
            if running["mode"] != mode or (running.get("jurisdiction") or None) != jurisdiction:
                raise IdentityVerificationValidationFailed(
                    "another identity-verification run is in progress; "
                    "resume or complete it before starting a new scope/mode")
            return self._run_dict(running), False
        scope_sql = " where country_code = %s" if jurisdiction else ""
        params = (jurisdiction,) if jurisdiction else ()
        cur.execute(f"select count(*) as n from public.medicines{scope_sql}", params)
        total = int(cur.fetchone()["n"])
        run_id = uuid.uuid4()
        cur.execute(
            "insert into public.medicine_identity_verification_runs"
            " (id, mode, status, jurisdiction, batch_size, rule_set_version,"
            "  algorithm_version, initiated_by_email, actor_type, rationale,"
            "  correlation_id, total_records)"
            " values (%s,%s,'running',%s,%s,%s,%s,%s,'human',%s,%s,%s) returning *",
            (run_id, mode, jurisdiction, batch_size, RULE_SET_VERSION,
             ALGORITHM_VERSION, actor.email, rationale, correlation_id, total))
        row = dict(cur.fetchone())
        self._audit(cur, actor, "identity_verification_started", run_id,
                    f"mode={mode} jurisdiction={jurisdiction or 'all'} total={total} "
                    f"batch_size={batch_size}; rationale={rationale[:300]}",
                    correlation_id)
        return self._run_dict(row), True

    def _refresh_run_counts(self, cur, run_id) -> dict:
        cur.execute(
            "select outcome, count(*) as n from public.medicine_identity_verification_outcomes"
            " where run_id = %s group by outcome", (run_id,))
        counts = {r["outcome"]: int(r["n"]) for r in cur.fetchall()}
        processed = sum(counts.values())
        cur.execute(
            "update public.medicine_identity_verification_runs"
            " set processed_records = %s, counts = %s where id = %s returning *",
            (processed, Json(counts), run_id))
        return dict(cur.fetchone())

    def _maybe_complete_run(self, cur, actor: Actor, run: dict,
                            correlation_id: str | None) -> dict:
        fresh = self._refresh_run_counts(cur, run["id"])
        if int(fresh["processed_records"]) >= int(fresh["total_records"] or 0):
            cur.execute(
                "update public.medicine_identity_verification_runs"
                " set status = 'completed', finished_at = now() where id = %s returning *",
                (run["id"],))
            fresh = dict(cur.fetchone())
            self._audit(cur, actor, "identity_verification_completed", run["id"],
                        f"mode={fresh['mode']} processed={fresh['processed_records']} "
                        f"counts={fresh.get('counts') or {}}", correlation_id)
        return self._run_dict(fresh)

    # -- processing ------------------------------------------------------------------------

    def _apply_decision(self, actor: Actor, run: dict, record: dict, planned: dict,
                        correlation_id: str | None) -> tuple[dict, str, list[str]]:
        """Execute-mode side effects for one record. Returns
        (final_result, new_status, extra_reasons)."""
        medicine = record["medicine"]
        medicine_id = str(medicine["id"])
        previous = medicine.get("verification_status")
        reasons = list(planned.get("reasons") or [])
        fields_completed: list[str] = []
        result = planned

        if planned["outcome"] == OUT_AUTO_VERIFIED or planned.get("completable"):
            if planned["outcome"] != OUT_AUTO_VERIFIED:
                # Deterministic missing-field completion, then re-classify.
                try:
                    completed = self._review.complete_missing_fields(
                        actor, medicine_id,
                        rationale=(f"Automated identity verification run {run['id']}: "
                                   f"deterministic completion from single permitted "
                                   f"source (rules {RULE_SET_VERSION})"),
                        correlation_id=correlation_id)
                    fields_completed = sorted(
                        (completed.get("fields_after") or {}).keys())
                    reasons.append(
                        "deterministically completed missing field(s) from the single "
                        f"linked source row: {', '.join(fields_completed) or 'none'}")
                except Exception as exc:
                    reasons.append(f"field completion not applied: {exc}"[:300])
                    result = dict(planned, reasons=reasons)
                    return result, previous, fields_completed
                with self._connect() as conn:
                    with conn.cursor() as cur:
                        reloaded = self._load_records(
                            cur, [medicine["id"]])[0]
                    conn.rollback()
                result = classify_identity(
                    reloaded["medicine"], reloaded["sources"],
                    duplicate_group_size=record["duplicate_group_size"],
                    review_state=record.get("review_state"))
                reasons.extend(result.get("reasons") or [])
                result = dict(result, reasons=reasons)
                if result["outcome"] != OUT_AUTO_VERIFIED:
                    return result, previous, fields_completed

            reference = result.get("reference_identifier") or "source_row"
            evidence_ref = (f"{reference} | identity-batch {str(run['id'])[:8]} "
                            f"| {result.get('classification')}")[:100]
            try:
                self._review.verify_medicine_identity(
                    actor, medicine_id,
                    rationale=(
                        f"Automated identity verification run {run['id']} "
                        f"({result.get('classification')}; rules {RULE_SET_VERSION}; "
                        f"algorithm {ALGORITHM_VERSION}); Super Admin-authorized "
                        f"deterministic batch. Evidence: {reference}"),
                    evidence_reference=evidence_ref,
                    correlation_id=correlation_id)
                return result, "verified", fields_completed
            except IdentityVerificationConflict as exc:
                result = dict(result, reasons=reasons + [f"concurrent state: {exc}"[:300]])
                return result, previous, fields_completed
            except Exception as exc:
                result = dict(result, reasons=reasons + [f"verification failed: {exc}"[:300]])
                result["outcome"] = "pending_manual"
                result["classification"] = "verification_failed"
                return result, previous, fields_completed
        return result, previous, fields_completed

    def process(self, actor: Actor, *, mode: str, jurisdiction: str | None,
                batch_size: int, max_records: int, rationale: str,
                correlation_id: str | None = None, run_id: str | None = None) -> dict:
        """Process up to ``max_records`` pending identities for a run.

        Creates a run (or resumes the running one / the given run) and
        processes in ``batch_size`` chunks. Idempotent: records with an
        outcome in this run are never reprocessed.
        """
        if mode not in ("dry_run", "execute"):
            raise IdentityVerificationValidationFailed("mode must be dry_run or execute")
        clean = (rationale or "").strip()
        if len(clean) < 10:
            raise IdentityVerificationValidationFailed(
                "a rationale of at least 10 characters is required")
        if len(clean) > 1600:
            raise IdentityVerificationValidationFailed("rationale is too long (max 1600 characters)")
        if not 25 <= int(batch_size) <= 1000:
            raise IdentityVerificationValidationFailed("batch_size must be between 25 and 1000")
        if not 1 <= int(max_records) <= 5000:
            raise IdentityVerificationValidationFailed("max_records must be between 1 and 5000")

        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("select 1")
            if not self._tables_present(cur):
                raise IdentityVerificationUnavailable(
                    "identity verification tables are not installed "
                    "(migration 20261212400000_phase454_identity_verification not applied)")
            if run_id:
                cur.execute(
                    "select * from public.medicine_identity_verification_runs where id = %s",
                    (run_id,))
                existing = cur.fetchone()
                if existing is None:
                    raise IdentityVerificationValidationFailed("run not found")
                if existing["status"] == "completed":
                    return {**self._run_dict(existing), "processed_this_request": 0,
                            "already_completed": True}
                if existing["status"] != "running":
                    cur.execute(
                        "update public.medicine_identity_verification_runs"
                        " set status = 'running' where id = %s returning *", (run_id,))
                    existing = dict(cur.fetchone())
                # Resume always continues the run in its ORIGINAL mode/scope:
                # a dry-run can never turn into execution via resume.
                mode = existing["mode"]
                jurisdiction = existing.get("jurisdiction") or None
                run = self._run_dict(existing)
                created = False
            else:
                run, created = self._get_or_create_run(
                    cur, actor, mode=mode, jurisdiction=jurisdiction,
                    batch_size=int(batch_size), rationale=clean,
                    correlation_id=correlation_id)
        conn.commit()

        processed = 0
        remaining = int(max_records)
        try:
            while remaining > 0:
                chunk_size = min(int(batch_size), remaining)
                with self._connect() as conn:
                    with conn.cursor() as cur:
                        scope_sql = " and m.country_code = %s" if run.get("jurisdiction") else ""
                        params: list = [run["id"]]
                        if run.get("jurisdiction"):
                            params.append(run["jurisdiction"])
                        params.append(chunk_size)
                        cur.execute(
                            "select m.id from public.medicines m"
                            " where not exists (select 1 from"
                            " public.medicine_identity_verification_outcomes o"
                            " where o.run_id = %s and o.medicine_id = m.id)"
                            + scope_sql + " order by m.id limit %s", params)
                        ids = [r["id"] for r in cur.fetchall()]
                        if not ids:
                            break
                        records = self._load_records(cur, ids)
                    conn.rollback()

                planned_list = plan_chunk(records)
                outcome_rows = []
                for record, planned in zip(records, planned_list):
                    medicine = record["medicine"]
                    new_status = medicine.get("verification_status")
                    fields_completed: list[str] = []
                    final = planned
                    if mode == "execute":
                        final, new_status, fields_completed = self._apply_decision(
                            actor, run, record, planned, correlation_id)
                    bucket = bucket_outcome(final, medicine)
                    outcome_rows.append({
                        "id": uuid.uuid4(),
                        "run_id": run["id"],
                        "medicine_id": medicine["id"],
                        "outcome": bucket,
                        "classification": final.get("classification"),
                        "previous_status": medicine.get("verification_status"),
                        "new_status": new_status,
                        "primary_source_row_id": (
                            uuid.UUID(final["primary_source_row_id"])
                            if final.get("primary_source_row_id") else None),
                        "primary_source_id": final.get("primary_source_id"),
                        "jurisdiction": medicine.get("country_code"),
                        "evidence_references": [
                            {"source_id": final.get("primary_source_id"),
                             "source_row_id": final.get("primary_source_row_id"),
                             "reference_identifier": final.get("reference_identifier"),
                             "reference_derivation": final.get("reference_derivation")}],
                        "reasons": (final.get("reasons") or [])[:20],
                        "details": {
                            "comparison": final.get("comparison") or {},
                            "evidence": final.get("evidence") or {},
                            "claims": record.get("claims_inventory") or {
                                "by_type": {}, "total": 0, "verified": 0,
                                "used_for_identity": False,
                                "action": "untouched_identity_only"},
                            "completable": bool(final.get("completable")),
                            "fields_completed": fields_completed,
                            "method_classification": final.get("classification"),
                            "mode": mode,
                        },
                        "rule_set_version": RULE_SET_VERSION,
                        "algorithm_version": ALGORITHM_VERSION,
                        "actor_email": actor.email,
                    })
                with self._connect() as conn, conn.cursor() as cur:
                    cur.executemany(
                        "insert into public.medicine_identity_verification_outcomes"
                        " (id, run_id, medicine_id, outcome, classification,"
                        "  previous_status, new_status, primary_source_row_id,"
                        "  primary_source_id, jurisdiction, evidence_references,"
                        "  reasons, details, rule_set_version, algorithm_version,"
                        "  actor_email, actor_type, method)"
                        " values (%(id)s,%(run_id)s,%(medicine_id)s,%(outcome)s,"
                        " %(classification)s,%(previous_status)s,%(new_status)s,"
                        " %(primary_source_row_id)s,%(primary_source_id)s,"
                        " %(jurisdiction)s,%(evidence_references)s,%(reasons)s,"
                        " %(details)s,%(rule_set_version)s,%(algorithm_version)s,"
                        " %(actor_email)s,'human','automated_identity_verification')"
                        " on conflict (run_id, medicine_id) do nothing",
                        [{**row,
                          "evidence_references": Json(row["evidence_references"]),
                          "reasons": Json(row["reasons"]),
                          "details": Json(row["details"])} for row in outcome_rows])
                    processed += len(outcome_rows)
                remaining -= len(outcome_rows)
        except IdentityVerificationValidationFailed:
            raise
        except Exception as exc:
            with self._connect() as conn, conn.cursor() as cur:
                cur.execute(
                    "update public.medicine_identity_verification_runs"
                    " set status = 'interrupted', error = %s where id = %s and status = 'running'",
                    (f"{type(exc).__name__}: {exc}"[:500], run["id"]))
            conn.commit()
            raise IdentityVerificationUnavailable(
                f"identity verification run interrupted: {type(exc).__name__}") from None

        with self._connect() as conn, conn.cursor() as cur:
            fresh = self._maybe_complete_run(cur, actor, run, correlation_id)
        conn.commit()
        return {**fresh, "processed_this_request": processed,
                "resumed": not created, "mode_applied": mode}

    # -- read surfaces --------------------------------------------------------------------

    def list_runs(self, limit: int = 10) -> list[dict]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("select 1")
            if not self._tables_present(cur):
                raise IdentityVerificationUnavailable(
                    "identity verification tables are not installed")
            cur.execute(
                "select * from public.medicine_identity_verification_runs"
                " order by created_at desc, id desc limit %s", (limit,))
            rows = [self._run_dict(r) for r in cur.fetchall()]
        conn.rollback()
        return rows

    def run_outcomes(self, run_id: str, *, outcome=None, classification=None,
                     jurisdiction=None, search=None, limit: int = 50,
                     offset: int = 0) -> dict:
        clauses = ["o.run_id = %s"]
        params: list = [run_id]
        if outcome:
            clauses.append("o.outcome = %s"); params.append(outcome)
        if classification:
            clauses.append("o.classification = %s"); params.append(classification)
        if jurisdiction:
            clauses.append("o.jurisdiction = %s"); params.append(jurisdiction)
        if search:
            clauses.append("m.generic_name ilike %s"); params.append(f"%{search}%")
        where = " and ".join(clauses)
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("select 1")
            if not self._tables_present(cur):
                raise IdentityVerificationUnavailable(
                    "identity verification tables are not installed")
            cur.execute(
                "select * from public.medicine_identity_verification_runs where id = %s",
                (run_id,))
            run = cur.fetchone()
            if run is None:
                raise IdentityVerificationValidationFailed("run not found")
            cur.execute(
                f"select count(*) as n from public.medicine_identity_verification_outcomes o"
                f" join public.medicines m on m.id = o.medicine_id where {where}", params)
            total = int(cur.fetchone()["n"])
            cur.execute(
                f"select o.*, m.generic_name from public.medicine_identity_verification_outcomes o"
                f" join public.medicines m on m.id = o.medicine_id where {where}"
                " order by m.generic_name, o.medicine_id limit %s offset %s",
                [*params, limit, offset])
            items = [{
                "medicine_id": str(r["medicine_id"]),
                "generic_name": r.get("generic_name"),
                "outcome": r["outcome"],
                "classification": r["classification"],
                "previous_status": r.get("previous_status"),
                "new_status": r.get("new_status"),
                "primary_source_id": r.get("primary_source_id"),
                "jurisdiction": r.get("jurisdiction"),
                "reasons": r.get("reasons") or [],
                "evidence_references": r.get("evidence_references") or [],
                "created_at": _iso(r.get("created_at")),
            } for r in cur.fetchall()]
        conn.rollback()
        return {"run": self._run_dict(run), "total": total, "items": items}

    def run_report(self, run_id: str) -> dict:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("select 1")
            if not self._tables_present(cur):
                raise IdentityVerificationUnavailable(
                    "identity verification tables are not installed")
            cur.execute(
                "select * from public.medicine_identity_verification_runs where id = %s",
                (run_id,))
            run = cur.fetchone()
            if run is None:
                raise IdentityVerificationValidationFailed("run not found")
            cur.execute(
                "select outcome, classification, jurisdiction, primary_source_id,"
                " count(*) as n from public.medicine_identity_verification_outcomes"
                " where run_id = %s group by 1,2,3,4", (run_id,))
            outcomes = [{
                "outcome": r["outcome"], "final_bucket": r["outcome"],
                "classification": r["classification"],
                "jurisdiction": r.get("jurisdiction") or "unknown",
                "primary_source_id": r.get("primary_source_id"),
                "_n": int(r["n"]),
            } for r in cur.fetchall()]
        conn.rollback()
        expanded: list[dict] = []
        for row in outcomes:
            expanded.extend([row] * row["_n"])
        return build_report(self._run_dict(run), expanded)
