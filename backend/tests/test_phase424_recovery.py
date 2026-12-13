"""Phase 4.24 focused tests: second-SPL recovery, bounded re-extraction,
licence/version/dosage publication gates, correction carry-forward.

Synthetic fixtures only (in-memory client). The isolated complete-gate
publish test stages synthetic data in the fake client only; no real
clinical claim is ever published by this suite.
"""

import dataclasses
import hashlib
import uuid

import pytest

from app.ingestion.adapters.dailymed import DailyMedAdapter
from app.ingestion.validator import validate_record
from app.repositories.medicine_repository import MedicineRepository

from fake_supabase import InMemorySupabaseClient
from test_adapters import SPL_XML
from test_phase423_clinical_review import SHA_A, SHA_B, SHA_C, _claim, _pipeline, _staged, _us_record


# -- §3 bounded re-extraction ------------------------------------------------------


def test_adapter_section_cap_is_bounded_8000_with_parser_1_2_stamps():
    long_text = "syntheticword " * 1200  # ~16800 chars in one paragraph
    xml = SPL_XML.replace("Example side effect recorded in the label.", long_text)
    record, _missing = DailyMedAdapter().parse_spl(
        xml, setid="example-setid-1", title="EXAMPLEBRAND tablet", accessed_at="2026-12-13"
    )
    side_effects = [c for c in record["claims"] if c["claim_type"] == "side_effect"]
    assert len(side_effects) == 1
    claim = side_effects[0]
    assert len(claim["text"]) == 8000  # bounded, not unbounded
    assert claim["parser_name"] == "dailymed_spl"
    assert claim["parser_version"] == "1.2.0"
    assert claim["document_sha256"] == record["sources"][0]["source_hash"]
    assert claim["document_sha256"] == hashlib.sha256(xml.encode("utf-8")).hexdigest()


def test_full_length_section_validates_under_bounded_cap():
    # Mirrors the pilot ibuprofen section: 4208 chars fits the 8000 bound
    # that replaces the old silent 2000-char truncation.
    text = "Synthetic full section text. " * 150  # 4200 chars
    record = _us_record(claims=[_claim("side_effect", text, "setid-a", SHA_A)])
    staged, errors = validate_record(record)
    assert errors == []
    # Validator canonicalizes claim text (trims surrounding whitespace).
    assert staged.claims[0].claim_text == text.strip()
    assert len(staged.claims[0].claim_text) > 2000  # no longer truncated at 2000


# -- §5/§6 gates: dosage, version metadata, publish licence -------------------------


def test_stage_dosage_claim_bypass_blocked_before_writes():
    client, _pipeline_obj = _pipeline()
    repo = MedicineRepository(client)
    staged = _staged()
    bad_claim = dataclasses.replace(staged.claims[0], claim_type="dosage")
    staged = dataclasses.replace(staged, claims=(bad_claim,))
    with pytest.raises(ValueError, match="not an allowed claim type"):
        repo.stage_record(staged)
    assert client.tables.get("medicines", []) == []
    assert client.tables.get("medicine_claims", []) == []


def _fully_verified_chain(client, pipeline):
    repo = pipeline._repository
    med_id = client.tables["medicines"][0]["id"]
    repo.verify_source(client.tables["medicine_sources"][0]["id"], "Reviewer")
    repo.verify_claim(client.tables["medicine_claims"][0]["id"], "Reviewer")
    repo.verify_medicine(med_id, "Reviewer")
    return repo, med_id


def test_publish_blocked_without_publish_licence_scope():
    client, pipeline = _pipeline()
    repo = pipeline._repository
    pipeline.ingest_records([_us_record()], source_name="Synthetic SPL", operator="T")
    repo, med_id = _fully_verified_chain(client, pipeline)
    # Supersede the seeded publish permission with a deferral.
    client.tables["source_licence_decisions"].append({
        "id": str(uuid.uuid4()),
        "source_id": "dailymed_spl",
        "scope": "publish",
        "decision": "deferred",
        "evidence_reference": "synthetic deferred publish scope",
        "reason": "Synthetic fixture: publication rights unresolved.",
        "restrictions": None,
        "reviewer_id": None,
        "created_at": "2027-06-01T00:00:00+00:00",
    })
    with pytest.raises(ValueError, match="licence scope publish"):
        repo.publish_medicine(med_id, "PublisherOperator")
    assert client.tables["medicines"][0]["is_published"] is False


def test_complete_gate_satisfiable_in_isolated_synthetic_environment():
    # Isolated fake-client chain only (seeded permitted licence scope);
    # proves the full gate sequence can complete without touching
    # production publication state.
    client, pipeline = _pipeline()
    pipeline.ingest_records([_us_record()], source_name="Synthetic SPL", operator="T")
    repo, med_id = _fully_verified_chain(client, pipeline)
    published = repo.publish_medicine(med_id, "PublisherOperator")
    assert published["is_published"] is True


def test_incomplete_version_metadata_blocks_medicine_verification():
    client, _pipeline_obj = _pipeline()
    repo = MedicineRepository(client)
    staged = _staged()
    bad_source = dataclasses.replace(staged.sources[0], data_version=None)
    staged = dataclasses.replace(staged, sources=(bad_source,))
    med_id = repo.stage_record(staged)
    repo.verify_source(client.tables["medicine_sources"][0]["id"], "Reviewer")
    repo.verify_claim(client.tables["medicine_claims"][0]["id"], "Reviewer")
    with pytest.raises(ValueError, match="incomplete document version metadata"):
        repo.verify_medicine(med_id, "Reviewer")


def test_correct_claim_carries_evidence_and_supports_bounded_reextraction():
    client, pipeline = _pipeline()
    repo = pipeline._repository
    pipeline.ingest_records([_us_record()], source_name="Synthetic SPL", operator="T")
    old_claim = client.tables["medicine_claims"][0]
    repo.verify_claim(old_claim["id"], "ClinicalReviewer")

    fuller_text = "Synthetic fuller section text. " * 150  # 4200 chars > old 2000 cap
    new_claim = repo.correct_claim(
        old_claim["id"], "ClinicalReviewer", fuller_text,
        "Bounded re-extraction of the full section (Phase 4.24).",
        parser_name="dailymed_spl", parser_version="1.2.0",
        extraction_run_id="synthetic-reextract-run",
    )
    assert new_claim["verification_status"] == "pending_review"
    assert new_claim["is_verified"] is False
    assert new_claim["supersedes_claim_id"] == old_claim["id"]
    assert new_claim["evidence_locator"] == old_claim["evidence_locator"]
    assert new_claim["document_sha256"] == old_claim["document_sha256"]
    assert new_claim["evidence_classification"] == old_claim["evidence_classification"]
    assert new_claim["parser_version"] == "1.2.0"
    assert new_claim["extraction_run_id"] == "synthetic-reextract-run"
    old_row = next(c for c in client.tables["medicine_claims"] if c["id"] == old_claim["id"])
    assert old_row["verification_status"] == "superseded"
    assert old_row["superseded_by_claim_id"] == new_claim["id"]

    with pytest.raises(ValueError, match="at most 8000"):
        repo.correct_claim(new_claim["id"], "ClinicalReviewer", "x" * 8001, "too long")


# -- §2 second-SPL recovery (synthetic mirror of the production recovery) ------------


def test_second_version_same_setid_attaches_supporting_and_new_evidence():
    client, pipeline = _pipeline()
    first = _us_record(setid="setid-a", sha=SHA_A, claims=[
        _claim("indication", "Synthetic fixture indication text.", "setid-a", SHA_A),
    ])
    pipeline.ingest_records([first], source_name="Synthetic SPL A", operator="T")

    # Same setid, older version (v2), different document bytes (SHA_B):
    # version identity differs, so this is a distinct source document.
    second = _us_record(setid="setid-a", sha=SHA_B, claims=[
        _claim("indication", "Synthetic fixture indication text.", "setid-a", SHA_B),
        _claim("warning", "Synthetic fixture warning text.", "setid-a", SHA_B),
    ])
    second["sources"][0]["data_version"] = 2
    report = pipeline.ingest_records([second], source_name="Synthetic SPL A v2", operator="T")
    assert (report.staged, report.duplicates) == (0, 1)
    assert (report.sources_attached, report.claims_attached) == (1, 2)
    # Identical indication text = supporting (no conflict entry); the
    # warning is a claim type the medicine did not have: surfaced as
    # new_claim_type (new evidence, nothing conflicting), not a conflict.
    assert len(report.conflicts) == 1
    assert report.conflicts[0]["claim_type"] == "warning"
    assert report.conflicts[0]["kind"] == "new_claim_type"
    assert report.conflicts[0]["existing_texts"] == []
    sources = client.tables["medicine_sources"]
    assert len(sources) == 2
    assert {s["data_version"] for s in sources} == {2, 3}
    assert len(client.tables["medicine_claims"]) == 3
    assert all(
        c["verification_status"] == "pending_review"
        for c in client.tables["medicine_claims"]
    )

    # Idempotent re-ingest of the recovered version attaches nothing.
    repeat = pipeline.ingest_records([second], source_name="Synthetic SPL A v2 repeat", operator="T")
    assert (repeat.sources_attached, repeat.claims_attached) == (0, 0)
    assert len(client.tables["medicine_sources"]) == 2
    assert len(client.tables["medicine_claims"]) == 3


def test_conflicting_second_document_text_reported_and_retained():
    client, pipeline = _pipeline()
    pipeline.ingest_records([_us_record(setid="setid-a", sha=SHA_A)], source_name="Synthetic", operator="T")
    conflicting = _us_record(setid="setid-c", sha=SHA_C, claims=[
        _claim("indication", "Synthetic conflicting indication text.", "setid-c", SHA_C),
    ])
    report = pipeline.ingest_records([conflicting], source_name="Synthetic C", operator="T")
    assert len(report.conflicts) == 1
    assert report.conflicts[0]["claim_type"] == "indication"
    assert report.conflicts[0]["kind"] == "conflicting_text"
    assert report.claims_attached == 1
    texts = {c["claim_text"] for c in client.tables["medicine_claims"]}
    assert texts == {
        "Synthetic fixture indication text.",
        "Synthetic conflicting indication text.",
    }


# -- §7 dashboard classification helpers (pure) ---------------------------------------


def test_clinical_detail_classification_helpers():
    from app.admin.clinical_service import (
        _relation_to_selected,
        _truncation_flags,
        _version_metadata_complete,
    )

    # Truncation warning only at exact historical caps.
    assert _truncation_flags("x" * 2000)["possibly_truncated"] is True
    assert _truncation_flags("x" * 8000)["possibly_truncated"] is True
    assert _truncation_flags("x" * 4208) == {"claim_text_length": 4208, "possibly_truncated": False}
    assert _truncation_flags(None)["claim_text_length"] == 0

    selected = {"claim_type": "indication", "claim_text": "Relieves synthetic pain."}
    assert _relation_to_selected(
        selected, {"claim_type": "indication", "claim_text": "relieves  SYNTHETIC pain."}
    ) == "supporting"
    assert _relation_to_selected(
        selected, {"claim_type": "indication", "claim_text": "Different synthetic text."}
    ) == "conflicting"
    assert _relation_to_selected(
        selected, {"claim_type": "warning", "claim_text": "Relieves synthetic pain."}
    ) == "other_claim_type"

    # Registered sources need full version metadata; legacy rows exempt.
    complete = {"source_id": "dailymed_spl", "source_hash": SHA_A,
                "reference_identifier": "setid-a", "data_version": 3}
    assert _version_metadata_complete(complete) is True
    assert _version_metadata_complete({**complete, "data_version": None}) is False
    assert _version_metadata_complete({**complete, "source_hash": None}) is False
    assert _version_metadata_complete({**complete, "source_id": None}) is None
