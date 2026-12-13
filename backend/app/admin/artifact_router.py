"""Phase 4.9 evidence artifact API (`/api/admin/artifacts`).

Backend-mediated delivery only: the browser never receives storage
credentials, bucket names, or object keys, and there are no signed/public
URLs. Every call requires a Phase 4.7 session + named permission;
state-changing calls additionally require CSRF + Origin validation.
Content responses are integrity-checked before a single byte is served.

Phase 4.10 Stage C adds Super Admin-only synthetic-test lifecycle removal
(`/removal/inspect`, `/removal/confirm`, permission
`artifacts.lifecycle.remove`): evidence artifacts are never removable
through this API.
"""

from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.admin.router import (
    NOT_CONFIGURED,
    Actor,
    csrf_protect,
    require_permission,
)
from app.config import get_settings
from app.ingestion.artifacts import (
    ArtifactConflict,
    ArtifactIntegrityError,
    ArtifactMissing,
    ArtifactNotFound,
    ArtifactService,
    ArtifactStoreUnavailable,
    ArtifactValidationFailed,
    LocalFilesystemStore,
    SupabaseStorageStore,
    sanitize_filename,
)

artifacts_router = APIRouter(prefix="/api/admin/artifacts", tags=["admin-artifacts"])
item_artifacts_router = APIRouter(prefix="/api/admin/review", tags=["admin-artifacts"])


@lru_cache(maxsize=4)
def _store_for(kind: str, local_root: str, supabase_url: str,
               service_role_key: str, bucket: str):
    if kind == "supabase":
        return SupabaseStorageStore(supabase_url, service_role_key, bucket)
    root = Path(local_root) if local_root else (
        Path(__file__).resolve().parents[2] / "var" / "artifact_store")
    return LocalFilesystemStore(root)


@lru_cache(maxsize=4)
def _artifact_service_for(database_url: str, kind: str, local_root: str,
                          supabase_url: str, service_role_key: str,
                          bucket: str, max_bytes: int) -> ArtifactService:
    store = _store_for(kind, local_root, supabase_url, service_role_key, bucket)
    return ArtifactService(database_url, store, max_bytes=max_bytes)


def get_artifact_service() -> ArtifactService:
    settings = get_settings()
    if not settings.database_url:
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    kind = settings.artifact_store.strip().lower()
    if kind not in ("local", "supabase"):
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    if kind == "supabase" and not settings.supabase_configured:
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    return _artifact_service_for(
        settings.database_url, kind, settings.artifact_local_root,
        settings.supabase_url or "", settings.supabase_service_role_key or "",
        settings.artifact_supabase_bucket, settings.artifact_max_bytes,
    )


def _map_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ArtifactNotFound):
        return HTTPException(status_code=404, detail="Artifact not found.")
    if isinstance(exc, ArtifactMissing):
        return HTTPException(status_code=404, detail="Artifact document is missing from storage.")
    if isinstance(exc, ArtifactConflict):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, ArtifactIntegrityError):
        return HTTPException(status_code=409, detail="Artifact failed integrity verification.")
    if isinstance(exc, ArtifactValidationFailed):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, ArtifactStoreUnavailable):
        return HTTPException(status_code=503, detail="Artifact storage is unavailable.")
    return HTTPException(status_code=500, detail="Artifact operation failed.")


@artifacts_router.get("")
def list_artifacts(status: str | None = None, source_id: str | None = None,
                   search: str | None = None, jurisdiction: str | None = None,
                   mime_type: str | None = None, purpose: str | None = None,
                   lifecycle_status: str | None = None,
                   limit: int = 100, offset: int = 0,
                   actor: Actor = Depends(require_permission("records.view")),
                   service: ArtifactService = Depends(get_artifact_service)) -> dict:
    return service.list_artifacts(status=status, limit=limit, offset=offset,
                                  source_id=source_id, search=search,
                                  jurisdiction=jurisdiction, mime_type=mime_type,
                                  purpose=purpose, lifecycle_status=lifecycle_status)


@artifacts_router.get("/report")
def report(actor: Actor = Depends(require_permission("records.view")),
           service: ArtifactService = Depends(get_artifact_service)) -> dict:
    return service.report()


@artifacts_router.get("/overview")
def overview(actor: Actor = Depends(require_permission("records.view")),
             service: ArtifactService = Depends(get_artifact_service)) -> dict:
    """Phase 4.13: DB-metadata storage overview. Byte totals are sums of
    recorded file sizes, explicitly not provider usage; no object keys,
    credentials, or provider quota data are exposed."""
    return service.overview()


@artifacts_router.post("/upload")
async def upload(file: UploadFile = File(...),
                 # Bounded text fields: together with multipart framing
                 # these keep total non-file overhead far below the
                 # middleware's 64 KiB upload-overhead allowance
                 # (app.main.ARTIFACT_UPLOAD_OVERHEAD_BYTES). Validation
                 # here is additive only — the service still enforces
                 # actual file size, MIME sniffing, SHA-256, jurisdiction,
                 # and purpose independently.
                 expected_sha256: str | None = Form(default=None, max_length=64),
                 source_url: str = Form(default="", max_length=2048),
                 source_organisation: str = Form(default="", max_length=2048),
                 document_title: str = Form(default="", max_length=2048),
                 publication_date: str | None = Form(default=None, max_length=32),
                 retrieved_at: str | None = Form(default=None, max_length=64),
                 jurisdiction: str = Form(default="IN", max_length=16),
                 purpose: str = Form(default="evidence", max_length=32),
                 source_id: str | None = Form(default=None, max_length=64),
                 actor: Actor = Depends(require_permission("sources.manage")),
                 _csrf: None = Depends(csrf_protect),
                 service: ArtifactService = Depends(get_artifact_service)) -> dict:
    filename = file.filename or "document"
    if len(filename) > 1024:
        raise HTTPException(status_code=422, detail="filename is too long")
    content = await file.read(service.max_bytes + 1)
    try:
        return service.upload(
            content, file.filename or "document", str(actor.user_id),
            expected_sha256=expected_sha256, source_url=source_url,
            source_organisation=source_organisation, document_title=document_title,
            publication_date=publication_date or None,
            retrieved_at=retrieved_at or None, jurisdiction=jurisdiction,
            purpose=purpose, source_id=source_id,
        )
    except (ArtifactValidationFailed, ArtifactStoreUnavailable,
            ArtifactIntegrityError) as exc:
        raise _map_error(exc) from exc


@artifacts_router.get("/{artifact_id}")
def get_artifact(artifact_id: str,
                 actor: Actor = Depends(require_permission("evidence.view")),
                 service: ArtifactService = Depends(get_artifact_service)) -> dict:
    row = service.get(artifact_id)
    if row is None:
        raise _map_error(ArtifactNotFound(artifact_id))
    return row


@artifacts_router.get("/{artifact_id}/versions")
def artifact_versions(artifact_id: str,
                      actor: Actor = Depends(require_permission("evidence.view")),
                      service: ArtifactService = Depends(get_artifact_service)) -> dict:
    try:
        return service.versions(artifact_id)
    except ArtifactNotFound as exc:
        raise _map_error(exc) from exc


@artifacts_router.get("/{artifact_id}/events")
def artifact_events(artifact_id: str, limit: int = 100,
                    actor: Actor = Depends(require_permission("evidence.view")),
                    service: ArtifactService = Depends(get_artifact_service)) -> dict:
    try:
        return service.list_events(artifact_id, limit=limit)
    except ArtifactNotFound as exc:
        raise _map_error(exc) from exc


@artifacts_router.post("/{artifact_id}/replace")
async def replace_artifact(artifact_id: str,
                           file: UploadFile = File(...),
                           reason: str = Form(default="", max_length=1000),
                           expected_sha256: str | None = Form(default=None, max_length=64),
                           actor: Actor = Depends(require_permission("artifacts.replace")),
                           _csrf: None = Depends(csrf_protect),
                           service: ArtifactService = Depends(get_artifact_service)) -> dict:
    """Phase 4.13: upload a replacement version as a NEW immutable artifact.

    Super Admin-only (`artifacts.replace`) + CSRF + Origin. The
    predecessor is preserved untouched and links are never redirected.
    """
    filename = file.filename or "document"
    if len(filename) > 1024:
        raise HTTPException(status_code=422, detail="filename is too long")
    content = await file.read(service.max_bytes + 1)
    try:
        return service.replace(
            artifact_id, content, filename, str(actor.user_id),
            reason=reason, expected_sha256=expected_sha256,
        )
    except (ArtifactNotFound, ArtifactValidationFailed, ArtifactConflict,
            ArtifactIntegrityError, ArtifactStoreUnavailable) as exc:
        raise _map_error(exc) from exc


@artifacts_router.post("/{artifact_id}/verify")
def verify_artifact(artifact_id: str,
                    actor: Actor = Depends(require_permission("evidence.view")),
                    _csrf: None = Depends(csrf_protect),
                    service: ArtifactService = Depends(get_artifact_service)) -> dict:
    try:
        return service.verify(artifact_id, str(actor.user_id))
    except (ArtifactNotFound, ArtifactStoreUnavailable) as exc:
        raise _map_error(exc) from exc


class RemovalConfirmRequest(BaseModel):
    expected_sha256: str = Field(max_length=64)
    removal_operation_id: str = Field(max_length=64)
    reason: str = Field(max_length=1000)
    confirmation_phrase: str = Field(max_length=128)


@artifacts_router.post("/{artifact_id}/removal/inspect")
def inspect_artifact_removal(artifact_id: str,
                             actor: Actor = Depends(require_permission("artifacts.lifecycle.remove")),
                             _csrf: None = Depends(csrf_protect),
                             service: ArtifactService = Depends(get_artifact_service)) -> dict:
    try:
        return service.inspect_removal(artifact_id, str(actor.user_id))
    except (ArtifactNotFound, ArtifactValidationFailed, ArtifactConflict,
            ArtifactIntegrityError, ArtifactStoreUnavailable) as exc:
        raise _map_error(exc) from exc


@artifacts_router.post("/{artifact_id}/removal/confirm")
def confirm_artifact_removal(artifact_id: str, body: RemovalConfirmRequest,
                             actor: Actor = Depends(require_permission("artifacts.lifecycle.remove")),
                             _csrf: None = Depends(csrf_protect),
                             service: ArtifactService = Depends(get_artifact_service)) -> dict:
    try:
        return service.confirm_removal(
            artifact_id, str(actor.user_id),
            expected_sha256=body.expected_sha256,
            removal_operation_id=body.removal_operation_id,
            reason=body.reason,
            confirmation_phrase=body.confirmation_phrase,
        )
    except (ArtifactNotFound, ArtifactValidationFailed, ArtifactConflict,
            ArtifactIntegrityError, ArtifactStoreUnavailable) as exc:
        raise _map_error(exc) from exc


class LinkRequest(BaseModel):
    item_id: str = Field(max_length=128)
    locator: str = Field(default="", max_length=500)


class SourceAssignmentRequest(BaseModel):
    source_id: str = Field(max_length=64)
    reason: str = Field(default="", max_length=1000)


@artifacts_router.post("/{artifact_id}/source")
def assign_artifact_source(artifact_id: str, body: SourceAssignmentRequest,
                           actor: Actor = Depends(require_permission("sources.manage")),
                           _csrf: None = Depends(csrf_protect),
                           service: ArtifactService = Depends(get_artifact_service)) -> dict:
    """Phase 4.12 R1: explicit, auditable artifact-to-source assignment.
    Mandatory reason for any change; removed artifacts refuse (409);
    unknown sources are 422. Never inferred server-side."""
    try:
        return service.assign_source(artifact_id, body.source_id,
                                     str(actor.user_id), reason=body.reason)
    except (ArtifactNotFound, ArtifactConflict, ArtifactValidationFailed) as exc:
        raise _map_error(exc) from exc


@artifacts_router.post("/{artifact_id}/links")
def link_artifact(artifact_id: str, body: LinkRequest,
                  actor: Actor = Depends(require_permission("sources.manage")),
                  _csrf: None = Depends(csrf_protect),
                  service: ArtifactService = Depends(get_artifact_service)) -> dict:
    try:
        return service.link(artifact_id, body.item_id, body.locator, str(actor.user_id))
    except (ArtifactNotFound, ArtifactConflict) as exc:
        raise _map_error(exc) from exc


@artifacts_router.get("/{artifact_id}/content")
def artifact_content(artifact_id: str, disposition: str = "inline",
                     actor: Actor = Depends(require_permission("evidence.view")),
                     service: ArtifactService = Depends(get_artifact_service)) -> Response:
    if disposition not in ("inline", "attachment"):
        raise HTTPException(status_code=422, detail="disposition must be inline or attachment")
    try:
        row, data = service.retrieve(
            artifact_id, str(actor.user_id),
            event_type="downloaded" if disposition == "attachment" else "retrieved",
        )
    except (ArtifactNotFound, ArtifactMissing, ArtifactIntegrityError,
            ArtifactStoreUnavailable) as exc:
        raise _map_error(exc) from exc
    safe_name = sanitize_filename(row["original_filename"])
    headers = {
        "Content-Disposition": f'{disposition}; filename="{safe_name}"',
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
        "ETag": f'"{row["sha256"]}"',
    }
    return Response(content=data, media_type=row["mime_type"], headers=headers)


@item_artifacts_router.get("/items/{item_id}/artifacts")
def item_artifacts(item_id: str,
                   actor: Actor = Depends(require_permission("records.view")),
                   service: ArtifactService = Depends(get_artifact_service)) -> dict:
    return {"item_id": item_id, "artifacts": service.item_artifacts(item_id)}
