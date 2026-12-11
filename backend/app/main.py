"""MediMind AI FastAPI application.

Endpoints:
  GET  /health     liveness plus (credential-free) database status
  GET  /api/info   public product information
  POST /api/chat   Phase 1 placeholder chat with safety checks

No endpoint returns environment values, keys, or connection strings.
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import db
from app.ai.safety_engine import DISCLAIMER
from app.config import get_settings
from app.schemas import ChatRequest, ChatResponse, HealthResponse, InfoResponse
from app.services.chat_service import get_chat_service

VERSION = "0.1.0"

settings = get_settings()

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
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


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
            "info": "GET /api/info",
            "chat": "POST /api/chat",
        },
    )


@app.post("/api/chat", response_model=ChatResponse)
def chat(payload: ChatRequest) -> ChatResponse:
    return get_chat_service().handle(payload)
