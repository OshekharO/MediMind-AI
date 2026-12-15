"""Phase 4.53 tests: Super Admin-assigned review automation.

Disposable PostgreSQL only (MEDIMIND_ADMIN_TEST_DATABASE_URL), synthetic
fixtures and synthetic accounts. Automation under test only assigns and
reads: no test asserts (or permits) automated verification, approval or
publication.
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
from test_phase449_review_workspace import _seed_medicine

DATA_EMAIL = "data423@example.org"
ROOT_EMAIL = "root@example.org"


@pytest.fixture()
def automation_client(clinical_client):
    if not API_DSN:
        pytest.skip("MEDIMIND_ADMIN_TEST_DATABASE_URL not set (disposable PostgreSQL required)")
    from app.admin.automation_router import get_automation_service
    from app.admin.automation_service import AutomationService
    from app.admin.publication_router import get_publication_service
    from app.admin.publication_service import PublicationService
    from app.admin.review_router import get_workspace_service
    from app.admin.review_workspace_service import MedicineReviewService
    from app.main import app

    app.dependency_overrides[get_automation_service] = lambda: AutomationService(API_DSN)
    app.dependency_overrides[get_workspace_service] = lambda: MedicineReviewService(API_DSN)
    app.dependency_overrides[get_publication_service] = lambda: PublicationService(API_DSN)
    try:
        yield clinical_client
    finally:
        for key in (get_automation_service, get_workspace_service, get_publication_service):
            app.dependency_overrides.pop(key, None)


def _csrf(client):
    me = client.get("/api/admin/auth/me")
    assert me.status_code == 200, me.text
    return {**API_ORIGIN, "X-CSRF-Token": me.json()["csrf_token"]}


def _post(client, path, payload):
    return client.post(path, json=payload, headers=_csrf(client))


def _seed_us_evidence_medicine(statuses=("Prescription",)):
    suffix = uuid.uuid4().hex[:8]
    generic = f"Synthetic453{suffix}"
    rows = _api_sql(
        "insert into public.medicines"
        " (generic_name, normalized_name, manufacturer, strength_text,"
        "  dosage_form, route_of_admin, country_code, regulatory_status,"
        "  verification_status, is_published)"
        " values (%s,%s,'Synthetic Laboratories 453','10 mg','Tablet','oral',"
        "  'US','unknown','pending_review',false) returning id",
        (generic, generic.lower()),
    )
    medicine_id = str(rows[0][0])
    for status in statuses:
        _api_sql(
            "insert into public.medicine_sources"
            " (medicine_id, title, url, source_type, publisher, jurisdiction,"
            "  licence_status, verification_status, source_id, submitted_by,"
            "  extraction_meta)"
            " values (%s,'Synthetic453 OpenFDA','https://example.invalid/fda453',"
            "  'regulator','Synthetic FDA','US','permitted','pending_review',"
            "  'openfda_drugsfda','submitter453@example.org',%s::jsonb)",
            (medicine_id,
             '{"application_number":"NDA453000","marketing_status":"%s"}' % status),
        )
    return medicine_id


def _review_state(medicine_id):
    rows = _api_sql(
        "select rs.review_state, u.email from public.medicine_review_state rs"
        " left join public.admin_users u on u.id = rs.assignee_id"
        " where rs.medicine_id=%s", (medicine_id,))
    return rows[0] if rows else None


def test_triage_assigns_capped_batches_idempotently(automation_client, clinical_service):
    actors = _api_actors(automation_client, clinical_service)
    root_client, _ = actors["root"]
    data_client, _ = actors["data"]
    approval_ids = [_seed_us_evidence_medicine() for _ in range(4)]
    conflict_id = _seed_us_evidence_medicine(("Prescription", "Discontinued"))
    in_id, _ = _seed_medicine()

    data_user = _api_sql("select id from public.admin_users where email=%s",
                         (DATA_EMAIL,))[0][0]

    resp = _post(root_client, "/api/admin/automation/triage",
                 {"queue": "us_approval", "max_assignments": 2})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["assigned_count"] == 2
    assert body["assignee"]["email"] == DATA_EMAIL
    assert body["initiated_by"] == ROOT_EMAIL
    run_id = body["run_id"]
    first_batch = list(body["assigned_medicine_ids"])
    assert set(first_batch) <= set(approval_ids)

    for med in first_batch:
        state = _review_state(med)
        assert state == ("assigned", DATA_EMAIL)
        rows = _api_sql("select verification_status, is_published"
                        " from public.medicines where id=%s", (med,))
        assert rows == [("pending_review", False)]
        rows = _api_sql("select actor, details::text from public.medicine_audit_log"
                        " where medicine_id=%s and action='review_state_changed'", (med,))
        assert rows and rows[0][0] == ROOT_EMAIL
        assert "automation triage run" in rows[0][1] and run_id in rows[0][1]

    # Other queues and the IN record are untouched by this run.
    assert _review_state(conflict_id) is None
    assert _review_state(in_id) is None

    # Human progress is never overwritten by later runs.
    progress = _post(data_client, f"/api/admin/review/medicines/{first_batch[0]}/review-state",
                     {"state": "in_review", "rationale": "Synthetic453 human progress."})
    assert progress.status_code == 200, progress.text

    resp = _post(root_client, "/api/admin/automation/triage",
                 {"queue": "us_approval", "max_assignments": 2})
    assert resp.status_code == 200, resp.text
    second_batch = resp.json()["assigned_medicine_ids"]
    assert len(second_batch) == 2
    assert set(second_batch).isdisjoint(first_batch)
    assert _review_state(first_batch[0]) == ("in_review", DATA_EMAIL)

    # Third run: queue exhausted - assigns nothing, overwrites nothing.
    resp = _post(root_client, "/api/admin/automation/triage",
                 {"queue": "us_approval", "max_assignments": 2})
    assert resp.status_code == 200, resp.text
    assert resp.json()["assigned_count"] == 0
    for med in approval_ids:
        state = _review_state(med)
        assert state is not None and state[0] in ("assigned", "in_review")
    assert str(data_user)


def test_triage_is_super_admin_assigned_only(automation_client, clinical_service):
    actors = _api_actors(automation_client, clinical_service)
    root_client, _ = actors["root"]
    data_client, _ = actors["data"]
    clinician_client, _ = actors["clinician"]
    _seed_us_evidence_medicine()

    # Data Reviewer holds review.identity.decide (bulk-assign permission)
    # but triage initiation is Super Admin-assigned only.
    denied = _post(data_client, "/api/admin/automation/triage",
                   {"queue": "us_approval", "max_assignments": 1})
    assert denied.status_code == 403, denied.text
    denied = _post(clinician_client, "/api/admin/automation/triage",
                   {"queue": "us_approval", "max_assignments": 1})
    assert denied.status_code == 403, denied.text

    bad_queue = _post(root_client, "/api/admin/automation/triage",
                      {"queue": "approve-everything", "max_assignments": 1})
    assert bad_queue.status_code == 422, bad_queue.text
    bad_cap = _post(root_client, "/api/admin/automation/triage",
                    {"queue": "us_approval", "max_assignments": 501})
    assert bad_cap.status_code == 422, bad_cap.text


def test_readiness_and_packet_are_read_only(automation_client, clinical_service):
    actors = _api_actors(automation_client, clinical_service)
    root_client, _ = actors["root"]
    med = _seed_us_evidence_medicine()

    def audit_counts():
        admin_rows = _api_sql("select count(*) from public.admin_audit_logs")
        med_rows = _api_sql("select count(*) from public.medicine_audit_log")
        return int(admin_rows[0][0]), int(med_rows[0][0])

    before = audit_counts()
    ready = root_client.get("/api/admin/automation/readiness")
    assert ready.status_code == 200, ready.text
    body = ready.json()
    assert "us_approval" in body["queues"] and "in" in body["queues"]
    assert "Super Admin-assigned" in body["note"]

    packet = root_client.get(f"/api/admin/automation/medicines/{med}/packet")
    assert packet.status_code == 200, packet.text
    pbody = packet.json()
    assert pbody["identity"]["verification_status"] == "pending_review"
    assert pbody["regulatory_evidence"]["state"] == "official_approval_evidence"
    assert pbody["eligibility"]["eligible"] is False
    assert any("verify medicine identity" in step for step in pbody["suggested_next_steps"])
    assert any("classifier state is not a decision" in step
               for step in pbody["suggested_next_steps"])

    missing = root_client.get(f"/api/admin/automation/medicines/{uuid.uuid4()}/packet")
    assert missing.status_code == 404, missing.text
    assert audit_counts() == before


def test_publish_candidates_classification(automation_client, clinical_service):
    actors = _api_actors(automation_client, clinical_service)
    root_client, _ = actors["root"]
    from test_phase428_publication import _seed_pub_medicine

    eligible = _seed_pub_medicine("GB", registered=True)
    identity_only = _seed_pub_medicine(
        "IN", regulatory="unknown", med_status="verified", registered=True,
        source_verified=False, claim_specs=(("indication", "pending_review"),))
    pending_id, _ = _seed_medicine()

    elig = root_client.get("/api/admin/automation/publish-candidates?mode=eligible&limit=25")
    assert elig.status_code == 200, elig.text
    elig_items = {i["medicine_id"]: i for i in elig.json()["items"]}
    assert eligible["medicine_id"] in elig_items
    assert elig_items[eligible["medicine_id"]]["eligible"] is True
    assert identity_only["medicine_id"] not in elig_items
    assert pending_id not in elig_items

    only = root_client.get("/api/admin/automation/publish-candidates?mode=identity_only&limit=25")
    assert only.status_code == 200, only.text
    only_items = {i["medicine_id"]: i for i in only.json()["items"]}
    assert identity_only["medicine_id"] in only_items
    io_item = only_items[identity_only["medicine_id"]]
    assert io_item["eligible"] is False
    assert io_item["super_admin_bypass_required"] is True
    assert "clinical_verification" in io_item["blocked_gate_ids"]
    assert "regulatory_status" in io_item["blocked_gate_ids"]
    assert pending_id not in only_items
    # Listing candidates never publishes anything.
    rows = _api_sql("select is_published from public.medicines where id=%s",
                    (identity_only["medicine_id"],))
    assert rows == [(False,)]

    bad_mode = root_client.get("/api/admin/automation/publish-candidates?mode=all")
    assert bad_mode.status_code == 422, bad_mode.text
