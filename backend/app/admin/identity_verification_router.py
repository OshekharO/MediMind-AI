"""Phase 4.54 automated identity-verification API.

Reads: ``records.view``. Execution (dry-run / execute / resume):
``review.identity.decide`` + CSRF + Super Admin role — every run is
initiated under a genuine Super Admin session, recorded in the run
row and audit log; the pipeline never fabricates a reviewer. Dry-run
writes only run/outcome accounting rows. Execute verifies identity
only for deterministic-rule matches through the existing governed
identity-verification path; it never verifies claims, records
regulatory approvals, or publishes.
"""

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.admin.identity_verification_service import (
    IdentityVerificationService,
    IdentityVerificationUnavailable,
    IdentityVerificationValidationFailed,
)
from app.admin.router import Actor, csrf_protect, require_permission
from app.config import get_settings

identity_verification_router = APIRouter(
    prefix="/api/admin/identity-verification", tags=["admin-identity-verification"])


def get_identity_verification_service() -> IdentityVerificationService:
    return IdentityVerificationService(get_settings().database_url)


def _correlation_id(request: Request) -> str | None:
    value = request.headers.get("X-Correlation-Id")
    return value[:100] if value else None


def _require_super_admin(actor: Actor) -> None:
    if "Super Admin" not in set(actor.roles or ()):
        raise HTTPException(
            status_code=403,
            detail="identity-verification runs are Super Admin-assigned only")


class IdentityRunRequest(BaseModel):
    jurisdiction: str | None = Field(default=None, max_length=8)
    batch_size: int = Field(default=200, ge=25, le=1000)
    max_records: int = Field(default=1000, ge=1, le=5000)
    rationale: str = Field(min_length=10, max_length=1600)


class IdentityResumeRequest(BaseModel):
    batch_size: int = Field(default=200, ge=25, le=1000)
    max_records: int = Field(default=1000, ge=1, le=5000)
    rationale: str = Field(min_length=10, max_length=1600)


@identity_verification_router.get("/summary")
def identity_summary(
        actor: Actor = Depends(require_permission("records.view")),
        service: IdentityVerificationService = Depends(get_identity_verification_service)) -> dict:
    _ = actor
    try:
        return service.summary()
    except IdentityVerificationUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@identity_verification_router.get("/runs")
def identity_runs(
        limit: int = Query(default=10, ge=1, le=50),
        actor: Actor = Depends(require_permission("records.view")),
        service: IdentityVerificationService = Depends(get_identity_verification_service)) -> dict:
    _ = actor
    try:
        return {"runs": service.list_runs(limit=limit)}
    except IdentityVerificationUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


def _process(payload_jurisdiction, batch_size, max_records, rationale,
             request, actor, service, mode, run_id=None) -> dict:
    _require_super_admin(actor)
    try:
        return service.process(
            actor, mode=mode, jurisdiction=payload_jurisdiction,
            batch_size=batch_size, max_records=max_records,
            rationale=rationale, correlation_id=_correlation_id(request),
            run_id=run_id)
    except IdentityVerificationValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except IdentityVerificationUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@identity_verification_router.post("/dry-run")
def identity_dry_run(payload: IdentityRunRequest, request: Request,
                     actor: Actor = Depends(require_permission("review.identity.decide")),
                     _: Actor = Depends(csrf_protect),
                     service: IdentityVerificationService = Depends(
                         get_identity_verification_service)) -> dict:
    """Classify the next batch without changing any medicine status."""
    jurisdiction = (payload.jurisdiction or "").strip().upper() or None
    if jurisdiction is not None and len(jurisdiction) != 2 and jurisdiction != "GLOBAL":
        raise HTTPException(status_code=422, detail="jurisdiction must be a 2-letter code or GLOBAL")
    return _process(jurisdiction, payload.batch_size, payload.max_records,
                    payload.rationale, request, actor, service, "dry_run")


@identity_verification_router.post("/execute")
def identity_execute(payload: IdentityRunRequest, request: Request,
                     actor: Actor = Depends(require_permission("review.identity.decide")),
                     _: Actor = Depends(csrf_protect),
                     service: IdentityVerificationService = Depends(
                         get_identity_verification_service)) -> dict:
    """Verify deterministic-rule matches in the next batch (identity only)."""
    jurisdiction = (payload.jurisdiction or "").strip().upper() or None
    if jurisdiction is not None and len(jurisdiction) != 2 and jurisdiction != "GLOBAL":
        raise HTTPException(status_code=422, detail="jurisdiction must be a 2-letter code or GLOBAL")
    return _process(jurisdiction, payload.batch_size, payload.max_records,
                    payload.rationale, request, actor, service, "execute")


@identity_verification_router.post("/runs/{run_id}/resume")
def identity_resume(run_id: str, payload: IdentityResumeRequest, request: Request,
                    actor: Actor = Depends(require_permission("review.identity.decide")),
                    _: Actor = Depends(csrf_protect),
                    service: IdentityVerificationService = Depends(
                        get_identity_verification_service)) -> dict:
    """Resume an incomplete run in its original mode/scope."""
    return _process(None, payload.batch_size, payload.max_records,
                    payload.rationale, request, actor, service, "execute",
                    run_id=run_id)


@identity_verification_router.get("/runs/{run_id}")
def identity_run_detail(
        run_id: str,
        outcome: str | None = None,
        classification: str | None = None,
        jurisdiction: str | None = None,
        search: str | None = None,
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        actor: Actor = Depends(require_permission("records.view")),
        service: IdentityVerificationService = Depends(get_identity_verification_service)) -> dict:
    _ = actor
    try:
        return service.run_outcomes(
            run_id, outcome=outcome, classification=classification,
            jurisdiction=jurisdiction, search=search, limit=limit, offset=offset)
    except IdentityVerificationValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except IdentityVerificationUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@identity_verification_router.get("/runs/{run_id}/report")
def identity_run_report(
        run_id: str,
        actor: Actor = Depends(require_permission("records.view")),
        service: IdentityVerificationService = Depends(get_identity_verification_service)) -> dict:
    _ = actor
    try:
        return service.run_report(run_id)
    except IdentityVerificationValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except IdentityVerificationUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
