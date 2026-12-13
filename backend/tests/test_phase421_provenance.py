"""Phase 4.21 focused tests: provenance hardening, acquisition gates,
evidence-to-claim traceability, and safety boundaries.

Synthetic fixtures only (in-memory client + the pre-existing synthetic
SPL_XML fixture, clearly labelled). Nothing here touches a live database
or inserts into production.
"""

import hashlib
from pathlib import Path

import pytest

from app.ingestion.acquisition import (
    dailymed_document_identity,
    ema_product_information_identity,
    evaluate_acquisition,
)
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.provenance import (
    build_extraction_provenance,
    canonicalize_text,
    parser_identity,
    source_row_hash,
)
from app.ingestion.validator import validate_record
from app.models import CLAIM_TYPES
from app.repositories.medicine_repository import MedicineRepository

from fake_supabase import InMemorySupabaseClient, example_raw_record
from test_adapters import _dailymed_adapter

REPO_ROOT = Path(__file__).resolve().parents[2]
SYNTH_SHA = hashlib.sha256(b"synthetic-phase421-fixture").hexdigest()


def _pipeline():
    client = InMemorySupabaseClient()
    return client, IngestionPipeline(MedicineRepository(client))


def _record_with_extraction(**overrides):
    record = example_raw_record(
        generic_name="Examplecin",
        strength="500 mg",
        dosage_form="Tablet",
        ingredients=[{"name": "example ingredient", "strength": "500 mg"}],
    )
    record["country_code"] = "IN"
    record["sources"] = [{
        "title": "Synthetic annexure (test fixture)",
        "url": "https://example.invalid/annexure.pdf",
        "source_type": "regulator",
        "publisher": "Example Bureau",
        "reference_identifier": "PIB annexure p.7 S.No.42 DrugCode.99",
        "accessed_at": "2026-12-13",
        "effective_at": "2026-02-06",
        "jurisdiction": "IN",
        "source_hash": SYNTH_SHA,
        "licence_status": "permitted",
        "extraction": build_extraction_provenance(
            source_id="pib_pmbjp", document_sha256=SYNTH_SHA,
            locator="PIB annexure p.7 S.No.42 DrugCode.99",
            original_text="Examplecin Tablets IP 500 mg",
            jurisdiction="IN", extraction_run_id="synthetic-run-421",
            extracted_at="2026-12-13T00:00:00+00:00",
        ),
    }]
    record["claims"] = []
    record.update(overrides)
    return record


# -- provenance persistence ------------------------------------------------------


def test_extraction_provenance_persisted_verbatim():
    client, pipeline = _pipeline()
    report = pipeline.ingest_records([_record_with_extraction()], source_name="Synthetic", operator="T")
    assert report.staged == 1
    source = client.tables["medicine_sources"][0]
    assert source["source_id"] == "pib_pmbjp"
    assert source["parser_name"] == parser_identity("pib_pmbjp")[0]
    assert source["parser_version"] == parser_identity("pib_pmbjp")[1]
    assert source["extraction_run_id"] == "synthetic-run-421"
    assert source["original_text"] == "Examplecin Tablets IP 500 mg"
    assert source["normalized_text"] == canonicalize_text("Examplecin Tablets IP 500 mg")
    assert source["source_row_hash"] == source_row_hash(
        source_id="pib_pmbjp", locator="PIB annexure p.7 S.No.42 DrugCode.99",
        original_text="Examplecin Tablets IP 500 mg", jurisdiction="IN")
    assert source["provenance_status"] == "current"
    assert source["extracted_at"] == "2026-12-13T00:00:00+00:00"
    # Exact locator preserved, never rewritten.
    assert source["reference_identifier"] == "PIB annexure p.7 S.No.42 DrugCode.99"


def test_legacy_record_without_extraction_stays_explicitly_unavailable():
    client, pipeline = _pipeline()
    record = example_raw_record()
    record["claims"] = []
    report = pipeline.ingest_records([record], source_name="Synthetic", operator="T")
    assert report.staged == 1
    source = client.tables["medicine_sources"][0]
    assert source["provenance_status"] == "legacy_unavailable"
    assert source["source_row_hash"] is None
    assert source["original_text"] is None
    assert source["parser_name"] is None


def test_malformed_source_row_hash_rejected():
    record = _record_with_extraction()
    record["sources"][0]["extraction"] = dict(
        record["sources"][0]["extraction"], source_row_hash="not-a-hash")
    _staged, errors = validate_record(record)
    assert any("source_row_hash" in e for e in errors)


def test_row_hash_detects_text_drift():
    base = dict(source_id="pib_pmbjp", locator="S.No.1", jurisdiction="IN")
    h1 = source_row_hash(original_text="Examplecin 500 mg", **base)
    h2 = source_row_hash(original_text="Examplecin 250 mg", **base)
    assert h1 != h2
    # Whitespace-only drift canonicalizes away; content drift does not.
    assert h1 == source_row_hash(original_text="  Examplecin   500 mg ", **base)


def test_migration_declares_immutability_and_queue():
    sql = (REPO_ROOT / "supabase/migrations/20261212300000_phase421_provenance_hardening.sql").read_text(encoding="utf-8")
    for needle in ("medicine_sources_provenance_immutable", "is immutable once set",
                   "identity_quality_issues", "identity_quality_issue_events",
                   "replayed_backfill", "provenance_status"):
        assert needle in sql, needle
    assert "'dosage'" not in sql.lower()


# -- acquisition foundation -------------------------------------------------------


@pytest.mark.parametrize("source_id", ["cdsco_sugam_web", "mohfw_stg"])
def test_excluded_sources_blocked_even_with_permitted_decision(source_id):
    decision = evaluate_acquisition(source_id, scope="store", latest_licence_decision="permitted")
    assert decision.allowed is False
    assert "source_excluded" in decision.blockers


@pytest.mark.parametrize("decision_value", [None, "permitted_with_restrictions", "deferred", "not_permitted"])
def test_permission_required_needs_exact_permitted(decision_value):
    # pmbi_products is permission_required in the registry.
    decision = evaluate_acquisition("pmbi_products", scope="store", latest_licence_decision=decision_value)
    assert decision.allowed is False
    assert "licence_not_permitted" in decision.blockers


def test_permission_required_permitted_allows_store_and_extract():
    for scope in ("store", "extract"):
        decision = evaluate_acquisition("pmbi_products", scope=scope, latest_licence_decision="permitted")
        assert decision.allowed is True
        assert decision.jurisdiction == "IN"


def test_supported_source_needs_no_licence_decision():
    decision = evaluate_acquisition("pib_pmbjp", scope="store")
    assert decision.allowed is True


def test_unknown_source_and_bad_scope_blocked():
    assert evaluate_acquisition("nope_source").allowed is False
    assert evaluate_acquisition("pib_pmbjp", scope="publish").allowed is False


def test_jurisdiction_never_rewritten():
    # WHO is GLOBAL in the registry: IN demand blocks, jurisdiction stays GLOBAL.
    decision = evaluate_acquisition("who_eml_2025", scope="store",
                                    latest_licence_decision="permitted",
                                    document_jurisdiction="IN")
    assert decision.allowed is False
    assert decision.jurisdiction == "GLOBAL"
    assert "jurisdiction_mismatch" in decision.blockers


def test_foreign_evidence_never_becomes_indian_approval():
    record = example_raw_record()
    record["country_code"] = "US"
    record.pop("regulatory_status", None)  # absent must default to unknown
    record["sources"][0]["jurisdiction"] = "US"
    record["claims"] = []
    staged, errors = validate_record(record)
    assert errors == []
    assert staged.medicine.regulatory_status == "unknown"
    assert staged.medicine.country_code == "US"
    assert staged.sources[0].jurisdiction == "US"


def test_manual_only_path_flagged():
    decision = evaluate_acquisition("cdsco_manual", scope="store", latest_licence_decision="permitted")
    assert decision.manual_only is True
    assert decision.allowed is True


def test_ema_identity_requires_exact_smpc_document():
    _ident, blockers = ema_product_information_identity(
        product_name="Exampleproduct", document_type="product page",
        version=None, source_url="https://example.invalid/page")
    assert "ema_document_not_smpc" in blockers
    assert "ema_document_version_unknown" in blockers
    ident, blockers = ema_product_information_identity(
        product_name="Exampleproduct", document_type="SmPC",
        version="2026-01", source_url="https://example.invalid/smpc.pdf")
    assert blockers == ()
    assert ident["jurisdiction"] == "EU"


def test_dailymed_identity_requires_setid_version_effective():
    _ident, blockers = dailymed_document_identity(
        setid=None, version="3", effective_at="2026-01-15",
        source_url="https://example.invalid/spl.xml")
    assert "dailymed_setid_unknown" in blockers
    ident, blockers = dailymed_document_identity(
        setid="abc", version="3", effective_at="2026-01-15",
        source_url="https://example.invalid/spl.xml")
    assert blockers == ()
    assert ident["jurisdiction"] == "US"


# -- evidence-to-claim traceability ------------------------------------------------


def test_claim_evidence_fields_persist_and_stay_unpublished():
    client, pipeline = _pipeline()
    record = _record_with_extraction()
    record["claims"] = [{
        "claim_type": "indication",
        "text": "Synthetic fixture indication text.",
        "source_index": 0,
        "evidence_locator": "Annexure section 4.1 (synthetic)",
        "document_sha256": SYNTH_SHA,
        "parser_name": "synthetic_parser",
        "parser_version": "0.0.1",
        "extraction_run_id": "synthetic-run-421",
        "evidence_classification": "direct_extraction",
    }]
    report = pipeline.ingest_records([record], source_name="Synthetic", operator="T")
    assert report.staged == 1
    claim = client.tables["medicine_claims"][0]
    assert claim["evidence_locator"] == "Annexure section 4.1 (synthetic)"
    assert claim["document_sha256"] == SYNTH_SHA
    assert claim["parser_name"] == "synthetic_parser"
    assert claim["extraction_run_id"] == "synthetic-run-421"
    assert claim["evidence_classification"] == "direct_extraction"
    # Evidence never auto-verifies or auto-publishes.
    assert claim["is_verified"] is False
    assert claim["verification_status"] == "pending_review"
    assert client.tables["medicines"][0]["is_published"] is False


@pytest.mark.parametrize("claim_type", CLAIM_TYPES)
def test_all_six_claim_types_accepted(claim_type):
    record = _record_with_extraction()
    record["claims"] = [{"claim_type": claim_type, "text": "Synthetic fixture text.", "source_index": 0}]
    staged, errors = validate_record(record)
    assert errors == []
    assert staged.claims[0].claim_type == claim_type


def test_dosage_claim_with_evidence_fields_still_rejected():
    record = _record_with_extraction()
    record["claims"] = [{
        "claim_type": "dosage", "text": "Synthetic dosage text.", "source_index": 0,
        "evidence_locator": "Section 4.2", "evidence_classification": "direct_extraction",
    }]
    _staged, errors = validate_record(record)
    assert any("dosage" in e for e in errors)


def test_unknown_evidence_classification_rejected():
    record = _record_with_extraction()
    record["claims"] = [{
        "claim_type": "warning", "text": "Synthetic text.", "source_index": 0,
        "evidence_classification": "model_generated",
    }]
    _staged, errors = validate_record(record)
    assert any("evidence_classification" in e for e in errors)


def test_conflicting_claims_stay_unresolved():
    client, pipeline = _pipeline()
    record = _record_with_extraction()
    record["claims"] = [
        {"claim_type": "indication", "text": "Synthetic claim A.", "source_index": 0,
         "evidence_locator": "Section 1"},
        {"claim_type": "indication", "text": "Synthetic claim B (conflicts).", "source_index": 0,
         "evidence_locator": "Section 2"},
    ]
    pipeline.ingest_records([record], source_name="Synthetic", operator="T")
    claims = client.tables["medicine_claims"]
    assert len(claims) == 2
    assert all(c["verification_status"] == "pending_review" and not c["is_verified"] for c in claims)
    assert client.tables["medicines"][0]["is_published"] is False


def test_synthetic_dailymed_demo_locators_and_no_dosage_section():
    """Clearly-labelled synthetic demo: pre-existing SPL_XML fixture only."""
    result = _dailymed_adapter().build_records("example")
    assert result.errors == []
    record = result.records[0]
    types = {c["claim_type"] for c in record["claims"]}
    assert "dosage" not in types
    assert types == {"indication", "side_effect", "storage"}
    for claim in record["claims"]:
        assert claim["evidence_locator"].startswith("SPL section LOINC ")
        assert claim["evidence_classification"] == "direct_extraction"
        assert claim["jurisdiction"] == "US"

    client, pipeline = _pipeline()
    report = pipeline.ingest_records([record], source_name="Synthetic SPL demo", operator="T")
    assert (report.staged, report.rejected) == (1, 0)
    med = client.tables["medicines"][0]
    assert med["country_code"] == "US"
    assert med["regulatory_status"] == "unknown"
    assert med["is_published"] is False
    claims = client.tables["medicine_claims"]
    assert len(claims) == 3
    assert all(c["jurisdiction"] == "US" for c in claims)
    assert {c["evidence_locator"] for c in claims} == {
        "SPL section LOINC 34067-9",
        "SPL section LOINC 34084-4",
        "SPL section LOINC 44425-7",
    }
