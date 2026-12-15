"""Phase 4.23 hosted clinical evidence review API (`/api/admin/clinical`).

Thin HTTP layer over `ClinicalReviewService`. Guarantees mirror the
identity-review API: session + named permission on every endpoint
(`records.view` to read, `review.claims.verify` to decide), CSRF+Origin
on decisions, reviewer identity derived from the session only (the
request schema physically has no reviewer/actor fields), and append-only
audit in both audit logs via the service transaction.
"""

from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.admin.clinical_service import (
    CLAIM_STATUSES,
    QUEUE_BUCKETS,
    SOURCE_DECISIONS,
    ClinicalConflict,
    ClinicalNotFound,
    ClinicalReviewService,
    ClinicalValidationFailed,
)
from app.admin.router import (
    NOT_CONFIGURED,
    Actor,
    _correlation_id,
    csrf_protect,
    require_permission,
)
from app.config import get_settings

clinical_router = APIRouter(prefix="/api/admin/clinical", tags=["admin-clinical"])


@lru_cache(maxsize=4)
def _clinical_service_for(database_url: str) -> ClinicalReviewService:
    return ClinicalReviewService(database_url)


def get_clinical_service() -> ClinicalReviewService:
    settings = get_settings()
    if not settings.database_url:
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    return _clinical_service_for(settings.database_url)


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Claim not found.")


@clinical_router.get("/claims")
def list_claims(status: str | None = None, jurisdiction: str | None = None,
                medicine_id: str | None = None, search: str | None = None,
                queue: str | None = None,
                limit: int = 50, offset: int = 0,
                actor: Actor = Depends(require_permission("records.view")),
                service: ClinicalReviewService = Depends(get_clinical_service)) -> dict:
    if status is not None and status not in CLAIM_STATUSES:
        raise HTTPException(
            status_code=422,
            detail=f"status must be one of {', '.join(CLAIM_STATUSES)}.",
        )
    if queue is not None and queue not in QUEUE_BUCKETS:
        raise HTTPException(
            status_code=422,
            detail=f"queue must be one of {', '.join(QUEUE_BUCKETS)}.",
        )
    if search is not None and len(search) > 200:
        raise HTTPException(status_code=422, detail="Search term too long.")
    return service.list_claims(
        status=status, jurisdiction=jurisdiction, medicine_id=medicine_id,
        search=search, queue=queue, limit=limit, offset=offset,
    )


@clinical_router.get("/claims/{claim_id}")
def get_claim(claim_id: str,
              actor: Actor = Depends(require_permission("records.view")),
              service: ClinicalReviewService = Depends(get_clinical_service)) -> dict:
    try:
        return service.get_claim(claim_id)
    except ClinicalNotFound:
        raise _not_found()


class ClinicalDecisionRequest(BaseModel):
    # Deliberately no reviewer/actor fields: identity is session-derived.
    decision: str = Field(max_length=32)
    reason: str | None = Field(default=None, max_length=2000)


@clinical_router.post("/claims/{claim_id}/decision")
def submit_clinical_decision(claim_id: str, payload: ClinicalDecisionRequest,
                             request: Request,
                             actor: Actor = Depends(require_permission("review.claims.verify")),
                             _: Actor = Depends(csrf_protect),
                             service: ClinicalReviewService = Depends(get_clinical_service)) -> dict:
    try:
        return service.decide(
            actor, claim_id, decision=payload.decision, reason=payload.reason,
            correlation_id=_correlation_id(request),
        )
    except ClinicalNotFound:
        raise _not_found()
    except ClinicalValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except ClinicalConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))


# Phase 4.26: hosted medicine-source verification. Separate from claim
# decisions (`sources.licence.review`, held by Data Reviewer / Super Admin)
# and from publisher approval. The request schema physically carries no
# reviewer/actor fields; identity is session-derived, and a rationale is
# mandatory (enforced again in the service).

class SourceVerificationRequest(BaseModel):
    rationale: str = Field(max_length=2000)


@clinical_router.post("/sources/{source_row_id}/verify")
def verify_source(source_row_id: str, payload: SourceVerificationRequest,
                  request: Request,
                  actor: Actor = Depends(require_permission("sources.licence.review")),
                  _: Actor = Depends(csrf_protect),
                  service: ClinicalReviewService = Depends(get_clinical_service)) -> dict:
    try:
        return service.verify_source(
            actor, source_row_id, rationale=payload.rationale,
            correlation_id=_correlation_id(request),
        )
    except ClinicalNotFound:
        raise HTTPException(status_code=404, detail="Source not found.")
    except ClinicalValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except ClinicalConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))


# Phase 4.49: per-source-row decision (verify / reject / request_evidence).
# Same permission + CSRF contract as verify; the service keeps verified and
# rejected rows terminal and records every decision in both audit logs.

class SourceDecisionRequest(BaseModel):
    decision: str = Field(max_length=32)
    rationale: str = Field(max_length=2000)


@clinical_router.post("/sources/{source_row_id}/decision")
def decide_source(source_row_id: str, payload: SourceDecisionRequest,
                  request: Request,
                  actor: Actor = Depends(require_permission("sources.licence.review")),
                  _: Actor = Depends(csrf_protect),
                  service: ClinicalReviewService = Depends(get_clinical_service)) -> dict:
    if payload.decision not in SOURCE_DECISIONS:
        raise HTTPException(
            status_code=422,
            detail=f"decision must be one of {', '.join(SOURCE_DECISIONS)}.",
        )
    try:
        return service.decide_source(
            actor, source_row_id, decision=payload.decision,
            rationale=payload.rationale,
            correlation_id=_correlation_id(request),
        )
    except ClinicalNotFound:
        raise HTTPException(status_code=404, detail="Source not found.")
    except ClinicalValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except ClinicalConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
