"""Phase 4.12 sources/licence/staging API integration tests.

Env-gated on MEDIMIND_ADMIN_TEST_DATABASE_URL (disposable PostgreSQL
only; drops/recreates admin + artifact + source tables, applies
migrations 47/48/49/491/410/412). Storage is the local-filesystem test
double. NEVER point at production.
"""

import hashlib
import os
from pathlib import Path

import psycopg
import pytest

from app.ingestion.source_registry import list_sources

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
    "20261212290000_phase416_independent_source_licence_review.sql",
]
ORIGIN = {"Origin": "http://localhost:5173"}
SUPER_PW = "SuperAdmin-Horse-9!"
USER_PW = "Reviewer-Horse-9!"
PDF_BYTES = b"%PDF-1.7\n% synthetic phase412 source test document\n"
PDF_SHA = hashlib.sha256(PDF_BYTES).hexdigest()
B7_ID = "9c6d87a4-b0ef-4987-974e-90c26a2e4d62"
B7_SHA = "2dfe898f53119c2321d02facfe062fde259ab0a0739fd2d960a932752c384fdf"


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


@pytest.fixture(scope="session")
def artifact_service(tmp_path_factory):
    from app.ingestion.artifacts import ArtifactService, LocalFilesystemStore

    root = tmp_path_factory.mktemp("phase412-store")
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
                " public.admin_review_decisions, public.admin_review_items,"
                " public.admin_sessions, public.admin_password_reset_tokens,"
                " public.admin_invitations, public.admin_user_roles,"
                " public.admin_users, public.admin_audit_logs cascade"
            )
            # TRUNCATE ... CASCADE via admin_users also empties public.sources
            # (registered_by FK). Re-seed from the code registry (identical
            # content to migration 18's seed; the migration seed itself is
            # verified by scripts/rehearse_postgres.py).
            from app.ingestion.source_registry import list_sources

            for d in list_sources():
                cur.execute(
                    "insert into public.sources"
                    " (source_id, display_name, publisher, jurisdiction, source_type,"
                    "  usage, licence_basis, formats, homepage, canonical_url, notes)"
                    " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
                    " on conflict (source_id) do nothing",
                    (d.source_id, d.display_name, d.publisher, d.jurisdiction,
                     d.source_type, d.usage, d.licence_basis, list(d.formats),
                     d.homepage, d.homepage, d.notes),
                )
    yield


@pytest.fixture()
def app_client(service, artifact_service):
    from fastapi.testclient import TestClient

    from app.admin.artifact_router import get_artifact_service
    from app.admin.review_router import get_source_service
    from app.admin.router import get_admin_service
    from app.admin.source_service import SourceService
    from app.main import app

    svc, _, _ = artifact_service
    app.dependency_overrides[get_admin_service] = lambda: service
    app.dependency_overrides[get_artifact_service] = lambda: svc
    app.dependency_overrides[get_source_service] = lambda: SourceService(DSN)
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_admin_service, None)
        app.dependency_overrides.pop(get_artifact_service, None)
        app.dependency_overrides.pop(get_source_service, None)


def _login(client, email, password):
    resp = client.post("/api/admin/auth/login", json={"email": email, "password": password}, headers=ORIGIN)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _invite(app_client, service, email, role):
    from fastapi.testclient import TestClient

    from app.main import app

    root = app_client.get("/api/admin/auth/me")
    assert root.status_code == 200, root.text
    created = app_client.post(
        "/api/admin/auth/invitations", json={"email": email, "roles": [role]},
        headers={**ORIGIN, "X-CSRF-Token": root.json()["csrf_token"]},
    )
    assert created.status_code == 201, created.text
    fresh = TestClient(app)
    accepted = fresh.post("/api/admin/auth/accept-invitation",
                          json={"email": email, "token": created.json()["invitation_token"], "password": USER_PW},
                          headers=ORIGIN)
    assert accepted.status_code == 200, accepted.text
    return fresh, _login(fresh, email, USER_PW)


def _actors(app_client, service):
    service.bootstrap_first_super_admin("root@example.org", SUPER_PW, "Root")
    root_client = app_client
    root_me = _login(root_client, "root@example.org", SUPER_PW)
    second_client, second_me = _invite(root_client, service, "second@example.org", "Super Admin")
    reviewer_client, reviewer_me = _invite(root_client, service, "data412@example.org", "Data Reviewer")
    # Refresh root CSRF after invitation rotations.
    root_me = root_client.get("/api/admin/auth/me").json()
    return {
        "root": (root_client, root_me),
        "second": (second_client, second_me),
        "reviewer": (reviewer_client, reviewer_me),
    }


def _upload(client, csrf, **fields):
    data = {k: str(v) for k, v in fields.items()}
    return client.post(
        "/api/admin/artifacts/upload",
        files={"file": ("evidence.pdf", PDF_BYTES, "application/pdf")},
        data=data,
        headers={**ORIGIN, "X-CSRF-Token": csrf},
    )


def _sql(statement, params=()):
    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(statement, params)
            return cur.fetchall() if cur.description else []


def test_sources_enriched_23_pending_licences(app_client, service):
    actors = _actors(app_client, service)
    client, _me = actors["root"]
    resp = client.get("/api/admin/sources")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # Registry-derived counts (Phase 4.50): canonical registry is 33
    # sources since Phase 4.46; derive instead of hardcoding.
    assert body["total"] == len(list_sources())
    by_id = {s["source_id"]: s for s in body["sources"]}
    assert by_id["who_eml_2025"]["jurisdiction"] == "GLOBAL"
    assert by_id["ema_medicines"]["jurisdiction"] == "EU"
    assert by_id["dailymed_spl"]["jurisdiction"] == "US"
    assert by_id["gujarat_edl"]["identity_licence_status"] == "pending"
    assert by_id["gujarat_edl"]["licence_by_scope"]["identity_only"]["decision"] == "pending"
    assert by_id["gujarat_edl"]["artifact_count"] == 0
    assert body["unresolved_artifact_count"] == 0
    assert len(body["eligibility_blockers"]) == len(
        [s for s in list_sources() if s.usage != "supported"])
    assert len(body["licence_blockers"]) == len(list_sources())


def test_sources_anonymous_401(app_client, service):
    from fastapi.testclient import TestClient

    from app.main import app

    assert TestClient(app).get("/api/admin/sources").status_code == 401


def test_assign_source_flow_idempotent_and_audited(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["root"]
    up = _upload(client, me["csrf_token"])
    assert up.status_code == 200, up.text
    aid = up.json()["id"]
    assert up.json()["source_id"] is None
    headers = {**ORIGIN, "X-CSRF-Token": me["csrf_token"]}
    # No reason -> 422 (controlled resolution).
    refused = client.post(f"/api/admin/artifacts/{aid}/source",
                          json={"source_id": "gujarat_edl", "reason": ""}, headers=headers)
    assert refused.status_code == 422, refused.text
    assigned = client.post(f"/api/admin/artifacts/{aid}/source",
                           json={"source_id": "gujarat_edl", "reason": "Phase 4.4 manifest match"},
                           headers=headers)
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["assigned"] is True
    assert assigned.json()["previous_source_id"] is None
    assert assigned.json()["source_id"] == "gujarat_edl"
    # Idempotent replay.
    replay = client.post(f"/api/admin/artifacts/{aid}/source",
                         json={"source_id": "gujarat_edl", "reason": "again"}, headers=headers)
    assert replay.json()["idempotent_replay"] is True
    assert replay.json()["assigned"] is False
    # Change requires reason; previous value recorded in the event.
    changed = client.post(f"/api/admin/artifacts/{aid}/source",
                          json={"source_id": "delhi_eml", "reason": "correction: wrong manifest row"},
                          headers=headers)
    assert changed.json()["previous_source_id"] == "gujarat_edl"
    events = _sql("select detail from public.evidence_artifact_events"
                  " where artifact_id=%s and event_type='source_assigned' order by created_at", (aid,))
    assert len(events) == 2
    assert events[1][0]["previous_source_id"] == "gujarat_edl"


def test_assign_source_rejections(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["root"]
    aid = _upload(client, me["csrf_token"]).json()["id"]
    headers = {**ORIGIN, "X-CSRF-Token": me["csrf_token"]}
    unknown = client.post(f"/api/admin/artifacts/{aid}/source",
                          json={"source_id": "bogus_source", "reason": "x"}, headers=headers)
    assert unknown.status_code == 422
    no_csrf = client.post(f"/api/admin/artifacts/{aid}/source",
                          json={"source_id": "nlem", "reason": "x"}, headers=ORIGIN)
    assert no_csrf.status_code == 403
    reviewer, rme = actors["reviewer"]
    # Permission-scope audit (Phase 4.16): the Data Reviewer holds the
    # dedicated licence-review permission, NOT `sources.manage`, so
    # artifact-to-source assignment stays denied (403).
    denied = reviewer.post(f"/api/admin/artifacts/{aid}/source",
                           json={"source_id": "nlem", "reason": "x"},
                           headers={**ORIGIN, "X-CSRF-Token": rme["csrf_token"]})
    assert denied.status_code == 403
    missing = client.post("/api/admin/artifacts/00000000-0000-0000-0000-000000000000/source",
                          json={"source_id": "nlem", "reason": "x"}, headers=headers)
    assert missing.status_code == 404


def test_b7_tombstone_preserved_and_unassignable(app_client, service):
    actors = _actors(app_client, service)
    root_id = _sql("select id from public.admin_users where email='root@example.org'")[0][0]
    _sql(
        "insert into public.evidence_artifacts"
        " (id, sha256, original_filename, storage_provider, object_key, mime_type,"
        "  file_size_bytes, status, uploaded_by, lifecycle_status)"
        " values (%s,%s,'medimind-storage-smoke-test-cf23e3689bff514a.pdf','supabase_storage',"
        " 'artifacts/b7/key','application/pdf',965,'verified',%s,'removed')",
        (B7_ID, B7_SHA, root_id),
    )
    client, me = actors["root"]
    resp = client.post(f"/api/admin/artifacts/{B7_ID}/source",
                       json={"source_id": "pib_pmbjp", "reason": "tempting"},
                       headers={**ORIGIN, "X-CSRF-Token": me["csrf_token"]})
    assert resp.status_code == 409
    row = _sql("select source_id, sha256, lifecycle_status from public.evidence_artifacts where id=%s",
               (B7_ID,))[0]
    assert row == (None, B7_SHA, "removed")


def test_licence_decision_self_approval_blocked_second_admin_decides(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["root"]
    up = _upload(client, me["csrf_token"], source_id="gujarat_edl")
    assert up.status_code == 200, up.text
    assert up.json()["source_id"] == "gujarat_edl"
    payload = {"scope": "identity_only", "decision": "permitted",
               "evidence_reference": "GMSCL licence letter ref (test fixture)",
               "reason": "Reviewed terms; identity use permitted."}
    blocked = client.post("/api/admin/sources/gujarat_edl/licence-decisions",
                          json=payload, headers={**ORIGIN, "X-CSRF-Token": me["csrf_token"]})
    assert blocked.status_code == 409, blocked.text
    second, sme = actors["second"]
    decided = second.post("/api/admin/sources/gujarat_edl/licence-decisions",
                          json=payload, headers={**ORIGIN, "X-CSRF-Token": sme["csrf_token"]})
    assert decided.status_code == 201, decided.text
    assert decided.json()["reviewer_email"] == "second@example.org"
    history = client.get("/api/admin/sources/gujarat_edl/licence-decisions")
    assert history.status_code == 200
    assert len(history.json()["decisions"]) == 1
    sources = client.get("/api/admin/sources").json()
    gujarat = [s for s in sources["sources"] if s["source_id"] == "gujarat_edl"][0]
    assert gujarat["identity_licence_status"] == "permitted"
    assert gujarat["artifact_count"] == 1


def test_licence_decision_validation_and_permissions(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["root"]
    base = {"scope": "identity_only", "decision": "permitted",
            "evidence_reference": "ev", "reason": "why"}
    headers = {**ORIGIN, "X-CSRF-Token": me["csrf_token"]}
    assert client.post("/api/admin/sources/nppa_prices/licence-decisions",
                       json={**base, "evidence_reference": " "}, headers=headers).status_code == 422
    assert client.post("/api/admin/sources/nppa_prices/licence-decisions",
                       json={**base, "scope": "bogus"}, headers=headers).status_code == 422
    assert client.post("/api/admin/sources/nppa_prices/licence-decisions",
                       json={**base, "decision": "maybe"}, headers=headers).status_code == 422
    assert client.post("/api/admin/sources/bogus_source/licence-decisions",
                       json=base, headers=headers).status_code == 404
    reviewer, rme = actors["reviewer"]
    # Phase 4.16 (migration 20): the Data Reviewer holds the dedicated
    # `sources.licence.review` permission (NOT `sources.manage`) and,
    # having neither registered nor uploaded this source, decides
    # independently (201).
    decided = reviewer.post("/api/admin/sources/nppa_prices/licence-decisions",
                            json=base, headers={**ORIGIN, "X-CSRF-Token": rme["csrf_token"]})
    assert decided.status_code == 201, decided.text
    assert decided.json()["reviewer_email"] == "data412@example.org"
    assert client.post("/api/admin/sources/nppa_prices/licence-decisions",
                       json=base, headers=ORIGIN).status_code == 403


def test_duplicate_upload_never_repoints_source(artifact_service):
    svc, _store, _root = artifact_service
    first = svc.upload(PDF_BYTES, "evidence.pdf", None, source_id="nlem")
    assert first["created"] is True and first["source_id"] == "nlem"
    again = svc.upload(PDF_BYTES, "evidence.pdf", None, source_id="pib_pmbjp")
    assert again["created"] is False
    assert again["source_id"] == "nlem"


def test_staging_readiness_blockers_then_eligible(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["root"]
    aid = _upload(client, me["csrf_token"]).json()["id"]
    client.post(f"/api/admin/artifacts/{aid}/source",
                json={"source_id": "pib_pmbjp", "reason": "manifest match"},
                headers={**ORIGIN, "X-CSRF-Token": me["csrf_token"]})
    before = client.get(f"/api/admin/sources/pib_pmbjp/staging-readiness?artifact_id={aid}")
    assert before.status_code == 200, before.text
    body = before.json()
    assert body["eligible"] is False
    assert "identity_licence_not_permitted" in body["blockers"]
    assert "operator_action_missing" in body["blockers"]
    assert "provenance_incomplete" in body["blockers"]
    second, sme = actors["second"]
    decided = second.post("/api/admin/sources/pib_pmbjp/licence-decisions",
                          json={"scope": "identity_only", "decision": "permitted",
                                "evidence_reference": "PIB reuse policy (test)",
                                "reason": "Identity-only pilot permitted."},
                          headers={**ORIGIN, "X-CSRF-Token": sme["csrf_token"]})
    assert decided.status_code == 201, decided.text
    after = client.get(
        f"/api/admin/sources/pib_pmbjp/staging-readiness?artifact_id={aid}"
        "&operator_action=operator:stage-run-1&provenance_complete=true")
    assert after.json()["eligible"] is True, after.text
    assert after.json()["blockers"] == []


def test_report_counts_by_source_and_unresolved(app_client, service):
    actors = _actors(app_client, service)
    client, me = actors["root"]
    aid = _upload(client, me["csrf_token"]).json()["id"]
    report = client.get("/api/admin/artifacts/report").json()
    assert report["unresolved_source_count"] == 1
    assert "nlem" not in report["by_source"]
    client.post(f"/api/admin/artifacts/{aid}/source",
                json={"source_id": "nlem", "reason": "manifest match"},
                headers={**ORIGIN, "X-CSRF-Token": me["csrf_token"]})
    report = client.get("/api/admin/artifacts/report").json()
    assert report["unresolved_source_count"] == 0
    assert report["by_source"] == {"nlem": 1}


# --- Phase 4.16: independent source licence review ---------------------------


def test_phase416_data_reviewer_independent_root_uploader_blocked(app_client, service):
    actors = _actors(app_client, service)
    root, rme_root = actors["root"]
    reviewer, rme = actors["reviewer"]
    up = _upload(root, rme_root["csrf_token"], source_id="gujarat_edl")
    assert up.status_code == 200, up.text

    root_view = {s["source_id"]: s for s in root.get("/api/admin/sources").json()["sources"]}
    assert root_view["gujarat_edl"]["licence_self_approval_blocked"] is True
    assert root_view["gujarat_edl"]["artifacts"][0]["sha256"] == PDF_SHA

    reviewer_view = {s["source_id"]: s for s in reviewer.get("/api/admin/sources").json()["sources"]}
    assert reviewer_view["gujarat_edl"]["licence_self_approval_blocked"] is False

    payload = {"scope": "identity_only", "decision": "permitted",
               "evidence_reference": "GMSCL EDL reuse terms (test fixture)",
               "reason": "Independent review: identity-only use permitted."}
    blocked = root.post("/api/admin/sources/gujarat_edl/licence-decisions", json=payload,
                        headers={**ORIGIN, "X-CSRF-Token": rme_root["csrf_token"]})
    assert blocked.status_code == 409, blocked.text
    decided = reviewer.post("/api/admin/sources/gujarat_edl/licence-decisions", json=payload,
                            headers={**ORIGIN, "X-CSRF-Token": rme["csrf_token"]})
    assert decided.status_code == 201, decided.text
    assert decided.json()["reviewer_email"] == "data412@example.org"
    after = {s["source_id"]: s for s in reviewer.get("/api/admin/sources").json()["sources"]}
    assert after["gujarat_edl"]["identity_licence_status"] == "permitted"


def test_phase416_restricted_deferred_scopes_and_append_only_history(app_client, service):
    actors = _actors(app_client, service)
    reviewer, rme = actors["reviewer"]
    headers = {**ORIGIN, "X-CSRF-Token": rme["csrf_token"]}
    base = {"evidence_reference": "NLEM host policy page (test fixture)", "reason": "Independent review."}

    missing = reviewer.post("/api/admin/sources/nlem/licence-decisions",
                            json={**base, "scope": "identity_only",
                                  "decision": "permitted_with_restrictions"}, headers=headers)
    assert missing.status_code == 422, missing.text
    restricted = reviewer.post("/api/admin/sources/nlem/licence-decisions",
                               json={**base, "scope": "identity_only",
                                     "decision": "permitted_with_restrictions",
                                     "restrictions": "internal review only; no redistribution"},
                               headers=headers)
    assert restricted.status_code == 201, restricted.text
    stray = reviewer.post("/api/admin/sources/nlem/licence-decisions",
                          json={**base, "scope": "store", "decision": "permitted",
                                "restrictions": "stray"}, headers=headers)
    assert stray.status_code == 422, stray.text
    deferred = reviewer.post("/api/admin/sources/nlem/licence-decisions",
                             json={**base, "scope": "clinical_claims", "decision": "deferred",
                                   "reason": "Awaiting written MoHFW clarification."}, headers=headers)
    assert deferred.status_code == 201, deferred.text
    stored = reviewer.post("/api/admin/sources/nlem/licence-decisions",
                           json={**base, "scope": "store", "decision": "permitted"}, headers=headers)
    assert stored.status_code == 201, stored.text

    nlem = {s["source_id"]: s
            for s in reviewer.get("/api/admin/sources").json()["sources"]}["nlem"]
    # Scope independence: each scope carries its own latest decision.
    assert nlem["licence_by_scope"]["identity_only"]["decision"] == "permitted_with_restrictions"
    assert nlem["licence_by_scope"]["identity_only"]["restrictions"] == "internal review only; no redistribution"
    assert nlem["licence_by_scope"]["clinical_claims"]["decision"] == "deferred"
    assert nlem["licence_by_scope"]["store"]["decision"] == "permitted"
    assert nlem["identity_licence_status"] == "permitted_with_restrictions"

    readiness = reviewer.get("/api/admin/sources/nlem/staging-readiness").json()
    assert "identity_licence_not_permitted" in readiness["blockers"]

    history = reviewer.get("/api/admin/sources/nlem/licence-decisions").json()["decisions"]
    assert [d["scope"] for d in history] == ["store", "clinical_claims", "identity_only"]
    assert history[0]["restrictions"] is None
    assert history[-1]["restrictions"] == "internal review only; no redistribution"

    # Append-only: UPDATE/DELETE are refused by trigger.
    with pytest.raises(Exception):
        _sql("update public.source_licence_decisions set decision='permitted'")
    with pytest.raises(Exception):
        _sql("delete from public.source_licence_decisions")
    audits = _sql("select count(*) from public.admin_audit_logs"
                  " where event_type='source_licence_decision'")
    assert audits[0][0] == 3


def test_phase416_enriched_artifact_provenance_fields(app_client, service):
    actors = _actors(app_client, service)
    root, rme = actors["root"]
    up = _upload(root, rme["csrf_token"], source_id="gujarat_edl",
                 document_title="GMSCL EDL 2025-26 (test)", publication_date="2025-04-01")
    assert up.status_code == 200, up.text
    gujarat = {s["source_id"]: s
               for s in root.get("/api/admin/sources").json()["sources"]}["gujarat_edl"]
    assert len(gujarat["artifacts"]) == 1
    art = gujarat["artifacts"][0]
    assert art["original_filename"] == "evidence.pdf"
    assert art["mime_type"] == "application/pdf"
    assert art["sha256"] == PDF_SHA
    assert art["file_size_bytes"] == len(PDF_BYTES)
    assert art["publication_date"] == "2025-04-01"
    assert art["document_title"] == "GMSCL EDL 2025-26 (test)"


def test_phase416_licence_review_permission_scope(app_client, service):
    """Permission-scope audit: `sources.licence.review` (Data Reviewer +
    Super Admin) authorizes ONLY licence recording. The broader
    `sources.manage` (artifact upload / source assignment / linking)
    stays Super-Admin-only; the Auditor can read history but not decide."""
    actors = _actors(app_client, service)
    root, rme_root = actors["root"]
    reviewer, rme = actors["reviewer"]

    # (/me calls rotate the session CSRF token; capture fresh tokens.)
    rev_me_full = reviewer.get("/api/admin/auth/me").json()
    rev_permissions = rev_me_full["permissions"]
    assert "sources.licence.review" in rev_permissions
    assert "sources.manage" not in rev_permissions
    reviewer_headers = {**ORIGIN, "X-CSRF-Token": rev_me_full["csrf_token"]}
    root_me_full = root.get("/api/admin/auth/me").json()
    root_permissions = root_me_full["permissions"]
    assert "sources.licence.review" in root_permissions
    assert "sources.manage" in root_permissions

    # Super Admin retains source-management operations (upload here).
    # (/me calls rotate the session CSRF token; use the freshest one.)
    up = _upload(root, root_me_full["csrf_token"], source_id="gujarat_edl")
    assert up.status_code == 200, up.text
    aid = up.json()["id"]

    # Data Reviewer CAN record a licence decision (root is the uploader,
    # so the reviewer is independent for this source).
    decided = reviewer.post(
        "/api/admin/sources/gujarat_edl/licence-decisions",
        json={"scope": "identity_only", "decision": "permitted",
              "evidence_reference": "GMSCL terms (scope test)",
              "reason": "Independent licence review."},
        headers=reviewer_headers)
    assert decided.status_code == 201, decided.text

    # ...but CANNOT perform unrelated source-management operations.
    assert _upload(reviewer, rev_me_full["csrf_token"]).status_code == 403
    assert reviewer.post(f"/api/admin/artifacts/{aid}/source",
                         json={"source_id": "nlem", "reason": "probe"},
                         headers=reviewer_headers).status_code == 403
    assert reviewer.post(f"/api/admin/artifacts/{aid}/links",
                         json={"item_id": "PROP-001", "locator": "p.1"},
                         headers=reviewer_headers).status_code == 403

    # Auditor: history is readable (records.view), deciding is not.
    auditor_client, auditor_me = _invite(root, service, "auditor416@example.org", "Auditor")
    assert auditor_client.get(
        "/api/admin/sources/gujarat_edl/licence-decisions").status_code == 200
    assert auditor_client.post(
        "/api/admin/sources/gujarat_edl/licence-decisions",
        json={"scope": "store", "decision": "permitted",
              "evidence_reference": "probe", "reason": "auditor must not decide"},
        headers={**ORIGIN, "X-CSRF-Token": auditor_me["csrf_token"]}).status_code == 403

    # Super Admin retains licence review for a source they did not upload.
    root_csrf = root.get("/api/admin/auth/me").json()["csrf_token"]
    root_decided = root.post(
        "/api/admin/sources/delhi_eml/licence-decisions",
        json={"scope": "identity_only", "decision": "permitted",
              "evidence_reference": "Delhi EML host policy (scope test)",
              "reason": "Super Admin independent for this source."},
        headers={**ORIGIN, "X-CSRF-Token": root_csrf})
    assert root_decided.status_code == 201, root_decided.text
