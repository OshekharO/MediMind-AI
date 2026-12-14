"""Phase 4.32 gated API tests: identity candidates + batch verification.

Env-gated on MEDIMIND_ADMIN_TEST_DATABASE_URL (disposable PostgreSQL via
the Phase 4.23 fixtures). Synthetic fixtures only. Covers: candidate
queue classification/readiness, detail comparison, batch verify with
per-item dual audit, rerun idempotency, mixed ready/blocked batches,
jurisdiction isolation, permission + CSRF enforcement, forged-field
resistance, and schema limits.
"""

import uuid

import pytest

from test_phase423_clinical_review import (
    API_DSN,
    API_ORIGIN,
    _api_actors,
    _api_sql,
    clinical_client,
    clinical_service,
)

pytestmark = pytest.mark.skipif(
    not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set (disposable PostgreSQL required)"
)


@pytest.fixture()
def candidates_client(clinical_client):
    if not API_DSN:
        pytest.skip("MEDIMIND_ADMIN_TEST_DATABASE_URL not set (disposable PostgreSQL required)")
    from app.admin.review_router import get_review_service
    from app.admin.review_service import ReviewService
    from app.main import app

    app.dependency_overrides[get_review_service] = lambda: ReviewService(API_DSN)
    try:
        yield clinical_client
    finally:
        app.dependency_overrides.pop(get_review_service, None)


def _seed(generic, strength="100 mg", form="Tablet", original=None,
          jurisdiction="IN", source_jurisdiction=None, status="pending_review"):
    suffix = uuid.uuid4().hex[:8]
    country = jurisdiction
    rows = _api_sql(
        "insert into public.medicines"
        " (generic_name, normalized_name, strength_text, dosage_form, country_code,"
        "  regulatory_status, verification_status, is_published)"
        " values (%s, %s, %s, %s, %s, 'unknown', %s, false) returning id",
        (generic, generic.lower(), strength, form, country, status),
    )
    medicine_id = str(rows[0][0])
    _api_sql(
        "insert into public.medicine_sources"
        " (medicine_id, title, url, source_type, publisher, jurisdiction,"
        "  source_hash, licence_status, verification_status, source_id,"
        "  reference_identifier, source_row_hash, original_text,"
        "  parser_name, parser_version)"
        " values (%s,'Synthetic PIB fixture','https://example.invalid/pib.pdf',"
        "  'regulator','PIB',%s,%s,'permitted','pending_review','pib_pmbjp',"
        "  %s,%s,%s,'pib_annexure','1.1.0')",
        (medicine_id, source_jurisdiction or jurisdiction, "c" * 64,
         f"PIB annexure synthetic {suffix}", "d" * 64,
         original if original is not None else f"{generic} {form}s IP {strength}"),
    )
    return medicine_id


def _csrf(client):
    me = client.get("/api/admin/auth/me")
    assert me.status_code == 200, me.text
    return {**API_ORIGIN, "X-CSRF-Token": me.json()["csrf_token"]}


def _batch(client, ids, rationale="Synthetic exact corroboration verified component-wise.", extra=None):
    body = {"medicine_ids": ids, "rationale": rationale}
    if extra:
        body.update(extra)
    return client.post("/api/admin/review/identity-verifications/batch",
                       json=body, headers=_csrf(client))


def test_candidates_list_classifies_and_filters(candidates_client, clinical_service):
    _api_actors(candidates_client, clinical_service)
    ready_id = _seed("Syntheticready")
    _seed("Syntheticpartial", strength=None)
    resp = candidates_client.get("/api/admin/review/identity-candidates?jurisdiction=IN&readiness=ready&limit=100")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    ids = {i["medicine_id"] for i in body["items"]}
    assert ready_id in ids
    assert body["counts_by_classification"].get("partial_match", 0) >= 1
    detail = candidates_client.get(f"/api/admin/review/identity-candidates/{ready_id}")
    assert detail.status_code == 200, detail.text
    d = detail.json()
    assert d["ready_for_batch"] is True
    assert d["algorithm"] == "identity_match 1.0.0"
    # Phase 4.33 §2 presentation: source correspondence label (not
    # independent corroboration), proposed normalized identity,
    # ingredients, and audit history are all exposed.
    assert d["evidence_basis"] == "source_correspondence"
    assert "not independent corroboration" in d["evidence_basis_note"]
    assert "generic_name" in d["proposed_normalized_identity"]
    assert isinstance(d["ingredients"], list)
    assert isinstance(d["audit_history"]["medicine_audit_log"], list)
    assert isinstance(d["audit_history"]["admin_audit_logs"], list)
    assert d["sources"][0]["original_text"].startswith("Syntheticready")
    assert "strength" in d["comparison"]


def test_batch_verify_success_dual_audit_and_rerun_idempotency(candidates_client, clinical_service):
    actors = _api_actors(candidates_client, clinical_service)
    data_client, _ = actors["data"]
    med_id = _seed("Syntheticbatch")
    resp = _batch(data_client, [med_id])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["verified_count"] == 1 and body["skipped_count"] == 0
    assert "identity_match 1.0.0" in body["verified"][0]["evidence_reference"]
    rows = _api_sql("select verification_status, is_published, verified_by from public.medicines where id=%s",
                    (med_id,))
    assert rows[0][0] == "verified" and rows[0][1] is False
    assert rows[0][2] == "data423@example.org"
    admin_audits = _api_sql(
        "select count(*) from public.admin_audit_logs"
        " where event_type='medicine_identity_verified' and target_id=%s", (med_id,))
    med_audits = _api_sql(
        "select count(*) from public.medicine_audit_log where medicine_id=%s and action='verified'",
        (med_id,))
    assert admin_audits[0][0] == 1 and med_audits[0][0] == 1
    # Rerun is idempotent: already verified -> skipped, no duplicate audit.
    resp2 = _batch(data_client, [med_id])
    body2 = resp2.json()
    assert body2["verified_count"] == 0 and body2["skipped_count"] == 1
    assert body2["skipped"][0]["classification"] == "already_verified"
    admin_audits2 = _api_sql(
        "select count(*) from public.admin_audit_logs"
        " where event_type='medicine_identity_verified' and target_id=%s", (med_id,))
    assert admin_audits2[0][0] == 1


def test_batch_mixed_ready_and_blocked_partial(candidates_client, clinical_service):
    actors = _api_actors(candidates_client, clinical_service)
    data_client, _ = actors["data"]
    ready_id = _seed("Syntheticmixedready")
    partial_id = _seed("Syntheticmixedpartial", strength=None, form=None)
    resp = _batch(data_client, [ready_id, partial_id])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["verified_count"] == 1 and body["skipped_count"] == 1
    skipped = body["skipped"][0]
    assert skipped["medicine_id"] == partial_id
    assert skipped["classification"] == "partial_match"
    rows = _api_sql("select verification_status from public.medicines where id=%s", (partial_id,))
    assert rows[0][0] == "pending_review"


def test_batch_requires_permission_and_csrf(candidates_client, clinical_service):
    actors = _api_actors(candidates_client, clinical_service)
    clinician_client, _ = actors["clinician"]
    med_id = _seed("Syntheticperm")
    resp = _batch(clinician_client, [med_id])
    assert resp.status_code == 403, resp.text
    data_client, _ = actors["data"]
    no_csrf = data_client.post(
        "/api/admin/review/identity-verifications/batch",
        json={"medicine_ids": [med_id], "rationale": "Synthetic rationale for csrf check."},
        headers=API_ORIGIN)
    assert no_csrf.status_code == 403, no_csrf.text
    rows = _api_sql("select verification_status from public.medicines where id=%s", (med_id,))
    assert rows[0][0] == "pending_review"


def test_batch_forged_fields_ignored_server_reclassifies(candidates_client, clinical_service):
    actors = _api_actors(candidates_client, clinical_service)
    data_client, _ = actors["data"]
    partial_id = _seed("Syntheticforged", strength=None)
    resp = _batch(data_client, [partial_id], extra={
        "classification": "exact_corroboration", "ready_for_batch": True,
        "actor_email": "root@example.org", "verification_status": "verified"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["verified_count"] == 0 and body["skipped_count"] == 1
    rows = _api_sql("select verification_status, verified_by from public.medicines where id=%s",
                    (partial_id,))
    assert rows[0][0] == "pending_review" and rows[0][1] is None


def test_jurisdiction_isolation(candidates_client, clinical_service):
    _api_actors(candidates_client, clinical_service)
    us_id = _seed("Syntheticusmed", jurisdiction="US")
    in_resp = candidates_client.get("/api/admin/review/identity-candidates?jurisdiction=IN&limit=100")
    assert us_id not in {i["medicine_id"] for i in in_resp.json()["items"]}
    us_resp = candidates_client.get("/api/admin/review/identity-candidates?jurisdiction=US&limit=100")
    assert us_id in {i["medicine_id"] for i in us_resp.json()["items"]}
    bad = candidates_client.get("/api/admin/review/identity-candidates?jurisdiction=XX")
    assert bad.status_code == 422


def test_batch_schema_limits_and_anonymous(candidates_client, clinical_service):
    actors = _api_actors(candidates_client, clinical_service)
    data_client, _ = actors["data"]
    too_many = _batch(data_client, [str(uuid.uuid4())] * 101)
    assert too_many.status_code == 422, too_many.text
    empty = _batch(data_client, [])
    assert empty.status_code == 422, empty.text
    short = _batch(data_client, [str(uuid.uuid4())], rationale="no")
    assert short.status_code == 422, short.text
    anon = candidates_client.get("/api/admin/review/identity-candidates")
    # The shared root client may already hold a session from _api_actors;
    # use a fresh unauthenticated client instead.
    from fastapi.testclient import TestClient
    from app.main import app
    fresh = TestClient(app, raise_server_exceptions=False)
    anon = fresh.get("/api/admin/review/identity-candidates")
    assert anon.status_code == 401, anon.text
