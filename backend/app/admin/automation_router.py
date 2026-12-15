"""Phase 4.53 review-automation API (`/api/admin/automation`).

Super Admin-assigned automation: triage runs must be initiated by a
Super Admin session (role-checked here in addition to the assignment
permission) and every assignment is audited to that initiator with the
automation run id. Read surfaces (`records.view`) never write audit
rows. Automation never verifies, approves or publishes — see
`automation_service.BOUNDARY_NOTE`.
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
