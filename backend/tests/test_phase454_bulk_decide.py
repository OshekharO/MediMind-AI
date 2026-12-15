"""Phase 4.54 tests: Super Admin-requested bulk-decide automation.

Disposable PostgreSQL only (MEDIMIND_ADMIN_TEST_DATABASE_URL), synthetic
fixtures and synthetic accounts. Bulk-decide executes identity/source
verification and — US approval-evidence queue only — a recorded FDA
approval under the initiating Super Admin; clinical claims are never
auto-decided and conflicting/incomplete/IN/GLOBAL records never receive
a recorded approval.
"""

import hashlib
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

ROOT_EMAIL = "root@example.org"
RATIONALE = "Synthetic454 admin-requested automation validation run."


@pytest.fixture()
def bulk_client(clinical_client):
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


def _seed_us454(statuses=("Prescription",), *, complete=True, with_claim=False,
                strength="10 mg"):
    suffix = uuid.uuid4().hex[:8]
    generic = f"Synthetic454{suffix}"
    rows = _api_sql(
        "insert into public.medicines"
        " (generic_name, normalized_name, manufacturer, strength_text,"
        "  dosage_form, route_of_admin, country_code, regulatory_status,"
        "  verification_status, is_published)"
        " values (%s,%s,'Synthetic Laboratories 454',%s,'Tablet','oral',"
        "  'US','unknown','pending_review',false) returning id",
        (generic, generic.lower(), strength),
    )
    medicine_id = str(rows[0][0])
    source_ids = []
    doc_hash = hashlib.sha256(f"synthetic454-{suffix}".encode()).hexdigest()
    for idx, status in enumerate(statuses):
        row_hash = hashlib.sha256(
            f"synthetic454-{suffix}-{idx}".encode()).hexdigest()
        version_cols = (", source_hash, reference_identifier, data_version"
                        if complete else "")
        version_vals = ",%s,%s,1" if complete else ""
        rows = _api_sql(
            "insert into public.medicine_sources"
            " (medicine_id, title, url, source_type, publisher, jurisdiction,"
            "  licence_status, verification_status, source_id, submitted_by,"
            "  extraction_meta" + version_cols + ")"
            " values (%s,'Synthetic454 OpenFDA','https://example.invalid/fda454',"
            "  'regulator','Synthetic FDA','US','permitted','pending_review',"
            "  'openfda_drugsfda','submitter454@example.org',%s::jsonb"
            + version_vals + ") returning id",
            ((medicine_id,
              '{"application_number":"NDA454000","marketing_status":"%s"}' % status,
              row_hash, f"NDA454000-{idx}")
             if complete else
             (medicine_id,
              '{"application_number":"NDA454000","marketing_status":"%s"}' % status)),
        )
        source_ids.append(str(rows[0][0]))
    claim_id = None
    if with_claim:
        rows = _api_sql(
            "insert into public.medicine_claims"
            " (medicine_id, source_id, claim_type, claim_text, jurisdiction,"
            "  verification_status, is_verified, evidence_locator, document_sha256,"
            "  parser_name, parser_version, extraction_run_id, evidence_classification)"
            " values (%s,%s,'indication','Synthetic454 fixture indication text.','US',"
            "  'pending_review',false,'Synthetic454 section indication',%s,"
            "  'openfda_drugsfda','1.0.0','synthetic454-run','direct_extraction')"
            " returning id",
            (medicine_id, source_ids[0], doc_hash),
        )
        claim_id = str(rows[0][0])
    return medicine_id, source_ids, claim_id


def _medicine_state(medicine_id):
    rows = _api_sql(
        "select verification_status, regulatory_status, is_published"
        " from public.medicines where id=%s", (medicine_id,))
    return rows[0] if rows else None


def _regulatory_rows(medicine_id):
    return _api_sql(
        "select decision, reviewer_email, reference_identifier"
        " from public.medicine_regulatory_verifications where medicine_id=%s",
        (medicine_id,))


def _audit_counts():
    admin_rows = _api_sql("select count(*) from public.admin_audit_logs")
    med_rows = _api_sql("select count(*) from public.medicine_audit_log")
    return int(admin_rows[0][0]), int(med_rows[0][0])


def test_preview_writes_nothing(bulk_client, clinical_service):
    actors = _api_actors(bulk_client, clinical_service)
    root_client, _ = actors["root"]
    med, source_ids, claim_id = _seed_us454(with_claim=True)

    headers = _csrf(root_client)
    before = _audit_counts()
    resp = root_client.post("/api/admin/automation/bulk-decide/preview",
                            json={"queue": "us_approval", "max_records": 10},
                            headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    plans = {p["medicine_id"]: p for p in body["plans"]}
    assert med in plans
    plan = plans[med]
    assert plan["identity"] == "verify"
    assert source_ids[0] in plan["source_ids_to_verify"]
    assert plan["regulatory_reference"] == "NDA454000"
    assert plan["pending_claims"] == 1
    assert body["summary"]["records_with_pending_claims"] >= 1

    # Zero writes: identity, source, claim and regulatory state untouched.
    assert _medicine_state(med) == ("pending_review", "unknown", False)
    rows = _api_sql("select verification_status, is_verified"
                    " from public.medicine_sources where id=%s", (source_ids[0],))
    assert rows == [("pending_review", False)]
    rows = _api_sql("select verification_status, is_verified"
                    " from public.medicine_claims where id=%s", (claim_id,))
    assert rows == [("pending_review", False)]
    assert _regulatory_rows(med) == []
    assert _audit_counts() == before


def test_execute_us_approval_identity_source_regulatory_publish(bulk_client, clinical_service):
    actors = _api_actors(bulk_client, clinical_service)
    root_client, _ = actors["root"]
    med, source_ids, claim_id = _seed_us454(with_claim=True)

    resp = _post(root_client, "/api/admin/automation/bulk-decide/execute",
                 {"queue": "us_approval", "max_records": 10,
                  "publish_identity_only": True, "rationale": RATIONALE})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["requested_by_admin"] == ROOT_EMAIL
    outcomes = {r["medicine_id"]: r for r in body["records"]}
    assert med in outcomes
    steps = outcomes[med]["steps"]
    assert steps["identity"] == "verified"
    assert source_ids[0] in steps["sources_verified"]
    assert steps["regulatory"].startswith("recorded_approved:NDA454000")
    assert steps["publish"] == "published_identity_only"
    assert steps["pending_claims_untouched"] == 1

    # Identity verified, FDA approval recorded, published via audited batch.
    assert _medicine_state(med) == ("verified", "approved", True)
    rows = _regulatory_rows(med)
    assert rows == [("approved", ROOT_EMAIL, "NDA454000")]
    rows = _api_sql("select verification_status, is_verified, reviewer"
                    " from public.medicine_sources where id=%s", (source_ids[0],))
    assert rows == [("verified", True, ROOT_EMAIL)]

    # Clinical claims are never auto-decided.
    rows = _api_sql("select verification_status, is_verified"
                    " from public.medicine_claims where id=%s", (claim_id,))
    assert rows == [("pending_review", False)]

    # Attribution: admin-requested automation with run id on the audit trail.
    rows = _api_sql("select actor, details::text from public.medicine_audit_log"
                    " where medicine_id=%s and action='verified'", (med,))
    assert rows and rows[0][0] == ROOT_EMAIL
    assert f"Bulk automation requested by admin {ROOT_EMAIL}" in rows[0][1]
    assert body["run_id"] in rows[0][1]
    assert RATIONALE[:20] in rows[0][1]


def test_execute_exclusions_conflicting_in_global_incomplete(bulk_client, clinical_service):
    actors = _api_actors(bulk_client, clinical_service)
    root_client, _ = actors["root"]

    conflict_med, conflict_sources, _ = _seed_us454(("Prescription", "Discontinued"))
    incomplete_med, _, _ = _seed_us454(strength=None)
    in_med, in_source = _seed_medicine(
        jurisdiction="IN", with_source=True, source_complete=True)
    global_med, global_source = _seed_medicine(
        jurisdiction="GLOBAL", with_source=True, source_complete=True)

    # Conflicting US evidence: identity/source may proceed, no recorded approval.
    resp = _post(root_client, "/api/admin/automation/bulk-decide/execute",
                 {"queue": "us_conflicting", "max_records": 10,
                  "publish_identity_only": False, "rationale": RATIONALE})
    assert resp.status_code == 200, resp.text
    outcomes = {r["medicine_id"]: r for r in resp.json()["records"]}
    assert outcomes[conflict_med]["steps"]["regulatory"] == "skipped_not_approval_evidence"
    assert _regulatory_rows(conflict_med) == []
    assert _medicine_state(conflict_med)[1] == "unknown"

    # IN queue: foreign/US approval recording never applies.
    resp = _post(root_client, "/api/admin/automation/bulk-decide/execute",
                 {"queue": "in", "max_records": 10,
                  "publish_identity_only": False, "rationale": RATIONALE})
    assert resp.status_code == 200, resp.text
    outcomes = {r["medicine_id"]: r for r in resp.json()["records"]}
    assert outcomes[in_med]["steps"]["regulatory"] == "skipped_not_approval_evidence"
    assert _regulatory_rows(in_med) == []
    assert _medicine_state(in_med)[1] == "unknown"

    # GLOBAL (WHO) queue: WHO listing is not a national marketing authorization.
    resp = _post(root_client, "/api/admin/automation/bulk-decide/execute",
                 {"queue": "global", "max_records": 10,
                  "publish_identity_only": False, "rationale": RATIONALE})
    assert resp.status_code == 200, resp.text
    outcomes = {r["medicine_id"]: r for r in resp.json()["records"]}
    assert outcomes[global_med]["steps"]["regulatory"] == "skipped_not_approval_evidence"
    assert _regulatory_rows(global_med) == []
    assert _medicine_state(global_med)[1] == "unknown"

    # Incomplete identity (missing strength): identity step skipped and no
    # recorded approval is attached to the incomplete identity.
    resp = _post(root_client, "/api/admin/automation/bulk-decide/execute",
                 {"queue": "us_approval", "max_records": 10,
                  "publish_identity_only": True, "rationale": RATIONALE})
    assert resp.status_code == 200, resp.text
    outcomes = {r["medicine_id"]: r for r in resp.json()["records"]}
    assert outcomes[incomplete_med]["steps"]["identity"] == "skipped_incomplete"
    assert outcomes[incomplete_med]["steps"]["regulatory"] == "skipped_not_approval_evidence"
    assert _regulatory_rows(incomplete_med) == []
    state = _medicine_state(incomplete_med)
    assert state == ("pending_review", "unknown", False)


def test_execute_denials_and_validation(bulk_client, clinical_service):
    actors = _api_actors(bulk_client, clinical_service)
    root_client, _ = actors["root"]
    data_client, _ = actors["data"]
    clinician_client, _ = actors["clinician"]
    _seed_us454()

    payload = {"queue": "us_approval", "max_records": 1,
               "publish_identity_only": False, "rationale": RATIONALE}
    # Data Reviewer holds review.identity.decide but is not Super Admin.
    assert _post(data_client, "/api/admin/automation/bulk-decide/execute",
                 payload).status_code == 403
    # Clinical Reviewer lacks the decide permission entirely.
    assert _post(clinician_client, "/api/admin/automation/bulk-decide/execute",
                 payload).status_code == 403

    assert _post(root_client, "/api/admin/automation/bulk-decide/execute",
                 {**payload, "queue": "approve-everything"}).status_code == 422
    assert _post(root_client, "/api/admin/automation/bulk-decide/execute",
                 {**payload, "max_records": 101}).status_code == 422
    assert _post(root_client, "/api/admin/automation/bulk-decide/execute",
                 {**payload, "rationale": "short"}).status_code == 422
    assert _post(root_client, "/api/admin/automation/bulk-decide/preview",
                 {"queue": "approve-everything", "max_records": 1}).status_code == 422


def test_cap_enforcement_and_partial_success(bulk_client, clinical_service):
    actors = _api_actors(bulk_client, clinical_service)
    root_client, _ = actors["root"]
    meds = [_seed_us454()[0] for _ in range(3)]

    preview = _post(root_client, "/api/admin/automation/bulk-decide/preview",
                    {"queue": "us_approval", "max_records": 2})
    assert preview.status_code == 200, preview.text
    assert preview.json()["planned_records"] == 2

    resp = _post(root_client, "/api/admin/automation/bulk-decide/execute",
                 {"queue": "us_approval", "max_records": 2,
                  "publish_identity_only": False, "rationale": RATIONALE})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["processed"] == 2
    assert body["counts"]["identity_verified"] == 2
    assert body["counts"]["regulatory_recorded"] == 2
    verified = [m for m in meds if _medicine_state(m)[0] == "verified"]
    assert len(verified) == 2
    pending = [m for m in meds if _medicine_state(m)[0] == "pending_review"]
    assert len(pending) == 1
    # No publish requested: everything stays unpublished.
    assert all(_medicine_state(m)[2] is False for m in meds)
