"""Phase 4.49 tests: Super Admin medicine-review workspace.

Pure tests pin the transparent priority scoring and the regulatory
decision -> gate-vocabulary mapping. Env-gated API tests (disposable
PostgreSQL via MEDIMIND_ADMIN_TEST_DATABASE_URL, Phase 4.23 fixtures)
cover: overview aggregates, queue filters + detail composition,
identity rejection (dual audit, conflicts, permission denial), review
state + bulk assignment partial success, regulatory verification
(evidence requirements, jurisdiction derivation, published guard,
append-only history), per-source decisions (verify/reject/request
evidence, terminal states), and bulk publication partial results.

Synthetic fixtures only; nothing touches production data.
"""

import uuid

import pytest

from app.admin.clinical_service import SOURCE_DECISIONS
from app.admin.review_workspace_service import (
    REGULATORY_DECISIONS,
    REVIEW_STATES,
    priority_components,
    regulatory_column_status,
)

from test_phase423_clinical_review import (
    API_DSN,
    API_ORIGIN,
    _api_actors,
    _api_sql,
    clinical_client,
    clinical_service,
)

# NOTE: no module-level skipif — pure tests always run; DB-gated tests
# skip through the fixtures when MEDIMIND_ADMIN_TEST_DATABASE_URL is unset
# (same pattern as test_phase428_publication.py).


# -- pure: priority scoring + regulatory mapping -------------------------------


def test_priority_components_complete_record():
    row = {
        "strength_text": "500 mg", "dosage_form": "Tablet",
        "manufacturer": "Synthetic Labs", "brand_count": 2,
        "ingredient_count": 1, "distinct_source_systems": 2,
        "verified_source_count": 1, "undecided_claim_count": 0,
        "verification_status": "pending_review",
    }
    score, reasons = priority_components(row)
    # 2 strength + 2 form + 1 manufacturer + 1 brand + 1 ingredient
    # + 2 systems + 2 verified source = 11
    assert score == 11
    assert "strength recorded" in reasons
    assert "has a verified source" in reasons


def test_priority_components_coroboration_capped_and_penalties():
    row = {
        "strength_text": None, "dosage_form": None, "manufacturer": None,
        "brand_count": 0, "ingredient_count": 0, "distinct_source_systems": 9,
        "verified_source_count": 0, "undecided_claim_count": 3,
        "verification_status": "rejected",
    }
    score, reasons = priority_components(row)
    # +3 capped systems -2 undecided -5 rejected = -4
    assert score == -4
    assert any("distinct source" in r for r in reasons)
    assert "identity rejected" in reasons


def test_priority_components_empty_is_zero():
    assert priority_components({}) == (0, [])


def test_regulatory_mapping_exact():
    expected = {
        "approved": "approved",
        "not_approved": "restricted",
        "withdrawn": "withdrawn",
        "suspended": "restricted",
        "unknown": "unknown",
        "needs_review": "unknown",
    }
    assert set(REGULATORY_DECISIONS) == set(expected)
    for decision, column in expected.items():
        assert regulatory_column_status(decision) == column


def test_workspace_vocabularies_disjoint_and_complete():
    assert set(REVIEW_STATES) == {
        "unassigned", "assigned", "in_review", "needs_evidence", "blocked"}
    assert set(SOURCE_DECISIONS) == {"verify", "reject", "request_evidence"}


# -- gated API fixture ------------------------------------------------------------


@pytest.fixture()
def workspace_client(clinical_client):
    if not API_DSN:
        pytest.skip("MEDIMIND_ADMIN_TEST_DATABASE_URL not set (disposable PostgreSQL required)")
    from app.admin.publication_router import get_publication_service
    from app.admin.publication_service import PublicationService
    from app.admin.review_router import get_workspace_service
    from app.admin.review_workspace_service import MedicineReviewService
    from app.main import app

    app.dependency_overrides[get_workspace_service] = lambda: MedicineReviewService(API_DSN)
    app.dependency_overrides[get_publication_service] = lambda: PublicationService(API_DSN)
    try:
        yield clinical_client
    finally:
        app.dependency_overrides.pop(get_workspace_service, None)
        app.dependency_overrides.pop(get_publication_service, None)


def _seed_medicine(*, jurisdiction="IN", status="pending_review",
                   regulatory="unknown", published=False, strength="500 mg",
                   dosage_form="Tablet", manufacturer="Synthetic Labs",
                   with_source=False, source_complete=False):
    suffix = uuid.uuid4().hex[:8]
    generic = f"Synthetic449{suffix}"
    rows = _api_sql(
        "insert into public.medicines"
        " (generic_name, normalized_name, country_code, regulatory_status,"
        "  verification_status, is_published, strength_text, dosage_form,"
        "  manufacturer, verified_by, verified_at)"
        " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,"
        "  case when %s='verified' then 'root@example.org' end,"
        "  case when %s='verified' then now() end) returning id",
        (generic, generic.lower(), jurisdiction, regulatory, status,
         published, strength, dosage_form, manufacturer, status, status),
    )
    medicine_id = str(rows[0][0])
    source_id = None
    if with_source:
        version_cols = (
            ", source_hash, reference_identifier, data_version"
            if source_complete else ""
        )
        version_vals = ",%s,%s,1" if source_complete else ""
        rows = _api_sql(
            "insert into public.medicine_sources"
            " (medicine_id, title, url, source_type, publisher, jurisdiction,"
            "  licence_status, verification_status, source_id, submitted_by"
            + version_cols + ")"
            " values (%s,'Synthetic source fixture','https://example.invalid/src',"
            "  'regulator','Synthetic Publisher',%s,'permitted','pending_review',"
            "  'pib_pmbjp','submitter@example.org'" + version_vals + ") returning id",
            (medicine_id, jurisdiction, "c" * 64, f"REF-{suffix}")
            if source_complete else (medicine_id, jurisdiction),
        )
        source_id = str(rows[0][0])
    return medicine_id, source_id


def _csrf(client):
    me = client.get("/api/admin/auth/me")
    assert me.status_code == 200, me.text
    return {**API_ORIGIN, "X-CSRF-Token": me.json()["csrf_token"]}


# -- overview + queue + detail -----------------------------------------------------


def test_overview_shape_and_counts(workspace_client, clinical_service):
    actors = _api_actors(workspace_client, clinical_service)
    root_client, _ = actors["root"]
    med_id, _ = _seed_medicine()
    resp = root_client.get("/api/admin/review/overview")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["totals"]["total"] >= 1
    by_jur = {r["country_code"]: r for r in body["by_jurisdiction"]}
    assert by_jur["IN"]["pending"] >= 1
    assert body["publication"]["eligible"] == 0
    assert body["review_workload"]["unassigned"] >= 1
    assert med_id


def test_queue_filters_and_detail_composition(workspace_client, clinical_service):
    actors = _api_actors(workspace_client, clinical_service)
    root_client, _ = actors["root"]
    med_id, source_row = _seed_medicine(with_source=True, source_complete=True)
    bare_id, _ = _seed_medicine(strength=None, dosage_form=None)
    _api_sql(
        "insert into public.medicine_brands"
        " (medicine_id, brand_name, normalized_brand_name, country_code)"
        " values (%s, 'SYNTHBRAND449', 'synthbrand449', 'IN')", (med_id,),
    )

    queue = root_client.get(
        "/api/admin/review/medicines?jurisdiction=IN&verification_status=pending_review"
        f"&search=SYNTHBRAND449")
    assert queue.status_code == 200, queue.text
    ids = [i["id"] for i in queue.json()["items"]]
    assert med_id in ids
    row = next(i for i in queue.json()["items"] if i["id"] == med_id)
    assert row["brands"] == ["SYNTHBRAND449"]
    assert row["source_count"] == 1
    assert row["priority_reasons"]

    missing = root_client.get(
        "/api/admin/review/medicines?jurisdiction=IN&missing=strength&limit=100")
    assert bare_id in [i["id"] for i in missing.json()["items"]]

    detail = root_client.get(f"/api/admin/review/medicines/{med_id}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["medicine"]["id"] == med_id
    assert body["brands"][0]["brand_name"] == "SYNTHBRAND449"
    assert body["sources"][0]["id"] == source_row
    assert "medicine_identity" in body["eligibility"]["blocked_gate_ids"]
    assert body["review_state"]["review_state"] == "unassigned"

    missing_detail = root_client.get(
        f"/api/admin/review/medicines/{uuid.uuid4()}")
    assert missing_detail.status_code == 404


# -- identity rejection --------------------------------------------------------------


def test_identity_rejection_flow_and_denial(workspace_client, clinical_service):
    actors = _api_actors(workspace_client, clinical_service)
    root_client, _ = actors["root"]
    clinician_client, _ = actors["clinician"]
    med_id, _ = _seed_medicine()

    denied = clinician_client.post(
        f"/api/admin/review/medicines/{med_id}/identity-rejection",
        json={"rationale": "Synthetic identity is contradicted by the source."},
        headers=_csrf(clinician_client))
    assert denied.status_code == 403, denied.text

    resp = root_client.post(
        f"/api/admin/review/medicines/{med_id}/identity-rejection",
        json={"rationale": "Synthetic identity is contradicted by the source."},
        headers=_csrf(root_client))
    assert resp.status_code == 200, resp.text
    assert resp.json()["verification_status"] == "rejected"
    rows = _api_sql(
        "select verification_status, verified_by, verified_at is not null, is_published"
        " from public.medicines where id=%s", (med_id,))
    assert rows == [("rejected", None, False, False)]
    audit = _api_sql(
        "select event_type from public.admin_audit_logs"
        " where target_type='medicine' and target_id=%s"
        " and event_type='medicine_identity_rejected'", (med_id,))
    assert audit == [("medicine_identity_rejected",)]
    med_audit = _api_sql(
        "select action, actor from public.medicine_audit_log"
        " where medicine_id=%s and action='identity_rejected'", (med_id,))
    assert med_audit == [("identity_rejected", "root@example.org")]

    again = root_client.post(
        f"/api/admin/review/medicines/{med_id}/identity-rejection",
        json={"rationale": "Synthetic second rejection attempt."},
        headers=_csrf(root_client))
    assert again.status_code == 409, again.text

    verified_id, _ = _seed_medicine(status="verified")
    refused = root_client.post(
        f"/api/admin/review/medicines/{verified_id}/identity-rejection",
        json={"rationale": "Synthetic rejection of verified record."},
        headers=_csrf(root_client))
    assert refused.status_code == 409, refused.text


# -- review state + bulk assignment ----------------------------------------------------


def test_review_state_and_bulk_assign_partial(workspace_client, clinical_service):
    actors = _api_actors(workspace_client, clinical_service)
    root_client, _ = actors["root"]
    _data_client, data_me = actors["data"]
    med_id, _ = _seed_medicine()
    other_id, _ = _seed_medicine()

    resp = root_client.post(
        "/api/admin/review/review-assignments/bulk",
        json={"medicine_ids": [med_id, str(uuid.uuid4()), other_id],
              "assignee_id": data_me["user"]["id"],
              "rationale": "Synthetic assignment batch."},
        headers=_csrf(root_client))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["updated_count"] == 2
    assert body["skipped_count"] == 1
    assert body["skipped"][0]["reason"] == "medicine not found"

    states = _api_sql(
        "select review_state, assignee_id::text from public.medicine_review_state"
        " where medicine_id=%s", (med_id,))
    assert states == [("assigned", data_me["user"]["id"])]

    state_resp = root_client.post(
        f"/api/admin/review/medicines/{med_id}/review-state",
        json={"state": "needs_evidence",
              "rationale": "Synthetic: awaiting manufacturer confirmation."},
        headers=_csrf(root_client))
    assert state_resp.status_code == 200, state_resp.text
    assert state_resp.json()["review_state"] == "needs_evidence"
    # Assignment preserved across a state change that does not mention it.
    assert state_resp.json()["assignee_id"] == data_me["user"]["id"]

    audit_rows = _api_sql(
        "select count(*) from public.admin_audit_logs"
        " where target_type='medicine' and target_id=%s"
        " and event_type='medicine_review_state'", (med_id,))
    assert audit_rows[0][0] == 2


# -- regulatory verification -------------------------------------------------------------


def _regulatory(client, med_id, **overrides):
    body = {
        "decision": "approved",
        "authority": "Synthetic Authority",
        "reference_identifier": "REG-449-1",
        "evidence_reference": "doc:synthetic-reg-449",
        "rationale": "Synthetic approval evidence inspected.",
    }
    body.update(overrides)
    return client.post(
        f"/api/admin/review/medicines/{med_id}/regulatory-verification",
        json=body, headers=_csrf(client))


def test_regulatory_verification_flow(workspace_client, clinical_service):
    actors = _api_actors(workspace_client, clinical_service)
    root_client, _ = actors["root"]
    clinician_client, _ = actors["clinician"]
    med_id, _ = _seed_medicine(jurisdiction="US")

    incomplete = _regulatory(root_client, med_id, reference_identifier=None)
    assert incomplete.status_code == 422, incomplete.text

    denied = _regulatory(clinician_client, med_id)
    assert denied.status_code == 403, denied.text

    resp = _regulatory(root_client, med_id)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["decision"] == "approved"
    assert body["jurisdiction"] == "US"
    assert body["previous_regulatory_status"] == "unknown"
    assert body["recorded_regulatory_status"] == "approved"
    rows = _api_sql(
        "select regulatory_status from public.medicines where id=%s", (med_id,))
    assert rows == [("approved",)]
    history = _api_sql(
        "select decision, recorded_regulatory_status, reviewer_email"
        " from public.medicine_regulatory_verifications where medicine_id=%s",
        (med_id,))
    assert history == [("approved", "approved", "root@example.org")]

    needs_review = _regulatory(
        root_client, med_id, decision="needs_review", authority=None,
        reference_identifier=None, evidence_reference=None,
        rationale="Synthetic: approval evidence contradictory.")
    assert needs_review.status_code == 200, needs_review.text
    assert needs_review.json()["recorded_regulatory_status"] == "unknown"
    rows = _api_sql(
        "select regulatory_status from public.medicines where id=%s", (med_id,))
    assert rows == [("unknown",)]


def test_regulatory_published_guard(workspace_client, clinical_service):
    actors = _api_actors(workspace_client, clinical_service)
    root_client, _ = actors["root"]
    med_id, _ = _seed_medicine(status="verified", published=True,
                               regulatory="approved")
    resp = _regulatory(root_client, med_id, decision="withdrawn")
    assert resp.status_code == 409, resp.text


# -- per-source decisions ------------------------------------------------------------------


def _source_decision(client, source_row, decision, rationale="Synthetic source assessment."):
    return client.post(
        f"/api/admin/clinical/sources/{source_row}/decision",
        json={"decision": decision, "rationale": rationale},
        headers=_csrf(client))


def test_source_decisions_reject_request_verify(workspace_client, clinical_service):
    actors = _api_actors(workspace_client, clinical_service)
    root_client, _ = actors["root"]

    med1, src1 = _seed_medicine(with_source=True, source_complete=True)
    resp = _source_decision(root_client, src1, "request_evidence")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "pending_review"
    rows = _api_sql(
        "select verification_status, is_verified, review_notes"
        " from public.medicine_sources where id=%s", (src1,))
    assert rows[0][0] == "pending_review" and rows[0][1] is False
    assert rows[0][2].startswith("Evidence requested:")

    resp = _source_decision(root_client, src1, "reject")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "rejected"
    rows = _api_sql(
        "select verification_status, is_verified, verified_at is not null"
        " from public.medicine_sources where id=%s", (src1,))
    assert rows == [("rejected", False, False)]

    again = _source_decision(root_client, src1, "verify")
    assert again.status_code == 409, again.text

    med2, src2 = _seed_medicine(with_source=True, source_complete=True)
    resp = _source_decision(root_client, src2, "verify")
    assert resp.status_code == 200, resp.text
    rows = _api_sql(
        "select verification_status, is_verified from public.medicine_sources"
        " where id=%s", (src2,))
    assert rows == [("verified", True)]

    decided = _source_decision(root_client, src2, "reject")
    assert decided.status_code == 409, decided.text

    bad = _source_decision(root_client, src2, "approve-everything")
    assert bad.status_code == 422, bad.text


# -- bulk publication ------------------------------------------------------------------------


def test_bulk_publish_partial_results(workspace_client, clinical_service):
    actors = _api_actors(workspace_client, clinical_service)
    root_client, _ = actors["root"]
    data_client, _ = actors["data"]
    med_id, _ = _seed_medicine()

    denied = data_client.post(
        "/api/admin/publication/publish/batch",
        json={"medicine_ids": [med_id], "rationale": "Synthetic bulk publish."},
        headers=_csrf(data_client))
    assert denied.status_code == 403, denied.text

    resp = root_client.post(
        "/api/admin/publication/publish/batch",
        json={"medicine_ids": [med_id, str(uuid.uuid4())],
              "rationale": "Synthetic bulk publish attempt."},
        headers=_csrf(root_client))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # Root is Super Admin: the existing audited bypass publishes med_id;
    # the unknown id is a per-record skip, never a batch failure.
    assert body["published_count"] == 1
    assert body["skipped_count"] == 1
    assert body["skipped"][0]["reason"] == "medicine not found"
    assert body["published"][0]["super_admin_bypass"] is True
    rows = _api_sql(
        "select is_published from public.medicines where id=%s", (med_id,))
    assert rows == [(True,)]
