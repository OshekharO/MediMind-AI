"""Production configuration hardening (Phase 3.1).

Development keeps the degraded-without-database behaviour. Production
(APP_ENV=production) must fail fast on missing Supabase configuration
or localhost/wildcard CORS, expose a real readiness probe, and reject
oversized request bodies.
"""

import pytest

from app.config import Settings

SECRET_VARS = (
    "SUPABASE_URL",
    "SUPABASE_SERVICE_ROLE_KEY",
    "SUPABASE_ANON_KEY",
    "DATABASE_URL",
    "CORS_ORIGINS",
)


def _clear_env(monkeypatch):
    for name in SECRET_VARS:
        monkeypatch.delenv(name, raising=False)


def test_development_does_not_require_database(monkeypatch):
    _clear_env(monkeypatch)
    settings = Settings(_env_file=None)
    settings.require_production_config()  # must not raise


def test_production_requires_supabase_pair_and_real_cors(monkeypatch):
    _clear_env(monkeypatch)
    settings = Settings(_env_file=None, app_env="production")
    with pytest.raises(RuntimeError) as excinfo:
        settings.require_production_config()
    message = str(excinfo.value)
    assert "SUPABASE_URL" in message
    assert "SUPABASE_SERVICE_ROLE_KEY" in message
    assert "CORS_ORIGINS" in message


def test_production_rejects_localhost_cors_even_with_pair(monkeypatch):
    _clear_env(monkeypatch)
    settings = Settings(
        _env_file=None,
        app_env="production",
        supabase_url="https://example.supabase.co",
        supabase_service_role_key="test-key",
        cors_origins="http://localhost:5173",
    )
    with pytest.raises(RuntimeError) as excinfo:
        settings.require_production_config()
    assert "CORS_ORIGINS" in str(excinfo.value)


def test_production_accepts_complete_config(monkeypatch):
    _clear_env(monkeypatch)
    settings = Settings(
        _env_file=None,
        app_env="production",
        supabase_url="https://example.supabase.co",
        supabase_service_role_key="test-key",
        cors_origins="https://app.example.org",
        # Phase 4.7: production also requires DATABASE_URL (admin service)
        # and a Secure admin cookie (derived True in production by default).
        database_url="postgresql://postgres.example:6543/postgres",
        # Phase 4.9.1: production evidence storage must be the durable
        # Supabase Storage store, never the local filesystem double.
        artifact_store="supabase",
        artifact_supabase_bucket="medimind-evidence",
    )
    settings.require_production_config()  # must not raise
    assert settings.cookie_secure is True


def test_production_rejects_wildcard_cors(monkeypatch):
    _clear_env(monkeypatch)
    for origins in ("*", "*,https://app.example.org"):
        settings = Settings(
            _env_file=None,
            app_env="production",
            supabase_url="https://example.supabase.co",
            supabase_service_role_key="test-key",
            cors_origins=origins,
        )
        with pytest.raises(RuntimeError) as excinfo:
            settings.require_production_config()
        assert "CORS_ORIGINS" in str(excinfo.value)


def test_ready_is_503_without_database(client):
    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"


def test_oversized_request_body_rejected_before_routing(client):
    response = client.post(
        "/api/chat",
        content="x" * 70_000,
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413
