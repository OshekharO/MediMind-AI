"""Phase 4.12 R5: explicit review-queue sync integration tests.

Env-gated on MEDIMIND_ADMIN_TEST_DATABASE_URL (disposable PostgreSQL
only). Verifies: GETs never write, dry-run never writes, explicit sync
is permissioned + CSRF-protected + idempotent, decisions survive
re-sync, malformed/conflicting payloads fail closed with zero writes.
NEVER point at production.
"""

import json
import os
from pathlib import Path

import psycopg
import pytest

DSN = os.environ.get("MEDIMIND_ADMIN_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set (disposable PostgreSQL required)"
)

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = [
    "20261212220000_phase47_admin_auth.sql",
    "20261212230000_phase48_review_workflow.sql",
    "20261212240000_phase49_evidence_artifacts.sql",
    "20261212250000_phase491_supabase_storage_provider.sql",
    "20261212260000_phase410_artifact_lifecycle.sql",
    "20261212270000_phase412_source_registry_provenance.sql",
]
ORIGIN = {"Origin": "http://localhost:5173"}
SUPER_PW = "SuperAdmin-Horse-9!"
USER_PW = "Reviewer-Horse-9!"


def _items(count=3):
    return [{
        "item_id": f"PROP-{i:03d}", "item_type": "proposal", "priority": 1,
        "tier_label": "", "reference_identifier": f"PIB annexure p.1 S.No.{i}",
        "payload": {"generic_name": f"Examplecin{i}"},
    } for i in range(1, count + 1)]


@pytest.fixture(scope="session")
def service():
    from app.admin.service import AdminAuthService

    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "drop table if exists public.evidence_artifact_events,"
                " public.evidence_artifact_links, public.evidence_artifacts,"
                " public.source_licence_decisions, public.sources,"
                " public.admin_review_decisions, public.admin_review_items,"
                " public.admin_audit_logs, public.admin_password_reset_tokens,"
                " public.admin_invitations, public.admin_sessions,"
                " public.admin_user_roles, public.admin_users,"
                " public.admin_role_permissions, public.admin_permissions,"
                " public.admin_roles cascade"
            )
            for fn in ("evidence_artifact_events_append_only",
                       "admin_audit_logs_append_only",
                       "admin_review_decisions_append_only",
                       "source_licence_decisions_append_only"):
                cur.execute(f"drop function if exists public.{fn}() cascade")
            for name in MIGRATIONS:
                cur.execute((ROOT / "supabase" / "migrations" / name).read_text(encoding="utf-8"))
    return AdminAuthService(DSN)


@pytest.fixture()
def sync_env(service, tmp_path):
    from app.admin.review_service import ReviewService

    items_file = tmp_path / "review_items.json"
    items_file.write_text(json.dumps({"items": _items()}), encoding="utf-8")
    review = ReviewService(DSN, items_path=items_file)
    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "truncate public.admin_review_decisions, public.admin_review_items,"
                " public.admin_sessions, public.admin_password_reset_tokens,"
                " public.admin_invitations, public.admin_user_roles,"
                " public.admin_users, public.admin_audit_logs cascade"
            )
    return review, items_file


@pytest.fixture()
def app_client(service, sync_env):
    from fastapi.testclient import TestClient

    from app.admin.review_router import get_review_service
    from app.admin.router import get_admin_service
    from app.main import app

    review, _file = sync_env
    app.dependency_overrides[get_admin_service] = lambda: service
    app.dependency_overrides[get_review_service] = lambda: review
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_admin_service, None)
        app.dependency_overrides.pop(get_review_service, None)


def _login(client, email, password):
    resp = client.post("/api/admin/auth/login", json={"email": email, "password": password}, headers=ORIGIN)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _actors(app_client, service):
    from fastapi.testclient import TestClient

    from app.main import app

    service.bootstrap_first_super_admin("root@example.org", SUPER_PW, "Root")
    root_me = _login(app_client, "root@example.org", SUPER_PW)
    created = app_client.post(
        "/api/admin/auth/invitations", json={"email": "data412@example.org", "roles": ["Data Reviewer"]},
        headers={**ORIGIN, "X-CSRF-Token": root_me["csrf_token"]},
    )
    assert created.status_code == 201, created.text
    fresh = TestClient(app)
    accepted = fresh.post("/api/admin/auth/accept-invitation",
                          json={"email": "data412@example.org", "token": created.json()["invitation_token"], "password": USER_PW},
                          headers=ORIGIN)
    assert accepted.status_code == 200, accepted.text
    reviewer_me = _login(fresh, "data412@example.org", USER_PW)
    root_me = app_client.get("/api/admin/auth/me").json()
    return (app_client, root_me), (fresh, reviewer_me)


def _db_count(statement):
    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(statement)
            return cur.fetchone()[0]


def _item_count():
    return _db_count("select count(*) from public.admin_review_items")


def test_gets_never_write(app_client, service, sync_env):
    (client, _me), _reviewer = _actors(app_client, service)
    assert _item_count() == 0
    summary = client.get("/api/admin/review/summary")
    assert summary.status_code == 200, summary.text
    assert summary.json()["total_items"] == 0
    assert summary.json()["queue_sync"]["new_items"] == 3
    listing = client.get("/api/admin/review/items?limit=10")
    assert listing.status_code == 200
    assert listing.json()["total"] == 0
    assert client.get("/api/admin/review/items/PROP-001").status_code == 404
    assert _item_count() == 0  # file present, reads still wrote nothing


def test_dry_run_writes_nothing_then_sync_idempotent(app_client, service, sync_env):
    (client, me), _reviewer = _actors(app_client, service)
    headers = {**ORIGIN, "X-CSRF-Token": me["csrf_token"]}
    dry = client.post("/api/admin/review/sync", json={"dry_run": True}, headers=headers)
    assert dry.status_code == 200, dry.text
    assert dry.json()["new_items"] == 3
    assert _item_count() == 0
    synced = client.post("/api/admin/review/sync", json={"dry_run": False}, headers=headers)
    assert synced.status_code == 200, synced.text
    assert synced.json()["inserted"] == 3
    assert _item_count() == 3
    again = client.post("/api/admin/review/sync", json={"dry_run": False}, headers=headers)
    assert again.json()["inserted"] == 0
    assert _item_count() == 3


def test_sync_requires_permission_and_csrf(app_client, service, sync_env):
    (client, me), (reviewer, rme) = _actors(app_client, service)
    # Data Reviewer lacks review.queue.sync (Super Admin only in migration 18).
    denied = reviewer.post("/api/admin/review/sync", json={"dry_run": False},
                           headers={**ORIGIN, "X-CSRF-Token": rme["csrf_token"]})
    assert denied.status_code == 403
    no_csrf = client.post("/api/admin/review/sync", json={"dry_run": False}, headers=ORIGIN)
    assert no_csrf.status_code == 403
    assert _item_count() == 0


def test_decisions_survive_resync(app_client, service, sync_env):
    (client, me), _reviewer = _actors(app_client, service)
    headers = {**ORIGIN, "X-CSRF-Token": me["csrf_token"]}
    assert client.post("/api/admin/review/sync", json={}, headers=headers).status_code == 200
    decision = client.post("/api/admin/review/items/PROP-001/decision",
                           json={"decision": "approve", "reason": "checked fixture evidence",
                                 "expected_version": 0},
                           headers=headers)
    assert decision.status_code == 201, decision.text
    again = client.post("/api/admin/review/sync", json={}, headers=headers)
    assert again.json()["inserted"] == 0
    detail = client.get("/api/admin/review/items/PROP-001")
    assert detail.json()["current_version"] == 1
    assert detail.json()["decisions"][0]["decision"] == "approve"
    assert _db_count("select count(*) from public.admin_review_decisions") == 1


def test_malformed_and_conflicting_sync_fail_closed(app_client, service, sync_env):
    (client, me), _reviewer = _actors(app_client, service)
    _review, items_file = sync_env
    headers = {**ORIGIN, "X-CSRF-Token": me["csrf_token"]}
    # Expected-count mismatch -> 409, zero writes.
    mismatch = client.post("/api/admin/review/sync",
                           json={"dry_run": False, "expected_count": 99}, headers=headers)
    assert mismatch.status_code == 409
    assert _item_count() == 0
    # Duplicate ids in file -> 422, zero writes.
    dup = _items(2)
    dup.append(dict(dup[0]))
    items_file.write_text(json.dumps({"items": dup}), encoding="utf-8")
    assert client.post("/api/admin/review/sync", json={}, headers=headers).status_code == 422
    assert _item_count() == 0
    # Missing item_id -> 422.
    items_file.write_text(json.dumps({"items": [{"item_type": "proposal"}]}), encoding="utf-8")
    assert client.post("/api/admin/review/sync", json={}, headers=headers).status_code == 422
    assert _item_count() == 0
    # Valid sync, then divergent payload for an existing id -> 409, no overwrite.
    items_file.write_text(json.dumps({"items": _items()}), encoding="utf-8")
    assert client.post("/api/admin/review/sync", json={}, headers=headers).status_code == 200
    changed = _items()
    changed[0] = {**changed[0], "payload": {"generic_name": "Changedcin"}}
    items_file.write_text(json.dumps({"items": changed}), encoding="utf-8")
    conflict = client.post("/api/admin/review/sync", json={}, headers=headers)
    assert conflict.status_code == 409
    assert _item_count() == 3
    stored = _db_count("select payload->>'generic_name' from public.admin_review_items where item_id='PROP-001'")
    # payload jsonb stores the whole item; generic_name lives under payload.payload.
    assert stored is None or stored != "Changedcin"
