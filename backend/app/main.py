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

from app import db
from app.admin.artifact_router import artifacts_router, item_artifacts_router
from app.admin.review_router import review_router, sources_router
from app.admin.router import router as admin_router
from app.ai.safety_engine import DISCLAIMER
from app.config import get_settings
from app.schemas import ChatRequest, ChatResponse, HealthResponse, InfoResponse
from app.services.chat_service import get_chat_service

VERSION = "0.1.0"

settings = get_settings()
# Fail fast on production misconfiguration (missing Supabase pair or
# localhost CORS). Development keeps degraded-without-database mode.
settings.require_production_config()


class MaxRequestBodyMiddleware:
    """Reject oversized request bodies before routing (413).

    Chat payloads are small (the message field is capped at 4000
    characters), so a 64 KiB ceiling is generous. Only an explicit
    Content-Length is checked; chunked bodies without the header are
    left to the server/proxy, which must enforce its own limit in
    production (see the deployment runbook).
    """

    def __init__(self, app, max_bytes: int = 65_536) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") == "http":
            for name, value in scope.get("headers", []):
                if name.lower() == b"content-length":
                    try:
                        size = int(value)
                    except ValueError:
                        size = 0
                    if size > self.max_bytes:
                        response = JSONResponse(
                            {"detail": "Request body too large"}, status_code=413
                        )
                        await response(scope, receive, send)
                        return
                    break
        await self.app(scope, receive, send)


app = FastAPI(
    title="MediMind AI",
    description=(
        "India-focused educational health information assistant. "
        "Phase 1 placeholder: no diagnosis, prescribing, or dosage advice."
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

app.add_middleware(MaxRequestBodyMiddleware)

# Phase 4.7 admin auth API (fails closed with 503 until DATABASE_URL set).
app.include_router(admin_router)
# Phase 4.8 hosted identity-review API (same fail-closed posture).
app.include_router(review_router)
app.include_router(sources_router)
# Phase 4.9 evidence artifact API (same fail-closed posture).
app.include_router(artifacts_router)
app.include_router(item_artifacts_router)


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
            "verified sources. Phase 1 returns safe placeholder responses "
            "until the curated database and custom NLP models are ready."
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
