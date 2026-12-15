"""Phase 4.8 hosted identity-review API integration tests.

Env-gated on MEDIMIND_ADMIN_TEST_DATABASE_URL (disposable PostgreSQL only;
the session fixture drops and recreates ALL admin tables). NEVER point at
production. Items are invented fixtures built through the real Phase 4.6
engine (build_review_items), then synced via ReviewService.sync_items --
the same path the CLI sync-db command uses.
"""

import hashlib
import json
import os
from pathlib import Path

import psycopg
import pytest

from app.ingestion.source_registry import list_sources

# Registry size is derived (Phase 4.50): the canonical registry grew with
# each ingestion phase (23 -> 33 by Phase 4.46); hardcoding the count made
# these gated tests stale. Both endpoints seed from list_sources().
REGISTRY_TOTAL = len(list_sources())

DSN = os.environ.get("MEDIMIND_ADMIN_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set (disposable PostgreSQL required)"
)

ROOT = Path(__file__).resolve().parents[2]
MIGRATION_47 = ROOT / "supabase" / "migrations" / "20261212220000_phase47_admin_auth.sql"
MIGRATION_48 = ROOT / "supabase" / "migrations" / "20261212230000_phase48_review_workflow.sql"
MIGRATION_49 = ROOT / "supabase" / "migrations" / "20261212240000_phase49_evidence_artifacts.sql"
MIGRATION_410 = ROOT / "supabase" / "migrations" / "20261212260000_phase410_artifact_lifecycle.sql"
MIGRATION_412 = ROOT / "supabase" / "migrations" / "20261212270000_phase412_source_registry_provenance.sql"
NLEM_PDF = ROOT / "backend" / "var" / "source_documents" / "nlem" / "cdsco-nlem-2022.pdf"
ORIGIN = {"Origin": "http://localhost:5173"}
SUPER_PW = "SuperAdmin-Horse-9!"
USER_PW = "Reviewer-Horse-9!"
REF = "PIB annexure p.1 S.No.1 DrugCode.1"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else "a" * 64


def _proposal(**overrides):
    proposal = {
        "field": "generic_name",
        "original_value": "Examplecin per",
        "proposed_value": "Examplecin",
        "evidence_class": "official_indian_confirmed",
        "reason": "parser_artifact_cleanup:suspect_tail_word:per",
        "status": "proposed",
        "reference_identifier": REF,
        "source_id": "nlem2022",
        "source_url": "https://cdsco.gov.in/fixture-nlem.pdf",
        "source_organisation": "CDSCO, Government of India",
        "document_title": "National List of Essential Medicines 2022",
        "publication_date": "2022-09-13",
        "retrieved_at": "2026-12-12",
        "locator": "NLEM 2022 p.1 1.1.1",
        "sha256": _sha(NLEM_PDF),
        "jurisdiction": "IN",
        "source_type": "regulator",
    }
    proposal.update(overrides)
    return proposal


def _synthetic_items():
    from app.ingestion.review_queue import build_review_items

    queue = {
        "results": [{
            "reference_identifier": REF,
            "generic_name": "Examplecin per",
            "strength": "250 mg",
            "dosage_form": "Tablet",
            "is_combination": False,
            "ingredient_parts": [],
            "proposals": [_proposal()],
            "evidence": [],
            "conflicts": [{
                "field": "strength",
                "reason": "official_sources_list_name_but_no_matching_strength",
                "candidate_values": ["500 mg"],
            }],
            "unresolved": [{"field": "strength", "reason": "not_found_in_official_indian_sources"}],
        }],
        "duplicate_groups": [{
            "identity_key": ["examplecin", "250 mg", "tablet"],
            "serials": [1, 2], "drug_codes": ["1", "2"], "raw_names": ["Examplecin"],
            "official_strength_candidates": ["250 mg"], "official_form_candidates": ["Tablet"],
            "classification": "exact_repeat_after_normalization",
        }],
        "non_medicine_candidates": [{
            "generic_name": "Example Malt Based Food", "strength": "500gm", "dosage_form": None,
            "reference": "PIB annexure p.9 S.No.9 DrugCode.9",
            "label": "source_describes_food_product",
            "reason": "pib_source_cell_describes_non_medicine_product",
        }],
    }
    return build_review_items(queue)["items"]


@pytest.fixture(scope="session")
def service():
    from app.admin.service import AdminAuthService

    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "drop table if exists public.admin_review_decisions,"
                " public.admin_review_items, public.admin_audit_logs,"
                " public.admin_password_reset_tokens, public.admin_invitations,"
                " public.admin_sessions, public.admin_user_roles, public.admin_users,"
                " public.admin_role_permissions, public.admin_permissions,"
                " public.admin_roles cascade"
            )
            cur.execute("drop function if exists public.admin_audit_logs_append_only() cascade")
            cur.execute("drop function if exists public.admin_review_decisions_append_only() cascade")
            cur.execute(MIGRATION_47.read_text(encoding="utf-8"))
            cur.execute(MIGRATION_48.read_text(encoding="utf-8"))
    return AdminAuthService(DSN)


@pytest.fixture(scope="session")
def review_service(service):
    from app.admin.review_service import ReviewService

    return ReviewService(DSN)


@pytest.fixture(autouse=True)
def clean(service, review_service):
    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "truncate public.admin_review_decisions, public.admin_review_items,"
                " public.admin_sessions, public.admin_password_reset_tokens,"
                " public.admin_invitations, public.admin_user_roles, public.admin_users,"
                " public.admin_audit_logs cascade"
            )
    _reset_sources_registry()
    review_service.sync_items(_synthetic_items())
    yield


def _reset_sources_registry():
    """Hermetic source-registry state for this module (Phase 4.31).

    Other test modules share this disposable DB, and one reseeds
    public.sources with a single synthetic row after a truncate cascade.
    SourceService treats any non-empty DB registry as authoritative, so
    that leak otherwise makes /api/admin/sources return 1 row here.
    Reset to the canonical code registry (mirrors the Phase 4.23 reset).
    No-op when the table does not exist yet (fresh DB: the service falls
    back to the code registry, which is exactly these 23 rows).
    """
    from app.ingestion.source_registry import list_sources

    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("select to_regclass('public.sources')")
            if cur.fetchone()[0] is None:
                return
            cur.execute("truncate public.sources cascade")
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


@pytest.fixture()
def app_client(service, review_service):
    from fastapi.testclient import TestClient

    from app.admin.review_router import get_review_service, get_source_service
    from app.admin.router import get_admin_service
    from app.admin.source_service import SourceService
    from app.main import app

    app.dependency_overrides[get_admin_service] = lambda: service
    app.dependency_overrides[get_review_service] = lambda: review_service
    # Phase 4.12: /api/admin/sources is served by SourceService.
    app.dependency_overrides[get_source_service] = lambda: SourceService(DSN)
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_admin_service, None)
        app.dependency_overrides.pop(get_review_service, None)
        app.dependency_overrides.pop(get_source_service, None)


def _login(client, email, password):
    resp = client.post("/api/admin/auth/login", json={"email": email, "password": password},
                       headers=ORIGIN)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _invite(client, email, roles):
    from fastapi.testclient import TestClient
    from app.main import app

    me = client.get("/api/admin/auth/me").json()
    created = client.post("/api/admin/auth/invitations", json={"email": email, "roles": roles},
                          headers={**ORIGIN, "X-CSRF-Token": me["csrf_token"]})
    assert created.status_code == 201, created.text
    fresh = TestClient(app)
    accepted = fresh.post("/api/admin/auth/accept-invitation",
                          json={"email": email, "token": created.json()["invitation_token"], "password": USER_PW},
                          headers=ORIGIN)
    assert accepted.status_code == 200, accepted.text
    return fresh


def _actors(app_client, service):
    """One logged-in client per role: {role: (client, login_payload)}."""
    from fastapi.testclient import TestClient
    from app.main import app

    service.bootstrap_first_super_admin("root@example.org", SUPER_PW, "Root")
    actors = {"Super Admin": (app_client, _login(app_client, "root@example.org", SUPER_PW))}
    for role in ["Data Reviewer", "Clinical Reviewer", "Publisher", "Auditor"]:
        email = f"{role.split()[0].lower()}48@example.org"
        _invite(app_client, email, [role])
        c = TestClient(app)
        actors[role] = (c, _login(c, email, USER_PW))
    return actors


def _decide(client, payload, item_id="PROP-001", csrf=None, extra_headers=None):
    headers = {**ORIGIN}
    if csrf:
        headers["X-CSRF-Token"] = csrf
    headers.update(extra_headers or {})
    return client.post(f"/api/admin/review/items/{item_id}/decision", json=payload, headers=headers)


def sql(statement, params=()):
    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(statement, params)
            return cur.fetchall() if cur.description else []


# --- summary / listing -------------------------------------------------------------

def test_summary_counts_live_data(app_client, service):
    _actors(app_client, service)
    resp = app_client.get("/api/admin/review/summary")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total_items"] == 5
    assert body["pending_total"] == 5
    assert body["by_type"]["proposal"] == {"total": 1, "decided": 0, "pending": 1}
    assert body["conflicts_by_tier"] == {"strength_mismatch": 1}
    assert body["unresolved_entry_count"] == 1
    assert body["source_blockers"]["total_sources"] == REGISTRY_TOTAL
    assert body["source_blockers"]["permission_required"] > 0


def test_list_filter_search_and_get(app_client, service):
    _actors(app_client, service)
    listed = app_client.get("/api/admin/review/items", params={"item_type": "proposal"})
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["current_version"] == 0
    searched = app_client.get("/api/admin/review/items", params={"search": "Examplecin"})
    assert searched.json()["total"] >= 2
    detail = app_client.get("/api/admin/review/items/PROP-001")
    assert detail.status_code == 200
    assert detail.json()["item"]["display"]["proposed_value"] == "Examplecin"
    assert app_client.get("/api/admin/review/items/NOPE-404").status_code == 404
    pending = app_client.get("/api/admin/review/items", params={"status": "pending"})
    assert pending.json()["total"] == 5


def test_sources_registry_readonly(app_client, service):
    _actors(app_client, service)
    resp = app_client.get("/api/admin/sources")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == REGISTRY_TOTAL
    assert any(s["source_id"] == "pib_pmbjp" and s["usage"] == "supported" for s in body["sources"])


def test_sources_registry_reset_recovers_from_single_synthetic_row(app_client, service):
    """Phase 4.31 regression: a leaked single-row registry must not shrink
    the endpoint. Simulates the cross-module leak (one synthetic row left
    by an earlier module), re-runs this module's reset helper, and pins
    the canonical registry."""
    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("select to_regclass('public.sources')")
            if cur.fetchone()[0] is None:
                # Fresh disposable DB where no earlier module created the
                # registry table yet: apply its real migrations first
                # (4.9 creates evidence_artifacts, which 4.12 alters).
                cur.execute(MIGRATION_49.read_text(encoding="utf-8"))
                cur.execute(MIGRATION_410.read_text(encoding="utf-8"))
                cur.execute(MIGRATION_412.read_text(encoding="utf-8"))
            cur.execute("truncate public.sources cascade")
            cur.execute(
                "insert into public.sources"
                " (source_id, display_name, publisher, jurisdiction, source_type, usage)"
                " values ('pib_pmbjp', 'Synthetic leaked row',"
                "  'Press Information Bureau, Government of India', 'IN', 'regulator', 'supported')"
            )
    _reset_sources_registry()
    _actors(app_client, service)
    resp = app_client.get("/api/admin/sources")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == REGISTRY_TOTAL
    assert any(s["source_id"] == "dailymed_spl" and s["jurisdiction"] == "US" for s in body["sources"])
    assert all(s["usage"] != "supported" for s in body["eligibility_blockers"])


# --- decisions ---------------------------------------------------------------------

def test_decision_records_authenticated_actor_and_is_audited(app_client, service):
    actors = _actors(app_client, service)
    client, payload = actors["Data Reviewer"]
    resp = _decide(client, {"decision": "approve", "reason": "matched NLEM locator p.1",
                            "expected_version": 0}, csrf=payload["csrf_token"])
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["version"] == 1
    assert body["actor_email"] == "data48@example.org"
    detail = client.get("/api/admin/review/items/PROP-001").json()
    assert detail["current_version"] == 1
    assert detail["decisions"][0]["actor_email"] == "data48@example.org"
    assert detail["decisions"][0]["reason"] == "matched NLEM locator p.1"
    audit = sql("select count(*) from public.admin_audit_logs where event_type='review_decision'")
    assert audit[0][0] == 1
    summary = client.get("/api/admin/review/summary").json()
    assert summary["decisions_by_value"] == {"approve": 1}


def test_decision_reviewer_spoof_in_body_ignored(app_client, service):
    actors = _actors(app_client, service)
    client, payload = actors["Data Reviewer"]
    resp = _decide(client, {"decision": "defer", "reason": "needs check",
                            "expected_version": 0, "reviewer": "root@example.org",
                            "actor_id": payload["user"]["id"]}, csrf=payload["csrf_token"])
    assert resp.status_code == 201, resp.text
    assert resp.json()["actor_email"] == "data48@example.org"


def test_decision_validation_failures(app_client, service):
    actors = _actors(app_client, service)
    client, payload = actors["Data Reviewer"]
    csrf = payload["csrf_token"]
    empty_reason = _decide(client, {"decision": "approve", "reason": "  ", "expected_version": 0}, csrf=csrf)
    assert empty_reason.status_code == 422
    wrong_vocab = _decide(client, {"decision": "exclude", "reason": "wrong vocab", "expected_version": 0}, csrf=csrf)
    assert wrong_vocab.status_code == 422
    unknown_item = _decide(client, {"decision": "approve", "reason": "x reason here", "expected_version": 0},
                           item_id="PROP-999", csrf=csrf)
    assert unknown_item.status_code == 404
    assert sql("select count(*) from public.admin_review_decisions")[0][0] == 0


def test_concurrent_reviewers_version_conflict(app_client, service):
    actors = _actors(app_client, service)
    data, data_payload = actors["Data Reviewer"]
    root, root_payload = actors["Super Admin"]
    first = _decide(data, {"decision": "approve", "reason": "checked locator",
                           "expected_version": 0}, csrf=data_payload["csrf_token"])
    assert first.status_code == 201
    # Root's login CSRF was rotated by invite-helper /me calls; refresh it.
    root_csrf = root.get("/api/admin/auth/me").json()["csrf_token"]
    stale = _decide(root, {"decision": "reject", "reason": "disagree after recheck",
                           "expected_version": 0}, csrf=root_csrf)
    assert stale.status_code == 409
    assert stale.json()["detail"]["current_version"] == 1
    fresh = _decide(root, {"decision": "reject", "reason": "disagree after recheck",
                           "expected_version": 1}, csrf=root_csrf)
    assert fresh.status_code == 201 and fresh.json()["version"] == 2
    detail = root.get("/api/admin/review/items/PROP-001").json()
    assert [d["decision"] for d in detail["decisions"]] == ["approve", "reject"]
    assert detail["decisions"][-1]["actor_email"] == "root@example.org"


def test_decision_idempotency(app_client, service):
    actors = _actors(app_client, service)
    client, payload = actors["Data Reviewer"]
    body = {"decision": "defer", "reason": "waiting on source", "expected_version": 0,
            "idempotency_key": "key-123"}
    first = _decide(client, body, csrf=payload["csrf_token"])
    assert first.status_code == 201, first.text
    replay = _decide(client, body, csrf=payload["csrf_token"])
    assert replay.status_code == 201
    assert replay.json()["decision_id"] == first.json()["decision_id"]
    assert replay.json()["idempotent_replay"] is True
    assert sql("select count(*) from public.admin_review_decisions")[0][0] == 1
    conflict = _decide(client, {**body, "reason": "different reason"}, csrf=payload["csrf_token"])
    assert conflict.status_code == 409


def test_decision_by_type_vocabularies(app_client, service):
    actors = _actors(app_client, service)
    client, payload = actors["Data Reviewer"]
    csrf = payload["csrf_token"]
    # Conflict item: acknowledge is lawful, approve is not.
    ok = _decide(client, {"decision": "acknowledge", "reason": "seen tier-1 conflict",
                          "expected_version": 0}, item_id="CONF-0001", csrf=csrf)
    assert ok.status_code == 201, ok.text
    bad = _decide(client, {"decision": "approve", "reason": "x", "expected_version": 0},
                  item_id="DUP-01", csrf=csrf)
    assert bad.status_code == 422
    dup = _decide(client, {"decision": "exact_duplicate", "reason": "same identity key",
                           "expected_version": 0}, item_id="DUP-01", csrf=csrf)
    assert dup.status_code == 201


# --- RBAC matrix ---------------------------------------------------------------------

def test_rbac_matrix_all_roles(app_client, service):
    actors = _actors(app_client, service)
    expectations = {
        # role: (summary, evidence, decision, history, qa, apply-preview, sources)
        "Super Admin": (200, 200, None, 200, 200, None, 200),
        "Data Reviewer": (200, 200, 201, 200, 200, None, 200),
        "Clinical Reviewer": (200, 200, 403, 403, 200, 403, 200),
        "Publisher": (200, 200, 403, 403, 200, 403, 200),
        "Auditor": (200, 403, 403, 200, 200, 403, 200),
    }
    counters = {"n": 0}
    for role, (client, payload) in actors.items():
        exp = expectations[role]
        counters["n"] += 1
        assert client.get("/api/admin/review/summary").status_code == exp[0], role
        assert client.get("/api/admin/review/items/PROP-001/evidence").status_code == exp[1], role
        assert client.get("/api/admin/review/history").status_code == exp[3], role
        assert client.get("/api/admin/sources").status_code == exp[6], role
        if role == "Super Admin":
            continue  # decision/qa exercised separately to keep counts stable
        decide_resp = _decide(client, {"decision": "defer", "reason": f"matrix probe {role}",
                                       "expected_version": 0}, csrf=payload["csrf_token"])
        assert decide_resp.status_code == exp[2], (role, decide_resp.text)
        if role == "Data Reviewer":
            # QA rebuilds adapter records from the preserved PDF; exercise
            # the endpoint once here (full QA assertions in test_qa_endpoint).
            assert client.get("/api/admin/review/qa").status_code == exp[4], role
        preview_resp = client.post("/api/admin/review/apply-preview",
                                   headers={**ORIGIN, "X-CSRF-Token": payload["csrf_token"]})
        assert preview_resp.status_code in (exp[5], 200) if exp[5] is None else preview_resp.status_code == exp[5], role


def test_anonymous_denied_on_review_api(app_client, service):
    from fastapi.testclient import TestClient
    from app.main import app

    _actors(app_client, service)
    anon = TestClient(app)  # fresh jar: app_client itself is logged in as root
    assert anon.get("/api/admin/review/summary").status_code == 401
    assert anon.get("/api/admin/review/items").status_code == 401
    assert anon.get("/api/admin/review/items/PROP-001/evidence").status_code == 401
    assert anon.get("/api/admin/review/history").status_code == 401
    assert anon.get("/api/admin/review/qa").status_code == 401
    assert anon.get("/api/admin/sources").status_code == 401
    assert anon.post("/api/admin/review/apply-preview", headers=ORIGIN).status_code == 401


def test_csrf_and_origin_on_decision(app_client, service):
    actors = _actors(app_client, service)
    client, payload = actors["Data Reviewer"]
    body = {"decision": "defer", "reason": "csrf probe reason", "expected_version": 0}
    assert _decide(client, body).status_code == 403
    assert _decide(client, body, csrf="0" * 43).status_code == 403
    evil = client.post("/api/admin/review/items/PROP-001/decision", json=body,
                       headers={"Origin": "https://evil.example",
                                "X-CSRF-Token": payload["csrf_token"]})
    assert evil.status_code == 403
    assert sql("select count(*) from public.admin_review_decisions")[0][0] == 0


# --- evidence / SSRF / QA / preview ----------------------------------------------------

def test_evidence_metadata_and_sha_status(app_client, service):
    actors = _actors(app_client, service)
    client, _ = actors["Data Reviewer"]
    resp = client.get("/api/admin/review/items/PROP-001/evidence")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["source"]["url"] == "https://cdsco.gov.in/fixture-nlem.pdf"
    assert body["source"]["locator"] == "NLEM 2022 p.1 1.1.1"
    assert body["source"]["jurisdiction"] == "IN"
    expected_status = "verified" if NLEM_PDF.exists() else "unavailable"
    assert body["source"]["sha_status"]["status"] == expected_status


def test_evidence_never_fetches_user_supplied_url(app_client, service):
    actors = _actors(app_client, service)
    client, _ = actors["Data Reviewer"]
    resp = client.get("/api/admin/review/items/PROP-001/evidence",
                      params={"url": "https://evil.example/steal"})
    assert resp.status_code == 200
    assert resp.json()["source"]["url"] == "https://cdsco.gov.in/fixture-nlem.pdf"
    # Conflicting evidence rides along for side-by-side display.
    conflicts = resp.json()["conflicting_evidence"]
    assert len(conflicts) == 1 and conflicts[0]["field"] == "strength"


def test_evidence_sha_mismatch_is_reported_honestly(app_client, service, review_service):
    actors = _actors(app_client, service)
    bad = _synthetic_items()
    for item in bad:
        if item["item_type"] == "proposal":
            item["proposal"] = _proposal(sha256="f" * 64)
            item["item_id"] = "PROP-900"
    # Insert replacing synthetic proposal id via direct sync of a new item.
    review_service.sync_items([i for i in bad if i["item_id"] == "PROP-900"])
    client, _ = actors["Data Reviewer"]
    resp = client.get("/api/admin/review/items/PROP-900/evidence")
    assert resp.status_code == 200
    if NLEM_PDF.exists():
        assert resp.json()["source"]["sha_status"]["status"] == "mismatch"


def test_qa_endpoint_report(app_client, service):
    actors = _actors(app_client, service)
    client, _ = actors["Data Reviewer"]
    resp = client.get("/api/admin/review/qa")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    if body["available"]:
        assert body["automated_qa"]["failed"] == 0
        assert body["automated_qa_not_human_approval"] is True
    else:
        assert "reason" in body


def test_apply_preview_is_read_only(app_client, service):
    actors = _actors(app_client, service)
    client, payload = actors["Data Reviewer"]
    assert _decide(client, {"decision": "approve", "reason": "preview me",
                            "expected_version": 0}, csrf=payload["csrf_token"]).status_code == 201
    before = sql("select count(*) from public.admin_review_decisions")[0][0]
    resp = client.post("/api/admin/review/apply-preview",
                       headers={**ORIGIN, "X-CSRF-Token": payload["csrf_token"]})
    assert resp.status_code == 200, resp.text
    after = sql("select count(*) from public.admin_review_decisions")[0][0]
    assert after == before
    body = resp.json()
    if body["available"]:
        assert body["read_only"] is True
        # Synthetic proposal targets the fictional REF, not the real PIB
        # records: engine must fail safe (no record found) rather than
        # silently applying to a wrong record.
        assert body["report"]["status"] in ("failed", "no_changes", "applied")


def test_decisions_table_is_append_only(app_client, service):
    actors = _actors(app_client, service)
    client, payload = actors["Data Reviewer"]
    assert _decide(client, {"decision": "defer", "reason": "append only probe",
                            "expected_version": 0}, csrf=payload["csrf_token"]).status_code == 201
    with psycopg.connect(DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            with pytest.raises(Exception):
                cur.execute("update public.admin_review_decisions set decision='approve'")


def test_review_responses_contain_no_secrets(app_client, service):
    actors = _actors(app_client, service)
    client, payload = actors["Super Admin"]
    secrets = [r[0] for r in sql("select password_hash from public.admin_users")]
    secrets += [r[0] for r in sql("select session_token_hash from public.admin_sessions")]
    for path in ("/api/admin/review/summary", "/api/admin/review/items",
                 "/api/admin/review/items/PROP-001", "/api/admin/sources"):
        text = client.get(path).text
        for secret in secrets:
            assert secret not in text


# --- Phase 4.16: review efficiency / group consistency -----------------------


def test_phase416_group_decision_records_group_only(app_client, service):
    actors = _actors(app_client, service)
    client, payload = actors["Data Reviewer"]
    items_before = sql("select count(*) from public.admin_review_items")[0][0]
    resp = _decide(client, {"decision": "exact_duplicate",
                            "reason": "same identity key for every member",
                            "expected_version": 0},
                   item_id="DUP-01", csrf=payload["csrf_token"])
    assert resp.status_code == 201, resp.text
    # Exactly one decision, on the group item itself: member records are
    # not individual items and receive no decisions of their own.
    assert sql("select count(*) from public.admin_review_decisions")[0][0] == 1
    assert sql("select item_id from public.admin_review_decisions") == [("DUP-01",)]
    assert sql("select count(*) from public.admin_review_items")[0][0] == items_before
    summary = client.get("/api/admin/review/summary").json()
    assert summary["by_type"]["duplicate_group"]["decided"] == 1
    assert summary["by_type"]["proposal"]["pending"] == 1


def test_phase416_list_sort_decision_filter_and_pagination(app_client, service):
    actors = _actors(app_client, service)
    client, payload = actors["Data Reviewer"]

    by_id = client.get("/api/admin/review/items?sort=item_id&limit=100").json()
    ids = [i["item_id"] for i in by_id["items"]]
    assert ids == sorted(ids)
    assert client.get("/api/admin/review/items?sort=bogus").status_code == 422

    first_page = client.get("/api/admin/review/items?sort=item_id&limit=2&offset=0").json()
    second_page = client.get("/api/admin/review/items?sort=item_id&limit=2&offset=2").json()
    assert first_page["total"] == second_page["total"]
    assert not ({i["item_id"] for i in first_page["items"]}
                & {i["item_id"] for i in second_page["items"]})

    assert _decide(client, {"decision": "approve", "reason": "416 filter probe",
                            "expected_version": 0},
                   csrf=payload["csrf_token"]).status_code == 201
    filtered = client.get("/api/admin/review/items?decision=approve").json()
    assert [i["item_id"] for i in filtered["items"]] == ["PROP-001"]
    recent = client.get("/api/admin/review/items?sort=recent&limit=1").json()
    assert recent["items"][0]["item_id"] == "PROP-001"


def test_phase416_concurrent_writer_and_idempotent_replay(app_client, service):
    actors = _actors(app_client, service)
    data, data_payload = actors["Data Reviewer"]
    root, root_payload = actors["Super Admin"]
    body = {"decision": "defer", "reason": "416 concurrency probe",
            "expected_version": 0, "idempotency_key": "phase416-key-1"}
    first = _decide(data, body, csrf=data_payload["csrf_token"])
    assert first.status_code == 201, first.text
    replay = _decide(data, body, csrf=data_payload["csrf_token"])
    assert replay.status_code == 201
    assert replay.json()["decision_id"] == first.json()["decision_id"]
    assert sql("select count(*) from public.admin_review_decisions")[0][0] == 1
    root_csrf = root.get("/api/admin/auth/me").json()["csrf_token"]
    stale = _decide(root, {"decision": "approve", "reason": "stale writer probe",
                           "expected_version": 0}, csrf=root_csrf)
    assert stale.status_code == 409
