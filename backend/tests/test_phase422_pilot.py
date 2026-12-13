"""Phase 4.22 focused tests: real-document metadata handling, failure
modes, jurisdiction isolation, and review/publish gates.

All fixtures are SYNTHETIC (in-memory client + labelled synthetic SPL
XML). The genuine DailyMed pilot documents were acquired and staged by
scripts/dailymed_pilot.py against production; no synthetic document in
this file touches production.
"""

import hashlib

import pytest

from app.ingestion.acquisition import ingredient_identity_match
from app.ingestion.adapters.base import AdapterError
from app.ingestion.adapters.dailymed import DailyMedAdapter
from app.ingestion.artifacts import ArtifactValidationFailed, sniff_mime
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.provenance import build_extraction_provenance
from app.ingestion.validator import validate_record
from app.repositories.medicine_repository import MedicineRepository

from fake_supabase import InMemorySupabaseClient, example_raw_record
from test_adapters import SETID, SPL_XML, _dailymed_adapter

SYNTH_SHA = hashlib.sha256(SPL_XML.encode("utf-8")).hexdigest()


def _pipeline():
    client = InMemorySupabaseClient()
    return client, IngestionPipeline(MedicineRepository(client))


# -- SPL evidence format gate (Phase 4.22 sniff exception) -----------------------


def test_spl_xml_accepted_only_in_hl7_namespace():
    real_shape = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<document xmlns="urn:hl7-org:v3"><title>synthetic</title></document>'
    )
    assert sniff_mime(real_shape, "label.xml") == "application/xml"
    assert sniff_mime(SPL_XML.encode(), "label.xml") == "application/xml"


@pytest.mark.parametrize("content,name", [
    (b"<html><script>alert(1)</script></html>", "page.xml"),
    (b'<?xml version="1.0"?><!DOCTYPE x><document xmlns="urn:hl7-org:v3"/>', "s.xml"),
    (b'<?xml version="1.0"?><document xmlns="urn:example:other"/>', "s.xml"),
    (b"<document>no namespace</document>", "s.xml"),
])
def test_non_spl_xml_still_blocked(content, name):
    with pytest.raises(ArtifactValidationFailed):
        sniff_mime(content, name)


def test_spl_rejected_under_wrong_extension():
    with pytest.raises(ArtifactValidationFailed):
        sniff_mime(SPL_XML.encode(), "label.txt")


# -- strict identity matching (no salt guessing) ----------------------------------


def test_salt_form_does_not_match_generic_identity():
    assert ingredient_identity_match("CETIRIZINE HYDROCHLORIDE", {"cetirizine"}) is False
    assert ingredient_identity_match("ATORVASTATIN CALCIUM TRIHYDRATE", {"atorvastatin"}) is False
    assert ingredient_identity_match("IBUPROFEN", {"ibuprofen"}) is True
    assert ingredient_identity_match("aspirin", {"aspirin"}) is True
    assert ingredient_identity_match(None, {"aspirin"}) is False


# -- real-document metadata shape (synthetic SPL through the real adapter) --------


def test_synthetic_spl_metadata_and_hash():
    adapter = DailyMedAdapter(fetch=lambda url: (_ for _ in ()).throw(AdapterError("unused")))
    record, _missing = adapter.parse_spl(
        SPL_XML, setid="synthetic-setid-422", title="SYNTHETIC LABEL",
        spl_version="3", published_date="2026-01-01")
    source = record["sources"][0]
    assert source["reference_identifier"] == "synthetic-setid-422"
    assert source["data_version"] == 3
    assert source["jurisdiction"] == "US"
    assert source["source_hash"] == SYNTH_SHA
    assert record["country_code"] == "US"
    assert record["regulatory_status"] == "unknown"


def test_hash_mismatch_detects_content_drift():
    adapter = DailyMedAdapter(fetch=lambda url: (_ for _ in ()).throw(AdapterError("unused")))
    record, _ = adapter.parse_spl(SPL_XML, setid="s1", spl_version="1")
    tampered = SPL_XML.replace("example verified purpose", "TAMPERED purpose")
    record2, _ = adapter.parse_spl(tampered, setid="s1", spl_version="1")
    assert record["sources"][0]["source_hash"] != record2["sources"][0]["source_hash"]
    assert record2["sources"][0]["source_hash"] == hashlib.sha256(tampered.encode()).hexdigest()


def test_spl_version_change_detected():
    adapter = DailyMedAdapter(fetch=lambda url: (_ for _ in ()).throw(AdapterError("unused")))
    v3, _ = adapter.parse_spl(SPL_XML, setid="s1", spl_version="3")
    v4, _ = adapter.parse_spl(SPL_XML, setid="s1", spl_version="4")
    assert v3["sources"][0]["data_version"] == 3
    assert v4["sources"][0]["data_version"] == 4


def test_incomplete_download_and_malformed_document_fail_honestly():
    spl_url = f"https://dailymed.nlm.nih.gov/dailymed/services/v2/spls/{SETID}.xml"
    failing = _dailymed_adapter(failing=(spl_url,))
    result = failing.build_records("example")
    assert result.records == []
    assert result.errors and result.errors[0]["stage"] == "download"

    adapter = DailyMedAdapter(fetch=lambda url: (_ for _ in ()).throw(AdapterError("unused")))
    with pytest.raises(AdapterError):
        adapter.parse_spl("this is not xml", setid="bad")


def test_dosage_section_never_becomes_claim():
    result = _dailymed_adapter().build_records("example")
    record = result.records[0]
    assert {c["claim_type"] for c in record["claims"]} == {"indication", "side_effect", "storage"}
    assert all("dosage" not in c["claim_type"] for c in record["claims"])


# -- staged US record: metadata persistence + idempotency --------------------------


def _us_record():
    record = example_raw_record(
        generic_name="IBUPROFEN",
        strength="200 mg",
        dosage_form="tablet",
        route="oral",
        country_code="US",
        ingredients=[{"name": "IBUPROFEN", "strength": "200 mg"}],
    )
    record.pop("regulatory_status", None)
    record["sources"] = [{
        "title": "SYNTHETIC SPL LABEL (test fixture)",
        "url": "https://example.invalid/spl",
        "source_type": "official_label",
        "publisher": "US National Library of Medicine (DailyMed)",
        "reference_identifier": "synthetic-setid-422",
        "data_version": 3,
        "accessed_at": "2026-12-13",
        "effective_at": "2026-01-01",
        "jurisdiction": "US",
        "source_hash": SYNTH_SHA,
        "licence_status": "permitted",
        "extraction": build_extraction_provenance(
            source_id="dailymed_spl", document_sha256=SYNTH_SHA,
            locator="synthetic-setid-422", original_text="SYNTHETIC SPL LABEL",
            jurisdiction="US", extraction_run_id="phase422-synthetic",
            extracted_at="2026-12-13T00:00:00+00:00"),
    }]
    record["sources"][0]["extraction"]["source_id"] = None  # no registry FK row
    record["claims"] = [{
        "claim_type": "indication", "text": "Synthetic fixture indication.",
        "source_index": 0, "jurisdiction": "US",
        "evidence_locator": "SPL section LOINC 34067-9",
        "evidence_classification": "direct_extraction",
    }]
    return record


def test_us_metadata_and_provenance_persisted():
    client, pipeline = _pipeline()
    report = pipeline.ingest_records([_us_record()], source_name="Synthetic SPL", operator="T")
    assert (report.staged, report.rejected) == (1, 0)
    med = client.tables["medicines"][0]
    assert med["country_code"] == "US"
    assert med["regulatory_status"] == "unknown"
    assert med["verification_status"] == "pending_review"
    assert med["is_published"] is False
    source = client.tables["medicine_sources"][0]
    assert source["jurisdiction"] == "US"
    assert source["source_hash"] == SYNTH_SHA
    assert source["parser_name"] == "dailymed_spl"
    assert source["provenance_status"] == "current"
    assert source["source_id"] is None
    claim = client.tables["medicine_claims"][0]
    assert claim["jurisdiction"] == "US"
    assert claim["evidence_locator"] == "SPL section LOINC 34067-9"
    assert claim["is_verified"] is False


def test_reacquisition_is_idempotent():
    client, pipeline = _pipeline()
    first = pipeline.ingest_records([_us_record()], source_name="Synthetic SPL", operator="T")
    second = pipeline.ingest_records([_us_record()], source_name="Synthetic SPL", operator="T")
    assert (first.staged, second.staged, second.duplicates) == (1, 0, 1)
    assert len(client.tables["medicines"]) == 1
    assert len(client.tables["medicine_claims"]) == 1  # no double-staged claims


# -- jurisdiction isolation ---------------------------------------------------------


def test_us_evidence_cannot_become_indian_claim_or_approval():
    client, pipeline = _pipeline()
    record = _us_record()
    record["country_code"] = "IN"  # caller tries to reframe as Indian
    report = pipeline.ingest_records([record], source_name="Synthetic SPL", operator="T")
    assert report.staged == 1
    med = client.tables["medicines"][0]
    assert med["regulatory_status"] == "unknown"  # never Indian approval
    assert client.tables["medicine_sources"][0]["jurisdiction"] == "US"
    assert client.tables["medicine_claims"][0]["jurisdiction"] == "US"


def test_same_name_different_market_stays_separate_identities():
    client, pipeline = _pipeline()
    us = _us_record()
    indian = example_raw_record(generic_name="IBUPROFEN", strength="200 mg", dosage_form="tablet")
    indian["claims"] = []
    report = pipeline.ingest_records([us, indian], source_name="Synthetic", operator="T")
    assert report.staged == 2
    countries = sorted(m["country_code"] for m in client.tables["medicines"])
    assert countries == ["IN", "US"]


# -- review workflow gates (synthetic; proves blocked-by-default) --------------------


def test_publish_blocked_until_source_claim_and_medicine_verified():
    client, pipeline = _pipeline()
    repo = pipeline._repository
    pipeline.ingest_records([_us_record()], source_name="Synthetic SPL", operator="T")
    med_id = client.tables["medicines"][0]["id"]
    claim_id = client.tables["medicine_claims"][0]["id"]
    source_id = client.tables["medicine_sources"][0]["id"]

    with pytest.raises(ValueError):
        repo.publish_medicine(med_id, "Operator")

    # Reviewer inspects the exact passage via locator, then verifies claim.
    repo.verify_claim(claim_id, "IndependentReviewer")
    claim = client.tables["medicine_claims"][0]
    assert claim["is_verified"] is True
    assert claim["reviewer"] == "IndependentReviewer"
    assert claim["reviewed_at"]
    assert client.tables["medicines"][0]["is_published"] is False

    with pytest.raises(ValueError):
        repo.publish_medicine(med_id, "Operator")  # medicine still unverified

    repo.verify_source(source_id, "IndependentReviewer")
    repo.verify_medicine(med_id, "IndependentReviewer")
    published = repo.publish_medicine(med_id, "Operator")
    assert published["is_published"] is True  # synthetic chain only; pilot never does this


def test_unverified_claim_cannot_verify_medicine():
    client, pipeline = _pipeline()
    repo = pipeline._repository
    pipeline.ingest_records([_us_record()], source_name="Synthetic SPL", operator="T")
    med_id = client.tables["medicines"][0]["id"]
    with pytest.raises(ValueError, match="no verified claim"):
        repo.verify_medicine(med_id, "Reviewer")
