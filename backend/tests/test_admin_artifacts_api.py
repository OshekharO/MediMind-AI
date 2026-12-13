"""Phase 4.9 evidence artifact API integration tests.

Env-gated on MEDIMIND_ADMIN_TEST_DATABASE_URL (disposable PostgreSQL only;
drops/recreates admin + artifact tables). Storage is the local-filesystem
test double in a temp directory — no buckets, no production anything.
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
M47 = ROOT / "supabase" / "migrations" / "20261212220000_phase47_admin_auth.sql"
M48 = ROOT / "supabase" / "migrations" / "20261212230000_phase48_review_workflow.sql"
M49 = ROOT / "supabase" / "migrations" / "20261212240000_phase49_evidence_artifacts.sql"
M491 = ROOT / "supabase" / "migrations" / "20261212250000_phase491_supabase_storage_provider.sql"
M410 = ROOT / "supabase" / "migrations" / "20261212260000_phase410_artifact_lifecycle.sql"
M412 = ROOT / "supabase" / "migrations" / "20261212270000_phase412_source_registry_provenance.sql"
M413 = ROOT / "supabase" / "migrations" / "20261212280000_phase413_artifact_replacement.sql"
ORIGIN = {"Origin": "http://localhost:5173"}
SUPER_PW = "SuperAdmin-Horse-9!"
USER_PW = "Reviewer-Horse-9!"
PDF_BYTES = b"%PDF-1.7\n% synthetic evidence document for tests\n"
PDF_SHA = hashlib.sha256(PDF_BYTES).hexdigest()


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
            cur.execute("drop function if exists public.source_licence_decisions_append_only() cascade")
            cur.execute(M47.read_text(encoding="utf-8"))
            cur.execute(M48.read_text(encoding="utf-8"))
            cur.execute(M49.read_text(encoding="utf-8"))
            cur.execute(M491.read_text(encoding="utf-8"))
            cur.execute(M410.read_text(encoding="utf-8"))
            cur.execute(M412.read_text(encoding="utf-8"))
            cur.execute(M413.read_text(encoding="utf-8"))
    return AdminAuthService(DSN)


@pytest.fixture(scope="session")
def artifact_service(tmp_path_factory):
    from app.ingestion.artifacts import ArtifactService, LocalFilesystemStore

    root = tmp_path_factory.mktemp("artifact-store")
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
    for role, suffix in [("Data Reviewer", "data49"), ("Auditor", "audit49")]:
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
    # Invitation POSTs rotate the Super Admin CSRF token on /me fetches;
    # refresh so callers use the current token.
    actors["Super Admin"] = (actors["Super Admin"][0],
                             actors["Super Admin"][0].get("/api/admin/auth/me").json())
    return actors


def _upload(client, csrf, content=PDF_BYTES, filename="evidence.pdf", **fields):
    data = {k: v for k, v in fields.items()}
    return client.post(
        "/api/admin/artifacts/upload",
        files={"file": (filename, content, "application/pdf")},
        data=data,
        headers={**ORIGIN, "X-CSRF-Token": csrf},
    )


def _sql(statement, params=()):
    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(statement, params)
            return cur.fetchall() if cur.description else []


def test_upload_success_verified_and_idempotent(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    resp = _upload(client, me["csrf_token"], source_organisation="CDSCO, Government of India",
                   document_title="Synthetic evidence", jurisdiction="IN")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "verified" and body["created"] is True
    assert body["sha256"] == PDF_SHA
    assert "object_key" not in body
    again = _upload(client, me["csrf_token"])
    assert again.json()["created"] is False and again.json()["id"] == body["id"]


def test_upload_hash_mismatch_flagged_not_verified(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    resp = _upload(client, me["csrf_token"], expected_sha256="f" * 64)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "hash_mismatch"


def test_upload_rejects_unsupported_and_html(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    assert _upload(client, me["csrf_token"], content=b"MZ\x90\x00exe", filename="evil.pdf").status_code == 422
    assert _upload(client, me["csrf_token"], content=b"<html>hi</html>", filename="page.txt").status_code == 422


def test_upload_requires_sources_manage_and_csrf(app_client, service):
    actors = _actors(app_client, service)
    reviewer, rme = actors["Data Reviewer"]
    assert _upload(reviewer, rme["csrf_token"]).status_code == 403
    client, me = actors["Super Admin"]
    no_csrf = client.post("/api/admin/artifacts/upload",
                          files={"file": ("e.pdf", PDF_BYTES, "application/pdf")}, headers=ORIGIN)
    assert no_csrf.status_code == 403
    bad_origin = client.post("/api/admin/artifacts/upload",
                             files={"file": ("e.pdf", PDF_BYTES, "application/pdf")},
                             headers={"Origin": "https://evil.example", "X-CSRF-Token": me["csrf_token"]})
    assert bad_origin.status_code == 403


def test_content_delivery_headers_and_auth(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    aid = _upload(client, me["csrf_token"], filename="../../etc/passwd.pdf").json()["id"]
    resp = client.get(f"/api/admin/artifacts/{aid}/content")
    assert resp.status_code == 200 and resp.content == PDF_BYTES
    assert resp.headers["content-disposition"].startswith("inline")
    assert "passwd.pdf" in resp.headers["content-disposition"]
    assert "../" not in resp.headers["content-disposition"]
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["cache-control"] == "private, no-store"
    assert resp.headers["etag"] == f'"{PDF_SHA}"'

    from fastapi.testclient import TestClient
    from app.main import app

    assert TestClient(app).get(f"/api/admin/artifacts/{aid}/content").status_code == 401
    # Auditor holds records.view/audit.view only — evidence.view is Data
    # Reviewer/Super Admin territory, so the Auditor is correctly denied.
    auditor, _ = actors["Auditor"]
    assert auditor.get(f"/api/admin/artifacts/{aid}/content").status_code == 403
    reviewer, _ = actors["Data Reviewer"]
    assert reviewer.get(f"/api/admin/artifacts/{aid}/content").status_code == 200


def test_verify_and_corruption_and_missing(app_client, service, artifact_service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    aid = _upload(client, me["csrf_token"]).json()["id"]
    svc, store, root = artifact_service
    key = _sql("select object_key from public.evidence_artifacts where id=%s", (aid,))[0][0]
    # Corrupt the stored object: content must fail closed, verify must flag.
    (root / key).write_bytes(b"%PDF-1.7 tampered")
    assert client.get(f"/api/admin/artifacts/{aid}/content").status_code == 409
    verified = client.post(f"/api/admin/artifacts/{aid}/verify",
                           headers={**ORIGIN, "X-CSRF-Token": me["csrf_token"]})
    assert verified.json()["status"] == "hash_mismatch"
    # Restore, then remove: missing handling on both paths.
    (root / key).unlink()
    store.put(key, PDF_BYTES)
    (root / key).unlink()
    assert client.get(f"/api/admin/artifacts/{aid}/content").status_code == 404
    verified2 = client.post(f"/api/admin/artifacts/{aid}/verify",
                            headers={**ORIGIN, "X-CSRF-Token": me["csrf_token"]})
    assert verified2.json()["status"] == "missing"
    report = client.get("/api/admin/artifacts/report").json()
    assert len(report["missing"]) == 1


def test_link_and_item_artifacts(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    aid = _upload(client, me["csrf_token"]).json()["id"]
    linked = client.post(f"/api/admin/artifacts/{aid}/links",
                         json={"item_id": "PROP-001", "locator": "p.1"},
                         headers={**ORIGIN, "X-CSRF-Token": me["csrf_token"]})
    assert linked.status_code == 200 and linked.json()["created"] is True
    bad = client.post(f"/api/admin/artifacts/{aid}/links",
                      json={"item_id": "NOPE-404", "locator": ""},
                      headers={**ORIGIN, "X-CSRF-Token": me["csrf_token"]})
    assert bad.status_code == 404
    listing = client.get("/api/admin/review/items/PROP-001/artifacts").json()
    assert listing["artifacts"][0]["id"] == aid and listing["artifacts"][0]["locator"] == "p.1"
    assert "object_key" not in listing["artifacts"][0]


def test_events_and_no_secrets(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    aid = _upload(client, me["csrf_token"]).json()["id"]
    client.get(f"/api/admin/artifacts/{aid}/content?disposition=attachment")
    types = [r[0] for r in _sql(
        "select event_type from public.evidence_artifact_events order by created_at")]
    assert "uploaded" in types and "downloaded" in types
    meta = client.get(f"/api/admin/artifacts/{aid}")
    assert SUPER_PW not in meta.text and "object_key" not in meta.text
    assert me["csrf_token"] not in meta.text


def test_reconcile_service(artifact_service):
    svc, store, root = artifact_service
    row = svc.upload(PDF_BYTES, "doc.pdf", None)
    key = _sql("select object_key from public.evidence_artifacts where id=%s", (row["id"],))[0][0]
    ok = svc.reconcile()
    assert ok["missing_in_store"] == [] and ok["orphans_in_store"] == []
    (root / key).unlink()
    gone = svc.reconcile()
    assert gone["missing_in_store"] == [row["id"]]


def test_upload_over_64kib_security_and_idempotency_unchanged(app_client, service):
    # Phase 4.10 Stage D remediation: a >64 KiB file passes the (now
    # upload-exempt) body-limit middleware, then the unchanged gates
    # apply — session auth, sources.manage, CSRF, Origin, expected
    # SHA-256, duplicate-content idempotency.
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    large = b"%PDF-1.7\n" + b"x" * 70_000
    large_sha = hashlib.sha256(large).hexdigest()

    reviewer, rme = actors["Data Reviewer"]
    assert _upload(reviewer, rme["csrf_token"], content=large,
                   filename="large.pdf").status_code == 403

    no_csrf = client.post("/api/admin/artifacts/upload",
                          files={"file": ("large.pdf", large, "application/pdf")},
                          headers=ORIGIN)
    assert no_csrf.status_code == 403
    bad_origin = client.post("/api/admin/artifacts/upload",
                             files={"file": ("large.pdf", large, "application/pdf")},
                             headers={"Origin": "https://evil.example",
                                      "X-CSRF-Token": me["csrf_token"]})
    assert bad_origin.status_code == 403

    from fastapi.testclient import TestClient
    from app.main import app

    assert _upload(TestClient(app), "unused", content=large,
                   filename="large.pdf").status_code == 401

    resp = _upload(client, me["csrf_token"], content=large, filename="large.pdf",
                   expected_sha256=large_sha, source_organisation="CDSCO, Government of India",
                   document_title="Large synthetic evidence", jurisdiction="IN")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "verified" and body["created"] is True
    assert body["sha256"] == large_sha and body["file_size_bytes"] == len(large)

    again = _upload(client, me["csrf_token"], content=large, filename="large.pdf",
                    expected_sha256=large_sha)
    assert again.status_code == 200, again.text
    assert again.json()["created"] is False and again.json()["id"] == body["id"]


def test_upload_handler_bounds_independent_of_middleware_ceiling(app_client, service, artifact_service):
    # Handler-level validation still binds the ACTUAL file against the
    # service ceiling even when the whole multipart body is far below
    # the middleware upload ceiling (25 MiB + 64 KiB here): exact-max
    # passes, max+1 is a 422 with nothing stored, and the bounded form
    # fields / filename reject oversized metadata with 422.
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    _svc_default, store, _root = artifact_service

    from app.admin.artifact_router import get_artifact_service
    from app.ingestion.artifacts import ArtifactService
    from app.main import app as fastapi_app

    small = ArtifactService(DSN, store, max_bytes=70_000)
    previous = fastapi_app.dependency_overrides.get(get_artifact_service)
    fastapi_app.dependency_overrides[get_artifact_service] = lambda: small
    try:
        prefix = b"%PDF-1.7\n"
        exact = prefix + b"x" * (70_000 - len(prefix))
        assert len(exact) == 70_000
        resp = _upload(client, me["csrf_token"], content=exact, filename="exact.pdf")
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "verified"
        assert resp.json()["file_size_bytes"] == 70_000

        over = exact + b"y"
        over_sha = hashlib.sha256(over).hexdigest()
        rejected = _upload(client, me["csrf_token"], content=over, filename="over.pdf")
        assert rejected.status_code == 422, rejected.text
        stored = _sql("select count(*) from public.evidence_artifacts where sha256=%s",
                      (over_sha,))[0][0]
        assert stored == 0

        long_title = _upload(client, me["csrf_token"],
                             content=b"%PDF-1.7\nsmall evidence", filename="small.pdf",
                             document_title="t" * 3000)
        assert long_title.status_code == 422, long_title.text

        long_name = _upload(client, me["csrf_token"],
                            content=b"%PDF-1.7\ndocument", filename="a" * 1030 + ".pdf")
        assert long_name.status_code == 422, long_name.text
    finally:
        if previous is None:
            fastapi_app.dependency_overrides.pop(get_artifact_service, None)
        else:
            fastapi_app.dependency_overrides[get_artifact_service] = previous
