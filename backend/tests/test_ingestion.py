"""Ingestion tests: normalization, parsing, validation, pipeline behaviour."""

import pytest

from app.ingestion import parser
from app.ingestion.normalizer import normalize_key, normalize_name, normalize_strength_text, strength_key
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.validator import validate_record
from app.repositories.medicine_repository import MedicineRepository

from fake_supabase import InMemorySupabaseClient, example_raw_record


def test_normalizers():
    assert normalize_name("  ParaCetamol  500mg ") == "paracetamol 500mg"
    assert normalize_strength_text("500 MG") == "500 mg"
    assert normalize_strength_text("500mg") == "500 mg"
    assert normalize_strength_text(None) is None
    assert strength_key("500MG") == "500 mg"
    assert normalize_key(None) == ""


def test_parse_json_payloads():
    assert parser.parse_json('[{"generic_name": "ExampleTablet"}]')[0]["generic_name"] == "ExampleTablet"
    wrapped = parser.parse_json('{"records": [{"generic_name": "ExampleTablet"}]}')
    assert wrapped[0]["generic_name"] == "ExampleTablet"
    with pytest.raises(ValueError):
        parser.parse_json("{not json")
    with pytest.raises(ValueError):
        parser.parse_json("[1, 2]")


def test_parse_csv_payload():
    text = (
        "generic_name,brands,ingredients,requires_prescription,"
        "source_title,source_url,source_type,claims_json\n"
        'ExampleTablet,ExampleBrand,"example ingredient=500 mg",true,'
        "Example Regulator Label,https://example.invalid/label,official_label,"
        '"[{""claim_type"": ""indication"", ""text"": ""Example purpose."", ""source_index"": 0}]"\n'
    )
    records = parser.parse_csv(text)
    assert len(records) == 1
    record = records[0]
    assert record["brands"] == ["ExampleBrand"]
    assert record["ingredients"] == [{"name": "example ingredient", "strength": "500 mg"}]
    assert record["requires_prescription"] is True
    assert record["sources"][0]["url"] == "https://example.invalid/label"
    assert record["claims"][0]["claim_type"] == "indication"
    with pytest.raises(ValueError):
        parser.parse_csv("name,url\nexample,https://example.invalid\n")


def test_validator_accepts_valid_record_unverified():
    raw = example_raw_record()
    raw["sources"][0]["is_verified"] = True  # payload must not self-verify
    raw["claims"][0]["is_verified"] = True
    staged, errors = validate_record(raw)

    assert errors == []
    assert staged is not None
    assert staged.medicine.generic_name == "ExampleTablet"
    assert staged.sources[0].is_verified is False
    assert staged.claims[0].is_verified is False


def test_validator_rejects_incomplete_and_malformed_records():
    raw = example_raw_record(generic_name="  ")
    raw["sources"][0]["url"] = "http://example.invalid/label"
    raw["regulatory_status"] = "bogus"
    staged, errors = validate_record(raw)

    assert staged is None
    assert len(errors) >= 3  # all problems are collected, not fail-fast


def test_validator_rejects_dosage_claims_and_bad_links():
    raw = example_raw_record()
    raw["claims"] = [
        {"claim_type": "dosage", "text": "Take two daily.", "source_index": 0},
        {"claim_type": "indication", "text": "Example purpose.", "source_index": 9},
    ]
    staged, errors = validate_record(raw)

    assert staged is None
    assert any("claim_type" in error for error in errors)
    assert any("source_index" in error for error in errors)


def test_pipeline_stages_rejects_and_detects_duplicates():
    client = InMemorySupabaseClient()
    pipeline = IngestionPipeline(MedicineRepository(client))
    invalid = example_raw_record(generic_name="BrokenTablet")
    invalid["sources"] = []

    report = pipeline.ingest_records(
        [example_raw_record(), invalid],
        source_name="Example Regulator",
        source_type="official_label",
        operator="Operator",
    )

    assert (report.received, report.staged, report.rejected, report.duplicates) == (2, 1, 1, 0)
    assert len(client.tables["medicines"]) == 1
    staged_row = client.tables["medicines"][0]
    # Staged records are never auto-verified or published.
    assert staged_row["verification_status"] == "pending_review"
    assert staged_row["is_published"] is False
    assert client.tables["medicine_sources"][0]["is_verified"] is False

    second = pipeline.ingest_records(
        [example_raw_record()],
        source_name="Example Regulator",
        source_type="official_label",
        operator="Operator",
    )
    assert (second.staged, second.duplicates) == (0, 1)
    # Duplicate detected: existing row untouched, nothing overwritten.
    assert len(client.tables["medicines"]) == 1
    assert client.tables["medicines"][0]["data_version"] == 1

    runs = client.tables["ingestion_runs"]
    assert runs[-1]["records_duplicate"] == 1
    actions = [row["action"] for row in client.tables["medicine_audit_log"]]
    assert actions == ["staged"]
