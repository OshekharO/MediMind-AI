"""Phase 4.28 hosted publication governance API (`/api/admin/publication`).

Thin HTTP layer over `PublicationService`. Guarantees mirror the clinical
API: session + named permission on every endpoint (`records.view` to read
eligibility, `review.publish` to publish), CSRF+Origin on publication,
publisher identity derived from the session only, and dual append-only
audit via the service transaction. The publish schema physically carries
no gate/eligibility fields and no reviewer identity: gate state is
re-derived server-side from stored rows, so client-supplied overrides
have no effect -- the sole exception is the session-derived Super Admin
audited bypass (Phase 4.34), whose bypassed gate ids are recorded in
both audit trails. Jurisdiction, when asserted by the caller, must match the
medicine record's own jurisdiction.
"""

from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.admin.publication_service import (
    PublicationConflict,
    PublicationNotFound,
    PublicationService,
    PublicationValidationFailed,
)
from app.admin.router import (
    NOT_CONFIGURED,
    Actor,
    _correlation_id,
    csrf_protect,
    require_permission,
)
from app.config import get_settings

publication_router = APIRouter(prefix="/api/admin/publication", tags=["admin-publication"])

_MEDICINE_STATUSES = ("pending_review", "verified", "rejected")


@lru_cache(maxsize=4)
def _publication_service_for(database_url: str) -> PublicationService:
    return PublicationService(database_url)


def get_publication_service() -> PublicationService:
    settings = get_settings()
    if not settings.database_url:
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    return _publication_service_for(settings.database_url)


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Medicine not found.")


@publication_router.get("/medicines")
def list_medicines(jurisdiction: str | None = None,
                   verification_status: str | None = None,
                   published: str | None = None,
                   source_id: str | None = None,
                   search: str | None = None,
                   limit: int = 50, offset: int = 0,
                   actor: Actor = Depends(require_permission("records.view")),
                   service: PublicationService = Depends(get_publication_service)) -> dict:
    if verification_status is not None and verification_status not in _MEDICINE_STATUSES:
        raise HTTPException(
            status_code=422,
            detail=f"verification_status must be one of {', '.join(_MEDICINE_STATUSES)}.",
        )
    published_flag: bool | None = None
    if published is not None:
        lowered = published.strip().lower()
        if lowered in ("true", "1"):
            published_flag = True
        elif lowered in ("false", "0"):
            published_flag = False
        else:
            raise HTTPException(status_code=422, detail="published must be true or false.")
    if search is not None and len(search) > 200:
        raise HTTPException(status_code=422, detail="Search term too long.")
    if source_id is not None and len(source_id) > 100:
        raise HTTPException(status_code=422, detail="source_id is too long.")
    return service.list_medicines(
        actor_permissions=actor.permissions,
        actor_roles=actor.roles,
        jurisdiction=jurisdiction,
        verification_status=verification_status,
        published=published_flag,
        source_id=source_id,
        search=search,
        limit=limit, offset=offset,
    )


@publication_router.get("/medicines/{medicine_id}/eligibility")
def get_eligibility(medicine_id: str,
                    actor: Actor = Depends(require_permission("records.view")),
                    service: PublicationService = Depends(get_publication_service)) -> dict:
    try:
        return service.get_eligibility(
            medicine_id, actor_permissions=actor.permissions,
            actor_roles=actor.roles)
    except PublicationNotFound:
        raise _not_found()


class PublicationRequest(BaseModel):
    # Deliberately no gate/eligibility/actor fields: gate state is
    # re-derived server-side and the publisher is the session actor.
    rationale: str = Field(max_length=2000)
    jurisdiction: str | None = Field(default=None, max_length=10)


class PublicationBatchRequest(BaseModel):
    # Same contract as PublicationRequest, batched by the service with
    # per-record gate re-derivation and partial-success results.
    medicine_ids: list[str] = Field(min_length=1, max_length=100)
    rationale: str = Field(min_length=1, max_length=2000)


@publication_router.post("/publish/batch")
def publish_batch(payload: PublicationBatchRequest, request: Request,
                  actor: Actor = Depends(require_permission("review.publish")),
                  _: Actor = Depends(csrf_protect),
                  service: PublicationService = Depends(get_publication_service)) -> dict:
    """Phase 4.49: bulk publication. Each medicine is published through
    the single-record path (gates re-derived, dual-audited); blocked or
    missing records return per-item reasons instead of failing the batch."""
    try:
        return service.publish_batch(
            actor, payload.medicine_ids, rationale=payload.rationale,
            correlation_id=_correlation_id(request))
    except PublicationValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@publication_router.post("/medicines/{medicine_id}/publish")
def publish_medicine(medicine_id: str, payload: PublicationRequest,
                     request: Request,
                     actor: Actor = Depends(require_permission("review.publish")),
                     _: Actor = Depends(csrf_protect),
                     service: PublicationService = Depends(get_publication_service)) -> dict:
    try:
        return service.publish(
            actor, medicine_id, rationale=payload.rationale,
            jurisdiction=payload.jurisdiction,
            correlation_id=_correlation_id(request),
        )
    except PublicationNotFound:
        raise _not_found()
    except PublicationValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except PublicationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@publication_router.post("/medicines/{medicine_id}/unpublish")
def unpublish_medicine(medicine_id: str, payload: PublicationRequest,
                       request: Request,
                       actor: Actor = Depends(require_permission("review.publish")),
                       _: Actor = Depends(csrf_protect),
                       service: PublicationService = Depends(get_publication_service)) -> dict:
    """Phase 4.37: audited reversal of a publication (Super Admin only in
    the service), so identity-only fast-track publication stays reversible
    without rewriting append-only history."""
    try:
        return service.unpublish(
            actor, medicine_id, rationale=payload.rationale,
            jurisdiction=payload.jurisdiction,
            correlation_id=_correlation_id(request),
        )
    except PublicationNotFound:
        raise _not_found()
    except PublicationValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except PublicationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
