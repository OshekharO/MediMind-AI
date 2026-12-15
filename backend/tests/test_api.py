"""API tests: health, info, placeholder chat, validation, secret hygiene."""

import uuid


def test_health_reports_ok_without_database(client):
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["version"] == "0.1.0"
    assert body["database"] == {"configured": False, "status": "not_configured", "detail": None}
    assert body["auth_configured"] is False


def test_health_never_leaks_secrets(client, monkeypatch):
    secret = "test-service-role-secret-value"
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", secret)
    # Unroutable local port: fails fast, exercises the error branch.
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg://invalid:invalid@localhost:1/db"
    )

    from app.config import get_settings

    get_settings.cache_clear()

    response = client.get("/health")

    assert response.status_code == 200
    assert secret not in response.text
    assert "invalid:invalid" not in response.text
    body = response.json()
    assert body["database"]["configured"] is True
    assert body["database"]["status"] == "error"
    assert body["auth_configured"] is True


def test_info(client):
    response = client.get("/api/info")

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "MediMind AI"
    assert "not a doctor" in body["disclaimer"]
    assert body["endpoints"]["chat"] == "POST /api/chat"


def test_chat_greeting_returns_placeholder(client):
    response = client.post("/api/chat", json={"message": "Hello"})

    assert response.status_code == 200
    body = response.json()
    assert body["intent"] == "greeting"
    assert body["is_placeholder"] is True
    assert "cannot diagnose medical conditions" in body["reply"]
    assert "educational health information assistant for India" in body["reply"]
    assert body["emergency_notice"] is None
    uuid.UUID(body["session_id"])  # parses as a UUID


def test_chat_preserves_session_id(client):
    session_id = str(uuid.uuid4())
    response = client.post(
        "/api/chat", json={"message": "Hello", "session_id": session_id}
    )

    assert response.status_code == 200
    assert response.json()["session_id"] == session_id


def test_chat_medicine_question_is_honest_about_empty_database(client):
    response = client.post(
        "/api/chat",
        json={"message": "What is the medicine 'ExampleTablet' used for?"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["intent"] == "medicine_info"
    assert "no verified, published records" in body["reply"]
    assert "ExampleTablet" in body["entities"]["quoted_terms"]
    assert body["entities"]["medicine_candidates"] == []


def test_chat_rejects_empty_and_blank_messages(client):
    assert client.post("/api/chat", json={"message": ""}).status_code == 422
    assert client.post("/api/chat", json={"message": "   "}).status_code == 422


def test_chat_rejects_overlong_message(client):
    response = client.post("/api/chat", json={"message": "x" * 4001})
    assert response.status_code == 422
