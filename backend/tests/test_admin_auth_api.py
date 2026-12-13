"""Phase 4.7 admin auth/RBAC integration tests.

Env-gated: set MEDIMIND_ADMIN_TEST_DATABASE_URL to a DISPOSABLE PostgreSQL
(created empty by the test session fixture by applying the Phase 4.7
migration after dropping admin tables). NEVER point this at production:
the fixture truncates admin tables.

Run with the rehearsal container:
  docker run -d --name medimind-admin-test -e POSTGRES_PASSWORD=test-only \
    -p 127.0.0.1:55433:5432 postgres:16-alpine
  $env:MEDIMIND_ADMIN_TEST_DATABASE_URL = "postgresql://postgres:test-only@127.0.0.1:55433/postgres"
  python -m pytest backend/tests/test_admin_auth_api.py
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

EXPECTED_PERMISSIONS = {
    "Super Admin": {
        "admin.users.manage", "admin.roles.view", "system.config.manage", "sources.manage",
        "audit.view", "records.view", "evidence.view", "review.identity.decide",
        "review.claims.verify", "review.publish",
    },
    "Data Reviewer": {"records.view", "evidence.view", "review.identity.decide"},
    "Clinical Reviewer": {"records.view", "evidence.view", "review.claims.verify"},
    "Publisher": {"records.view", "evidence.view", "review.publish"},
    "Auditor": {"records.view", "audit.view"},
}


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


def login(client, email, password, headers=None):
    return client.post("/api/admin/auth/login", json={"email": email, "password": password},
                       headers={**ORIGIN, **(headers or {})})


def boot_super(service):
    user_id = service.bootstrap_first_super_admin("root@example.org", SUPER_PW, "Root Admin")
    return user_id


def invite_and_accept(client, service, super_client, email, roles, password=USER_PW):
    """Create+accept an invitation as the logged-in super admin; return actor payload."""
    me = super_client.get("/api/admin/auth/me").json()
    resp = super_client.post(
        "/api/admin/auth/invitations", json={"email": email, "roles": roles},
        headers={**ORIGIN, "X-CSRF-Token": me["csrf_token"]},
    )
    assert resp.status_code == 201, resp.text
    token = resp.json()["invitation_token"]
    from fastapi.testclient import TestClient
    from app.main import app
    fresh = TestClient(app)
    accepted = fresh.post(
        "/api/admin/auth/accept-invitation",
        json={"email": email, "token": token, "password": password, "display_name": email.split("@")[0]},
        headers=ORIGIN,
    )
    assert accepted.status_code == 200, accepted.text
    return accepted.json()


def sql(statement, params=()):
    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(statement, params)
            return cur.fetchall() if cur.description else []


# --- authentication ------------------------------------------------------------

def test_login_valid_sets_httponly_cookie_and_me_works(client, service):
    boot_super(service)
    resp = login(client, "root@example.org", SUPER_PW)
    assert resp.status_code == 200, resp.text
    set_cookie = resp.headers.get("set-cookie", "")
    assert "HttpOnly" in set_cookie
    assert "mm_admin_session=" in set_cookie
    body = resp.json()
    assert body["user"]["email"] == "root@example.org"
    assert body["roles"] == ["Super Admin"]
    assert body["csrf_token"]
    me_res = client.get("/api/admin/auth/me")
    assert me_res.status_code == 200
    assert me_res.json()["csrf_token"] and me_res.json()["csrf_token"] != body["csrf_token"]


def test_login_failures_are_generic_and_enumeration_resistant(client, service):
    boot_super(service)
    wrong_pw = login(client, "root@example.org", "Wrong-Horse-9-Pass")
    unknown = login(client, "ghost@example.org", "Wrong-Horse-9-Pass")
    assert wrong_pw.status_code == unknown.status_code == 401
    assert wrong_pw.json() == unknown.json() == {"detail": "Invalid email or password."}
    failed = sql("select count(*) from public.admin_audit_logs where event_type='login_failed'")
    assert failed[0][0] == 2


def test_login_body_cannot_spoof_roles(client, service):
    boot_super(service)
    resp = client.post("/api/admin/auth/login",
                       json={"email": "root@example.org", "password": SUPER_PW,
                             "roles": ["Super Admin"], "user_id": "00000000-0000-0000-0000-000000000000"},
                       headers=ORIGIN)
    assert resp.status_code == 200
    # Identity/roles come from the session row only; spoofed fields ignored.
    assert resp.json()["roles"] == ["Super Admin"]


def test_session_rotation_on_login(client, service):
    from fastapi.testclient import TestClient
    from app.main import app
    boot_super(service)
    first = login(client, "root@example.org", SUPER_PW)
    assert first.status_code == 200
    first_token = client.cookies.get("mm_admin_session")
    assert first_token
    second_client = TestClient(app)
    second_client.cookies.set("mm_admin_session", first_token)
    rotated = login(second_client, "root@example.org", SUPER_PW)
    assert rotated.status_code == 200
    old = TestClient(app)
    old.cookies.set("mm_admin_session", first_token)
    assert old.get("/api/admin/auth/me").status_code == 401


def test_logout_revokes_session(client, service):
    boot_super(service)
    body = login(client, "root@example.org", SUPER_PW).json()
    out = client.post("/api/admin/auth/logout", headers={**ORIGIN, "X-CSRF-Token": body["csrf_token"]})
    assert out.status_code == 200
    assert client.get("/api/admin/auth/me").status_code == 401


def test_malformed_and_absent_cookie_rejected(client, service):
    boot_super(service)
    assert client.get("/api/admin/auth/me").status_code == 401
    client.cookies.set("mm_admin_session", "x")
    assert client.get("/api/admin/auth/me").status_code == 401
    client.cookies.set("mm_admin_session", "a" * 43)
    assert client.get("/api/admin/auth/me").status_code == 401


def test_idle_expiry_rejects_session(client, service):
    boot_super(service)
    assert login(client, "root@example.org", SUPER_PW).status_code == 200
    sql("update public.admin_sessions set idle_expires_at = now() - interval '1 minute'")
    assert client.get("/api/admin/auth/me").status_code == 401
    events = sql("select count(*) from public.admin_audit_logs where event_type='session_expired'")
    assert events[0][0] >= 1


def test_absolute_expiry_rejects_session(client, service):
    boot_super(service)
    assert login(client, "root@example.org", SUPER_PW).status_code == 200
    sql("update public.admin_sessions set absolute_expires_at = now() - interval '1 minute',"
        " idle_expires_at = now() + interval '1 hour'")
    assert client.get("/api/admin/auth/me").status_code == 401


def test_change_password_flow_and_other_sessions_revoked(client, service):
    from fastapi.testclient import TestClient
    from app.main import app
    boot_super(service)
    body = login(client, "root@example.org", SUPER_PW).json()
    other = TestClient(app)
    assert login(other, "root@example.org", SUPER_PW).status_code == 200

    wrong = client.post("/api/admin/auth/change-password",
                        json={"current_password": "nope-nope-9-x", "new_password": "New-Horse-99-Zz"},
                        headers={**ORIGIN, "X-CSRF-Token": body["csrf_token"]})
    assert wrong.status_code == 401
    weak = client.post("/api/admin/auth/change-password",
                       json={"current_password": SUPER_PW, "new_password": "short"},
                       headers={**ORIGIN, "X-CSRF-Token": body["csrf_token"]})
    assert weak.status_code == 422
    ok = client.post("/api/admin/auth/change-password",
                     json={"current_password": SUPER_PW, "new_password": "New-Horse-99-Zz"},
                     headers={**ORIGIN, "X-CSRF-Token": body["csrf_token"]})
    assert ok.status_code == 200, ok.text
    # Other session revoked; current session survives.
    assert other.get("/api/admin/auth/me").status_code == 401
    assert client.get("/api/admin/auth/me").status_code == 200
    fresh = TestClient(app)
    assert login(fresh, "root@example.org", SUPER_PW).status_code == 401
    assert login(fresh, "root@example.org", "New-Horse-99-Zz").status_code == 200


def test_login_rate_limiting_locks_out_after_max_failures(client, service):
    from fastapi.testclient import TestClient
    from app.main import app
    boot_super(service)
    attacker = TestClient(app)
    for _ in range(5):
        assert login(attacker, "root@example.org", "Wrong-Horse-9-Pass").status_code == 401
    # Even the correct password is now generically refused.
    assert login(attacker, "root@example.org", SUPER_PW).status_code == 401


# --- invitations & resets --------------------------------------------------------

def test_invitation_lifecycle_and_reuse_prevention(client, service):
    boot_super(service)
    body = login(client, "root@example.org", SUPER_PW).json()
    created = client.post("/api/admin/auth/invitations",
                          json={"email": "rev@example.org", "roles": ["Data Reviewer"]},
                          headers={**ORIGIN, "X-CSRF-Token": body["csrf_token"]})
    assert created.status_code == 201, created.text
    token = created.json()["invitation_token"]
    assert token

    from fastapi.testclient import TestClient
    from app.main import app
    fresh = TestClient(app)
    accepted = fresh.post("/api/admin/auth/accept-invitation",
                          json={"email": "rev@example.org", "token": token, "password": USER_PW}, headers=ORIGIN)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["roles"] == ["Data Reviewer"]
    # Consumed: reuse refused generically.
    reuse = fresh.post("/api/admin/auth/accept-invitation",
                       json={"email": "rev@example.org", "token": token, "password": USER_PW}, headers=ORIGIN)
    assert reuse.status_code == 401
    # Stored value is a hash, never the raw token.
    rows = sql("select token_hash from public.admin_invitations")
    assert all(r[0] != token and len(r[0]) == 64 for r in rows)
    # Invited account can log in.
    assert login(fresh, "rev@example.org", USER_PW).status_code == 200


def test_invitation_expiry(client, service):
    boot_super(service)
    body = login(client, "root@example.org", SUPER_PW).json()
    created = client.post("/api/admin/auth/invitations",
                          json={"email": "late@example.org", "roles": ["Auditor"]},
                          headers={**ORIGIN, "X-CSRF-Token": body["csrf_token"]})
    token = created.json()["invitation_token"]
    sql("update public.admin_invitations set expires_at = now() - interval '1 minute'")
    from fastapi.testclient import TestClient
    from app.main import app
    fresh = TestClient(app)
    resp = fresh.post("/api/admin/auth/accept-invitation",
                      json={"email": "late@example.org", "token": token, "password": USER_PW}, headers=ORIGIN)
    assert resp.status_code == 401


def test_password_reset_flow_revokes_sessions(client, service):
    from fastapi.testclient import TestClient
    from app.main import app
    boot_super(service)
    body = login(client, "root@example.org", SUPER_PW).json()
    invite_and_accept(client, service, client, "rev2@example.org", ["Data Reviewer"])
    users = client.get("/api/admin/users", headers=ORIGIN).json()["users"]
    target = next(u for u in users if u["email"] == "rev2@example.org")
    rev_client = TestClient(app)
    assert login(rev_client, "rev2@example.org", USER_PW).status_code == 200

    fresh_csrf = client.get("/api/admin/auth/me").json()["csrf_token"]
    issued = client.post(f"/api/admin/users/{target['id']}/password-reset",
                         headers={**ORIGIN, "X-CSRF-Token": fresh_csrf})
    assert issued.status_code == 201, issued.text
    reset_token = issued.json()["reset_token"]
    fresh = TestClient(app)
    done = fresh.post("/api/admin/auth/accept-password-reset",
                      json={"token": reset_token, "new_password": "Reset-Horse-99-Zz"},
                      headers=ORIGIN)
    assert done.status_code == 200, done.text
    # All prior sessions revoked; old password dead; reuse refused.
    assert rev_client.get("/api/admin/auth/me").status_code == 401
    assert login(fresh, "rev2@example.org", USER_PW).status_code == 401
    assert login(fresh, "rev2@example.org", "Reset-Horse-99-Zz").status_code == 200
    reuse = fresh.post("/api/admin/auth/accept-password-reset",
                       json={"token": reset_token, "new_password": "Reset-Horse-99-Zz"},
                       headers=ORIGIN)
    assert reuse.status_code == 401


# --- RBAC -------------------------------------------------------------------------

def _role_clients(client, service):
    """Seed one user per role; return {role: (TestClient, payload)} incl. Super Admin."""
    from fastapi.testclient import TestClient
    from app.main import app
    boot_super(service)
    super_body = login(client, "root@example.org", SUPER_PW).json()
    result = {"Super Admin": (client, super_body)}
    for role in ["Data Reviewer", "Clinical Reviewer", "Publisher", "Auditor"]:
        email = f"{role.split()[0].lower()}@example.org"
        invite_and_accept(client, service, client, email, [role])
        c = TestClient(app)
        payload = login(c, email, USER_PW).json()
        result[role] = (c, payload)
    return result


def test_rbac_permission_matrix_via_me(client, service):
    actors = _role_clients(client, service)
    for role, expected in EXPECTED_PERMISSIONS.items():
        c, payload = actors[role]
        assert set(payload["permissions"]) == expected, role
        assert payload["roles"] == [role]
    roles_resp = actors["Super Admin"][0].get("/api/admin/roles")
    seeded = {r["role"]: set(r["permissions"]) for r in roles_resp.json()["roles"]}
    assert seeded == EXPECTED_PERMISSIONS


def test_rbac_endpoint_enforcement(client, service):
    actors = _role_clients(client, service)
    super_client, _ = actors["Super Admin"]
    data_client, data_body = actors["Data Reviewer"]
    clinical_client, _ = actors["Clinical Reviewer"]
    publisher_client, pub_body = actors["Publisher"]
    auditor_client, _ = actors["Auditor"]

    # admin.users.manage: only Super Admin.
    assert super_client.get("/api/admin/users").status_code == 200
    for c in (data_client, clinical_client, publisher_client, auditor_client):
        assert c.get("/api/admin/users").status_code == 403

    # audit.view: Super Admin + Auditor only.
    assert auditor_client.get("/api/admin/audit-logs").status_code == 200
    for c in (data_client, clinical_client, publisher_client):
        assert c.get("/api/admin/audit-logs").status_code == 403

    # Publisher cannot manage users/sources configuration (no such endpoint
    # can be reached: invitations require admin.users.manage).
    resp = publisher_client.post("/api/admin/auth/invitations",
                                 json={"email": "x@example.org", "roles": ["Auditor"]},
                                 headers={**ORIGIN, "X-CSRF-Token": pub_body["csrf_token"]})
    assert resp.status_code == 403

    # Data Reviewer cannot assign roles (incl. self-escalation to Super Admin).
    users = super_client.get("/api/admin/users").json()["users"]
    data_id = next(u["id"] for u in users if u["email"] == "data@example.org")
    resp = data_client.patch(f"/api/admin/users/{data_id}/roles",
                             json={"roles": ["Super Admin"]},
                             headers={**ORIGIN, "X-CSRF-Token": data_body["csrf_token"]})
    assert resp.status_code == 403

    # Auditor is read-only: mutations denied everywhere.
    resp = auditor_client.post(f"/api/admin/users/{data_id}/deactivate",
                               headers={**ORIGIN, "X-CSRF-Token": "whatever"})
    assert resp.status_code == 403

    # Clinical Reviewer / Data Reviewer lack review.publish (no publish
    # endpoint exists in this phase; permission check is the gate).
    assert "review.publish" not in data_body["permissions"]
    assert "review.publish" in pub_body["permissions"]


def test_anonymous_denied_everywhere(client, service):
    boot_super(service)
    assert client.get("/api/admin/users").status_code == 401
    assert client.get("/api/admin/roles").status_code == 401
    assert client.get("/api/admin/audit-logs").status_code == 401
    assert client.post("/api/admin/users/00000000-0000-0000-0000-000000000000/deactivate",
                       headers=ORIGIN).status_code == 401


def test_self_modification_and_last_super_admin_guards(client, service):
    from app.admin.service import Conflict, Forbidden
    boot_super(service)
    body = login(client, "root@example.org", SUPER_PW).json()
    me_id = body["user"]["id"]
    # Cannot demote/deactivate self.
    assert client.patch(f"/api/admin/users/{me_id}/roles", json={"roles": ["Auditor"]},
                        headers={**ORIGIN, "X-CSRF-Token": body["csrf_token"]}).status_code == 403
    assert client.post(f"/api/admin/users/{me_id}/deactivate",
                       headers={**ORIGIN, "X-CSRF-Token": body["csrf_token"]}).status_code == 403

    # Second Super Admin demotes the first (allowed: not self, not last).
    invite_and_accept(client, service, client, "second@example.org", ["Super Admin"])
    csrf = client.get("/api/admin/auth/me").json()["csrf_token"]
    from fastapi.testclient import TestClient
    from app.main import app
    second = TestClient(app)
    second_body = login(second, "second@example.org", USER_PW).json()
    assert second.patch(f"/api/admin/users/{me_id}/roles", json={"roles": ["Data Reviewer"]},
                        headers={**ORIGIN, "X-CSRF-Token": second_body["csrf_token"]}).status_code == 200

    # second is now the LAST active Super Admin: a service-level demotion
    # attempt by the (now Data Reviewer) root actor — with the manage
    # permission only assumed at service level to reach the guard — must
    # raise Conflict; likewise deactivation.
    second_id = second_body["user"]["id"]
    root_actor = _actor(service, me_id)
    root_actor.permissions = set(root_actor.permissions) | {"admin.users.manage"}
    with pytest.raises(Conflict):
        service.set_user_roles(root_actor, second_id, ["Auditor"])
    with pytest.raises(Conflict):
        service.deactivate_user(root_actor, second_id)


def _actor(service, user_id):
    from app.admin.service import Actor
    rows = sql("select email, display_name from public.admin_users where id=%s", (user_id,))
    roles_rows = sql(
        "select r.name from public.admin_user_roles ur join public.admin_roles r"
        " on r.id=ur.role_id where ur.user_id=%s", (user_id,))
    roles = {r[0] for r in roles_rows}
    return Actor(user_id=str(user_id), email=rows[0][0], display_name=rows[0][1],
                 roles=roles, permissions=set().union(*[EXPECTED_PERMISSIONS[r] for r in roles]))


def test_service_blocks_super_admin_escalation_by_non_super(client, service):
    from app.admin.service import Forbidden
    boot_super(service)
    assert login(client, "root@example.org", SUPER_PW).status_code == 200
    invite_and_accept(client, service, client, "almost@example.org", ["Data Reviewer"])
    users = service.list_users()
    target_id = next(u["id"] for u in users if u["email"] == "almost@example.org")
    fake_actor = _actor(service, target_id)
    fake_actor.permissions = set(fake_actor.permissions) | {"admin.users.manage"}
    root_id = next(u["id"] for u in users if u["email"] == "root@example.org")
    with pytest.raises(Forbidden):
        service.set_user_roles(fake_actor, root_id, ["Publisher", "Super Admin"])


def test_deactivation_revokes_sessions_and_blocks_login(client, service):
    from fastapi.testclient import TestClient
    from app.main import app
    boot_super(service)
    body = login(client, "root@example.org", SUPER_PW).json()
    invite_and_accept(client, service, client, "goner@example.org", ["Auditor"])
    goner = TestClient(app)
    assert login(goner, "goner@example.org", USER_PW).status_code == 200
    users = client.get("/api/admin/users").json()["users"]
    gid = next(u["id"] for u in users if u["email"] == "goner@example.org")
    # Fresh CSRF (me rotated it; use latest from /me).
    csrf = client.get("/api/admin/auth/me").json()["csrf_token"]
    resp = client.post(f"/api/admin/users/{gid}/deactivate",
                       headers={**ORIGIN, "X-CSRF-Token": csrf})
    assert resp.status_code == 200, resp.text
    assert goner.get("/api/admin/auth/me").status_code == 401
    assert login(goner, "goner@example.org", USER_PW).status_code == 401


def test_bootstrap_refused_when_super_admin_exists(service):
    from app.admin.service import Conflict
    boot_super(service)
    with pytest.raises(Conflict):
        service.bootstrap_first_super_admin("another@example.org", "Another-Horse-9!", "Second")


# --- CSRF / origin / audit hygiene ------------------------------------------------

def test_csrf_missing_wrong_and_origin(client, service):
    boot_super(service)
    body = login(client, "root@example.org", SUPER_PW).json()
    payload = {"email": "csrf@example.org", "roles": ["Auditor"]}
    no_token = client.post("/api/admin/auth/invitations", json=payload, headers=ORIGIN)
    assert no_token.status_code == 403
    wrong = client.post("/api/admin/auth/invitations", json=payload,
                        headers={**ORIGIN, "X-CSRF-Token": "deadbeef" * 8})
    assert wrong.status_code == 403
    bad_origin = client.post("/api/admin/auth/invitations", json=payload,
                             headers={"Origin": "https://evil.example",
                                      "X-CSRF-Token": body["csrf_token"]})
    assert bad_origin.status_code == 403
    events = sql("select count(*) from public.admin_audit_logs where event_type='csrf_failed'")
    assert events[0][0] >= 2


def test_audit_trail_events_and_no_secrets(client, service):
    boot_super(service)
    assert login(client, "root@example.org", "Wrong-Horse-9-Pass").status_code == 401
    body = login(client, "root@example.org", SUPER_PW).json()
    invite_and_accept(client, service, client, "audited@example.org", ["Auditor"])
    me = client.get("/api/admin/auth/me").json()
    client.post("/api/admin/auth/logout", headers={**ORIGIN, "X-CSRF-Token": me["csrf_token"]})
    events = {r[0] for r in sql("select distinct event_type from public.admin_audit_logs")}
    assert {"login_failed", "login_success", "invitation_created",
            "invitation_accepted", "logout", "bootstrap_super_admin_created"} <= events
    blob = " ".join(
        str(r)
        for r in sql("select coalesce(reason,''), coalesce(target_id,''), coalesce(target_type,'')"
                     " from public.admin_audit_logs")
    )
    for secret in (SUPER_PW, USER_PW, "Wrong-Horse-9-Pass"):
        assert secret not in blob
    # Audit rows are append-only at the DB level.
    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            with pytest.raises(Exception):
                cur.execute("update public.admin_audit_logs set outcome='failure' where id ="
                            " (select id from public.admin_audit_logs limit 1)")
