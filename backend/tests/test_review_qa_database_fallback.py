"""Hosted QA / apply-preview database fallback (post-4.28 fix).

On hosted deploys the gitignored preserved files (Phase 4.5 queue JSON
and the PIB annexure PDF under backend/var/) are absent, so QA and
apply-preview returned unavailable. ReviewService now falls back to
read-only reconstruction from hosted rows: PIB-sourced medicines
(incl. pib_pmbjp sources, ingredients, brands) for records, and
proposal items grouped by reference for the QA queue. File-based paths
stay preferred when the preserved files exist (local semantics
unchanged); with neither files nor rows the honest unavailable response
is preserved.

Gated on MEDIMIND_ADMIN_TEST_DATABASE_URL (disposable PostgreSQL via the
Phase 4.23 full-chain fixtures). Synthetic rows only; nothing here
touches production or writes medicine records.
"""

import hashlib
import uuid

import pytest

from test_phase423_clinical_review import (
    API_DSN,
    API_SUPER_PW,
    _api_sql,
    clinical_client,
    clinical_service,
)

REF = "PIB annexure p.1 S.No.428 DrugCode.428"
GENERIC = "Syntheticqa428"
PROPOSED = "Syntheticqa428 Corrected"
PIB_SHA = hashlib.sha256(b"synthetic-qa-428-pib").hexdigest()
PROPOSAL_SHA = hashlib.sha256(b"synthetic-qa-428-proposal").hexdigest()


def _fallback_service(clinical_client, monkeypatch, tmp_path):
    """ReviewService pointed at absent preserved files (hosted posture)."""
    import app.admin.review_service as review_module
    from app.admin.review_service import ReviewService

    monkeypatch.setattr(review_module, "PIB_PDF", tmp_path / "missing-pib.pdf")
    monkeypatch.setattr(review_module, "SHA_FILES", {})
    return ReviewService(API_DSN, queue_path=tmp_path / "missing-queue.json")


def _seed_pib_medicine():
    suffix = GENERIC.lower()
    rows = _api_sql(
        "insert into public.medicines"
        " (generic_name, normalized_name, manufacturer, strength_text,"
        "  dosage_form, route_of_admin, country_code, regulatory_status,"
        "  verification_status, is_published)"
        " values (%s,%s,'Synthetic Laboratories QA','10 mg','Tablet','oral',"
        "  'IN','unknown','pending_review',false) returning id",
        (GENERIC, suffix),
    )
    medicine_id = str(rows[0][0])
    # ingredients survive the per-test medicines truncate; keep names unique.
    ingredient_name = f"syntheticqa428 ingredient {uuid.uuid4().hex[:8]}"
    rows = _api_sql(
        "insert into public.ingredients (name, normalized_name)"
        " values (%s,%s) returning id",
        (ingredient_name, ingredient_name),
    )
    ingredient_id = str(rows[0][0])
    _api_sql(
        "insert into public.medicine_ingredients (medicine_id, ingredient_id, strength_text)"
        " values (%s,%s,'10 mg')",
        (medicine_id, ingredient_id),
    )
    _api_sql(
        "insert into public.medicine_sources"
        " (medicine_id, title, url, source_type, publisher, jurisdiction,"
        "  source_hash, licence_status, verification_status, source_id,"
        "  reference_identifier, data_version, parser_name, parser_version,"
        "  extraction_run_id)"
        " values (%s,'PIB PMBJP medicine-list annexure (synthetic)',"
        "  'https://static.pib.gov.in/WriteReadData/specificdocs/documents/2026/feb/doc202626781701.pdf',"
        "  'regulator','Press Information Bureau, Government of India','IN',"
        "  %s,'unknown','pending_review','pib_pmbjp',%s,null,"
        "  'pib_pmbjp','1.0.0','synthetic-qa-428')",
        (medicine_id, PIB_SHA, REF),
    )
    return medicine_id


def _seed_proposal(service):
    proposal = {
        "field": "generic_name",
        "original_value": GENERIC,
        "proposed_value": PROPOSED,
        "evidence_class": "official_indian_confirmed",
        "reason": "synthetic_qa_fallback_fixture",
        "status": "proposed",
        "reference_identifier": REF,
        "source_id": "nlem2022",
        "source_url": "https://cdsco.gov.in/opencms/resources/UploadCDSCOWeb/2018/UploadConsumer/nlem2022.pdf",
        "source_organisation": "Central Drugs Standard Control Organisation (CDSCO), Government of India",
        "document_title": "National List of Essential Medicines 2022",
        "publication_date": "2022-09-13",
        "retrieved_at": "2026-12-12",
        "locator": "NLEM 2022 p.1 6.428",
        "sha256": PROPOSAL_SHA,
        "jurisdiction": "IN",
        "source_type": "regulator",
    }
    service.sync_items([{
        "item_id": "PROP-QA-428",
        "item_type": "proposal",
        "priority": 1,
        "tier_label": "synthetic",
        "reference_identifier": REF,
        "allowed_decisions": ["approve", "reject"],
        "proposal": proposal,
    }])


def _seed_approved_decision(clinical_service):
    clinical_service.bootstrap_first_super_admin("root@example.org", API_SUPER_PW, "Root")
    actor_id = _api_sql(
        "select id from public.admin_users where email = 'root@example.org'"
    )[0][0]
    _api_sql(
        "insert into public.admin_review_decisions"
        " (item_id, actor_id, decision, reason, version, idempotency_key)"
        " values ('PROP-QA-428',%s,'approve','synthetic fallback preview',1,"
        "  'synthetic-qa-428-decision')",
        (actor_id,),
    )


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_qa_falls_back_to_database_when_preserved_files_absent(
        clinical_client, clinical_service, monkeypatch, tmp_path):
    service = _fallback_service(clinical_client, monkeypatch, tmp_path)
    _seed_pib_medicine()
    _seed_proposal(service)

    result = service.qa()
    assert result["available"] is True, result
    assert result["queue_source"] == "database_proposals"
    assert result["records_source"] == "database"
    assert result["expected_sha_source"] == "unavailable_on_server"
    assert result["records_loaded"] == 1
    report = result["automated_qa"]
    assert report["failed"] == 0, report["failures"]
    assert report["passed"] == report["total"] > 0
    assert result["automated_qa_not_human_approval"] is True


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_apply_preview_falls_back_to_database_and_stays_read_only(
        clinical_client, clinical_service, monkeypatch, tmp_path):
    service = _fallback_service(clinical_client, monkeypatch, tmp_path)
    medicine_id = _seed_pib_medicine()
    _seed_proposal(service)
    _seed_approved_decision(clinical_service)

    decisions_before = _api_sql("select count(*) from public.admin_review_decisions")[0][0]
    result = service.apply_preview()
    assert result["available"] is True, result
    assert result["records_source"] == "database"
    assert result["read_only"] is True
    assert result["report"]["status"] == "applied", result["report"]
    assert len(result["would_change"]) == 1
    change = result["would_change"][0]
    assert change["field"] == "generic_name"
    assert change["original_value"] == GENERIC
    assert change["proposed_value"] == PROPOSED
    assert result["records_unchanged"] == result["records_loaded"] - 1

    # Strictly read-only: medicine row untouched, no new decisions.
    generic_now = _api_sql(
        "select generic_name from public.medicines where id = %s", (medicine_id,)
    )[0][0]
    assert generic_now == GENERIC
    decisions_after = _api_sql("select count(*) from public.admin_review_decisions")[0][0]
    assert decisions_after == decisions_before


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_qa_and_preview_stay_unavailable_without_files_or_rows(
        clinical_client, clinical_service, monkeypatch, tmp_path):
    # Reset DB (via clinical_client) has no PIB medicines and no proposal
    # items: the honest unavailable response is preserved, not fabricated.
    service = _fallback_service(clinical_client, monkeypatch, tmp_path)
    qa = service.qa()
    assert qa["available"] is False and "reason" in qa
    preview = service.apply_preview()
    assert preview["available"] is False and "reason" in preview
