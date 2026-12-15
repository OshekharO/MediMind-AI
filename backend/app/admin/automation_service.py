"""Phase 4.53: human-decision-preserving review automation.

Automation here prepares, prioritizes and assigns work. It never
verifies an identity, approves a source, records a regulatory or
clinical decision, or publishes a medicine: those remain session-derived
human decisions through the existing services, whose gates are reused
unchanged (no second eligibility evaluator).

The only "auto approval" path in MediMind AI remains the existing
Super Admin-assigned one (Phase 4.34 audited bypass): a Super Admin
session initiates each automation run and owns its rationale, recorded
per assignment; and identity-only publication still requires that same
Super Admin session to confirm each batch through the
Publication workflow. Automation runs are therefore restricted to
Super Admin initiators at the router layer and are idempotent:
already-assigned or human-progressed records are never overwritten.
"""

import uuid

from app.admin.publication_service import PublicationNotFound, PublicationService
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
    "Automation assigns and prepares work only. It never verifies, "
    "approves or publishes. The sole auto-approval path is Super "
    "Admin-assigned: a Super Admin session initiates each run (audited "
    "per record) and identity-only publication still requires that "
    "Super Admin to confirm each batch in Publication."
)


class AutomationValidationFailed(ValueError):
    pass


class AutomationNotFound(LookupError):
    pass


class AutomationService:
    def __init__(self, database_url: str, workspace=None, publication=None) -> None:
        self._url = database_url
        self._workspace = workspace or MedicineReviewService(database_url)
        self._publication = publication or PublicationService(database_url)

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
