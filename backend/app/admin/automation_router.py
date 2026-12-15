"""Phase 4.53/4.54 review-automation API (`/api/admin/automation`).

Super Admin-assigned automation: triage and bulk-decide runs must be
initiated by a Super Admin session (role-checked here in addition to
the assignment permission) and every write is audited to that initiator
with the automation run id. Read surfaces (`records.view`) never write
audit rows. Bulk-decide executes identity/source verification and —
US approval-evidence queue only — a recorded FDA approval, plus
optional identity-only publication, only under the initiating Super
Admin with "Bulk automation requested by admin ..." attribution;
claims are never auto-decided — see `automation_service`.
"""

from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.admin.automation_service import (
    AutomationNotFound,
    AutomationService,
    AutomationValidationFailed,
)
from app.admin.publication_service import PublicationService
from app.admin.review_workspace_service import MedicineReviewService
from app.admin.router import (
    NOT_CONFIGURED,
    Actor,
    _correlation_id,
    csrf_protect,
    require_permission,
)
from app.config import get_settings

automation_router = APIRouter(prefix="/api/admin/automation", tags=["admin-automation"])


@lru_cache(maxsize=4)
def _automation_service_for(database_url: str) -> AutomationService:
    return AutomationService(
        database_url,
        workspace=MedicineReviewService(database_url),
        publication=PublicationService(database_url),
    )


def get_automation_service() -> AutomationService:
    settings = get_settings()
    if not settings.database_url:
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    return _automation_service_for(settings.database_url)


class TriageRequest(BaseModel):
    queue: str = Field(max_length=32)
    max_assignments: int = Field(default=100, ge=1, le=500)


class BulkDecidePreviewRequest(BaseModel):
    queue: str = Field(max_length=32)
    max_records: int = Field(default=25, ge=1, le=100)


class BulkDecideExecuteRequest(BaseModel):
    queue: str = Field(max_length=32)
    max_records: int = Field(default=25, ge=1, le=100)
    publish_identity_only: bool = False
    rationale: str = Field(min_length=10, max_length=1600)


@automation_router.post("/triage")
def run_triage(payload: TriageRequest, request: Request,
               actor: Actor = Depends(require_permission("review.identity.decide")),
               _: Actor = Depends(csrf_protect),
               service: AutomationService = Depends(get_automation_service)) -> dict:
    """Assign a capped batch of unassigned pending medicines to the
    least-loaded Data Reviewer. Super Admin-assigned only: the
    initiating session must hold the Super Admin role, and each
    assignment records that initiator plus the automation run id."""
    if "Super Admin" not in set(actor.roles or ()):
        raise HTTPException(
            status_code=403,
            detail="automation triage runs are Super Admin-assigned only")
    try:
        return service.run_triage(
            actor, queue=payload.queue,
            max_assignments=payload.max_assignments,
            correlation_id=_correlation_id(request))
    except AutomationValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@automation_router.post("/bulk-decide/preview")
def bulk_decide_preview(payload: BulkDecidePreviewRequest,
                        actor: Actor = Depends(require_permission("records.view")),
                        _: Actor = Depends(csrf_protect),
                        service: AutomationService = Depends(get_automation_service)) -> dict:
    """Dry-run plan for one bulk-decide run: exact per-record steps,
    zero writes. Actual execution requires a Super Admin session."""
    try:
        return service.bulk_decide_preview(
            queue=payload.queue, max_records=payload.max_records,
            initiator_email=actor.email)
    except AutomationValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@automation_router.post("/bulk-decide/execute")
def bulk_decide_execute(payload: BulkDecideExecuteRequest, request: Request,
                        actor: Actor = Depends(require_permission("review.identity.decide")),
                        _: Actor = Depends(csrf_protect),
                        service: AutomationService = Depends(get_automation_service)) -> dict:
    """Execute one Super Admin-assigned bulk-decide run (cap 100).

    Identity verification, source-evidence verification and — only for
    the US approval-evidence queue — a recorded FDA approval are
    written through the existing services with the initiating Super
    Admin as actor; every rationale states the automation was requested
    by that admin. Clinical claims are never auto-decided. Per-record
    partial success is reported; a failed record never aborts the run.
    """
    if "Super Admin" not in set(actor.roles or ()):
        raise HTTPException(
            status_code=403,
            detail="bulk-decide automation runs are Super Admin-assigned only")
    try:
        return service.execute_bulk_decide(
            actor, queue=payload.queue, max_records=payload.max_records,
            publish_identity_only=payload.publish_identity_only,
            rationale=payload.rationale,
            correlation_id=_correlation_id(request))
    except AutomationValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@automation_router.get("/readiness")
def automation_readiness(
        actor: Actor = Depends(require_permission("records.view")),
        service: AutomationService = Depends(get_automation_service)) -> dict:
    return service.readiness(actor_permissions=actor.permissions)


@automation_router.get("/publish-candidates")
def publish_candidates(mode: str = "eligible", limit: int = 25,
                       actor: Actor = Depends(require_permission("records.view")),
                       service: AutomationService = Depends(get_automation_service)) -> dict:
    try:
        return service.publish_candidates(mode=mode, limit=limit)
    except AutomationValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@automation_router.get("/medicines/{medicine_id}/packet")
def medicine_packet(medicine_id: str,
                    actor: Actor = Depends(require_permission("records.view")),
                    service: AutomationService = Depends(get_automation_service)) -> dict:
    try:
        return service.medicine_packet(
            medicine_id, actor_permissions=actor.permissions,
            actor_roles=actor.roles)
    except AutomationNotFound:
        raise HTTPException(status_code=404, detail="Medicine not found.") from None
