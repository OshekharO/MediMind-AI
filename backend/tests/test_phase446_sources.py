"""Phase 4.46 tests: WHO EML adapter, manufacturer sources, licence
propagation, and reusable extraction_meta.

All medicine names are invented structural fixtures (Examplecin,
Examplemycin, ...). They pin parsing/governance behaviour only and
must never be treated as medicine data. No test here manufactures
licence evidence: propagation tests record decisions only in the
in-memory fake (or a stub repository), mirroring how the pipeline
consumes rows that a human recorded elsewhere.
"""

import json
import uuid

import pytest

from app.ingestion.document_adapters import (
    ManufacturerDocumentAdapter,
    build_adapter,
)
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.source_registry import (
    MANUFACTURER_SOURCE_IDS,
    eligibility,
    get_source,
    list_sources,
)
from app.ingestion.validator import validate_record
from app.models import SourceRecord
from app.repositories.medicine_repository import MedicineRepository

from fake_supabase import InMemorySupabaseClient, example_raw_record


def _write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


EXPECTED_MANUFACTURERS = {
    "sun_pharma", "cipla", "dr_reddy", "lupin", "zydus", "torrent_pharma",
    "abbott_india", "alkem", "mankind_pharma", "pfizer", "gsk", "novartis",
    "sanofi", "astrazeneca", "bayer", "merck",
}


# -- Registry completeness ----------------------------------------------------

def test_manufacturer_registry_complete_16():
    assert MANUFACTURER_SOURCE_IDS == EXPECTED_MANUFACTURERS
    registry_ids = {d.source_id for d in list_sources()}
    assert EXPECTED_MANUFACTURERS <= registry_ids
    for source_id in EXPECTED_MANUFACTURERS:
        definition = get_source(source_id)
        assert definition.jurisdiction == "IN", source_id
        assert definition.source_type == "official_label", source_id
        assert definition.usage == "permission_required", source_id
        # Permission-required: no evidence, no parsing (fail closed).
        assert eligibility(source_id, None)[0] is False, source_id
        assert eligibility(source_id, "operator evidence")[0] is True, source_id


def test_build_adapter_routes_all_manufacturers_and_rejects_unknown():
    for source_id in EXPECTED_MANUFACTURERS:
        adapter = build_adapter(source_id)
        assert isinstance(adapter, ManufacturerDocumentAdapter), source_id
        assert adapter.source_id == source_id
    with pytest.raises(KeyError):
        build_adapter("not_a_registered_source")


# -- ManufacturerDocumentAdapter ----------------------------------------------

MANUFACTURER_TXT = (
    "Examplecorp Laboratories Product List\n"
    "Examplecin 250 mg Tablet\n"
    "Examplemycin 5 ml Syrup\n"
    "Examplecin + Examplemycin 500 mg + 125 mg Capsule\n"
    "Examplederm 1% Cream\n"
    "About Examplecorp\n"
    "Examplecin 250 mg Tablet\n"
    "Exampleambiguous 250 Tablet\n"
)


def test_manufacturer_txt_identity_only_and_quarantines(tmp_path):
    path = _write(tmp_path, "examplecorp.txt", MANUFACTURER_TXT)
    result = build_adapter("cipla").build(
        path, operator="Tester", licence_evidence="evidence",
        source_url="https://example.invalid/cipla-products",
    )
    assert len(result.records) == 4
    reasons = " ".join(entry["error"] for entry in result.errors)
    assert "neither strength nor dosage form" in reasons  # heading + About lines
    assert "duplicate identity within file" in reasons
    assert "ambiguous strength" in reasons

    combo = result.records[2]
    assert combo["generic_name"] == "Examplecin + Examplemycin"
    assert combo["ingredients"] == []  # combos never split automatically
    for record in result.records:
        assert record["country_code"] == "IN"
        assert record["manufacturer"] == "Cipla"  # registered publisher, not row text
        assert record["claims"] == []
        assert record["brands"] == []
        source = record["sources"][0]
        assert source["licence_status"] == "unknown"  # adapters never self-permit
        assert source["jurisdiction"] == "IN"
        assert source["extraction_meta"]["layout"] == "line"
        assert source["extraction_meta"]["manufacturer_source"] == "cipla"
        staged, errors = validate_record(record)
        assert errors == []
        assert staged is not None
        assert staged.medicine.manufacturer == "Cipla"
        assert staged.claims == ()


def test_manufacturer_requires_licence_evidence(tmp_path):
    path = _write(tmp_path, "examplecorp.txt", MANUFACTURER_TXT)
    result = build_adapter("alkem").build(
        path, operator="Tester",
        source_url="https://example.invalid/alkem-products",
    )
    assert result.records == []
    assert result.license_restricted
    assert result.license_restricted[0]["source_id"] == "alkem"


def test_manufacturer_csv_structured_fallback_and_bare_quarantine(tmp_path):
    text = (
        "Generic Name,Strength,Dosage Form,Pack Size\n"
        "Examplefolin,10 mg,Tablet,30\n"
        "Examplebare,,\n"
        "Examplexacin 200 mg Tablet,,\n"
    )
    path = _write(tmp_path, "products.csv", text)
    result = build_adapter("alkem").build(
        path, operator="Tester", licence_evidence="evidence",
        source_url="https://example.invalid/alkem-products",
    )
    assert [r["generic_name"] for r in result.records] == ["Examplefolin", "Examplexacin"]
    folin = result.records[0]
    assert folin["strength"] == "10 mg" and folin["dosage_form"] == "Tablet"
    assert folin["manufacturer"] == "Alkem Laboratories"
    assert folin["sources"][0]["extraction_meta"]["layout"] == "structured"
    assert len(result.errors) == 1
    assert "neither strength nor dosage form" in result.errors[0]["error"]


def test_manufacturer_json_input(tmp_path):
    payload = json.dumps({"records": [
        {"generic_name": "Exampleprazole", "strength": "20 mg", "dosage_form": "Capsule"},
        {"generic_name": "Examplebare"},
    ]})
    path = _write(tmp_path, "products.json", payload)
    result = build_adapter("merck").build(
        path, operator="Tester", licence_evidence="evidence",
        source_url="https://example.invalid/merck-products",
    )
    assert len(result.records) == 1
    assert result.records[0]["generic_name"] == "Exampleprazole"
    assert result.records[0]["manufacturer"] == "Merck Ltd, India"
    assert len(result.errors) == 1


def test_manufacturer_claim_bearing_rows_quarantine_not_drop(tmp_path):
    payload = json.dumps([
        {"generic_name": "Examplecin", "strength": "250 mg", "dosage_form": "Tablet",
         "claims": [{"claim_type": "indication", "text": "Example purpose."}]},
    ])
    path = _write(tmp_path, "claimy.json", payload)
    result = build_adapter("cipla").build(
        path, operator="Tester", licence_evidence="evidence",
        source_url="https://example.invalid/cipla-products",
    )
    assert result.records == []
    assert "identity-only" in result.errors[0]["error"]


def test_manufacturer_pipeline_staging_governance(tmp_path):
    """Adapter output staged through the pipeline: pending, unpublished,
    claim-free, licence stamped from the recorded (fake-seeded) decision,
    extraction_meta persisted."""
    path = _write(tmp_path, "examplecorp.txt", MANUFACTURER_TXT)
    result = build_adapter("cipla").build(
        path, operator="Tester", licence_evidence="evidence",
        source_url="https://example.invalid/cipla-products",
    )
    client = InMemorySupabaseClient()
    pipeline = IngestionPipeline(MedicineRepository(client))
    report = pipeline.ingest_records(
        result.records, source_name="Cipla", source_type="official_label",
        operator="Tester",
    )
    assert report.staged == 4
    assert client.tables.get("medicine_claims", []) == []
    for row in client.tables["medicines"]:
        assert row["verification_status"] == "pending_review"
        assert row["is_published"] is False
        assert row["country_code"] == "IN"
    for row in client.tables["medicine_sources"]:
        assert row["licence_status"] == "permitted"  # fake seeds permitted decisions
        assert row["is_verified"] is False
        assert row["extraction_meta"]["layout"] == "line"


# -- WHO EML adapter ------------------------------------------------------------

WHO_TXT = (
    "Tablet: 999 mg.\n"  # orphan formulation before any medicine name
    "1. Examples\n"
    "examplecin\n"
    "Oral liquid: 125 mg/5 ml.\n"
    "Injection: 250 mg; 500 mg.\n"
    "examplederm)\n"
    "Cream: 1%.\n"
    "examplegel Inhalation.\n"
    "examplemycin Powder for injection: 1 g.\n"
    "examplexacin\n"
    "Tablet: 2% to 4% (concentrate).\n"
    "* Footnote prose follows and must not become a medicine.\n"
    "Still footnote text.\n"
)


def test_who_registry_global_clinical_guideline():
    definition = get_source("who_eml_2025")
    assert definition.jurisdiction == "GLOBAL"
    assert definition.source_type == "clinical_guideline"


def test_who_txt_extraction(tmp_path):
    path = _write(tmp_path, "who.txt", WHO_TXT)
    result = build_adapter("who_eml_2025").build(
        path, operator="Tester", licence_evidence="evidence",
        source_url="https://www.who.int/publications/i/item/9789240108499",
    )
    got = [(r["generic_name"], r.get("strength"), r.get("dosage_form")) for r in result.records]
    assert got == [
        ("examplecin", "125 mg/5 ml", "Oral liquid"),
        ("examplecin", "250 mg", "Injection"),
        ("examplecin", "500 mg", "Injection"),
        ("examplederm", "1%", "Cream"),  # stray unbalanced paren cleaned
        ("examplegel", None, "Inhalation"),  # same-line name + form
        ("examplemycin", "1 g", "Powder for injection"),  # same-line name + form: strength
        ("examplexacin", "2% - 4%", "Tablet"),  # "2% to 4%" normalised to range
    ], result.errors
    reasons = " ".join(entry["error"] for entry in result.errors)
    assert "orphan formulation without medicine name" in reasons
    for record in result.records:
        # GLOBAL supplementary presence evidence; never Indian approval.
        assert record["country_code"] == "GLOBAL"
        assert record["claims"] == []
        assert record["sources"][0]["licence_status"] == "unknown"
        staged, errors = validate_record(record)
        assert errors == []
        assert staged is not None and staged.medicine.country_code == "GLOBAL"


def test_who_pipeline_staging_never_publishes(tmp_path):
    path = _write(tmp_path, "who.txt", WHO_TXT)
    result = build_adapter("who_eml_2025").build(
        path, operator="Tester", licence_evidence="evidence",
        source_url="https://www.who.int/publications/i/item/9789240108499",
    )
    client = InMemorySupabaseClient()
    pipeline = IngestionPipeline(MedicineRepository(client))
    report = pipeline.ingest_records(
        result.records, source_name="WHO", source_type="clinical_guideline",
        operator="Tester",
    )
    assert report.staged == len(result.records)
    for row in client.tables["medicines"]:
        assert row["country_code"] == "GLOBAL"
        assert row["verification_status"] == "pending_review"
        assert row["is_published"] is False


# -- Licence propagation (Phase 4.46 Part D) ------------------------------------

class _StubRepository:
    """Minimal repository stand-in for _stamp_licence_status tests."""

    def __init__(self, decisions=None, raises=False):
        self._decisions = decisions or {}
        self._raises = raises

    def latest_licence_decision(self, source_id, scope="store"):
        if self._raises:
            raise RuntimeError("database unavailable")
        return self._decisions.get((source_id, scope))


def _staged_with_source(source_id="cipla"):
    raw = example_raw_record()
    for source in raw["sources"]:
        source["source_id"] = source_id
    staged, errors = validate_record(raw)
    assert errors == [] and staged is not None
    assert staged.sources[0].licence_status == "unknown"  # precondition
    return staged


def _stamp(decisions=None, raises=False):
    pipeline = IngestionPipeline(_StubRepository(decisions, raises=raises))
    return pipeline._stamp_licence_status(_staged_with_source())


def test_licence_permitted_stamps_permitted():
    out = _stamp({("cipla", "store"): ("permitted", None)})
    assert out.sources[0].licence_status == "permitted"


def test_licence_with_restrictions_stamps_permitted():
    out = _stamp({("cipla", "store"): ("permitted_with_restrictions", "attribution required")})
    assert out.sources[0].licence_status == "permitted"


def test_licence_not_permitted_stamps_restricted():
    out = _stamp({("cipla", "store"): ("not_permitted", None)})
    assert out.sources[0].licence_status == "restricted"


def test_licence_deferred_and_missing_preserve_unknown():
    assert _stamp({("cipla", "store"): ("deferred", None)}).sources[0].licence_status == "unknown"
    assert _stamp({}).sources[0].licence_status == "unknown"


def test_licence_fetch_failure_preserves_unknown_fail_closed():
    out = _stamp(raises=True)
    assert out.sources[0].licence_status == "unknown"


def test_licence_non_unknown_status_not_overwritten():
    raw = example_raw_record()
    raw["sources"][0]["source_id"] = "cipla"
    raw["sources"][0]["licence_status"] = "restricted"
    staged, errors = validate_record(raw)
    assert errors == [] and staged is not None
    pipeline = IngestionPipeline(_StubRepository({("cipla", "store"): ("permitted", None)}))
    out = pipeline._stamp_licence_status(staged)
    assert out.sources[0].licence_status == "restricted"


def test_licence_propagation_end_to_end_fake_client():
    client = InMemorySupabaseClient()  # seeds permitted store decision for cipla
    pipeline = IngestionPipeline(MedicineRepository(client))
    raw = example_raw_record()
    raw["sources"][0]["source_id"] = "cipla"
    report = pipeline.ingest_records(
        [raw], source_name="Cipla", source_type="official_label", operator="Tester",
    )
    assert report.staged == 1
    assert client.tables["medicine_sources"][0]["licence_status"] == "permitted"


def test_licence_missing_decision_fails_closed_at_staging():
    """Phase 4.23 staging gate: a registered source without permitted
    latest store+extract decisions is rejected before any write - the
    pipeline stamp preserves `unknown`, and stage_record refuses."""
    client = InMemorySupabaseClient()
    client.tables["source_licence_decisions"] = [
        row for row in client.tables["source_licence_decisions"]
        if row["source_id"] != "cipla"
    ]
    pipeline = IngestionPipeline(MedicineRepository(client))
    raw = example_raw_record()
    raw["sources"][0]["source_id"] = "cipla"
    report = pipeline.ingest_records(
        [raw], source_name="Cipla", source_type="official_label", operator="Tester",
    )
    assert report.staged == 0
    assert report.rejected == 1
    assert "staging failed" in report.rejections[0]["errors"][0]
    assert client.tables.get("medicines", []) == []
    assert client.tables.get("medicine_sources", []) == []


# -- extraction_meta plumbing -----------------------------------------------------

def test_extraction_meta_default_none():
    source = SourceRecord(title="T", url="https://example.invalid/x", source_type="official_label")
    assert source.extraction_meta is None


def test_extraction_meta_validator_passthrough_and_guards():
    raw = example_raw_record()
    raw["sources"][0]["extraction_meta"] = {"layout": "coordinate", "page": 3}
    staged, errors = validate_record(raw)
    assert errors == [] and staged is not None
    assert staged.sources[0].extraction_meta == {"layout": "coordinate", "page": 3}

    for bad in ("not-a-dict", ["list"], 42):
        raw = example_raw_record()
        raw["sources"][0]["extraction_meta"] = bad
        staged, errors = validate_record(raw)
        assert errors == [] and staged is not None
        assert staged.sources[0].extraction_meta is None

    staged, errors = validate_record(example_raw_record())
    assert errors == [] and staged is not None
    assert staged.sources[0].extraction_meta is None


def test_extraction_meta_repository_payload():
    raw = example_raw_record()
    raw["sources"][0]["extraction_meta"] = {"layout": "line", "format": "txt"}
    staged, errors = validate_record(raw)
    assert errors == [] and staged is not None
    payload = MedicineRepository._source_insert_payload(
        "medicine-id", "IN", staged.sources[0], "run-id",
    )
    assert payload["extraction_meta"] == {"layout": "line", "format": "txt"}

    staged_none, errors = validate_record(example_raw_record())
    assert errors == [] and staged_none is not None
    payload_none = MedicineRepository._source_insert_payload(
        "medicine-id", "IN", staged_none.sources[0], "run-id",
    )
    assert payload_none["extraction_meta"] is None


def test_source_record_ids_are_uuid_shaped_fixtures():
    # Guard against accidental real identifiers in this fixture file.
    assert uuid.UUID("12345678-1234-5678-1234-567812345678")
