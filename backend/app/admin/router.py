"""Phase 4.7 admin authentication API (minimal, versioned under /api/admin).

Security posture:
- Actor identity comes ONLY from the validated server-side session cookie;
  request-body ids/roles are never trusted for identity (extra fields in
  login bodies are ignored by the schema).
- Every state-changing authenticated request requires the synchronizer
  CSRF token (header X-CSRF-Token) bound to the session row, plus Origin
  validation. SameSite is a backstop, never the sole defense.
- Every protected endpoint checks a named permission via dependency;
  denial is audited. Error responses are generic — no DB errors/stack
  traces leak. Login failures are indistinguishable (no enumeration).
- The session cookie is HttpOnly, Secure in production, SameSite from
  config (lax same-site; none for cross-site Cloudflare->Render, which
  requires Secure). Path is scoped to /api/admin.
- When DATABASE_URL is not configured the admin API fails closed (503
  generic) while the public chatbot is unaffected.
"""

import uuid
from functools import lru_cache
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.admin.security import hash_fingerprint
from app.admin.service import (
    GENERIC_LOGIN_FAILURE,
    GENERIC_TOKEN_FAILURE,
    Actor,
    AdminAuthService,
    Conflict,
    Forbidden,
    InvalidCredentials,
    InvalidToken,
    NotFound,
    ValidationFailed,
)
from app.config import get_settings

router = APIRouter(prefix="/api/admin", tags=["admin"])

NOT_CONFIGURED = "Admin authentication is not configured."
NOT_AUTHENTICATED = "Authentication required."
NOT_PERMITTED = "Request not permitted."


@lru_cache(maxsize=4)
def _service_for(database_url: str) -> AdminAuthService:
    settings = get_settings()
    return AdminAuthService(
        database_url,
        idle_minutes=settings.admin_session_idle_minutes,
        absolute_hours=settings.admin_session_absolute_hours,
        max_failures=settings.admin_login_max_failures,
        window_minutes=settings.admin_login_window_minutes,
        invitation_ttl_hours=settings.admin_invitation_ttl_hours,
        reset_ttl_hours=settings.admin_password_reset_ttl_hours,
    )


def get_admin_service() -> AdminAuthService:
    settings = get_settings()
    if not settings.database_url:
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    return _service_for(settings.database_url)


def _correlation_id(request: Request) -> str | None:
    existing = request.headers.get("x-correlation-id")
    if existing and len(existing) <= 64:
        return existing
    return str(uuid.uuid4())


def _ip_hash(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for", "")
    ip = forwarded.split(",")[0].strip() if forwarded else (request.client.host if request.client else "")
    return hash_fingerprint(ip or None)


def _ua_hash(request: Request) -> str | None:
    return hash_fingerprint(request.headers.get("user-agent"))


def verify_origin(request: Request) -> None:
    """Reject cross-origin state-changing requests from non-allowlisted origins."""
    allowed = set(get_settings().cors_origin_list)
    origin = request.headers.get("origin")
    candidate = origin
    if not candidate:
        referer = request.headers.get("referer") or ""
        if referer:
            parsed = urlparse(referer)
            if parsed.scheme and parsed.netloc:
                candidate = f"{parsed.scheme}://{parsed.netloc}"
    if candidate and candidate.rstrip("/") not in {o.rstrip("/") for o in allowed}:
        raise HTTPException(status_code=403, detail=NOT_PERMITTED)


async def get_current_actor(request: Request, service: AdminAuthService = Depends(get_admin_service)) -> Actor:
    settings = get_settings()
    actor = service.resolve_session(request.cookies.get(settings.admin_cookie_name))
    if actor is None:
        raise HTTPException(status_code=401, detail=NOT_AUTHENTICATED)
    return actor


def require_permission(permission: str):
    async def dependency(request: Request, actor: Actor = Depends(get_current_actor),
                         service: AdminAuthService = Depends(get_admin_service)) -> Actor:
        if not actor.has(permission):
            service.deny_access_audit(
                actor, "access_denied", target_type="permission", target_id=permission,
                correlation_id=_correlation_id(request),
            )
            raise HTTPException(status_code=403, detail=NOT_PERMITTED)
        return actor

    return dependency


def require_any_permission(*permissions: str):
    """Access when the actor holds at least one of the named permissions."""
    async def dependency(request: Request, actor: Actor = Depends(get_current_actor),
                         service: AdminAuthService = Depends(get_admin_service)) -> Actor:
        if not any(actor.has(p) for p in permissions):
            service.deny_access_audit(
                actor, "access_denied", target_type="permission",
                target_id="|".join(permissions), correlation_id=_correlation_id(request),
            )
            raise HTTPException(status_code=403, detail=NOT_PERMITTED)
        return actor

    return dependency


def csrf_protect(request: Request, actor: Actor = Depends(get_current_actor),
                 service: AdminAuthService = Depends(get_admin_service)) -> Actor:
    verify_origin(request)
    if request.method in {"POST", "PATCH", "PUT", "DELETE"}:
        if not service.verify_csrf(actor, request.headers.get("x-csrf-token")):
            service.deny_access_audit(
                actor, "csrf_failed", target_type="request", target_id=request.url.path,
                correlation_id=_correlation_id(request),
            )
            raise HTTPException(status_code=403, detail=NOT_PERMITTED)
    return actor


def _set_session_cookie(response: Response, raw_token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=settings.admin_cookie_name,
        value=raw_token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,  # type: ignore[arg-type]
        path="/api/admin",
        max_age=settings.admin_session_absolute_hours * 3600,
    )


def _clear_session_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(
        key=settings.admin_cookie_name,
        path="/api/admin",
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,  # type: ignore[arg-type]
    )


def _actor_payload(actor: Actor, csrf_token: str | None = None) -> dict:
    return {
        "user": {
            "id": actor.user_id,
            "email": actor.email,
            "display_name": actor.display_name,
        },
        "roles": sorted(actor.roles),
        "permissions": sorted(actor.permissions),
        "csrf_token": csrf_token,
    }


# --- schemas -----------------------------------------------------------------

class LoginRequest(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(max_length=128)


class InvitationCreateRequest(BaseModel):
    email: str = Field(max_length=254)
    roles: list[str] = Field(max_length=5)


class AcceptInvitationRequest(BaseModel):
    email: str = Field(max_length=254)
    token: str = Field(max_length=512)
    password: str = Field(max_length=128)
    display_name: str | None = Field(default=None, max_length=120)


class AcceptPasswordResetRequest(BaseModel):
    token: str = Field(max_length=512)
    new_password: str = Field(max_length=128)


class SetRolesRequest(BaseModel):
    roles: list[str] = Field(max_length=5)


class ReasonRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


class ProfileUpdateRequest(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)


# --- auth endpoints ------------------------------------------------------------

@router.post("/auth/login")
def login(payload: LoginRequest, request: Request, response: Response,
          service: AdminAuthService = Depends(get_admin_service)) -> dict:
    verify_origin(request)
    settings = get_settings()
    try:
        raw_session, raw_csrf, actor = service.authenticate(
            payload.email,
            payload.password,
            ip_hash=_ip_hash(request),
            ua_hash=_ua_hash(request),
            correlation_id=_correlation_id(request),
            presented_session_token=request.cookies.get(settings.admin_cookie_name),
        )
    except InvalidCredentials:
        raise HTTPException(status_code=401, detail=GENERIC_LOGIN_FAILURE)
    _set_session_cookie(response, raw_session)
    return _actor_payload(actor, csrf_token=raw_csrf)


@router.post("/auth/logout")
def logout(request: Request, response: Response,
           actor: Actor = Depends(csrf_protect),
           service: AdminAuthService = Depends(get_admin_service)) -> dict:
    service.logout(actor, ip_hash=_ip_hash(request), correlation_id=_correlation_id(request))
    _clear_session_cookie(response)
    return {"status": "logged_out"}


@router.get("/auth/me")
def me(actor: Actor = Depends(get_current_actor),
       service: AdminAuthService = Depends(get_admin_service)) -> dict:
    # Session restoration: the raw CSRF token is re-issued only to the
    # holder of the HttpOnly session cookie, over this authenticated call.
    # The stored hash is never exposed; a fresh token replaces it.
    fresh = service.rotate_csrf(actor)
    return _actor_payload(actor, csrf_token=fresh)


@router.post("/auth/change-password")
def change_password(payload: ChangePasswordRequest, request: Request,
                    actor: Actor = Depends(csrf_protect),
                    service: AdminAuthService = Depends(get_admin_service)) -> dict:
    try:
        service.change_password(
            actor, payload.current_password, payload.new_password,
            correlation_id=_correlation_id(request),
        )
    except ValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except InvalidCredentials:
        raise HTTPException(status_code=401, detail=GENERIC_LOGIN_FAILURE)
    return {"status": "password_changed"}


@router.post("/auth/invitations", status_code=201)
def create_invitation(payload: InvitationCreateRequest, request: Request,
                      actor: Actor = Depends(require_permission("admin.users.manage")),
                      _: Actor = Depends(csrf_protect),
                      service: AdminAuthService = Depends(get_admin_service)) -> dict:
    try:
        raw_token, expires = service.create_invitation(
            actor, payload.email, payload.roles, correlation_id=_correlation_id(request),
        )
    except ValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    # Raw token returned exactly once to the authorized Super Admin for
    # operator-controlled delivery. Only its hash is stored server-side.
    return {"invitation_token": raw_token, "expires_at": expires.isoformat(),
            "email": payload.email.lower()}


@router.post("/auth/accept-invitation")
def accept_invitation(payload: AcceptInvitationRequest, request: Request,
                      service: AdminAuthService = Depends(get_admin_service)) -> dict:
    verify_origin(request)
    try:
        actor = service.accept_invitation(
            payload.token, payload.password, payload.display_name,
            email=payload.email, correlation_id=_correlation_id(request),
        )
    except InvalidToken as exc:
        # Phase 4.14.1: safe, fixed failure-class messages from the service
        # (invalid token / email mismatch / expired / revoked / already
        # used). No token or password data is ever included.
        raise HTTPException(status_code=401, detail=str(exc) or GENERIC_TOKEN_FAILURE)
    except ValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return _actor_payload(actor)


@router.post("/users/{user_id}/password-reset", status_code=201)
def issue_password_reset(user_id: str, request: Request,
                         actor: Actor = Depends(require_permission("admin.users.manage")),
                         _: Actor = Depends(csrf_protect),
                         service: AdminAuthService = Depends(get_admin_service)) -> dict:
    try:
        raw_token, expires = service.create_password_reset(
            actor, user_id, correlation_id=_correlation_id(request),
        )
    except NotFound:
        raise HTTPException(status_code=404, detail="Administrator not found.")
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"reset_token": raw_token, "expires_at": expires.isoformat()}


@router.post("/auth/accept-password-reset")
def accept_password_reset(payload: AcceptPasswordResetRequest, request: Request,
                          service: AdminAuthService = Depends(get_admin_service)) -> dict:
    verify_origin(request)
    try:
        service.accept_password_reset(
            payload.token, payload.new_password, correlation_id=_correlation_id(request),
        )
    except InvalidToken:
        raise HTTPException(status_code=401, detail=GENERIC_TOKEN_FAILURE)
    except ValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"status": "password_reset_accepted"}


# --- administration endpoints --------------------------------------------------

@router.get("/users")
def list_users(search: str | None = None, role: str | None = None,
               status: str | None = None, limit: int = 100, offset: int = 0,
               actor: Actor = Depends(require_permission("admin.users.manage")),
               service: AdminAuthService = Depends(get_admin_service)) -> dict:
    try:
        return service.list_users_page(search=search, role=role, status=status,
                                       limit=limit, offset=offset)
    except ValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/users/{user_id}")
def get_user(user_id: str, audit_limit: int = 20, audit_offset: int = 0,
             actor: Actor = Depends(require_permission("admin.users.manage")),
             service: AdminAuthService = Depends(get_admin_service)) -> dict:
    try:
        return service.get_user(user_id, audit_limit=audit_limit,
                                audit_offset=audit_offset)
    except NotFound:
        raise HTTPException(status_code=404, detail="Administrator not found.")


@router.post("/users/{user_id}/reactivate")
def reactivate_user(user_id: str, payload: ReasonRequest, request: Request,
                    actor: Actor = Depends(require_permission("admin.users.manage")),
                    _: Actor = Depends(csrf_protect),
                    service: AdminAuthService = Depends(get_admin_service)) -> dict:
    try:
        service.reactivate_user(actor, user_id, reason=payload.reason,
                                correlation_id=_correlation_id(request))
    except Forbidden as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except NotFound:
        raise HTTPException(status_code=404, detail="Administrator not found.")
    return {"status": "reactivated", "user_id": user_id}


@router.post("/users/{user_id}/revoke-sessions")
def revoke_user_sessions(user_id: str, payload: ReasonRequest, request: Request,
                         actor: Actor = Depends(require_permission("admin.users.manage")),
                         _: Actor = Depends(csrf_protect),
                         service: AdminAuthService = Depends(get_admin_service)) -> dict:
    try:
        revoked = service.revoke_user_sessions_admin(
            actor, user_id, reason=payload.reason,
            correlation_id=_correlation_id(request))
    except NotFound:
        raise HTTPException(status_code=404, detail="Administrator not found.")
    return {"status": "sessions_revoked", "user_id": user_id, "revoked_count": revoked}


@router.patch("/users/{user_id}/profile")
def update_user_profile(user_id: str, payload: ProfileUpdateRequest, request: Request,
                        actor: Actor = Depends(get_current_actor),
                        _: Actor = Depends(csrf_protect),
                        service: AdminAuthService = Depends(get_admin_service)) -> dict:
    try:
        service.update_user_profile(actor, user_id, payload.display_name,
                                    correlation_id=_correlation_id(request))
    except Forbidden as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except NotFound:
        raise HTTPException(status_code=404, detail="Administrator not found.")
    except ValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"status": "profile_updated", "user_id": user_id}


@router.get("/invitations")
def list_invitations(status: str | None = None, limit: int = 100, offset: int = 0,
                     actor: Actor = Depends(require_permission("admin.users.manage")),
                     service: AdminAuthService = Depends(get_admin_service)) -> dict:
    try:
        return service.list_invitations(status=status, limit=limit, offset=offset)
    except ValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/invitations/{invitation_id}/revoke")
def revoke_invitation(invitation_id: str, request: Request,
                      actor: Actor = Depends(require_permission("admin.users.manage")),
                      _: Actor = Depends(csrf_protect),
                      service: AdminAuthService = Depends(get_admin_service)) -> dict:
    try:
        service.revoke_invitation(actor, invitation_id,
                                  correlation_id=_correlation_id(request))
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except NotFound:
        raise HTTPException(status_code=404, detail="Invitation not found.")
    return {"status": "invitation_revoked", "invitation_id": invitation_id}


@router.post("/invitations/{invitation_id}/resend")
def resend_invitation(invitation_id: str, request: Request,
                      actor: Actor = Depends(require_permission("admin.users.manage")),
                      _: Actor = Depends(csrf_protect),
                      service: AdminAuthService = Depends(get_admin_service)) -> dict:
    try:
        raw_token, expires, iid, email = service.resend_invitation(
            actor, invitation_id, correlation_id=_correlation_id(request))
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except NotFound:
        raise HTTPException(status_code=404, detail="Invitation not found.")
    except ValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    # Raw token returned exactly once for operator-controlled delivery.
    # No email is sent by this system; delivery is the operator's task.
    return {"invitation_token": raw_token, "expires_at": expires.isoformat(),
            "invitation_id": iid, "email": email}


@router.get("/roles")
def list_roles(actor: Actor = Depends(require_permission("admin.roles.view")),
               service: AdminAuthService = Depends(get_admin_service)) -> dict:
    return {"roles": service.list_roles()}


@router.patch("/users/{user_id}/roles")
def set_roles(user_id: str, payload: SetRolesRequest, request: Request,
              actor: Actor = Depends(require_permission("admin.users.manage")),
              _: Actor = Depends(csrf_protect),
              service: AdminAuthService = Depends(get_admin_service)) -> dict:
    try:
        service.set_user_roles(actor, user_id, payload.roles, correlation_id=_correlation_id(request))
    except Forbidden as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except NotFound:
        raise HTTPException(status_code=404, detail="Administrator not found.")
    except ValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"status": "roles_updated", "user_id": user_id, "roles": sorted(set(payload.roles))}


@router.post("/users/{user_id}/deactivate")
def deactivate(user_id: str, request: Request,
               actor: Actor = Depends(require_permission("admin.users.manage")),
               _: Actor = Depends(csrf_protect),
               service: AdminAuthService = Depends(get_admin_service)) -> dict:
    try:
        service.deactivate_user(actor, user_id, correlation_id=_correlation_id(request))
    except Forbidden as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except Conflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except NotFound:
        raise HTTPException(status_code=404, detail="Administrator not found.")
    return {"status": "deactivated", "user_id": user_id}


@router.get("/audit-logs")
def audit_logs(limit: int = 100, offset: int = 0, event_type: str | None = None,
               actor: Actor = Depends(require_permission("audit.view")),
               service: AdminAuthService = Depends(get_admin_service)) -> dict:
    return {"audit_logs": service.list_audit_logs(limit=limit, offset=offset, event_type=event_type)}
