"""Pydantic request/response schemas for the MediMind AI API."""

import uuid

from pydantic import BaseModel, Field, field_validator


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: uuid.UUID | None = None
    anonymous_id: str | None = Field(default=None, max_length=128)

    @field_validator("message")
    @classmethod
    def message_must_not_be_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Message must not be empty")
        return stripped


class ChatResponse(BaseModel):
    session_id: uuid.UUID
    reply: str
    intent: str
    entities: dict = Field(default_factory=dict)
    safety_flags: list[str] = Field(default_factory=list)
    disclaimer: str
    emergency_notice: str | None = None
    is_placeholder: bool = True
    # Phase 4.53 additive LLM fields (defaults keep the Phase 1 contract):
    # provider is set only when Gemini actually drafted the reply;
    # citations originate from backend verified retrieval only.
    provider: str | None = None
    citations: list[dict] = Field(default_factory=list)
    is_general_educational: bool = False
    evidence_unavailable: bool = False
    correlation_id: str | None = None


class DatabaseStatus(BaseModel):
    configured: bool
    status: str
    detail: str | None = None


class HealthResponse(BaseModel):
    status: str
    version: str
    database: DatabaseStatus
    auth_configured: bool
    llm: dict = Field(default_factory=dict)


class InfoResponse(BaseModel):
    name: str
    version: str
    description: str
    disclaimer: str
    endpoints: dict[str, str]
