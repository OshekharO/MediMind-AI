"""Phase 4.7 unit tests (no database): password policy, hashing, tokens,
production cookie configuration. Integration behaviour lives in
test_admin_auth_api.py (env-gated on a disposable PostgreSQL).
"""

import pytest

from app.admin.security import (
    generate_token,
    hash_password,
    hash_token,
    password_needs_rehash,
    token_matches,
    validate_password,
    verify_password,
    verify_against_dummy,
)
from app.config import Settings


def test_password_hash_is_argon2id_and_verifies():
    digest = hash_password("Correct-Horse-9-Battery")
    assert digest.startswith("$argon2id$")
    assert verify_password(digest, "Correct-Horse-9-Battery") is True
    assert verify_password(digest, "Correct-Horse-8-Battery") is False
    assert password_needs_rehash(digest) is False
    # Random salt per hash.
    assert hash_password("Correct-Horse-9-Battery") != digest


def test_verify_against_dummy_never_raises():
    verify_against_dummy("anything-at-all-1")


@pytest.mark.parametrize("password,should_fail", [
    ("Short1", True),
    ("onlyletterslongenough", True),      # no digit
    ("123456789012345", True),            # no letter
    ("password1234", True),               # blocklisted
    ("Correct-Horse-9-Battery", False),
    ("Tr0ub4dor&3xtraLong", False),
])
def test_password_policy(password, should_fail):
    errors = validate_password(password)
    assert bool(errors) is should_fail


def test_password_policy_rejects_email_match():
    assert validate_password("Operator9xQz", email="operator9xqz@example.org")


def test_tokens_are_opaque_and_hash_compared():
    one, two = generate_token(), generate_token()
    assert one != two and len(one) >= 43
    assert token_matches(one, hash_token(one)) is True
    assert token_matches(one + "x", hash_token(one)) is False
    assert token_matches("", hash_token(one)) is False


def _production_settings(**overrides):
    base = dict(
        _env_file=None,
        app_env="production",
        supabase_url="https://example.supabase.co",
        supabase_service_role_key="test-key",
        cors_origins="https://app.example.org",
        database_url="postgresql://postgres.example:6543/postgres",
        # Phase 4.9: complete production config also needs durable storage.
        artifact_store="supabase",
        artifact_supabase_bucket="medimind-evidence",
    )
    base.update(overrides)
    return Settings(**base)


def test_production_cookie_secure_by_default():
    settings = _production_settings()
    assert settings.cookie_secure is True
    settings.require_production_config()


def test_production_rejects_insecure_cookie():
    settings = _production_settings(admin_cookie_secure=False)
    with pytest.raises(RuntimeError) as excinfo:
        settings.require_production_config()
    assert "ADMIN_COOKIE_SECURE" in str(excinfo.value)


def test_production_samesite_none_requires_secure():
    settings = _production_settings(admin_cookie_samesite="none", admin_cookie_secure=False)
    with pytest.raises(RuntimeError):
        settings.require_production_config()
    ok = _production_settings(admin_cookie_samesite="none")
    ok.require_production_config()
    assert ok.cookie_samesite == "none" and ok.cookie_secure is True


def test_production_requires_database_url_for_admin():
    settings = _production_settings(database_url=None)
    with pytest.raises(RuntimeError) as excinfo:
        settings.require_production_config()
    assert "DATABASE_URL" in str(excinfo.value)


def test_development_cookie_not_secure_by_default():
    settings = Settings(_env_file=None, app_env="development")
    assert settings.cookie_secure is False
    assert settings.cookie_samesite == "lax"
