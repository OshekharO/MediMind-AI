"""Phase 4.14.1 manual invitation acceptance API tests.

Env-gated on MEDIMIND_ADMIN_TEST_DATABASE_URL (disposable PostgreSQL
only). Uses disposable invitations/accounts exclusively. NEVER point
this at production.
"""

import hashlib
import os
from pathlib import Path

import psycopg
import pytest

DSN = os.environ.get("MEDIMIND_ADMIN_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set (disposable PostgreSQL required)"
)

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = ROOT / "supabase" / "migrations" / "20261212220000_phase47_admin_auth.sql"
ORIGIN = {"Origin": "http://localhost:5173"}
SUPER_PW = "SuperAdmin-Horse-9!"
USER_PW = "Reviewer-Horse-9!"


@pytest.fixture(scope="session")
def service():
    from app.admin.service import AdminAuthService

    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "drop table if exists public.admin_audit_logs,"
                " public.admin_password_reset_tokens, public.admin_invitations,"
                " public.admin_sessions, public.admin_user_roles, public.admin_users,"
                " public.admin_role_permissions, public.admin_permissions,"
                " public.admin_roles cascade"
            )
            cur.execute("drop function if exists public.admin_audit_logs_append_only() cascade")
            cur.execute(MIGRATION.read_text(encoding="utf-8"))
    return AdminAuthService(DSN)


@pytest.fixture(autouse=True)
def clean(service):
    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "truncate public.admin_sessions, public.admin_password_reset_tokens,"
                " public.admin_invitations, public.admin_user_roles, public.admin_users,"
                " public.admin_audit_logs cascade"
            )
    yield


@pytest.fixture()
def client(service):
    from fastapi.testclient import TestClient

    from app.admin.router import get_admin_service
    from app.main import app

    app.dependency_overrides[get_admin_service] = lambda: service
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_admin_service, None)


def _login(client_, email, password):
    resp = client_.post(
        "/api/admin/auth/login", json={"email": email, "password": password}, headers=ORIGIN
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _csrf(client_):
    return client_.get("/api/admin/auth/me").json()["csrf_token"]


def _boot_and_login(client_, service):
    service.bootstrap_first_super_admin("root@example.org", SUPER_PW, "Root Admin")
    return _login(client_, "root@example.org", SUPER_PW)


def _create_invitation(super_client, email, roles):
    resp = super_client.post(
        "/api/admin/auth/invitations", json={"email": email, "roles": roles},
        headers={**ORIGIN, "X-CSRF-Token": _csrf(super_client)},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["invitation_token"]


def _accept(email, token, password=USER_PW, headers=None):
    from fastapi.testclient import TestClient

    from app.main import app

    fresh = TestClient(app)
    resp = fresh.post(
        "/api/admin/auth/accept-invitation",
        json={"email": email, "token": token, "password": password},
        headers=headers or ORIGIN,
    )
    return fresh, resp


def _sql(query):
    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(query)
            return cur.fetchall() if cur.description else []


def _user_count():
    return _sql("select count(*) from public.admin_users")[0][0]


def test_valid_acceptance_assigns_roles_no_session_then_login(client, service):
    _boot_and_login(client, service)
    token = _create_invitation(
        client, "invitee4141@example.org", ["Data Reviewer", "Auditor"]
    )

    fresh, resp = _accept("invitee4141@example.org", token)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["user"]["email"] == "invitee4141@example.org"
    assert body["roles"] == ["Auditor", "Data Reviewer"]
    # Acceptance must not start a session: /me stays unauthenticated.
    assert fresh.get("/api/admin/auth/me").status_code == 401
    # Raw token/password never echoed in the success response.
    assert token not in resp.text and USER_PW not in resp.text

    # Invitation is consumed and bound to the new user; only the hash stored.
    row = _sql(
        "select token_hash, consumed_at is not null, consumed_by is not null"
        " from public.admin_invitations"
    )[0]
    assert row[0] == hashlib.sha256(token.encode()).hexdigest()
    assert row[0] != token and row[1] and row[2]

    # Normal login works with the invited roles.
    me = _login(fresh, "invitee4141@example.org", USER_PW)
    assert me["roles"] == ["Auditor", "Data Reviewer"]


def test_invalid_token_rejected_safely(client, service):
    _boot_and_login(client, service)
    fake = "distinctive-fake-token-4141"
    _, resp = _accept("nobody4141@example.org", fake)
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid invitation token."
    assert fake not in resp.text
    assert _user_count() == 1


def test_wrong_email_rejected_and_invitation_remains_usable(client, service):
    _boot_and_login(client, service)
    token = _create_invitation(client, "right4141@example.org", ["Auditor"])

    _, resp = _accept("wrong4141@example.org", token)
    assert resp.status_code == 401
    assert resp.json()["detail"] == "The email address does not match this invitation."
    assert _user_count() == 1

    # A failed mismatch attempt does not consume the invitation.
    _, ok = _accept("right4141@example.org", token)
    assert ok.status_code == 200, ok.text


def test_expired_invitation_rejected(client, service):
    _boot_and_login(client, service)
    token = _create_invitation(client, "late4141@example.org", ["Auditor"])
    _sql("update public.admin_invitations set expires_at = now() - interval '1 minute'")

    _, resp = _accept("late4141@example.org", token)
    assert resp.status_code == 401
    assert resp.json()["detail"] == "This invitation has expired."
    assert _user_count() == 1


def test_revoked_invitation_rejected(client, service):
    _boot_and_login(client, service)
    token = _create_invitation(client, "revoked4141@example.org", ["Auditor"])
    inv_id = client.get("/api/admin/invitations").json()["invitations"][0]["id"]
    revoked = client.post(
        f"/api/admin/invitations/{inv_id}/revoke", json={"reason": "no longer needed"},
        headers={**ORIGIN, "X-CSRF-Token": _csrf(client)},
    )
    assert revoked.status_code == 200, revoked.text

    _, resp = _accept("revoked4141@example.org", token)
    assert resp.status_code == 401
    assert resp.json()["detail"] == "This invitation has been revoked."
    assert _user_count() == 1


def test_reused_token_and_duplicate_submission_rejected(client, service):
    _boot_and_login(client, service)
    token = _create_invitation(client, "reuse4141@example.org", ["Data Reviewer"])

    _, first = _accept("reuse4141@example.org", token)
    assert first.status_code == 200, first.text
    # Duplicate submission and any later reuse are refused identically.
    for _ in range(2):
        _, again = _accept("reuse4141@example.org", token)
        assert again.status_code == 401
        assert again.json()["detail"] == "This invitation has already been used."
    assert _user_count() == 2


def test_weak_passwords_rejected_without_consuming(client, service):
    _boot_and_login(client, service)
    token = _create_invitation(client, "weakpw4141@example.org", ["Auditor"])

    short = _accept("weakpw4141@example.org", token, password="short1")[1]
    assert short.status_code == 422
    assert "12" in short.json()["detail"]

    common = _accept("weakpw4141@example.org", token, password="password1234")[1]
    assert common.status_code == 422
    assert "common" in common.json()["detail"]

    email_named = _accept("weakpw4141@example.org", token, password="weakpw4141")[1]
    assert email_named.status_code == 422

    # None of the failed attempts consumed the invitation.
    assert _user_count() == 1
    ok = _accept("weakpw4141@example.org", token)[1]
    assert ok.status_code == 200, ok.text


def test_missing_email_field_is_validation_error(client, service):
    from fastapi.testclient import TestClient

    from app.main import app

    _boot_and_login(client, service)
    token = _create_invitation(client, "noemail4141@example.org", ["Auditor"])
    resp = TestClient(app).post(
        "/api/admin/auth/accept-invitation",
        json={"token": token, "password": USER_PW},
        headers=ORIGIN,
    )
    assert resp.status_code == 422
    assert _user_count() == 1


def test_invalid_role_on_invitation_rejected(client, service):
    _boot_and_login(client, service)
    token = _create_invitation(client, "badrole4141@example.org", ["Auditor"])
    # Simulate a corrupted/legacy invitation row directly in the disposable DB.
    _sql("update public.admin_invitations set role_names = '[\"No Such Role\"]'")

    _, resp = _accept("badrole4141@example.org", token)
    assert resp.status_code == 401
    assert resp.json()["detail"] == "This invitation is not valid."
    assert _user_count() == 1


def test_wrong_origin_rejected(client, service):
    _boot_and_login(client, service)
    token = _create_invitation(client, "origin4141@example.org", ["Auditor"])

    _, resp = _accept(
        "origin4141@example.org", token,
        headers={"Origin": "https://evil.example"},
    )
    assert resp.status_code == 403
    assert _user_count() == 1


def test_no_raw_token_or_password_in_audit_trail(client, service):
    _boot_and_login(client, service)
    token = _create_invitation(client, "audit4141@example.org", ["Auditor"])
    _accept("wrong4141@example.org", token)
    _accept("audit4141@example.org", token, password="short1")
    _accept("audit4141@example.org", token)

    rows = _sql(
        "select coalesce(reason,''), coalesce(target_id::text,''),"
        " coalesce(email_hash,''), coalesce(ip_hash,''), coalesce(correlation_id::text,'')"
        " from public.admin_audit_logs"
    )
    blob = "\n".join(str(v) for row in rows for v in row)
    assert token not in blob
    assert USER_PW not in blob and "short1" not in blob
    assert hashlib.sha256(token.encode()).hexdigest() not in blob
