"""Phase 4.10 Stage C artifact lifecycle removal integration tests.

Env-gated on MEDIMIND_ADMIN_TEST_DATABASE_URL (disposable PostgreSQL only;
drops/recreates admin + artifact tables, applies migrations 47/48/49/491/
410). Storage is the local-filesystem test double in a temp directory.
The legacy-B7 end-to-end test additionally requires the real 965-byte B7
smoke PDF under the system temp dir (skipped when absent).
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
MIGRATIONS = [
    "20261212220000_phase47_admin_auth.sql",
    "20261212230000_phase48_review_workflow.sql",
    "20261212240000_phase49_evidence_artifacts.sql",
    "20261212250000_phase491_supabase_storage_provider.sql",
    "20261212260000_phase410_artifact_lifecycle.sql",
    "20261212270000_phase412_source_registry_provenance.sql",
    "20261212280000_phase413_artifact_replacement.sql",
]
ORIGIN = {"Origin": "http://localhost:5173"}
SUPER_PW = "SuperAdmin-Horse-9!"
USER_PW = "Reviewer-Horse-9!"
PDF_BYTES = b"%PDF-1.7\n% synthetic lifecycle test document\n"
PDF_SHA = hashlib.sha256(PDF_BYTES).hexdigest()
B7_PDF = Path(
    r"C:\Users\dusky\AppData\Local\Temp\kilo"
    r"\medimind-storage-smoke-test-cf23e3689bff514a.pdf"
)
LEGACY_B7_ID = "9c6d87a4-b0ef-4987-974e-90c26a2e4d62"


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
            cur.execute("drop function if exists public.evidence_artifact_events_append_only() cascade")
            cur.execute("drop function if exists public.admin_audit_logs_append_only() cascade")
            cur.execute("drop function if exists public.admin_review_decisions_append_only() cascade")
            for name in MIGRATIONS:
                cur.execute(
                    (ROOT / "supabase" / "migrations" / name).read_text(encoding="utf-8"))
    return AdminAuthService(DSN)


@pytest.fixture(scope="session")
def artifact_service(tmp_path_factory):
    from app.ingestion.artifacts import ArtifactService, LocalFilesystemStore

    root = tmp_path_factory.mktemp("artifact-lifecycle-store")
    store = LocalFilesystemStore(root)
    return ArtifactService(DSN, store), store, root


@pytest.fixture(autouse=True)
def clean(service, artifact_service):
    _svc, _store, root = artifact_service
    for path in root.rglob("*"):
        if path.is_file():
            path.unlink()
    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "truncate public.evidence_artifact_events, public.evidence_artifact_links,"
                " public.evidence_artifacts, public.source_licence_decisions,"
                " public.admin_review_decisions,"
                " public.admin_review_items, public.admin_sessions,"
                " public.admin_password_reset_tokens, public.admin_invitations,"
                " public.admin_user_roles, public.admin_users, public.admin_audit_logs cascade"
            )
    from app.admin.review_service import ReviewService

    ReviewService(DSN).sync_items([{
        "item_id": "PROP-001", "item_type": "proposal", "priority": 1,
        "tier_label": "", "reference_identifier": "PIB annexure p.1 S.No.1",
        "payload": {"generic_name": "Examplecin"},
    }])
    yield


@pytest.fixture()
def app_client(service, artifact_service):
    from fastapi.testclient import TestClient

    from app.admin.artifact_router import get_artifact_service
    from app.admin.router import get_admin_service
    from app.main import app

    svc, _, _ = artifact_service
    app.dependency_overrides[get_admin_service] = lambda: service
    app.dependency_overrides[get_artifact_service] = lambda: svc
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_admin_service, None)
        app.dependency_overrides.pop(get_artifact_service, None)


def _login(client, email, password):
    resp = client.post("/api/admin/auth/login", json={"email": email, "password": password}, headers=ORIGIN)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _actors(app_client, service):
    from fastapi.testclient import TestClient

    from app.main import app

    service.bootstrap_first_super_admin("root@example.org", SUPER_PW, "Root")
    actors = {"Super Admin": (app_client, _login(app_client, "root@example.org", SUPER_PW))}
    for role, suffix in [("Data Reviewer", "data410"), ("Auditor", "audit410")]:
        email = f"{suffix}@example.org"
        me = actors["Super Admin"][0].get("/api/admin/auth/me").json()
        created = actors["Super Admin"][0].post(
            "/api/admin/auth/invitations", json={"email": email, "roles": [role]},
            headers={**ORIGIN, "X-CSRF-Token": me["csrf_token"]},
        )
        assert created.status_code == 201, created.text
        fresh = TestClient(app)
        accepted = fresh.post("/api/admin/auth/accept-invitation",
                              json={"email": email, "token": created.json()["invitation_token"], "password": USER_PW},
                              headers=ORIGIN)
        assert accepted.status_code == 200, accepted.text
        actors[role] = (fresh, _login(fresh, email, USER_PW))
    actors["Super Admin"] = (actors["Super Admin"][0],
                             actors["Super Admin"][0].get("/api/admin/auth/me").json())
    return actors


def _upload(client, csrf, content=PDF_BYTES, filename="evidence.pdf", **fields):
    return client.post(
        "/api/admin/artifacts/upload",
        files={"file": (filename, content, "application/pdf")},
        data={k: v for k, v in fields.items()},
        headers={**ORIGIN, "X-CSRF-Token": csrf},
    )


def _sql(statement, params=()):
    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(statement, params)
            return cur.fetchall() if cur.description else []


def _inspect(client, csrf, aid):
    return client.post(f"/api/admin/artifacts/{aid}/removal/inspect",
                       headers={**ORIGIN, "X-CSRF-Token": csrf})


def _confirm(client, csrf, aid, operation_id, sha=PDF_SHA, phrase=None,
             reason="Stage C lifecycle test cleanup"):
    return client.post(
        f"/api/admin/artifacts/{aid}/removal/confirm",
        json={
            "expected_sha256": sha,
            "removal_operation_id": operation_id,
            "reason": reason,
            "confirmation_phrase": phrase if phrase is not None else f"REMOVE {aid}",
        },
        headers={**ORIGIN, "X-CSRF-Token": csrf},
    )


def test_synthetic_inspect_confirm_end_to_end(app_client, service, artifact_service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    uploaded = _upload(client, me["csrf_token"], purpose="synthetic_test")
    assert uploaded.status_code == 200, uploaded.text
    body = uploaded.json()
    aid = body["id"]
    assert body["artifact_purpose"] == "synthetic_test"
    assert body["lifecycle_status"] == "active"

    inspected = _inspect(client, me["csrf_token"], aid)
    assert inspected.status_code == 200, inspected.text
    info = inspected.json()
    assert info["eligible"] is True and info["blockers"] == []
    assert info["confirmation_phrase"] == f"REMOVE {aid}"
    assert "object_key" not in info
    operation_id = info["removal_operation_id"]
    # Idempotent re-inspect returns the same pending operation.
    again = _inspect(client, me["csrf_token"], aid).json()
    assert again["removal_operation_id"] == operation_id

    # Wrong phrase and wrong hash fail closed without mutations.
    assert _confirm(client, me["csrf_token"], aid, operation_id,
                    phrase="REMOVE something-else").status_code == 422
    assert _confirm(client, me["csrf_token"], aid, operation_id,
                    sha="f" * 64).status_code == 422
    assert client.get(f"/api/admin/artifacts/{aid}/content").status_code == 200

    confirmed = _confirm(client, me["csrf_token"], aid, operation_id)
    assert confirmed.status_code == 200, confirmed.text
    done = confirmed.json()
    assert done["lifecycle_status"] == "removed" and done["already_removed"] is False
    assert done["storage_absent"] is True

    _svc, store, _root = artifact_service
    key = _sql("select object_key from public.evidence_artifacts where id=%s", (aid,))[0][0]
    assert store.get(key) is None
    # Tombstone: retrieval refuses, verify does not resurrect.
    assert client.get(f"/api/admin/artifacts/{aid}/content").status_code == 404
    verified = client.post(f"/api/admin/artifacts/{aid}/verify",
                           headers={**ORIGIN, "X-CSRF-Token": me["csrf_token"]})
    assert verified.json()["lifecycle_status"] == "removed"
    # Linking a removed artifact is refused.
    linked = client.post(f"/api/admin/artifacts/{aid}/links",
                         json={"item_id": "PROP-001", "locator": "p.1"},
                         headers={**ORIGIN, "X-CSRF-Token": me["csrf_token"]})
    assert linked.status_code == 409
    # Replay with the same operation returns the prior result.
    replay = _confirm(client, me["csrf_token"], aid, operation_id)
    assert replay.status_code == 200 and replay.json()["already_removed"] is True
    # Auditable history retained (a 'retrieved' event from the content GET
    # above legitimately interleaves, so check the removal subsequence;
    # executed/verified share one transaction timestamp).
    types = [r[0] for r in _sql(
        "select event_type from public.evidence_artifact_events where artifact_id=%s"
        " order by created_at", (aid,))]
    removal_types = [t for t in types if t.startswith("removal_")]
    assert removal_types[0] == "removal_requested"
    assert set(removal_types) == {"removal_requested", "removal_executed",
                                  "removal_verified"}


def test_evidence_artifact_never_eligible(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    aid = _upload(client, me["csrf_token"]).json()["id"]  # default purpose=evidence
    info = _inspect(client, me["csrf_token"], aid).json()
    assert info["eligible"] is False
    assert "not_synthetic_test" in info["blockers"]
    assert info["removal_operation_id"] is None
    # Confirm without a successful inspect is a conflict.
    conflict = _confirm(client, me["csrf_token"], aid,
                        "12345678-1234-1234-1234-123456789abc")
    assert conflict.status_code == 409
    # Object untouched and still retrievable.
    assert client.get(f"/api/admin/artifacts/{aid}/content").status_code == 200


def test_linked_synthetic_is_blocked(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    aid = _upload(client, me["csrf_token"], purpose="synthetic_test").json()["id"]
    linked = client.post(f"/api/admin/artifacts/{aid}/links",
                         json={"item_id": "PROP-001", "locator": "p.1"},
                         headers={**ORIGIN, "X-CSRF-Token": me["csrf_token"]})
    assert linked.status_code == 200
    info = _inspect(client, me["csrf_token"], aid).json()
    assert info["eligible"] is False and info["link_count"] == 1
    assert "linked_to_review_items" in info["blockers"]


def test_removal_permission_and_csrf_enforced(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    aid = _upload(client, me["csrf_token"], purpose="synthetic_test").json()["id"]

    reviewer, rme = actors["Data Reviewer"]
    assert _inspect(reviewer, rme["csrf_token"], aid).status_code == 403
    auditor, ame = actors["Auditor"]
    assert _inspect(auditor, ame["csrf_token"], aid).status_code == 403
    assert _confirm(auditor, ame["csrf_token"], aid,
                    "12345678-1234-1234-1234-123456789abc").status_code == 403
    # Super Admin without CSRF, and from a foreign origin: refused.
    assert client.post(f"/api/admin/artifacts/{aid}/removal/inspect",
                       headers=ORIGIN).status_code == 403
    assert client.post(f"/api/admin/artifacts/{aid}/removal/inspect",
                       headers={"Origin": "https://evil.example",
                                "X-CSRF-Token": me["csrf_token"]}).status_code == 403

    from fastapi.testclient import TestClient
    from app.main import app

    assert TestClient(app).post(
        f"/api/admin/artifacts/{aid}/removal/inspect", headers=ORIGIN).status_code == 401


def test_upload_purpose_validation(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    assert _upload(client, me["csrf_token"], purpose="bogus").status_code == 422


def test_storage_failure_records_removal_failed_then_retry_succeeds(
        artifact_service, monkeypatch):
    from app.ingestion.artifacts import ArtifactStoreUnavailable

    svc, store, _root = artifact_service
    row = svc.upload(PDF_BYTES, "retry.pdf", None, purpose="synthetic_test")
    aid = row["id"]
    info = svc.inspect_removal(aid)
    assert info["eligible"] is True
    operation_id = info["removal_operation_id"]

    real_remove = store.remove

    def boom(key):
        raise ArtifactStoreUnavailable("simulated storage outage")

    monkeypatch.setattr(store, "remove", boom)
    with pytest.raises(ArtifactStoreUnavailable):
        svc.confirm_removal(
            aid, None, expected_sha256=PDF_SHA,
            removal_operation_id=operation_id, reason="retry test",
            confirmation_phrase=f"REMOVE {aid}")
    after = svc.get(aid)
    assert after["lifecycle_status"] == "removal_failed"
    assert store.exists(_sql(
        "select object_key from public.evidence_artifacts where id=%s", (aid,))[0][0])

    monkeypatch.setattr(store, "remove", real_remove)
    done = svc.confirm_removal(
        aid, None, expected_sha256=PDF_SHA,
        removal_operation_id=operation_id, reason="retry test",
        confirmation_phrase=f"REMOVE {aid}")
    assert done["lifecycle_status"] == "removed" and done["already_removed"] is False
    types = [r[0] for r in _sql(
        "select event_type from public.evidence_artifact_events where artifact_id=%s"
        " order by created_at", (aid,))]
    assert "removal_failed" in types


@pytest.mark.skipif(not B7_PDF.exists(), reason="B7 synthetic PDF fixture not present")
def test_legacy_b7_exact_exception_end_to_end(app_client, service, artifact_service):
    from app.ingestion.artifacts import (
        LEGACY_B7_FILENAME,
        LEGACY_B7_SHA256,
        LEGACY_B7_SIZE_BYTES,
    )

    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    content = B7_PDF.read_bytes()
    assert len(content) == LEGACY_B7_SIZE_BYTES
    assert hashlib.sha256(content).hexdigest() == LEGACY_B7_SHA256
    _svc, store, _root = artifact_service
    key = f"artifacts/{LEGACY_B7_SHA256}/12345678-1234-1234-1234-123456789abc"
    store.put(key, content)
    _sql(
        "insert into public.evidence_artifacts"
        " (id, sha256, original_filename, storage_provider, object_key, mime_type,"
        "  file_size_bytes, status, uploaded_by)"
        " values (%s,%s,%s,'supabase_storage',%s,'application/pdf',%s,'verified',null)",
        (LEGACY_B7_ID, LEGACY_B7_SHA256, LEGACY_B7_FILENAME, key, LEGACY_B7_SIZE_BYTES),
    )
    info = _inspect(client, me["csrf_token"], LEGACY_B7_ID)
    assert info.status_code == 200, info.text
    payload = info.json()
    assert payload["eligible"] is True and payload["is_legacy_b7_exception"] is True
    assert payload["artifact_purpose"] == "evidence"  # legacy row stays evidence
    confirmed = _confirm(client, me["csrf_token"], LEGACY_B7_ID,
                         payload["removal_operation_id"], sha=LEGACY_B7_SHA256,
                         reason="B7 cleanup after Stage C")
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["lifecycle_status"] == "removed"
    assert store.get(key) is None


def test_legacy_b7_mismatch_rejected(app_client, service, artifact_service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    _svc, store, _root = artifact_service
    key = "artifacts/" + "e" * 64 + "/12345678-1234-1234-1234-123456789abc"
    store.put(key, PDF_BYTES)
    # Correct legacy id/filename/sha but wrong size: exception must not apply.
    _sql(
        "insert into public.evidence_artifacts"
        " (id, sha256, original_filename, storage_provider, object_key, mime_type,"
        "  file_size_bytes, status)"
        " values (%s,%s,%s,'supabase_storage',%s,'application/pdf',966,'verified')",
        (LEGACY_B7_ID,
         "2dfe898f53119c2321d02facfe062fde259ab0a0739fd2d960a932752c384fdf",
         "medimind-storage-smoke-test-cf23e3689bff514a.pdf", key),
    )
    info = _inspect(client, me["csrf_token"], LEGACY_B7_ID).json()
    assert info["eligible"] is False and info["is_legacy_b7_exception"] is False
    assert "not_synthetic_test" in info["blockers"]
