"""Database access (server-side only).

Uses the Supabase Python client when SUPABASE_URL and the service role
key are configured, and SQLAlchemy for the DATABASE_URL health check.
This module must never be imported by frontend code: the service role
key bypasses Row Level Security and stays on the server.

When no database is configured, every function degrades safely: health
reports `not_configured`, retrieval returns nothing, and chat storage is
skipped. The demo therefore runs with no credentials at all.
"""

import logging
import uuid
from datetime import datetime, timezone

from app.config import get_settings

logger = logging.getLogger(__name__)

_client = None
_client_resolved = False


def get_supabase_client():
    """Return a cached Supabase client, or None when not configured."""
    global _client, _client_resolved
    if _client_resolved:
        return _client
    _client_resolved = True

    settings = get_settings()
    if not settings.supabase_configured:
        return None
    try:
        from supabase import create_client

        _client = create_client(
            settings.supabase_url, settings.supabase_service_role_key
        )
    except Exception as exc:
        logger.warning("Supabase client unavailable: %s", type(exc).__name__)
        _client = None
    return _client


def _normalise_database_url(url: str) -> str:
    # Supabase URLs use postgresql://, which SQLAlchemy maps to psycopg2.
    # This project installs psycopg v3, so spell the dialect out.
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    return url


def check_database_connection() -> dict:
    """Report database reachability without leaking any credential."""
    settings = get_settings()

    if settings.database_url:
        try:
            from sqlalchemy import create_engine, text

            engine = create_engine(
                _normalise_database_url(settings.database_url),
                pool_pre_ping=True,
                connect_args={"connect_timeout": 3},
            )
            try:
                with engine.connect() as connection:
                    connection.execute(text("SELECT 1"))
            finally:
                engine.dispose()
            return {"configured": True, "status": "ok"}
        except Exception as exc:
            return {
                "configured": True,
                "status": "error",
                "detail": type(exc).__name__,
            }

    client = get_supabase_client()
    if client is not None:
        try:
            client.table("medicines").select("id").limit(1).execute()
            return {"configured": True, "status": "ok"}
        except Exception as exc:
            return {
                "configured": True,
                "status": "error",
                "detail": type(exc).__name__,
            }

    return {"configured": False, "status": "not_configured"}


def store_chat_turn(
    session_id: uuid.UUID,
    anonymous_id: str | None,
    user_text: str,
    assistant_text: str,
    intent: str,
    entities: dict,
    safety_flags: list[str],
) -> None:
    """Persist one chat turn when a database is configured. Best effort."""
    client = get_supabase_client()
    if client is None:
        return
    try:
        try:
            client.table("chat_sessions").insert(
                {
                    "id": str(session_id),
                    "anonymous_id": anonymous_id,
                    "title": user_text[:80],
                }
            ).execute()
        except Exception:
            pass  # Session row already exists for this conversation.

        client.table("chat_messages").insert(
            [
                {
                    "session_id": str(session_id),
                    "role": "user",
                    "content": user_text,
                    "intent": intent,
                    "entities": entities,
                    "safety_flags": safety_flags,
                },
                {
                    "session_id": str(session_id),
                    "role": "assistant",
                    "content": assistant_text,
                    "intent": intent,
                    "entities": entities,
                    "safety_flags": safety_flags,
                    "model_name": "phase1-template",
                },
            ]
        ).execute()

        client.table("chat_sessions").update(
            {"last_message_at": datetime.now(timezone.utc).isoformat()}
        ).eq("id", str(session_id)).execute()
    except Exception as exc:
        logger.warning("Chat storage failed: %s", type(exc).__name__)
