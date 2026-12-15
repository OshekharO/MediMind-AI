"""MediMind AI FastAPI application.

Endpoints:
  GET  /health     liveness plus (credential-free) database status
  GET  /ready      readiness: 503 until the database is reachable
  GET  /api/info   public product information
  POST /api/chat   Phase 1 placeholder chat with safety checks

No endpoint returns environment values, keys, or connection strings.
"""

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import uuid as _uuid

from app import db
from app.admin.artifact_router import artifacts_router, item_artifacts_router
from app.admin.automation_router import automation_router
from app.admin.identity_verification_router import identity_verification_router
from app.admin.clinical_router import clinical_router
from app.admin.publication_router import publication_router
from app.admin.review_router import review_router, sources_router
from app.admin.router import router as admin_router
from app.public_router import public_router
from app.ai.gemini_provider import provider_from_settings
from app.ai.safety_engine import DISCLAIMER
from app.config import get_settings
from app.schemas import ChatRequest, ChatResponse, HealthResponse, InfoResponse
from app.services.chat_service import get_chat_service

VERSION = "0.1.0"

settings = get_settings()
# Fail fast on production misconfiguration (missing Supabase pair or
# localhost CORS). Development keeps degraded-without-database mode.
settings.require_production_config()


# Phase 4.10 Stage D remediation: the only route exempt from the 64 KiB
# ceiling is the authenticated evidence-artifact upload. Match is EXACT
# (method + path equality against the routing path) — prefixes, trailing
# slashes, extra segments, query tricks, and other methods never qualify.
ARTIFACT_UPLOAD_PATH = "/api/admin/artifacts/upload"
ARTIFACT_UPLOAD_METHOD = "POST"
# Phase 4.13: the replacement upload route gets the same narrow exemption.
# Match is exact-shaped: POST /api/admin/artifacts/{uuid}/replace where the
# middle segment is a single parseable UUID -- prefixes, trailing slashes,
# extra segments, non-UUID segments, and other methods never qualify.
ARTIFACT_REPLACE_PREFIX = "/api/admin/artifacts/"
ARTIFACT_REPLACE_SUFFIX = "/replace"
ARTIFACT_REPLACE_METHOD = "POST"
DEFAULT_BODY_MAX_BYTES = 65_536
# Multipart overhead allowance for the upload route: boundary lines,
# per-part headers (incl. the bounded filename), CRLFs, and the bounded
# text fields (see artifact_router Form(max_length=...) bounds). 64 KiB
# is >8x the worst case those bounds produce. The allowance caps TOTAL
# overhead (body minus file bytes) only in combination with the file
# near max: `upload_limit = artifact_max_bytes + overhead`.
ARTIFACT_UPLOAD_OVERHEAD_BYTES = 65_536


def is_artifact_replace_path(method, path) -> bool:
    """Exact-shaped matcher for POST /api/admin/artifacts/{uuid}/replace."""
    if method != ARTIFACT_REPLACE_METHOD or not isinstance(path, str):
        return False
    if not path.startswith(ARTIFACT_REPLACE_PREFIX) or not path.endswith(ARTIFACT_REPLACE_SUFFIX):
        return False
    middle = path[len(ARTIFACT_REPLACE_PREFIX):-len(ARTIFACT_REPLACE_SUFFIX)]
    if not middle or "/" in middle:
        return False
    try:
        _uuid.UUID(middle)
    except (ValueError, AttributeError, TypeError):
        return False
    return True


class MaxRequestBodyMiddleware:
    """Reject oversized request bodies before routing (413).

    Chat payloads are small (the message field is capped at 4000
    characters), so a 64 KiB ceiling is generous for every route except
    the evidence-artifact upload, whose ceiling is
    ``artifact_max_bytes + ARTIFACT_UPLOAD_OVERHEAD_BYTES``.

    Enforcement counts the ACTUAL streamed bytes; Content-Length is only
    a fast-path hint and is never trusted alone:
    - a valid Content-Length above the applicable ceiling fails fast;
    - missing, invalid, negative, or lying Content-Length values fall
      through to actual counting (chunked/streaming bodies included);
    - the body is buffered only up to the ceiling — the moment the
      running total exceeds it the request is rejected with 413 WITHOUT
      calling downstream (no partial consumption, no truncation, no
      unbounded buffering). Accepted bodies are replayed to downstream
      as a single http.request message.
    """

    def __init__(self, app, max_bytes: int = DEFAULT_BODY_MAX_BYTES,
                 upload_max_bytes: int | None = None,
                 upload_overhead_bytes: int = ARTIFACT_UPLOAD_OVERHEAD_BYTES) -> None:
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        if upload_overhead_bytes < 0:
            raise ValueError("upload_overhead_bytes must not be negative")
        if upload_max_bytes is None:
            upload_max_bytes = get_settings().artifact_max_bytes
        if upload_max_bytes < 0:
            raise ValueError("upload_max_bytes must not be negative")
        self.app = app
        self.max_bytes = max_bytes
        self.upload_max_bytes = upload_max_bytes
        self.upload_overhead_bytes = upload_overhead_bytes
        self.upload_limit = upload_max_bytes + upload_overhead_bytes

    def _limit_for(self, scope) -> int:
        if (scope.get("method") == ARTIFACT_UPLOAD_METHOD
                and scope.get("path") == ARTIFACT_UPLOAD_PATH):
            return self.upload_limit
        if is_artifact_replace_path(scope.get("method"), scope.get("path")):
            return self.upload_limit
        return self.max_bytes

    @staticmethod
    async def _reject(scope, receive, send) -> None:
        response = JSONResponse({"detail": "Request body too large"}, status_code=413)
        await response(scope, receive, send)

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        limit = self._limit_for(scope)
        # Fast path: any parseable Content-Length already over the
        # ceiling rejects immediately. Unparseable/negative/missing
        # values are ignored here and decided by actual counting below.
        for name, value in scope.get("headers", []):
            if name.lower() == b"content-length":
                try:
                    size = int(value)
                except (TypeError, ValueError):
                    continue
                if size > limit:
                    await self._reject(scope, receive, send)
                    return
        # Count actual streamed bytes with capped buffering.
        chunks: list[bytes] = []
        total = 0
        disconnected = False
        while True:
            message = await receive()
            if message.get("type") == "http.disconnect":
                disconnected = True
                break
            if message.get("type") != "http.request":
                # Unexpected pre-body message: fail closed by ending the
                # body here; downstream sees the buffered bytes then a
                # disconnect, never an unbounded stream.
                disconnected = True
                break
            piece = message.get("body") or b""
            total += len(piece)
            if total > limit:
                await self._reject(scope, receive, send)
                return
            if piece:
                chunks.append(piece)
            if not message.get("more_body"):
                break
        body = b"".join(chunks)
        delivered = False

        async def replay_receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        await self.app(scope, replay_receive, send)


app = FastAPI(
    title="MediMind AI",
    description=(
        "India-focused educational health information assistant. "
        "Safety-first: no diagnosis, prescribing, or dosage advice."
    ),
    version=VERSION,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    # Credentialed CORS is required for the Phase 4.7 admin session cookie
    # (Cloudflare Pages -> Render are different origins). Production config
    # rejects wildcard/localhost origins, so credentials are only ever
    # granted to exact allow-listed origins. The public chat API does not
    # need credentials and ignores them.
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["Content-Type", "X-CSRF-Token", "X-Correlation-Id"],
)

app.add_middleware(
    MaxRequestBodyMiddleware,
    max_bytes=DEFAULT_BODY_MAX_BYTES,
    upload_max_bytes=settings.artifact_max_bytes,
    upload_overhead_bytes=ARTIFACT_UPLOAD_OVERHEAD_BYTES,
)

# Phase 4.7 admin auth API (fails closed with 503 until DATABASE_URL set).
app.include_router(admin_router)
# Phase 4.8 hosted identity-review API (same fail-closed posture).
app.include_router(review_router)
app.include_router(sources_router)
# Phase 4.23 hosted clinical evidence review API (same posture).
app.include_router(clinical_router)
# Phase 4.28 hosted publication governance API (same posture).
app.include_router(publication_router)
app.include_router(automation_router)
app.include_router(identity_verification_router)
# Phase 4.9 evidence artifact API (same fail-closed posture).
app.include_router(artifacts_router)
app.include_router(item_artifacts_router)
# Phase 4.36 public verified-identity directory (read-only, no auth).
app.include_router(public_router)


@app.exception_handler(Exception)
async def admin_db_failure_handler(request: Request, exc: Exception) -> JSONResponse:
    """Admin DB failures (e.g. Phase 4.7 migration not yet applied) fail
    closed with a generic 503 — never a 500 with internal detail. Public
    routes keep default behaviour (re-raised)."""
    if request.url.path.startswith("/api/admin"):
        return JSONResponse(
            {"detail": "Admin authentication is not configured."}, status_code=503
        )
    raise exc


@app.get("/", include_in_schema=False)
def root() -> dict:
    return {"name": "MediMind AI", "status": "ok", "version": VERSION, "docs": "/docs"}


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    # Read through get_settings() per request (still cached) so the flag
    # always reflects the process environment.
    return HealthResponse(
        status="ok",
        version=VERSION,
        database=db.check_database_connection(),
        auth_configured=get_settings().supabase_configured,
        # Safe LLM configuration status (names/booleans only, no key).
        llm=provider_from_settings(get_settings()).status(),
    )


@app.get("/ready", include_in_schema=False)
def ready() -> JSONResponse:
    # Readiness for deploy smoke probes: unlike /health liveness, this
    # fails (503) until a database is both configured and reachable.
    database = db.check_database_connection()
    if database.get("configured") and database.get("status") == "ok":
        return JSONResponse({"status": "ready", "database": database})
    return JSONResponse(
        {"status": "not_ready", "database": database},
        status_code=503,
    )


@app.get("/api/info", response_model=InfoResponse)
def info() -> InfoResponse:
    return InfoResponse(
        name="MediMind AI",
        version=VERSION,
        description=(
            "Educational medicine information assistant for India, built on "
            "verified sources. Answers medicine questions only from "
            "published, verified records and provides general educational "
            "information otherwise, with safety checks on every reply."
        ),
        disclaimer=DISCLAIMER,
        endpoints={
            "health": "GET /health",
            "ready": "GET /ready",
            "info": "GET /api/info",
            "chat": "POST /api/chat",
        },
    )


@app.post("/api/chat", response_model=ChatResponse)
def chat(payload: ChatRequest) -> ChatResponse:
    return get_chat_service().handle(payload)
