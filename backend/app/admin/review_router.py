"""Phase 4.8 hosted identity-review API (`/api/admin/review`, `/api/admin/sources`).

Thin HTTP layer over `ReviewService`, which delegates all decision rules
to the Phase 4.6 engine (`app.ingestion.review_queue`). Guarantees:

- Every endpoint requires a Phase 4.7 session + named permission
  (deny-by-default; denials audited by the shared dependencies).
- Decisions: actor identity from the session only (any reviewer fields in
  the body are ignored by schema), mandatory reason, optimistic
  concurrency via `expected_version` (409 on mismatch), optional
  `Idempotency-Key` header/body field for safe retries.
- State-changing calls use the Phase 4.7 CSRF + Origin dependencies.
- QA and apply-preview are read-only computations over in-memory adapter
  records; they write nothing (not even audit rows) by design.
- Evidence responses contain only server-stored metadata. The backend
  never fetches URLs supplied by anyone (no SSRF surface); user-supplied
  query parameters cannot influence which source is returned.
- No filesystem paths, session hashes, or secrets are exposed.
"""

from functools import lru_cache

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from app.admin.review_service import (
    IdentityVerificationConflict,
    IdempotencyConflict,
    ReviewNotFound,
    ReviewService,
    ReviewSyncConflict,
    ReviewSyncValidationFailed,
    ReviewValidationFailed,
    VersionConflict,
)
from app.admin.regulatory_evidence import EVIDENCE_STATES
from app.admin.review_workspace_service import (
    REGULATORY_DECISIONS,
    REVIEW_STATES,
    MedicineReviewService,
    WorkspaceConflict,
    WorkspaceNotFound,
    WorkspaceValidationFailed,
)
from app.admin.source_service import (
    SourceConflict,
    SourceNotFound,
    SourceService,
    SourceValidationFailed,
)
from app.admin.router import (
    NOT_CONFIGURED,
    Actor,
    _correlation_id,
    csrf_protect,
    get_current_actor,
    require_any_permission,
    require_permission,
)
from app.config import get_settings

review_router = APIRouter(prefix="/api/admin/review", tags=["admin-review"])
sources_router = APIRouter(prefix="/api/admin", tags=["admin-sources"])


@lru_cache(maxsize=4)
def _review_service_for(database_url: str) -> ReviewService:
    return ReviewService(database_url)


def get_review_service() -> ReviewService:
    settings = get_settings()
    if not settings.database_url:
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    return _review_service_for(settings.database_url)


@lru_cache(maxsize=4)
def _workspace_service_for(database_url: str) -> MedicineReviewService:
    return MedicineReviewService(database_url)


def get_workspace_service() -> MedicineReviewService:
    settings = get_settings()
    if not settings.database_url:
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    return _workspace_service_for(settings.database_url)


@lru_cache(maxsize=4)
def _source_service_for(database_url: str) -> SourceService:
    return SourceService(database_url)


def get_source_service() -> SourceService:
    settings = get_settings()
    if not settings.database_url:
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    return _source_service_for(settings.database_url)


class DecisionRequest(BaseModel):
    decision: str = Field(max_length=64)
    reason: str = Field(max_length=2000)
    expected_version: int = Field(ge=0)
    idempotency_key: str | None = Field(default=None, max_length=128)


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Review item not found.")


@review_router.get("/summary")
def summary(actor: Actor = Depends(require_permission("records.view")),
            service: ReviewService = Depends(get_review_service)) -> dict:
    return service.summary()


@review_router.get("/items")
def list_items(item_type: str | None = None, status: str | None = None,
               decision: str | None = None, search: str | None = None,
               priority: int | None = None, limit: int = 50, offset: int = 0,
               sort: str = "priority",
               actor: Actor = Depends(require_permission("records.view")),
               service: ReviewService = Depends(get_review_service)) -> dict:
    if search is not None and len(search) > 200:
        raise HTTPException(status_code=422, detail="Search term too long.")
    if status not in (None, "pending", "decided"):
        raise HTTPException(status_code=422, detail="status must be pending or decided.")
    if sort not in ("priority", "item_id", "recent"):
        raise HTTPException(status_code=422, detail="sort must be priority, item_id or recent.")
    return service.list_items(item_type=item_type, status=status, decision=decision,
                              search=search, priority=priority, limit=limit, offset=offset,
                              sort=sort)


@review_router.get("/items/{item_id}")
def get_item(item_id: str, actor: Actor = Depends(require_permission("records.view")),
             service: ReviewService = Depends(get_review_service)) -> dict:
    try:
        return service.get_item(item_id)
    except ReviewNotFound:
        raise _not_found()


@review_router.get("/items/{item_id}/evidence")
def get_evidence(item_id: str, actor: Actor = Depends(require_permission("evidence.view")),
                 service: ReviewService = Depends(get_review_service)) -> dict:
    try:
        return service.evidence(item_id)
    except ReviewNotFound:
        raise _not_found()


@review_router.post("/items/{item_id}/decision", status_code=201)
def submit_decision(item_id: str, payload: DecisionRequest, request: Request,
                    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
                    actor: Actor = Depends(require_permission("review.identity.decide")),
                    _: Actor = Depends(csrf_protect),
                    service: ReviewService = Depends(get_review_service)) -> dict:
    key = idempotency_key_header or payload.idempotency_key
    try:
        result = service.decide(
            actor, item_id, payload.decision, payload.reason,
            payload.expected_version, key, correlation_id=_correlation_id(request),
        )
    except ReviewNotFound:
        raise _not_found()
    except ReviewValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except VersionConflict as exc:
        raise HTTPException(status_code=409, detail={
            "message": "This item changed since you loaded it; reload before deciding.",
            "current_version": exc.current_version,
        })
    except IdempotencyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return result


@review_router.get("/history")
def history(limit: int = 50, offset: int = 0, actor_id: str | None = None,
            actor: Actor = Depends(require_any_permission("audit.view", "review.identity.decide")),
            service: ReviewService = Depends(get_review_service)) -> dict:
    return service.history(limit=limit, offset=offset, actor_id=actor_id)


@review_router.get("/qa")
def qa(actor: Actor = Depends(require_permission("records.view")),
       service: ReviewService = Depends(get_review_service)) -> dict:
    return service.qa()


@review_router.post("/apply-preview")
def apply_preview(actor: Actor = Depends(require_permission("review.identity.decide")),
                  _: Actor = Depends(csrf_protect),
                  service: ReviewService = Depends(get_review_service)) -> dict:
    return service.apply_preview()


class IdentityVerificationRequest(BaseModel):
    # Deliberately no actor/reviewer/status fields: the verifying actor is
    # always the authenticated session, and only pending_review -> verified
    # transitions are lawful (enforced transactionally in the service).
    rationale: str = Field(min_length=3, max_length=2000)
    evidence_reference: str | None = Field(default=None, max_length=100)


@review_router.post("/medicines/{medicine_id}/identity-verification")
def verify_medicine_identity(medicine_id: str, payload: IdentityVerificationRequest,
                             request: Request,
                             actor: Actor = Depends(require_permission("review.identity.decide")),
                             _: Actor = Depends(csrf_protect),
                             service: ReviewService = Depends(get_review_service)) -> dict:
    """Phase 4.30: explicit medicine identity verification (identity only).

    Distinct from publication: verifying identity never publishes, never
    verifies claims/sources, and never upgrades regulatory status.
    """
    try:
        return service.verify_medicine_identity(
            actor, medicine_id, payload.rationale,
            payload.evidence_reference, correlation_id=_correlation_id(request),
        )
    except ReviewNotFound:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    except IdentityVerificationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ReviewValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))


class CompleteFieldsRequest(BaseModel):
    # Deliberately no field/value inputs: completion values are derived
    # server-side from the record's own pinned source row, and only for
    # fields that are currently missing.
    rationale: str = Field(min_length=3, max_length=2000)


@review_router.post("/medicines/{medicine_id}/complete-fields")
def complete_medicine_fields(medicine_id: str, payload: CompleteFieldsRequest,
                             request: Request,
                             actor: Actor = Depends(require_permission("review.identity.decide")),
                             _: Actor = Depends(csrf_protect),
                             service: ReviewService = Depends(get_review_service)) -> dict:
    """Phase 4.35: deterministic completion of missing identity fields.

    Extraction repair only: fills empty strength/dosage-form from the
    record's own source row with dual audit. Never verifies identity,
    never publishes, and never overwrites a present field.
    """
    try:
        return service.complete_missing_fields(
            actor, medicine_id, payload.rationale,
            correlation_id=_correlation_id(request),
        )
    except ReviewNotFound:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    except ReviewValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))


IDENTITY_JURISDICTIONS = {"IN", "US", "GB", "EU", "GLOBAL"}


@review_router.get("/identity-candidates")
def identity_candidates(jurisdiction: str = "IN", readiness: str | None = None,
                        classification: str | None = None, search: str | None = None,
                        limit: int = 25, offset: int = 0,
                        actor: Actor = Depends(require_permission("records.view")),
                        service: ReviewService = Depends(get_review_service)) -> dict:
    """Phase 4.32: deterministic exact-match candidate queue (read-only)."""
    if jurisdiction not in IDENTITY_JURISDICTIONS:
        raise HTTPException(status_code=422, detail="unsupported jurisdiction")
    if readiness not in (None, "ready", "blocked"):
        raise HTTPException(status_code=422, detail="readiness must be 'ready' or 'blocked'")
    if not 1 <= limit <= 100 or offset < 0:
        raise HTTPException(status_code=422, detail="limit must be 1..100 and offset >= 0")
    return service.identity_candidates(
        jurisdiction=jurisdiction, readiness=readiness,
        classification=classification, search=search, limit=limit, offset=offset)


@review_router.get("/identity-candidates/{medicine_id}")
def identity_candidate_detail(medicine_id: str,
                              actor: Actor = Depends(require_permission("records.view")),
                              service: ReviewService = Depends(get_review_service)) -> dict:
    """Phase 4.32: side-by-side record vs source-row comparison (read-only)."""
    try:
        return service.identity_candidate_detail(medicine_id)
    except ReviewNotFound:
        raise HTTPException(status_code=404, detail="Medicine not found.")


class IdentityBatchVerificationRequest(BaseModel):
    # Deliberately no actor/reviewer/status/classification fields: the actor
    # is always the session, and readiness is re-classified server-side.
    medicine_ids: list[str] = Field(min_length=1, max_length=100)
    rationale: str = Field(min_length=3, max_length=2000)


@review_router.post("/identity-verifications/batch")
def verify_identity_batch(payload: IdentityBatchVerificationRequest, request: Request,
                          actor: Actor = Depends(require_permission("review.identity.decide")),
                          _: Actor = Depends(csrf_protect),
                          service: ReviewService = Depends(get_review_service)) -> dict:
    """Phase 4.32: batch identity verification of reviewer-selected,
    server-classified exact-match candidates. Identity only — never
    publication, claim/source verification, or regulatory upgrade."""
    try:
        return service.verify_identity_batch(
            actor, payload.medicine_ids, payload.rationale,
            correlation_id=_correlation_id(request))
    except ReviewValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))


# -- Phase 4.49 medicine review workspace -------------------------------------
# Medicine-centric queue/detail/decisions over the existing domain tables.
# Reads: records.view. Writes: review.identity.decide (identity rejection,
# review state, assignment), review.regulatory.verify (regulatory records).
# Actor identity is always session-derived; schemas carry no actor fields.
# Publication remains exclusively in publication_router.

_WORKSPACE_MISSING = (
    "strength", "dosage_form", "manufacturer", "route", "brands",
    "ingredients", "verified_source", "sources",
)
_WORKSPACE_CLINICAL = ("no_claims", "has_verified_claim", "has_undecided_claim")
_WORKSPACE_SORTS = ("priority", "updated", "generic", "created")
_MEDICINE_STATUSES = ("pending_review", "verified", "rejected")
_REGULATORY_STATUSES = ("approved", "unknown", "withdrawn", "restricted")


@review_router.get("/overview")
def review_overview(actor: Actor = Depends(require_permission("records.view")),
                    service: MedicineReviewService = Depends(get_workspace_service)) -> dict:
    """Phase 4.49 dashboard aggregates from live tables (no hardcoding)."""
    return service.overview(actor_permissions=actor.permissions, actor_roles=actor.roles)


@review_router.get("/medicines")
def list_review_medicines(
        jurisdiction: str | None = None, source_id: str | None = None,
        manufacturer: str | None = None, search: str | None = None,
        dosage_form: str | None = None, strength: str | None = None,
        verification_status: str | None = None,
        regulatory_status: str | None = None, published: str | None = None,
        review_state: str | None = None, assignee_id: str | None = None,
        missing: str | None = None, clinical: str | None = None,
        has_verified_source: str | None = None, regulatory_evidence: str | None = None,
        sort: str = "priority",
        limit: int = 50, offset: int = 0,
        actor: Actor = Depends(require_permission("records.view")),
        service: MedicineReviewService = Depends(get_workspace_service)) -> dict:
    """Paginated server-side review queue with completeness filters."""
    if verification_status is not None and verification_status not in _MEDICINE_STATUSES:
        raise HTTPException(status_code=422, detail="unsupported verification_status")
    if regulatory_status is not None and regulatory_status not in _REGULATORY_STATUSES:
        raise HTTPException(status_code=422, detail="unsupported regulatory_status")
    if review_state is not None and review_state not in REVIEW_STATES:
        raise HTTPException(status_code=422, detail="unsupported review_state")
    if missing is not None and missing not in _WORKSPACE_MISSING:
        raise HTTPException(status_code=422, detail="unsupported missing filter")
    if clinical is not None and clinical not in _WORKSPACE_CLINICAL:
        raise HTTPException(status_code=422, detail="unsupported clinical filter")
    if regulatory_evidence is not None and regulatory_evidence not in EVIDENCE_STATES:
        raise HTTPException(status_code=422, detail="unsupported regulatory_evidence filter")
    if sort not in _WORKSPACE_SORTS:
        raise HTTPException(status_code=422, detail="unsupported sort")
    for label, value in (("search", search), ("manufacturer", manufacturer),
                         ("dosage_form", dosage_form), ("strength", strength), ("source_id", source_id)):
        if value is not None and len(value) > 200:
            raise HTTPException(status_code=422, detail=f"{label} is too long.")
    if not 1 <= limit <= 200 or offset < 0:
        raise HTTPException(status_code=422, detail="limit must be 1..200 and offset >= 0")
    published_flag: bool | None = None
    if published is not None:
        lowered = published.strip().lower()
        if lowered in ("true", "1"):
            published_flag = True
        elif lowered in ("false", "0"):
            published_flag = False
        else:
            raise HTTPException(status_code=422, detail="published must be true or false.")
    verified_source_flag: bool | None = None
    if has_verified_source is not None:
        lowered = has_verified_source.strip().lower()
        if lowered in ("true", "1"):
            verified_source_flag = True
        elif lowered in ("false", "0"):
            verified_source_flag = False
        else:
            raise HTTPException(status_code=422, detail="has_verified_source must be true or false.")
    effective_assignee = actor.user_id if assignee_id == "me" else assignee_id
    return service.list_review_medicines(
        jurisdiction=jurisdiction, source_id=source_id, manufacturer=manufacturer,
        search=search, dosage_form=dosage_form, strength=strength,
        verification_status=verification_status,
        regulatory_status=regulatory_status, published=published_flag,
        review_state=review_state, assignee_id=effective_assignee,
        missing=missing, clinical=clinical,
        has_verified_source=verified_source_flag,
        regulatory_evidence=regulatory_evidence, sort=sort,
        limit=limit, offset=offset)


@review_router.get("/medicines/{medicine_id}")
def get_review_medicine(medicine_id: str,
                        actor: Actor = Depends(require_permission("records.view")),
                        service: MedicineReviewService = Depends(get_workspace_service)) -> dict:
    """Full review detail: identity, brands, ingredients, source evidence,
    claims, regulatory history, review state, eligibility gates, audit."""
    try:
        return service.get_review_detail(
            medicine_id, actor_permissions=actor.permissions, actor_roles=actor.roles)
    except WorkspaceNotFound:
        raise HTTPException(status_code=404, detail="Medicine not found.")


class IdentityRejectionRequest(BaseModel):
    rationale: str = Field(min_length=3, max_length=2000)


@review_router.post("/medicines/{medicine_id}/identity-rejection")
def reject_medicine_identity(medicine_id: str, payload: IdentityRejectionRequest,
                             request: Request,
                             actor: Actor = Depends(require_permission("review.identity.decide")),
                             _: Actor = Depends(csrf_protect),
                             service: MedicineReviewService = Depends(get_workspace_service)) -> dict:
    """Phase 4.49: explicit identity rejection (pending_review -> rejected)."""
    try:
        return service.reject_medicine_identity(
            actor, medicine_id, rationale=payload.rationale,
            correlation_id=_correlation_id(request))
    except WorkspaceNotFound:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    except WorkspaceConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except WorkspaceValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))


class ReviewStateRequest(BaseModel):
    state: str = Field(max_length=32)
    rationale: str | None = Field(default=None, max_length=2000)
    assignee_id: str | None = Field(default=None, max_length=64)


@review_router.post("/medicines/{medicine_id}/review-state")
def set_medicine_review_state(medicine_id: str, payload: ReviewStateRequest,
                              request: Request,
                              actor: Actor = Depends(require_permission("review.identity.decide")),
                              _: Actor = Depends(csrf_protect),
                              service: MedicineReviewService = Depends(get_workspace_service)) -> dict:
    """Phase 4.49: assignment / progress state (independent of verification)."""
    if payload.state not in REVIEW_STATES:
        raise HTTPException(status_code=422, detail="unsupported review state")
    try:
        return service.set_review_state(
            actor, medicine_id, state=payload.state, rationale=payload.rationale,
            assignee_id=payload.assignee_id,
            assignee_provided=payload.assignee_id is not None,
            correlation_id=_correlation_id(request))
    except WorkspaceNotFound:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    except WorkspaceValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))


class BulkAssignRequest(BaseModel):
    medicine_ids: list[str] = Field(min_length=1, max_length=100)
    assignee_id: str | None = Field(default=None, max_length=64)
    rationale: str | None = Field(default=None, max_length=2000)


@review_router.post("/review-assignments/bulk")
def bulk_assign_review(payload: BulkAssignRequest, request: Request,
                       actor: Actor = Depends(require_permission("review.identity.decide")),
                       _: Actor = Depends(csrf_protect),
                       service: MedicineReviewService = Depends(get_workspace_service)) -> dict:
    """Phase 4.49: per-record audited assignment with partial success.
    assignee_id null unassigns; 'me' assigns to the session actor."""
    effective = actor.user_id if payload.assignee_id == "me" else payload.assignee_id
    try:
        return service.bulk_assign(
            actor, payload.medicine_ids, assignee_id=effective,
            rationale=payload.rationale, correlation_id=_correlation_id(request))
    except WorkspaceValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))


class RegulatoryVerificationRequest(BaseModel):
    # Deliberately no jurisdiction/reviewer fields: jurisdiction is derived
    # from the medicine record and the reviewer from the session.
    decision: str = Field(max_length=32)
    rationale: str = Field(min_length=3, max_length=2000)
    authority: str | None = Field(default=None, max_length=200)
    reference_identifier: str | None = Field(default=None, max_length=200)
    effective_on: str | None = Field(default=None, max_length=32)
    expires_on: str | None = Field(default=None, max_length=32)
    evidence_reference: str | None = Field(default=None, max_length=500)


@review_router.post("/medicines/{medicine_id}/regulatory-verification")
def record_regulatory_verification(medicine_id: str, payload: RegulatoryVerificationRequest,
                                   request: Request,
                                   actor: Actor = Depends(require_permission("review.regulatory.verify")),
                                   _: Actor = Depends(csrf_protect),
                                   service: MedicineReviewService = Depends(get_workspace_service)) -> dict:
    """Phase 4.49: append-only jurisdiction-specific regulatory decision."""
    if payload.decision not in REGULATORY_DECISIONS:
        raise HTTPException(status_code=422, detail="unsupported regulatory decision")
    try:
        return service.record_regulatory_verification(
            actor, medicine_id, decision=payload.decision,
            authority=payload.authority,
            reference_identifier=payload.reference_identifier,
            effective_on=payload.effective_on, expires_on=payload.expires_on,
            evidence_reference=payload.evidence_reference,
            rationale=payload.rationale, correlation_id=_correlation_id(request))
    except WorkspaceNotFound:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    except WorkspaceConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except WorkspaceValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))


class SyncRequest(BaseModel):
    dry_run: bool = False
    expected_count: int | None = Field(default=None, ge=0)


@review_router.post("/sync")
def sync_review_queue(payload: SyncRequest,
                      actor: Actor = Depends(require_permission("review.queue.sync")),
                      _: Actor = Depends(csrf_protect),
                      service: ReviewService = Depends(get_review_service)) -> dict:
    """Phase 4.12 R5: the ONLY sync path. Explicit, permissioned
    (`review.queue.sync`), CSRF+Origin protected, insert-if-missing,
    decisions never overwritten. `dry_run` writes nothing."""
    if payload.dry_run:
        return {"dry_run": True, **service.preview_sync()}
    try:
        result = service.sync_items_explicit(expected_count=payload.expected_count)
    except ReviewSyncValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except ReviewSyncConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"dry_run": False, **result}


@sources_router.get("/sources")
def sources(actor: Actor = Depends(require_permission("records.view")),
            service: SourceService = Depends(get_source_service)) -> dict:
    """Enriched registry view (Phase 4.12): classifications plus, per
    source, the latest human licence decision per scope (pending when
    none recorded) and active artifact counts. Read-only."""
    return service.list_sources_enriched(actor_id=str(actor.user_id))


@sources_router.get("/sources/observations")
def source_observations(
        source_id: str | None = None, jurisdiction: str | None = None,
        search: str | None = None, manufacturer: str | None = None,
        licence_status: str | None = None, verification_status: str | None = None,
        extraction_run_id: str | None = None, evidence: str | None = None,
        sort: str = "created_desc", limit: int = 50, offset: int = 0,
        actor: Actor = Depends(require_permission("records.view")),
        service: MedicineReviewService = Depends(get_workspace_service)) -> dict:
    """Phase 4.51 source-data explorer: paginated `medicine_sources`
    observation rows (not the registered-source registry). Read-only."""
    # Stored stamp vocabulary (medicine_sources_licence_status_check):
    # permitted / restricted / unknown.
    if licence_status is not None and licence_status not in (
            "permitted", "restricted", "unknown"):
        raise HTTPException(status_code=422, detail="unsupported licence_status")
    if verification_status is not None and verification_status not in _MEDICINE_STATUSES:
        raise HTTPException(status_code=422, detail="unsupported verification_status")
    if evidence is not None and evidence not in (
            "with_artifact", "without_artifact", "with_extraction_meta"):
        raise HTTPException(status_code=422, detail="unsupported evidence filter")
    if sort not in ("created_desc", "created_asc", "medicine_asc"):
        raise HTTPException(status_code=422, detail="unsupported sort")
    for label, value in (("search", search), ("manufacturer", manufacturer),
                         ("source_id", source_id),
                         ("extraction_run_id", extraction_run_id)):
        if value is not None and len(value) > 200:
            raise HTTPException(status_code=422, detail=f"{label} is too long.")
    if not 1 <= limit <= 200 or offset < 0:
        raise HTTPException(status_code=422, detail="limit must be 1..200 and offset >= 0")
    return service.list_source_observations(
        source_id=source_id, jurisdiction=jurisdiction, search=search,
        manufacturer=manufacturer, licence_status=licence_status,
        verification_status=verification_status,
        extraction_run_id=extraction_run_id, evidence=evidence,
        sort=sort, limit=limit, offset=offset)


class LicenceDecisionRequest(BaseModel):
    scope: str = Field(max_length=32)
    decision: str = Field(max_length=32)
    evidence_reference: str = Field(max_length=1000)
    reason: str = Field(max_length=2000)
    # Phase 4.16: required iff decision == permitted_with_restrictions.
    restrictions: str | None = Field(default=None, max_length=1000)


def _source_not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Source not found.")


@sources_router.get("/sources/{source_id}/licence-decisions")
def licence_history(source_id: str,
                    actor: Actor = Depends(require_permission("records.view")),
                    service: SourceService = Depends(get_source_service)) -> dict:
    try:
        return service.licence_history(source_id)
    except SourceNotFound:
        raise _source_not_found()


@sources_router.post("/sources/{source_id}/licence-decisions", status_code=201)
def record_licence_decision(source_id: str, payload: LicenceDecisionRequest,
                            request: Request,
                            actor: Actor = Depends(require_permission("sources.licence.review")),
                            _: Actor = Depends(csrf_protect),
                            service: SourceService = Depends(get_source_service)) -> dict:
    """Append-only human licence decision. Reviewer identity comes from
    the session only. The uploader/registrar of the source cannot
    decide (self-approval fails closed, 409)."""
    try:
        return service.record_licence_decision(
            actor, source_id, payload.scope, payload.decision,
            payload.evidence_reference, payload.reason,
            correlation_id=_correlation_id(request),
            restrictions=payload.restrictions,
        )
    except SourceNotFound:
        raise _source_not_found()
    except SourceValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except SourceConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@sources_router.get("/sources/{source_id}/staging-readiness")
def staging_readiness(source_id: str, artifact_id: str | None = None,
                      operator_action: str = "",
                      provenance_complete: bool = False,
                      actor: Actor = Depends(require_permission("records.view")),
                      service: SourceService = Depends(get_source_service)) -> dict:
    """Phase 4.12 R7 gate report (read-only): every unmet condition is a
    named blocker. Passing readiness stages nothing by itself."""
    try:
        return service.staging_readiness(
            source_id, artifact_id=artifact_id,
            operator_action=operator_action,
            provenance_complete=provenance_complete)
    except SourceNotFound:
        raise _source_not_found()
