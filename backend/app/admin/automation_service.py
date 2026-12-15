"""Phase 4.53/4.54: human-decision-preserving review automation.

Triage/readiness surfaces prepare, prioritize and assign work; they
never verify an identity, approve a source, record a regulatory or
clinical decision, or publish a medicine.

Phase 4.54 adds one narrow, Super Admin-assigned bulk-decide path
(`bulk_decide_preview` / `execute_bulk_decide`): a single capped
(<=100 records), previewable run initiated by a Super Admin session
executes, per record and through the existing services only,
(1) identity verification for complete pending identities,
(2) source-evidence verification for rows passing the existing
blockers, and (3) ONLY for the US approval-evidence queue, an
append-only recorded FDA approval from the stored application number
+ active marketing status, with optional identity-only publication via
the existing `publish_batch` Super Admin bypass. Every executed
decision records "Bulk automation requested by admin <email> run <id>"
in its rationale/audit, so the initiating human is accountable per
record. Clinical claims are never auto-decided; conflicting-evidence,
incomplete, no-evidence, IN and GLOBAL records never receive a
recorded approval here. No second eligibility evaluator is introduced;
the ten publication gates remain authoritative.

All other decisions remain session-derived human decisions through the
existing services (no gate bypass except the existing audited Super
Admin bypass in `publish_batch`). Automation runs are restricted to
Super Admin initiators at the router layer and are idempotent:
already-assigned or human-progressed records are never overwritten.
"""

import uuid

from app.admin.clinical_service import ClinicalReviewService
from app.admin.publication_service import PublicationNotFound, PublicationService
from app.admin.review_service import ReviewService
from app.admin.review_workspace_service import (
    MedicineReviewService,
    WorkspaceNotFound,
)
from app.db_pool import pooled_connection

QUEUES = {
    "us_approval": {
        "label": "US approval-evidence candidates",
        "jurisdiction": "US",
        "regulatory_evidence": "official_approval_evidence",
    },
    "us_conflicting": {
        "label": "US conflicting-evidence candidates (adjudication first)",
        "jurisdiction": "US",
        "regulatory_evidence": "conflicting_evidence",
    },
    "us_incomplete": {
        "label": "US incomplete-evidence candidates",
        "jurisdiction": "US",
        "regulatory_evidence": "evidence_incomplete",
    },
    "us_no_evidence": {
        "label": "US identities without authoritative evidence",
        "jurisdiction": "US",
        "regulatory_evidence": "no_authoritative_evidence",
    },
    "in": {"label": "IN pending identities", "jurisdiction": "IN"},
    "global": {"label": "GLOBAL (WHO) pending identities", "jurisdiction": "GLOBAL"},
}

BOUNDARY_NOTE = (
    "Triage/readiness automation assigns and prepares work only. The one "
    "Super Admin-assigned bulk-decide exception (Phase 4.54) executes "
    "identity verification, source-evidence verification and — US "
    "approval-evidence queue only — a recorded FDA approval, plus "
    "optional identity-only publication, solely for a Super "
    "Admin-initiated run of at most 100 records: every decision records "
    "that initiating admin and run id in its rationale/audit. Clinical "
    "claims are never auto-decided, and conflicting, incomplete, IN or "
    "GLOBAL records never receive a recorded approval."
)


class AutomationValidationFailed(ValueError):
    pass


class AutomationNotFound(LookupError):
    pass


class AutomationService:
    def __init__(self, database_url: str, workspace=None, publication=None,
                 review=None, clinical=None) -> None:
        self._url = database_url
        self._workspace = workspace or MedicineReviewService(database_url)
        self._publication = publication or PublicationService(database_url)
        self._review = review or ReviewService(database_url)
        self._clinical = clinical or ClinicalReviewService(database_url)

    def _connect(self):
        return pooled_connection(self._url)

    # -- triage assignment (Super Admin-initiated, audited per record) ---------------

    def _least_loaded_data_reviewer(self, cur):
        cur.execute(
            "select u.id, u.email, count(rs.medicine_id) as assigned_now"
            " from public.admin_users u"
            " join public.admin_user_roles ur on ur.user_id = u.id"
            " join public.admin_roles r on r.id = ur.role_id and r.name = 'Data Reviewer'"
            " left join public.medicine_review_state rs"
            "   on rs.assignee_id = u.id and rs.review_state = 'assigned'"
            " where u.is_active"
            " group by u.id, u.email"
            " order by assigned_now asc, u.email asc limit 1")
        row = cur.fetchone()
        if row is None:
            return None
        return {"id": str(row["id"]), "email": row["email"],
                "assigned_now": int(row["assigned_now"])}

    def run_triage(self, actor, *, queue: str, max_assignments: int,
                   correlation_id: str | None = None) -> dict:
        """Assign up to `max_assignments` unassigned pending medicines in
        `queue` to the least-loaded active Data Reviewer.

        Initiator is the authenticated Super Admin (router-enforced);
        every assignment is written by the existing audited
        `set_review_state` path with an automation-run rationale, so
        attribution stays truthful: the human initiator, the run id and
        the queue rule are all on the audit record. Records already
        assigned or in a human-set progress state are excluded by the
        queue filter and never overwritten; re-running assigns the next
        batch (idempotent). No verification state is touched.
        """
        spec = QUEUES.get(queue)
        if spec is None:
            raise AutomationValidationFailed(
                f"queue must be one of {', '.join(sorted(QUEUES))}")
        if not 1 <= int(max_assignments) <= 500:
            raise AutomationValidationFailed(
                "max_assignments must be between 1 and 500")
        with self._connect() as conn, conn.cursor() as cur:
            assignee = self._least_loaded_data_reviewer(cur)
        if assignee is None:
            raise AutomationValidationFailed(
                "no active Data Reviewer account is available for assignment")

        candidates = self._workspace.list_review_medicines(
            jurisdiction=spec["jurisdiction"],
            regulatory_evidence=spec.get("regulatory_evidence"),
            verification_status="pending_review",
            published=False,
            review_state="unassigned",
            sort="priority",
            limit=min(int(max_assignments) * 3, 500),
            offset=0,
        )
        run_id = uuid.uuid4().hex[:12]
        rationale = (
            f"Phase 4.53 Super Admin-assigned automation triage run {run_id} "
            f"queue={queue}; assignment only, no verification decision")
        assigned, skipped = [], []
        for item in candidates["items"]:
            if len(assigned) >= int(max_assignments):
                break
            try:
                self._workspace.set_review_state(
                    actor, item["id"], state="assigned",
                    rationale=rationale, assignee_id=assignee["id"],
                    assignee_provided=True, correlation_id=correlation_id)
                assigned.append(str(item["id"]))
            except Exception as exc:  # per-record partial success, mirror bulk assign
                skipped.append({"medicine_id": str(item["id"]),
                                "reason": str(exc)[:300]})
        return {
            "run_id": run_id,
            "queue": queue,
            "queue_label": spec["label"],
            "initiated_by": actor.email,
            "assignee": assignee,
            "candidate_total": candidates["total"],
            "scanned": len(candidates["items"]),
            "assigned_count": len(assigned),
            "skipped_count": len(skipped),
            "assigned_medicine_ids": assigned,
            "skipped": skipped,
            "note": BOUNDARY_NOTE,
        }

    # -- bulk decide (Super Admin-assigned, admin-requested automation) ----------------
    #
    # One capped, previewable bulk run initiated by a Super Admin session.
    # Every executed decision is recorded through the existing services
    # with the initiating Super Admin as actor and a rationale stating
    # "Bulk automation requested by admin <email> run <id> ...", so the
    # human who delegated the run is accountable per record. Rules are
    # deliberately narrow:
    # - identity: only pending records with strength + dosage form +
    #   manufacturer recorded and at least one source observation;
    # - sources: only rows passing the existing verification blockers
    #   (permitted licence, complete version metadata, not self-submitted);
    # - regulatory: ONLY the US approval-evidence queue, from the stored
    #   FDA application number + active marketing status, recorded with
    #   authority/reference/evidence through the existing append-only
    #   path. Conflicting/incomplete/no-evidence US, IN and GLOBAL records
    #   never receive a recorded approval here;
    # - claims: never auto-decided;
    # - publication: only when explicitly requested, via the existing
    #   publish_batch (Super Admin audited bypass semantics for
    #   identity-only records), after the identity step succeeded.

    _ACTIVE_FDA_STATUSES = {"prescription", "over-the-counter"}

    def _bulk_prefix(self, actor, run_id: str, queue: str) -> str:
        return (f"Bulk automation requested by admin {actor.email} "
                f"run {run_id} queue={queue}: ")

    def _record_plan(self, row: dict, queue: str, initiator_email: str) -> dict:
        medicine_id = str(row["id"])
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "select id, source_id, licence_status, verification_status,"
                " is_verified, submitted_by, source_hash, reference_identifier,"
                " data_version, extraction_meta, jurisdiction"
                " from public.medicine_sources where medicine_id = %s"
                " order by created_at, id", (medicine_id,))
            sources = [dict(r) for r in cur.fetchall()]
            cur.execute(
                "select count(*) as n from public.medicine_claims"
                " where medicine_id = %s and verification_status = 'pending_review'",
                (medicine_id,))
            pending_claims = int(cur.fetchone()["n"])
        identity_ok = bool(
            str(row.get("strength_text") or "").strip()
            and str(row.get("dosage_form") or "").strip()
            and str(row.get("manufacturer") or "").strip()
            and sources)
        verifiable = []
        for s in sources:
            if s.get("verification_status") in ("verified", "rejected") or s.get("is_verified"):
                continue
            if (s.get("licence_status") or "") == "restricted":
                continue
            if s.get("source_id") and not (
                    s.get("source_hash") and s.get("reference_identifier")
                    and s.get("data_version") is not None):
                continue
            if s.get("submitted_by") and str(s["submitted_by"]) == initiator_email:
                continue
            verifiable.append(str(s["id"]))
        regulatory_ref, regulatory_source = None, None
        regulatory = "skip_not_approval_evidence"
        if queue == "us_approval":
            for s in sources:
                if s.get("source_id") != "openfda_drugsfda":
                    continue
                if (s.get("jurisdiction") or "").upper() != "US":
                    continue
                meta = s.get("extraction_meta") or {}
                if not isinstance(meta, dict):
                    continue
                application = str(meta.get("application_number") or "").strip()
                status = str(meta.get("marketing_status") or "").strip().lower()
                if application and status in self._ACTIVE_FDA_STATUSES:
                    regulatory_ref, regulatory_source = application, str(s["id"])
                    break
            if regulatory_ref and not identity_ok:
                # A recorded approval is never attached to an identity the
                # run itself could not verify as complete.
                regulatory_ref, regulatory_source = None, None
                regulatory = "skip_identity_incomplete"
            elif regulatory_ref:
                regulatory = f"record_approved:{regulatory_ref}"
        return {
            "medicine_id": medicine_id,
            "generic_name": row.get("generic_name"),
            "jurisdiction": row.get("country_code"),
            "identity": "verify" if identity_ok else "skip_incomplete_identity",
            "source_ids_to_verify": verifiable,
            "regulatory": regulatory,
            "regulatory_reference": regulatory_ref,
            "regulatory_source_id": regulatory_source,
            "pending_claims": pending_claims,
        }

    def _bulk_cohort(self, queue: str, max_records: int, initiator_email: str) -> dict:
        spec = QUEUES.get(queue)
        if spec is None:
            raise AutomationValidationFailed(
                f"queue must be one of {', '.join(sorted(QUEUES))}")
        if not 1 <= int(max_records) <= 100:
            raise AutomationValidationFailed(
                "max_records must be between 1 and 100")
        scan = self._workspace.list_review_medicines(
            jurisdiction=spec["jurisdiction"],
            regulatory_evidence=spec.get("regulatory_evidence"),
            verification_status="pending_review",
            published=False,
            sort="priority",
            limit=min(int(max_records) * 2, 200),
            offset=0,
        )
        plans, skipped_state = [], 0
        for row in scan["items"]:
            if len(plans) >= int(max_records):
                break
            if str(row.get("review_state") or "unassigned") not in ("unassigned", "assigned"):
                skipped_state += 1
                continue
            plans.append(self._record_plan(row, queue, initiator_email))
        return {"plans": plans, "candidate_total": scan["total"],
                "skipped_human_state": skipped_state}

    def bulk_decide_preview(self, *, queue: str, max_records: int,
                            initiator_email: str) -> dict:
        """Dry run: exact per-record plan, zero writes."""
        cohort = self._bulk_cohort(queue, max_records, initiator_email)
        plans = cohort["plans"]
        return {
            "queue": queue,
            "queue_label": QUEUES[queue]["label"],
            "candidate_total": cohort["candidate_total"],
            "planned_records": len(plans),
            "summary": {
                "identity_verify": sum(1 for p in plans if p["identity"] == "verify"),
                "identity_skip": sum(1 for p in plans if p["identity"] != "verify"),
                "sources_to_verify": sum(len(p["source_ids_to_verify"]) for p in plans),
                "regulatory_record": sum(
                    1 for p in plans if p["regulatory_reference"]),
                "records_with_pending_claims": sum(
                    1 for p in plans if p["pending_claims"] > 0),
            },
            "skipped_human_state": cohort["skipped_human_state"],
            "plans": plans,
            "note": (BOUNDARY_NOTE + " Preview writes nothing; execute "
                     "requires a Super Admin session and records the "
                     "initiating admin on every decision."),
        }

    def execute_bulk_decide(self, actor, *, queue: str, max_records: int,
                            publish_identity_only: bool, rationale: str,
                            correlation_id: str | None = None) -> dict:
        """Execute one Super Admin-assigned bulk decide run.

        The initiating Super Admin is the recorded actor for every
        decision; each rationale states the automation was requested by
        that admin and names the run. Per-record partial success: a
        failed step is reported and never aborts the run, and a failed
        identity step skips the rest of that record.
        """
        clean = (rationale or "").strip()
        if len(clean) < 10:
            raise AutomationValidationFailed(
                "bulk decide requires a rationale of at least 10 characters")
        if len(clean) > 1600:
            raise AutomationValidationFailed("rationale is too long (max 1600 characters)")
        run_id = uuid.uuid4().hex[:12]
        prefix = self._bulk_prefix(actor, run_id, queue)
        full_rationale = (prefix + clean)[:1900]
        cohort = self._bulk_cohort(queue, max_records, actor.email)

        records = []
        publish_ids: list[str] = []
        counts = {"identity_verified": 0, "sources_verified": 0,
                  "regulatory_recorded": 0, "published": 0}
        for plan in cohort["plans"]:
            outcome = {"medicine_id": plan["medicine_id"],
                       "generic_name": plan["generic_name"], "steps": {}}
            identity_now_verified = False
            if plan["identity"] == "verify":
                try:
                    self._review.verify_medicine_identity(
                        actor, plan["medicine_id"],
                        rationale=full_rationale,
                        evidence_reference=f"bulk-decide-{run_id}",
                        correlation_id=correlation_id)
                    outcome["steps"]["identity"] = "verified"
                    identity_now_verified = True
                    counts["identity_verified"] += 1
                except Exception as exc:
                    outcome["steps"]["identity"] = f"failed: {exc}"[:300]
            else:
                outcome["steps"]["identity"] = "skipped_incomplete"
            if outcome["steps"]["identity"].startswith("failed"):
                outcome["steps"]["aborted"] = "identity step failed; remaining steps skipped"
                records.append(outcome)
                continue
            verified_sources = []
            for source_id in plan["source_ids_to_verify"]:
                try:
                    self._clinical.decide_source(
                        actor, source_id, decision="verify",
                        rationale=full_rationale, correlation_id=correlation_id)
                    verified_sources.append(source_id)
                    counts["sources_verified"] += 1
                except Exception as exc:
                    outcome.setdefault("source_failures", []).append(
                        {"source_id": source_id, "reason": str(exc)[:300]})
            outcome["steps"]["sources_verified"] = verified_sources
            if plan["regulatory_reference"]:
                try:
                    self._workspace.record_regulatory_verification(
                        actor, plan["medicine_id"], decision="approved",
                        authority="U.S. Food and Drug Administration",
                        reference_identifier=plan["regulatory_reference"],
                        effective_on=None, expires_on=None,
                        evidence_reference=(
                            f"OpenFDA stored source row {plan['regulatory_source_id']} "
                            f"via bulk decide run {run_id}"),
                        rationale=full_rationale,
                        correlation_id=correlation_id)
                    outcome["steps"]["regulatory"] = (
                        f"recorded_approved:{plan['regulatory_reference']}")
                    counts["regulatory_recorded"] += 1
                except Exception as exc:
                    outcome["steps"]["regulatory"] = f"failed: {exc}"[:300]
            else:
                outcome["steps"]["regulatory"] = "skipped_not_approval_evidence"
            outcome["steps"]["pending_claims_untouched"] = plan["pending_claims"]
            if publish_identity_only and identity_now_verified:
                publish_ids.append(plan["medicine_id"])
                outcome["steps"]["publish"] = "queued"
            records.append(outcome)

        publish_summary = None
        if publish_ids:
            try:
                publish_summary = self._publication.publish_batch(
                    actor, publish_ids, rationale=full_rationale,
                    correlation_id=correlation_id)
                counts["published"] = int(publish_summary.get("published_count") or 0)
                published_ids = {str(p.get("medicine_id"))
                                 for p in publish_summary.get("published", [])}
                skipped_map = {str(s.get("medicine_id")): s.get("reason")
                               for s in publish_summary.get("skipped", [])}
                for outcome in records:
                    if outcome["steps"].get("publish") == "queued":
                        mid = outcome["medicine_id"]
                        outcome["steps"]["publish"] = (
                            "published_identity_only" if mid in published_ids
                            else f"skipped:{skipped_map.get(mid, 'not published')}"[:300])
            except Exception as exc:
                publish_summary = {"error": str(exc)[:300]}
                for outcome in records:
                    if outcome["steps"].get("publish") == "queued":
                        outcome["steps"]["publish"] = f"failed:{exc}"[:300]

        return {
            "run_id": run_id,
            "queue": queue,
            "queue_label": QUEUES[queue]["label"],
            "requested_by_admin": actor.email,
            "initiated_by": actor.email,
            "processed": len(records),
            "candidate_total": cohort["candidate_total"],
            "counts": counts,
            "publish_identity_only": bool(publish_identity_only),
            "publish_summary": publish_summary,
            "records": records,
            "note": (BOUNDARY_NOTE + " Every executed decision above was "
                     "requested by the initiating Super Admin and records "
                     "that admin plus this run id in its rationale/audit."),
        }

    # -- read-only surfaces -------------------------------------------------------------

    def readiness(self, *, actor_permissions) -> dict:
        ov = self._workspace.overview(actor_permissions=actor_permissions)
        return {
            "totals": ov["totals"],
            "by_jurisdiction": ov["by_jurisdiction"],
            "regulatory_evidence": ov.get("regulatory_evidence"),
            "publication": ov.get("publication"),
            "claims_by_status": ov.get("claims_by_status"),
            "review_workload": ov.get("review_workload"),
            "queues": {key: spec["label"] for key, spec in QUEUES.items()},
            "note": BOUNDARY_NOTE,
        }

    def publish_candidates(self, *, mode: str, limit: int) -> dict:
        """List medicines ready for a *human* publication decision.

        `eligible` — passes every gate when evaluated as a Publisher
        (existing evaluator, no bypass). `identity_only` — identity
        verified but unpublished; publishing these still requires a
        Super Admin session through the existing audited bypass in
        Publication. Automation only lists; it never publishes.
        """
        if mode not in ("eligible", "identity_only"):
            raise AutomationValidationFailed(
                "mode must be one of eligible, identity_only")
        if not 1 <= int(limit) <= 100:
            raise AutomationValidationFailed("limit must be between 1 and 100")
        clause = ("verification_status = 'verified' and not is_published"
                  + (" and regulatory_status = 'approved'" if mode == "eligible" else ""))
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"select id, generic_name, country_code from public.medicines"
                f" where {clause} order by updated_at desc limit 200")
            rows = [(str(r["id"]), r["generic_name"], r["country_code"])
                    for r in cur.fetchall()]
        items = []
        for medicine_id, generic_name, country in rows:
            if len(items) >= int(limit):
                break
            ev = self._publication.get_eligibility(
                medicine_id, actor_permissions={"review.publish"}, actor_roles=())
            if mode == "eligible" and ev.get("eligible") is not True:
                continue
            items.append({
                "medicine_id": medicine_id,
                "generic_name": generic_name,
                "jurisdiction": country,
                "eligible": bool(ev.get("eligible")),
                "blocked_gate_ids": ev.get("blocked_gate_ids") or [],
                "super_admin_bypass_required": ev.get("eligible") is not True,
            })
        return {
            "mode": mode,
            "scanned": len(rows),
            "returned": len(items),
            "items": items,
            "note": BOUNDARY_NOTE,
        }

    def medicine_packet(self, medicine_id: str, *, actor_permissions,
                        actor_roles) -> dict:
        """Assembled evidence packet for one medicine (read-only)."""
        try:
            detail = self._workspace.get_review_detail(
                medicine_id, actor_permissions=actor_permissions)
            elig = self._publication.get_eligibility(
                medicine_id, actor_permissions=actor_permissions,
                actor_roles=actor_roles)
        except (WorkspaceNotFound, PublicationNotFound):
            raise AutomationNotFound(medicine_id) from None
        med = detail["medicine"]
        steps: list[str] = []
        if med.get("verification_status") != "verified":
            steps.append("Data Reviewer (session required): verify medicine identity")
        sources = detail.get("sources") or []
        if sources and not any(s.get("verification_status") == "verified"
                               or s.get("is_verified") for s in sources):
            steps.append("Data Reviewer (session required): verify source evidence")
        if not sources:
            steps.append("Data Reviewer (session required): this medicine has no source observations")
        if str(med.get("regulatory_status") or "unknown") == "unknown":
            steps.append(
                "Regulatory recording (session required): record a decision from "
                "stored evidence; the classifier state is not a decision")
        claims = detail.get("claims") or []
        if any(str(c.get("verification_status") or "pending_review") == "pending_review"
               for c in claims):
            steps.append("Clinical Reviewer (session required): decide pending claims")
        if elig.get("eligible"):
            steps.append("Publisher (session required): record passes all gates and may be published in Publication")
        elif med.get("verification_status") == "verified":
            steps.append(
                "Super Admin only: identity-only publication via the existing "
                "audited bypass remains possible in Publication with rationale; "
                "automation never executes it")
        return {
            "medicine_id": str(med["id"]),
            "identity": {
                "generic_name": med.get("generic_name"),
                "jurisdiction": med.get("country_code"),
                "verification_status": med.get("verification_status"),
                "regulatory_status": med.get("regulatory_status"),
                "is_published": bool(med.get("is_published")),
                "manufacturer": med.get("manufacturer"),
                "strength_text": med.get("strength_text"),
                "dosage_form": med.get("dosage_form"),
            },
            "regulatory_evidence": detail.get("regulatory_evidence"),
            "sources": [
                {
                    "source_id": s.get("source_id"),
                    "licence_status": s.get("licence_status"),
                    "verification_status": s.get("verification_status"),
                }
                for s in sources
            ],
            "claims_summary": elig.get("claims_summary"),
            "eligibility": {
                "eligible": bool(elig.get("eligible")),
                "blocked_gate_ids": elig.get("blocked_gate_ids") or [],
                "super_admin_bypass": bool(elig.get("super_admin_bypass")),
            },
            "suggested_next_steps": steps,
            "note": BOUNDARY_NOTE,
        }
