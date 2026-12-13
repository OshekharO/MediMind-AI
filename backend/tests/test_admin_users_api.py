"""Phase 4.13 admin user-management API integration tests.

Env-gated on MEDIMIND_ADMIN_TEST_DATABASE_URL (disposable PostgreSQL
only). Fixture drops/recreates the Phase 4.7 admin tables. NEVER point
this at production.
"""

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
    resp = client_.post("/api/admin/auth/login", json={"email": email, "password": password}, headers=ORIGIN)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _csrf(client_):
    return client_.get("/api/admin/auth/me").json()["csrf_token"]


def _boot_and_login(client_, service):
    service.bootstrap_first_super_admin("root@example.org", SUPER_PW, "Root Admin")
    return _login(client_, "root@example.org", SUPER_PW)


def _invite_accept(super_client, email, roles, password=USER_PW):
    from fastapi.testclient import TestClient

    from app.main import app

    resp = super_client.post(
        "/api/admin/auth/invitations", json={"email": email, "roles": roles},
        headers={**ORIGIN, "X-CSRF-Token": _csrf(super_client)},
    )
    assert resp.status_code == 201, resp.text
    fresh = TestClient(app)
    accepted = fresh.post(
        "/api/admin/auth/accept-invitation",
        json={"email": email, "token": resp.json()["invitation_token"], "password": password,
              "display_name": email.split("@")[0]},
        headers=ORIGIN,
    )
    assert accepted.status_code == 200, accepted.text
    # Accept-invitation sets no cookie; log the fresh client in so callers
    # hold a real session (mirrors test_admin_auth_api._role_clients).
    _login(fresh, email, password)
    return fresh, accepted.json()


def test_list_users_enriched_search_filter_pagination(client, service):
    _boot_and_login(client, service)
    _invite_accept(client, "data413@example.org", ["Data Reviewer"])
    _invite_accept(client, "audit413@example.org", ["Auditor"])

    resp = client.get("/api/admin/users?limit=2&offset=0")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 3 and len(body["users"]) == 2
    root = next(u for u in client.get("/api/admin/users").json()["users"]
                if u["email"] == "root@example.org")
    assert root["is_active"] is True
    assert root["deactivated_at"] is None
    assert root["active_session_count"] >= 1
    assert root["last_activity_at"] is not None
    assert "password_hash" not in root

    found = client.get("/api/admin/users", params={"search": "audit413"}).json()
    assert found["total"] == 1 and found["users"][0]["email"] == "audit413@example.org"
    assert found["users"][0]["roles"] == ["Auditor"]

    by_role = client.get("/api/admin/users", params={"role": "Data Reviewer"}).json()
    assert by_role["total"] == 1
    inactive = client.get("/api/admin/users", params={"status": "inactive"}).json()
    assert inactive["total"] == 0


def test_user_detail_includes_invitations_and_audit_without_token_hash(client, service):
    _boot_and_login(client, service)
    pending = client.post(
        "/api/admin/auth/invitations", json={"email": "pending413@example.org", "roles": ["Auditor"]},
        headers={**ORIGIN, "X-CSRF-Token": _csrf(client)},
    )
    assert pending.status_code == 201
    inv_id = None
    listing = client.get("/api/admin/invitations").json()
    assert listing["total"] == 1
    inv = listing["invitations"][0]
    assert inv["status"] == "pending" and inv["email"] == "pending413@example.org"
    assert "token_hash" not in inv and "token" not in inv
    inv_id = inv["id"]

    _, payload = _invite_accept(client, "detail413@example.org", ["Data Reviewer"])
    uid = payload["user"]["id"]
    detail = client.get(f"/api/admin/users/{uid}").json()
    assert detail["email"] == "detail413@example.org"
    assert any(i["email"] == "detail413@example.org" for i in detail["invitations"])
    assert detail["recent_audit"], "expected audit activity for the user"
    assert "token_hash" not in str(detail)
    assert inv_id

    missing = client.get("/api/admin/users/00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404


def test_reactivate_restores_login_and_audits(client, service):
    _boot_and_login(client, service)
    fresh, payload = _invite_accept(client, "boomerang413@example.org", ["Auditor"])
    uid = payload["user"]["id"]
    resp = client.post(f"/api/admin/users/{uid}/deactivate",
                       headers={**ORIGIN, "X-CSRF-Token": _csrf(client)})
    assert resp.status_code == 200, resp.text
    assert _login_status(fresh, "boomerang413@example.org") == 401

    again = client.post(f"/api/admin/users/{uid}/reactivate",
                        json={"reason": "rehired for testing"},
                        headers={**ORIGIN, "X-CSRF-Token": _csrf(client)})
    assert again.status_code == 200, again.text
    assert _login_status(fresh, "boomerang413@example.org") == 200
    detail = client.get(f"/api/admin/users/{uid}").json()
    assert detail["is_active"] is True and detail["deactivated_at"] is None
    assert any(a["event_type"] == "user_reactivated" for a in detail["recent_audit"])

    # Already active -> 409. Self-reactivate -> 403 (service guard).
    conflict = client.post(f"/api/admin/users/{uid}/reactivate", json={},
                           headers={**ORIGIN, "X-CSRF-Token": _csrf(client)})
    assert conflict.status_code == 409


def _login_status(client_, email):
    return client_.post("/api/admin/auth/login",
                        json={"email": email, "password": USER_PW}, headers=ORIGIN).status_code


def test_revoke_sessions_other_user_and_self_keeps_current(client, service):
    _boot_and_login(client, service)
    fresh, payload = _invite_accept(client, "sess413@example.org", ["Data Reviewer"])
    uid = payload["user"]["id"]
    assert _login_status(fresh, "sess413@example.org") == 200
    assert fresh.get("/api/admin/auth/me").status_code == 200

    resp = client.post(f"/api/admin/users/{uid}/revoke-sessions", json={"reason": "testing"},
                       headers={**ORIGIN, "X-CSRF-Token": _csrf(client)})
    assert resp.status_code == 200, resp.text
    assert resp.json()["revoked_count"] >= 1
    assert fresh.get("/api/admin/auth/me").status_code == 401

    # Self-revocation revokes other sessions only; current session survives.
    from fastapi.testclient import TestClient

    from app.main import app

    other = TestClient(app)
    assert _login_status(other, "root@example.org") if False else other.post(
        "/api/admin/auth/login", json={"email": "root@example.org", "password": SUPER_PW},
        headers=ORIGIN).status_code == 200
    me_id = client.get("/api/admin/auth/me").json()["user"]["id"]
    resp = client.post(f"/api/admin/users/{me_id}/revoke-sessions", json={},
                       headers={**ORIGIN, "X-CSRF-Token": _csrf(client)})
    assert resp.status_code == 200, resp.text
    assert client.get("/api/admin/auth/me").status_code == 200
    assert other.get("/api/admin/auth/me").status_code == 401


def test_profile_update_self_other_and_forbidden(client, service):
    _boot_and_login(client, service)
    fresh, payload = _invite_accept(client, "prof413@example.org", ["Data Reviewer"])
    uid = payload["user"]["id"]

    own = fresh.patch(f"/api/admin/users/{uid}/profile", json={"display_name": "Prof User"},
                      headers={**ORIGIN, "X-CSRF-Token": _csrf(fresh)})
    assert own.status_code == 200, own.text
    assert client.get(f"/api/admin/users/{uid}").json()["display_name"] == "Prof User"

    by_admin = client.patch(f"/api/admin/users/{uid}/profile", json={"display_name": "Edited Name"},
                            headers={**ORIGIN, "X-CSRF-Token": _csrf(client)})
    assert by_admin.status_code == 200, by_admin.text

    # A non-manager cannot edit someone else's profile.
    forbidden = fresh.patch("/api/admin/users/00000000-0000-0000-0000-000000000000/profile",
                            json={"display_name": "Nope"},
                            headers={**ORIGIN, "X-CSRF-Token": _csrf(fresh)})
    # Unknown target with manage permission would be 404; without it, the
    # service rejects a foreign profile edit before lookup semantics leak.
    assert forbidden.status_code in (403, 404)


def test_invitation_revoke_and_resend_rotation(client, service):
    _boot_and_login(client, service)
    from fastapi.testclient import TestClient

    from app.main import app

    created = client.post(
        "/api/admin/auth/invitations", json={"email": "rotate413@example.org", "roles": ["Auditor"]},
        headers={**ORIGIN, "X-CSRF-Token": _csrf(client)},
    )
    assert created.status_code == 201
    old_token = created.json()["invitation_token"]
    inv_id = client.get("/api/admin/invitations").json()["invitations"][0]["id"]

    resent = client.post(f"/api/admin/invitations/{inv_id}/resend",
                         headers={**ORIGIN, "X-CSRF-Token": _csrf(client)})
    assert resent.status_code == 200, resent.text
    new_token = resent.json()["invitation_token"]
    assert new_token and new_token != old_token
    assert SUPER_PW not in resent.text

    fresh = TestClient(app)
    old_try = fresh.post("/api/admin/auth/accept-invitation",
                         json={"email": "rotate413@example.org", "token": old_token, "password": USER_PW}, headers=ORIGIN)
    assert old_try.status_code == 401
    ok = fresh.post("/api/admin/auth/accept-invitation",
                    json={"email": "rotate413@example.org", "token": new_token, "password": USER_PW}, headers=ORIGIN)
    assert ok.status_code == 200, ok.text

    # Resending a consumed invitation conflicts.
    consumed = client.post(f"/api/admin/invitations/{inv_id}/resend",
                           headers={**ORIGIN, "X-CSRF-Token": _csrf(client)})
    assert consumed.status_code == 409

    created2 = client.post(
        "/api/admin/auth/invitations", json={"email": "revoke413@example.org", "roles": ["Auditor"]},
        headers={**ORIGIN, "X-CSRF-Token": _csrf(client)},
    )
    assert created2.status_code == 201
    inv2 = next(i for i in client.get("/api/admin/invitations").json()["invitations"]
               if i["email"] == "revoke413@example.org")
    revoked = client.post(f"/api/admin/invitations/{inv2['id']}/revoke",
                          headers={**ORIGIN, "X-CSRF-Token": _csrf(client)})
    assert revoked.status_code == 200, revoked.text
    again = client.post(f"/api/admin/invitations/{inv2['id']}/revoke",
                        headers={**ORIGIN, "X-CSRF-Token": _csrf(client)})
    assert again.status_code == 409
    dead = TestClient(app).post(
        "/api/admin/auth/accept-invitation",
        json={"email": "revoke413@example.org", "token": created2.json()["invitation_token"], "password": USER_PW}, headers=ORIGIN)
    assert dead.status_code == 401


def test_anonymous_and_non_manager_denied(client, service):
    _boot_and_login(client, service)
    fresh, payload = _invite_accept(client, "plain413@example.org", ["Data Reviewer"])
    uid = payload["user"]["id"]

    assert client.get("/api/admin/invitations").status_code == 200
    # Anonymous: 401 everywhere (fresh client without override login).
    from fastapi.testclient import TestClient

    from app.main import app

    anon = TestClient(app)
    assert anon.get("/api/admin/users").status_code == 401
    assert anon.get("/api/admin/invitations").status_code == 401
    assert anon.get(f"/api/admin/users/{uid}").status_code == 401

    # Non-manager (Data Reviewer lacks admin.users.manage): 403.
    assert fresh.get("/api/admin/users").status_code == 403
    assert fresh.get(f"/api/admin/users/{uid}").status_code == 403
    assert fresh.get("/api/admin/invitations").status_code == 403
    assert fresh.post(f"/api/admin/users/{uid}/reactivate", json={},
                      headers={**ORIGIN, "X-CSRF-Token": _csrf(fresh)}).status_code == 403
    assert fresh.post(f"/api/admin/users/{uid}/revoke-sessions", json={},
                      headers={**ORIGIN, "X-CSRF-Token": _csrf(fresh)}).status_code == 403


def test_last_super_admin_and_self_guards_unchanged(client, service):
    body = _boot_and_login(client, service)
    me_id = body["user"]["id"]
    assert client.post(f"/api/admin/users/{me_id}/deactivate",
                       headers={**ORIGIN, "X-CSRF-Token": _csrf(client)}).status_code == 403
    assert client.post(f"/api/admin/users/{me_id}/reactivate", json={},
                       headers={**ORIGIN, "X-CSRF-Token": _csrf(client)}).status_code == 403


def test_user_detail_recent_audit_pagination(client, service):
    _boot_and_login(client, service)
    _, payload = _invite_accept(client, "paged413@example.org", ["Data Reviewer"])
    uid = payload["user"]["id"]

    # Generate several audit rows targeting this user (profile edits by admin).
    for i in range(7):
        resp = client.patch(
            f"/api/admin/users/{uid}/profile", json={"display_name": f"Paged {i}"},
            headers={**ORIGIN, "X-CSRF-Token": _csrf(client)},
        )
        assert resp.status_code == 200, resp.text

    page1 = client.get(f"/api/admin/users/{uid}?audit_limit=5&audit_offset=0").json()
    total = page1["recent_audit_total"]
    assert total >= 7
    assert len(page1["recent_audit"]) == 5
    assert page1["recent_audit_limit"] == 5 and page1["recent_audit_offset"] == 0

    page2 = client.get(f"/api/admin/users/{uid}?audit_limit=5&audit_offset=5").json()
    ids1 = {r["id"] for r in page1["recent_audit"]}
    ids2 = {r["id"] for r in page2["recent_audit"]}
    assert ids1.isdisjoint(ids2)
    assert len(ids1) + len(ids2) == min(total, 10)

    # Default keeps the previous behaviour (up to 20 rows, most recent first).
    default = client.get(f"/api/admin/users/{uid}").json()
    assert len(default["recent_audit"]) == min(total, 20)
    assert default["recent_audit"][0]["id"] == page1["recent_audit"][0]["id"]

    # Clamping: nonsensical limits are bounded, never errors.
    clamped_low = client.get(f"/api/admin/users/{uid}?audit_limit=0").json()
    assert len(clamped_low["recent_audit"]) == 1
    clamped_high = client.get(f"/api/admin/users/{uid}?audit_limit=9999").json()
    assert clamped_high["recent_audit_limit"] == 100
    assert len(clamped_high["recent_audit"]) == min(total, 100)
