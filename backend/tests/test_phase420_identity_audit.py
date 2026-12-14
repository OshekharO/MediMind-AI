"""Phase 4.20 focused tests: identity integrity after the 4.19 population.

Covers the audit corrections and invariants for staged-but-unpublished
identities: populate/validator key contract (the 4.19 ingredient-strength
drop), combination integrity (one FDC medicine, per-ingredient strengths),
duplicate detection, provenance preservation, jurisdiction separation,
regulatory-status separation, and zero clinical-claim creation.
Synthetic fixtures only (in-memory client); no network or live database.
"""

import hashlib
import importlib.util
from pathlib import Path

import pytest

from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.validator import validate_record
from app.repositories.medicine_repository import MedicineRepository

from fake_supabase import InMemorySupabaseClient

REPO_ROOT = Path(__file__).resolve().parents[2]
PIB_SHA = "f54a140d9dc82880dcbb7672c18942417e8c9fe904376c742b6319665cdf9a08"


def _load_populate_module():
    path = REPO_ROOT / "scripts" / "populate_identities.py"
    spec = importlib.util.spec_from_file_location("phase419_populate", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _identity_record(**overrides):
    record = {
        "generic_name": "Examplecombo 10mg and Othercin 20mg",
        "strength": "10mg, 20mg",
        "dosage_form": "Tablet",
        "country_code": "IN",
        "brands": [],
        "ingredients": [
            {"name": "Examplecombo", "strength": "10mg"},
            {"name": "Othercin", "strength": "20mg"},
        ],
        "sources": [
            {
                "title": "Example annexure - example.pdf",
                "url": "https://static.example.invalid/annexure.pdf",
                "source_type": "regulator",
                "publisher": "Example Bureau",
                "reference_identifier": "PIB annexure p.1 S.No.1 DrugCode.1",
                "accessed_at": "2026-12-13",
                "effective_at": "2026-02-06",
                "jurisdiction": "IN",
                "source_hash": PIB_SHA,
                "licence_status": "permitted",
                "submitted_by": "phase419-population",
                "is_verified": True,  # payload must not self-verify
            }
        ],
        "claims": [],
    }
    record.update(overrides)
    return record


def _pipeline():
    client = InMemorySupabaseClient()
    return client, IngestionPipeline(MedicineRepository(client))


# -- populate/validator key contract (Phase 4.19 defect) ----------------------


def test_populate_parse_components_emits_validator_keys():
    populate = _load_populate_module()
    ings = populate.parse_components(
        "Abacavir 600mg and Lamivudine 300mg", ["Abacavir", "Lamivudine"]
    )
    assert ings == [
        {"name": "Abacavir", "strength": "600mg"},
        {"name": "Lamivudine", "strength": "300mg"},
    ]
    # The validator contract reads ingredient["strength"]; strengths must
    # survive validation (regression: "strength_text" key was dropped).
    staged, errors = validate_record(
        _identity_record(ingredients=ings)
    )
    assert errors == []
    assert [i.strength_text for i in staged.medicine.ingredients] == ["600mg", "300mg"]


def test_populate_parse_components_lopinavir_shape():
    populate = _load_populate_module()
    ings = populate.parse_components(
        "Lopinavir and Ritonavir (200mg + 50mg", ["Lopinavir", "Ritonavir"]
    )
    assert [(i["name"], i["strength"]) for i in ings] == [
        ("Lopinavir", "200mg"),
        ("Ritonavir", "50mg"),
    ]


# -- combination integrity -----------------------------------------------------


def test_fdc_stages_as_one_medicine_with_ingredient_strengths():
    client, pipeline = _pipeline()
    report = pipeline.ingest_records(
        [_identity_record()], source_name="Example annexure", operator="Tester"
    )
    assert (report.staged, report.rejected, report.duplicates) == (1, 0, 0)

    medicines = client.tables["medicines"]
    assert len(medicines) == 1  # one identity per actual combination product
    med = medicines[0]
    assert med["verification_status"] == "pending_review"
    assert med["is_published"] is False
    assert med["regulatory_status"] == "unknown"  # absence -> unknown, never approved

    links = client.tables["medicine_ingredients"]
    assert len(links) == 2
    by_ingredient = {}
    for link in links:
        ing = next(r for r in client.tables["ingredients"] if r["id"] == link["ingredient_id"])
        by_ingredient[ing["name"]] = link["strength_text"]
    assert by_ingredient == {"Examplecombo": "10 mg", "Othercin": "20 mg"}

    # No accidental splitting: ingredients never became standalone medicines.
    names = {m["generic_name"] for m in medicines}
    assert "Examplecombo" not in names and "Othercin" not in names

    # Identity-only staging creates zero clinical claims.
    assert client.tables.get("medicine_claims", []) == []


def test_reingest_same_fdc_is_duplicate_not_double_staged():
    client, pipeline = _pipeline()
    first = pipeline.ingest_records([_identity_record()], source_name="Example", operator="T")
    second = pipeline.ingest_records([_identity_record()], source_name="Example", operator="T")
    assert first.staged == 1
    assert (second.staged, second.duplicates) == (0, 1)
    assert len(client.tables["medicines"]) == 1
    assert len(client.tables["medicine_ingredients"]) == 2


def test_same_name_and_strength_different_form_are_distinct_identities():
    client, pipeline = _pipeline()
    tablet = _identity_record(
        generic_name="Examplecin", strength="500 mg", dosage_form="Tablet", ingredients=[]
    )
    capsule = _identity_record(
        generic_name="Examplecin", strength="500 mg", dosage_form="Capsule", ingredients=[]
    )
    report = pipeline.ingest_records([tablet, capsule], source_name="Example", operator="T")
    assert (report.staged, report.duplicates) == (2, 0)
    assert len(client.tables["medicines"]) == 2


# -- provenance -----------------------------------------------------------------


def test_provenance_preserved_and_never_self_verified():
    client, pipeline = _pipeline()
    pipeline.ingest_records([_identity_record()], source_name="Example", operator="Tester")

    source = client.tables["medicine_sources"][0]
    assert source["reference_identifier"] == "PIB annexure p.1 S.No.1 DrugCode.1"
    assert source["source_hash"] == PIB_SHA
    assert source["jurisdiction"] == "IN"
    assert source["licence_status"] == "permitted"
    assert source["submitted_by"] == "phase419-population"
    assert source["is_verified"] is False  # payload True was ignored
    assert source["reviewer"] is None
    assert source["verified_at"] is None


def test_invalid_source_hash_rejected():
    record = _identity_record()
    record["sources"] = [dict(record["sources"][0], source_hash="not-a-hash")]
    _staged, errors = validate_record(record)
    assert any("source_hash" in e for e in errors)


# -- jurisdiction separation -----------------------------------------------------


def test_foreign_source_jurisdiction_preserved_not_rewritten_to_in():
    client, pipeline = _pipeline()
    record = _identity_record(country_code="IN")
    record["sources"] = [dict(record["sources"][0], jurisdiction="US")]
    report = pipeline.ingest_records([record], source_name="Example", operator="T")
    assert report.staged == 1
    assert client.tables["medicines"][0]["country_code"] == "IN"
    assert client.tables["medicine_sources"][0]["jurisdiction"] == "US"


def test_global_jurisdiction_storable_but_never_matches_indian_staging():
    # Phase 4.28 (migration 23): GLOBAL is a known jurisdiction and is
    # storable at validation. The safety property now lives at the staging
    # layer: GLOBAL evidence still cannot satisfy an IN staging request
    # (jurisdiction_mismatch), so global guidance is never staged as
    # Indian identity evidence.
    record = _identity_record()
    record["sources"] = [dict(record["sources"][0], jurisdiction="GLOBAL")]
    _staged, errors = validate_record(record)
    assert not any("jurisdiction" in e for e in errors), errors

    from app.ingestion.staging_gate import (
        StagingContext,
        StagingRequest,
        evaluate_identity_staging,
    )

    request = StagingRequest(
        source_id="who_eml_2025", artifact_id="artifact-1",
        artifact_format="pdf", operator_action="operator:test",
    )
    context = StagingContext(
        source_registered=True, source_usage="permission_required",
        source_jurisdiction="GLOBAL", artifact_linked_source_id="who_eml_2025",
        artifact_status="verified", artifact_lifecycle="active",
        identity_only_licence="permitted", parser_supported=True,
        provenance_complete=True, blocking_issues=[],
    )
    result = evaluate_identity_staging(request, context)
    assert result.eligible is False
    assert "jurisdiction_mismatch" in result.blockers


# -- regulatory-status separation / no clinical claims ---------------------------


def test_dosage_claim_type_rejected():
    record = _identity_record(
        claims=[{"claim_type": "dosage", "text": "Take two daily.", "source_index": 0}]
    )
    _staged, errors = validate_record(record)
    assert any("dosage" in e for e in errors)


def test_missing_strength_and_form_stage_honestly_without_invention():
    record = _identity_record(
        generic_name="Examplecin", strength=None, dosage_form=None, ingredients=[]
    )
    record.pop("strength")
    record.pop("dosage_form")
    staged, errors = validate_record(record)
    assert errors == []
    assert staged.medicine.strength_text is None
    assert staged.medicine.dosage_form is None
    assert staged.medicine.regulatory_status == "unknown"
    assert staged.claims == ()


def test_identity_staging_publishes_nothing_and_verifies_nothing():
    client, pipeline = _pipeline()
    pipeline.ingest_records([_identity_record()], source_name="Example", operator="T")
    for med in client.tables["medicines"]:
        assert med["is_published"] is False
        assert med["verification_status"] == "pending_review"
        assert med.get("verified_by") is None
    assert client.tables.get("medicine_claims", []) == []
    audits = client.tables.get("medicine_audit_log", [])
    assert audits and all(a["action"] == "staged" for a in audits)
