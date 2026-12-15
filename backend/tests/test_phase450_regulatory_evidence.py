"""Phase 4.50 tests: regulatory-evidence classification, jurisdiction
isolation, and evidence-filtered queue behaviour.

Pure classifier tests pin every evidence state and prove that foreign
approval evidence can never classify an Indian (or WHO-only) identity.
Env-gated API tests (disposable PostgreSQL via the Phase 4.23 fixtures)
cover the queue `regulatory_evidence` filter, overview coverage counts,
detail classification, and the invariant that classification alone never
records a regulatory decision or verifies anything.

Synthetic fixtures only; production data is never modified.
"""

import uuid

import pytest
from psycopg.types.json import Json

from app.admin.regulatory_evidence import (
    EVIDENCE_STATES,
    classify_regulatory_evidence,
)

from test_phase423_clinical_review import (
    API_DSN,
    API_ORIGIN,
    _api_actors,
    _api_sql,
    clinical_client,
    clinical_service,
)


def _fda_source(status="Prescription", application="NDA000000", jurisdiction="US"):
    return {
        "source_id": "openfda_drugsfda",
        "jurisdiction": jurisdiction,
        "extraction_meta": {
            "application_number": application,
            "marketing_status": status,
        },
    }


def _row(source_id, jurisdiction, meta=None):
    return {"source_id": source_id, "jurisdiction": jurisdiction,
            "extraction_meta": meta or {}}


# -- pure classifier -----------------------------------------------------------------


def test_us_active_application_is_approval_evidence():
    result = classify_regulatory_evidence("US", [_fda_source("Prescription")])
    assert result["state"] == "official_approval_evidence"
    assert result["signals"] == ["approval"]
    otc = classify_regulatory_evidence("US", [_fda_source("Over-the-counter")])
    assert otc["state"] == "official_approval_evidence"


def test_us_discontinued_and_tentative_are_incomplete_not_approved():
    discontinued = classify_regulatory_evidence("US", [_fda_source("Discontinued")])
    assert discontinued["state"] == "evidence_incomplete"
    tentative = classify_regulatory_evidence(
        "US", [_fda_source("None (Tentative Approval)")])
    assert tentative["state"] == "evidence_incomplete"


def test_us_withdrawn_and_conflicts():
    withdrawn = classify_regulatory_evidence("US", [_fda_source("Withdrawn")])
    assert withdrawn["state"] == "official_withdrawal_evidence"
    conflict = classify_regulatory_evidence(
        "US", [_fda_source("Prescription", "NDA1"), _fda_source("Discontinued", "NDA2")])
    assert conflict["state"] == "conflicting_evidence"
    conflict2 = classify_regulatory_evidence(
        "US", [_fda_source("Over-the-counter", "NDA1"), _fda_source("Withdrawn", "NDA2")])
    assert conflict2["state"] == "conflicting_evidence"


def test_us_legacy_without_application_and_dailymed():
    legacy = classify_regulatory_evidence(
        "US", [_row("openfda_drugsfda", "US")])
    assert legacy["state"] == "no_authoritative_evidence"
    label = classify_regulatory_evidence("US", [_row("dailymed_spl", "US")])
    assert label["state"] == "evidence_incomplete"


def test_foreign_approval_never_satisfies_indian_identity():
    # An IN medicine whose only signal-like row is a US FDA approval row
    # (cross-jurisdiction attachment) must classify as no evidence.
    result = classify_regulatory_evidence("IN", [_fda_source("Prescription")])
    assert result["state"] == "no_authoritative_evidence"
    assert any("cross-jurisdiction" in r for r in result["reasons"])


def test_indian_sources_and_cdsco_manual():
    manufacturer = classify_regulatory_evidence(
        "IN", [_row("sun_pharma", "IN"), _row("pib_pmbjp", "IN")])
    assert manufacturer["state"] == "no_authoritative_evidence"
    cdsco = classify_regulatory_evidence("IN", [_row("cdsco_manual", "IN")])
    assert cdsco["state"] == "official_approval_evidence"


def test_who_listing_is_never_national_authorization():
    who = classify_regulatory_evidence("GLOBAL", [_row("who_eml_2025", "GLOBAL")])
    assert who["state"] == "no_authoritative_evidence"
    # WHO evidence attached to an IN identity likewise proves nothing local.
    who_in = classify_regulatory_evidence("IN", [_row("who_eml_2025", "GLOBAL")])
    assert who_in["state"] == "no_authoritative_evidence"


def test_vocabulary_complete_and_missing_evidence_never_negative():
    assert set(EVIDENCE_STATES) == {
        "official_approval_evidence", "official_withdrawal_evidence",
        "official_restriction_evidence", "official_nonapproval_evidence",
        "evidence_incomplete", "conflicting_evidence",
        "no_authoritative_evidence", "source_unavailable",
    }
    empty = classify_regulatory_evidence("US", [])
    assert empty["state"] == "no_authoritative_evidence"


# -- gated API tests --------------------------------------------------------------------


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


def _seed_us_medicine_with_fda(status="Prescription"):
    suffix = uuid.uuid4().hex[:8]
    generic = f"Synthetic450{suffix}"
    rows = _api_sql(
        "insert into public.medicines"
        " (generic_name, normalized_name, country_code, regulatory_status,"
        "  verification_status, is_published, strength_text, dosage_form)"
        " values (%s,%s,'US','unknown','pending_review',false,'500 mg','Tablet')"
        " returning id",
        (generic, generic.lower()),
    )
    medicine_id = str(rows[0][0])
    _api_sql(
        "insert into public.medicine_sources"
        " (medicine_id, title, url, source_type, publisher, jurisdiction,"
        "  licence_status, verification_status, source_id, submitted_by,"
        "  source_hash, reference_identifier, data_version, extraction_meta)"
        " values (%s,'Synthetic FDA fixture','https://example.invalid/fda.json',"
        "  'regulator','FDA','US','permitted','pending_review','openfda_drugsfda',"
        "  'submitter@example.org',%s,%s,1,%s)",
        (medicine_id, "d" * 64, f"NDA450{suffix}",
         Json({"application_number": f"NDA450{suffix}",
               "marketing_status": status, "layout": "structured"})),
    )
    return medicine_id


def test_evidence_filter_overview_and_detail(workspace_client, clinical_service):
    actors = _api_actors(workspace_client, clinical_service)
    root_client, _ = actors["root"]
    med_id = _seed_us_medicine_with_fda("Prescription")
    disc_id = _seed_us_medicine_with_fda("Discontinued")

    queue = root_client.get(
        "/api/admin/review/medicines?regulatory_evidence=official_approval_evidence"
        "&jurisdiction=US")
    assert queue.status_code == 200, queue.text
    ids = [i["id"] for i in queue.json()["items"]]
    assert med_id in ids
    assert disc_id not in ids
    row = next(i for i in queue.json()["items"] if i["id"] == med_id)
    assert row["regulatory_evidence_state"] == "official_approval_evidence"

    overview = root_client.get("/api/admin/review/overview")
    assert overview.status_code == 200, overview.text
    evidence = overview.json()["regulatory_evidence"]
    assert evidence["approval_evidence_candidates"] >= 1

    detail = root_client.get(f"/api/admin/review/medicines/{med_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["regulatory_evidence"]["state"] == "official_approval_evidence"

    # Classification recorded nothing: gate status and verification untouched.
    rows = _api_sql(
        "select regulatory_status, verification_status from public.medicines"
        " where id=%s", (med_id,))
    assert rows == [("unknown", "pending_review")]
    decisions = _api_sql(
        "select count(*) from public.medicine_regulatory_verifications"
        " where medicine_id=%s", (med_id,))
    assert decisions[0][0] == 0


def test_evidence_filter_rejects_unknown_state(workspace_client, clinical_service):
    actors = _api_actors(workspace_client, clinical_service)
    root_client, _ = actors["root"]
    resp = root_client.get(
        "/api/admin/review/medicines?regulatory_evidence=approved-by-vibes")
    assert resp.status_code == 422, resp.text
