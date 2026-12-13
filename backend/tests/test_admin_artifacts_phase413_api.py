"""Phase 4.13 evidence & storage API tests (filters/overview/replace).

Env-gated on MEDIMIND_ADMIN_TEST_DATABASE_URL (disposable PostgreSQL
only); storage is the local-filesystem test double. Migrations
47/48/49/491/410/412/413 are applied by the session fixture.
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
PDF_V1 = b"%PDF-1.7\n% phase413 evidence v1\n"
PDF_V2 = b"%PDF-1.7\n% phase413 evidence v2 corrected\n"
PDF_V3 = b"%PDF-1.7\n% phase413 evidence v3 corrected again\n"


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
            for name in MIGRATIONS:
                cur.execute((ROOT / "supabase" / "migrations" / name).read_text(encoding="utf-8"))
    return AdminAuthService(DSN)


@pytest.fixture(scope="session")
def artifact_service(tmp_path_factory):
    from app.ingestion.artifacts import ArtifactService, LocalFilesystemStore

    root = tmp_path_factory.mktemp("artifact-413-store")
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
            # TRUNCATE ... CASCADE via admin_users also empties public.sources
            # (registered_by FK). Re-seed the one source these tests use so
            # the source_id FK is satisfied (code registry validates names).
            cur.execute(
                "insert into public.sources"
                " (source_id, display_name, publisher, jurisdiction, source_type, usage)"
                " values ('pib_pmbjp', 'PIB PMBJP medicine-list annexure',"
                " 'Press Information Bureau, Government of India', 'IN', 'regulator', 'supported')"
                " on conflict (source_id) do nothing"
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


def _login(client_, email, password):
    resp = client_.post("/api/admin/auth/login", json={"email": email, "password": password}, headers=ORIGIN)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _actors(app_client, service):
    from fastapi.testclient import TestClient

    from app.main import app

    service.bootstrap_first_super_admin("root@example.org", SUPER_PW, "Root")
    actors = {"Super Admin": (app_client, _login(app_client, "root@example.org", SUPER_PW))}
    for role, suffix in [("Data Reviewer", "data413"), ("Auditor", "audit413")]:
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


def _csrf(client_):
    return client_.get("/api/admin/auth/me").json()["csrf_token"]


def _upload(client_, csrf, content=PDF_V1, filename="evidence-v1.pdf", **fields):
    return client_.post(
        "/api/admin/artifacts/upload",
        files={"file": (filename, content, "application/pdf")},
        data=fields,
        headers={**ORIGIN, "X-CSRF-Token": csrf},
    )


def _replace(client_, csrf, artifact_id, content=PDF_V2, filename="evidence-v2.pdf", **fields):
    data = {"reason": "corrected source scan"}
    data.update(fields)
    return client_.post(
        f"/api/admin/artifacts/{artifact_id}/replace",
        files={"file": (filename, content, "application/pdf")},
        data=data,
        headers={**ORIGIN, "X-CSRF-Token": csrf},
    )


def _sql(statement, params=()):
    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(statement, params)
            return cur.fetchall() if cur.description else []


def test_filters_search_and_overview(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    csrf = _csrf(client)
    up = _upload(client, csrf, source_organisation="PIB", document_title="Annexure One",
                 jurisdiction="IN", source_id="pib_pmbjp")
    assert up.status_code == 200, up.text
    aid = up.json()["id"]
    assert up.json()["source_id"] == "pib_pmbjp"

    by_search = client.get("/api/admin/artifacts", params={"search": "Annexure"}).json()
    assert by_search["total"] == 1 and by_search["artifacts"][0]["id"] == aid
    by_sha = client.get("/api/admin/artifacts", params={"search": up.json()["sha256"][:12]}).json()
    assert by_sha["total"] == 1
    by_jurisdiction = client.get("/api/admin/artifacts", params={"jurisdiction": "US"}).json()
    assert by_jurisdiction["total"] == 0
    by_purpose = client.get("/api/admin/artifacts", params={"purpose": "synthetic_test"}).json()
    assert by_purpose["total"] == 0
    by_lifecycle = client.get("/api/admin/artifacts", params={"lifecycle_status": "active"}).json()
    assert by_lifecycle["total"] == 1
    by_mime = client.get("/api/admin/artifacts", params={"mime_type": "text/csv"}).json()
    assert by_mime["total"] == 0
    assert "object_key" not in str(by_search)

    overview = client.get("/api/admin/artifacts/overview")
    assert overview.status_code == 200, overview.text
    body = overview.json()
    assert body["total"] == 1 and body["active_count"] == 1
    assert body["active_bytes"] == len(PDF_V1)
    assert body["bytes_basis"] == "database_recorded_file_size_bytes_not_provider_usage"
    assert body["by_jurisdiction"] == {"IN": 1}
    assert body["by_source"] == {"pib_pmbjp": 1}
    assert body["unresolved_source_count"] == 0
    assert body["pending_verification"] == 0
    assert "object_key" not in str(body)


def test_replace_creates_new_artifact_preserves_original_and_links(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    csrf = _csrf(client)
    aid = _upload(client, csrf, source_id="pib_pmbjp",
                  document_title="Original title").json()["id"]
    linked = client.post(f"/api/admin/artifacts/{aid}/links",
                         json={"item_id": "PROP-001", "locator": "p.1"},
                         headers={**ORIGIN, "X-CSRF-Token": csrf})
    assert linked.status_code == 200 and linked.json()["created"] is True

    replaced = _replace(client, csrf, aid)
    assert replaced.status_code == 200, replaced.text
    body = replaced.json()
    new_id = body["id"]
    assert new_id != aid
    assert body["replaces_artifact_id"] == aid
    assert body["sha256"] == hashlib.sha256(PDF_V2).hexdigest()
    assert body["status"] == "verified"
    assert body["source_id"] == "pib_pmbjp"  # copied provenance, recorded explicitly in test
    assert body["document_title"] == "Original title"
    assert "object_key" not in body

    # Original row + metadata untouched; link NOT redirected.
    original = client.get(f"/api/admin/artifacts/{aid}").json()
    assert original["sha256"] == hashlib.sha256(PDF_V1).hexdigest()
    assert original["lifecycle_status"] == "active"
    items = client.get("/api/admin/review/items/PROP-001/artifacts").json()["artifacts"]
    assert [a["id"] for a in items] == [aid]
    counts = _sql("select count(*) from public.evidence_artifact_links where artifact_id=%s", (new_id,))
    assert counts[0][0] == 0

    # Events on both sides.
    new_events = client.get(f"/api/admin/artifacts/{new_id}/events").json()["events"]
    assert any(e["event_type"] == "replaced" for e in new_events)
    old_events = client.get(f"/api/admin/artifacts/{aid}/events").json()["events"]
    assert any(e["event_type"] == "replaced_by" for e in old_events)

    # Versions chain from either side.
    chain = client.get(f"/api/admin/artifacts/{aid}/versions").json()["chain"]
    assert [c["id"] for c in chain] == [aid, new_id]
    chain2 = client.get(f"/api/admin/artifacts/{new_id}/versions").json()["chain"]
    assert [c["id"] for c in chain2] == [aid, new_id]
    assert "object_key" not in str(chain)

    # Second replacement extends the chain.
    third = _replace(client, _csrf(client), new_id, content=PDF_V3, filename="evidence-v3.pdf")
    assert third.status_code == 200, third.text
    chain3 = client.get(f"/api/admin/artifacts/{aid}/versions").json()["chain"]
    assert [c["id"] for c in chain3] == [aid, new_id, third.json()["id"]]

    overview = client.get("/api/admin/artifacts/overview").json()
    assert overview["total"] == 3
    assert overview["replacements"]["replaced_events"] == 2


def test_replace_guards_identical_missing_reason_and_permissions(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    csrf = _csrf(client)
    aid = _upload(client, csrf).json()["id"]

    identical = _replace(client, csrf, aid, content=PDF_V1, filename="same.pdf")
    assert identical.status_code == 409, identical.text

    no_reason = client.post(
        f"/api/admin/artifacts/{aid}/replace",
        files={"file": ("v2.pdf", PDF_V2, "application/pdf")},
        data={"reason": ""},
        headers={**ORIGIN, "X-CSRF-Token": _csrf(client)},
    )
    assert no_reason.status_code == 422, no_reason.text

    wrong_sha = _replace(client, _csrf(client), aid, expected_sha256="f" * 64)
    assert wrong_sha.status_code == 422

    # No CSRF -> 403. Wrong origin -> 403.
    no_csrf = client.post(
        f"/api/admin/artifacts/{aid}/replace",
        files={"file": ("v2.pdf", PDF_V2, "application/pdf")},
        data={"reason": "x"}, headers=ORIGIN)
    assert no_csrf.status_code == 403
    bad_origin = client.post(
        f"/api/admin/artifacts/{aid}/replace",
        files={"file": ("v2.pdf", PDF_V2, "application/pdf")},
        data={"reason": "x"},
        headers={"Origin": "https://evil.example", "X-CSRF-Token": _csrf(client)})
    assert bad_origin.status_code == 403

    # Non-Super-Admin roles lack artifacts.replace (Data Reviewer and Auditor).
    for role in ("Data Reviewer", "Auditor"):
        rc, _rme = actors[role]
        denied = _replace(rc, _csrf(rc), aid)
        assert denied.status_code == 403, (role, denied.text)

    # Unknown artifact -> 404; nothing new stored by failed attempts.
    missing = _replace(client, _csrf(client), "00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404
    total = _sql("select count(*) from public.evidence_artifacts")[0][0]
    assert total == 1


def test_replace_removed_artifact_conflicts(app_client, service, artifact_service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    csrf = _csrf(client)
    # Synthetic artifact removed via the Stage C flow, then replace must refuse.
    aid = _upload(client, csrf, content=PDF_V1, filename="synthetic.pdf",
                  purpose="synthetic_test").json()["id"]
    inspected = client.post(f"/api/admin/artifacts/{aid}/removal/inspect",
                            headers={**ORIGIN, "X-CSRF-Token": _csrf(client)})
    assert inspected.status_code == 200, inspected.text
    body = inspected.json()
    removed = client.post(
        f"/api/admin/artifacts/{aid}/removal/confirm",
        json={"expected_sha256": body["sha256"],
              "removal_operation_id": body["removal_operation_id"],
              "reason": "synthetic cleanup",
              "confirmation_phrase": body["confirmation_phrase"]},
        headers={**ORIGIN, "X-CSRF-Token": _csrf(client)},
    )
    assert removed.status_code == 200, removed.text
    attempt = _replace(client, _csrf(client), aid)
    assert attempt.status_code == 409, attempt.text


def test_anonymous_denied_overview_versions_events(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["Super Admin"]
    aid = _upload(client, _csrf(client)).json()["id"]

    from fastapi.testclient import TestClient

    from app.main import app

    anon = TestClient(app)
    assert anon.get("/api/admin/artifacts/overview").status_code == 401
    assert anon.get(f"/api/admin/artifacts/{aid}/versions").status_code == 401
    assert anon.get(f"/api/admin/artifacts/{aid}/events").status_code == 401
    # Auditor lacks evidence.view -> versions/events denied (403).
    auditor, _ = actors["Auditor"]
    assert auditor.get(f"/api/admin/artifacts/{aid}/versions").status_code == 403
    assert auditor.get(f"/api/admin/artifacts/{aid}/events").status_code == 403
    # Unknown artifact versions -> 404 for a permitted caller.
    assert client.get("/api/admin/artifacts/00000000-0000-0000-0000-000000000000/versions").status_code == 404
