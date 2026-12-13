"""Phase 4.12 R4: deterministic extraction provenance (unit, no DB)."""

import hashlib

from app.ingestion.provenance import (
    PROVENANCE_SCHEMA_VERSION,
    PROVENANCE_STATUS_CURRENT,
    PROVENANCE_STATUS_LEGACY,
    build_extraction_provenance,
    canonicalize_text,
    legacy_extraction_provenance,
    parser_identity,
    source_row_hash,
)

DOC_SHA = "a" * 64


def test_canonicalize_nfc_and_whitespace():
    assert canonicalize_text("  Paracetamol   500\tmg ") == "Paracetamol 500 mg"
    # NFC: e + combining acute == precomposed e-acute after canonicalization.
    assert canonicalize_text("café") == canonicalize_text("café")
    assert canonicalize_text("") == ""


def test_row_hash_deterministic_and_whitespace_stable():
    h1 = source_row_hash(source_id="pib_pmbjp", locator="p.1 S.No.1",
                         original_text="Paracetamol 500 mg Tablet", jurisdiction="IN")
    h2 = source_row_hash(source_id="pib_pmbjp", locator=" p.1  S.No.1 ",
                         original_text="Paracetamol   500 mg Tablet", jurisdiction="IN")
    assert h1 == h2
    assert len(h1) == 64


def test_row_hash_changes_on_content_change():
    base = source_row_hash(source_id="pib_pmbjp", locator="p.1",
                           original_text="Paracetamol 500 mg", jurisdiction="IN")
    changed_text = source_row_hash(source_id="pib_pmbjp", locator="p.1",
                                   original_text="Paracetamol 250 mg", jurisdiction="IN")
    changed_locator = source_row_hash(source_id="pib_pmbjp", locator="p.2",
                                      original_text="Paracetamol 500 mg", jurisdiction="IN")
    changed_source = source_row_hash(source_id="nlem", locator="p.1",
                                     original_text="Paracetamol 500 mg", jurisdiction="IN")
    changed_jurisdiction = source_row_hash(source_id="pib_pmbjp", locator="p.1",
                                           original_text="Paracetamol 500 mg", jurisdiction="GLOBAL")
    assert len({base, changed_text, changed_locator, changed_source, changed_jurisdiction}) == 5


def test_build_provenance_fields_and_parser_identity():
    block = build_extraction_provenance(
        source_id="pib_pmbjp", document_sha256=DOC_SHA, locator="PIB annexure p.1 S.No.1",
        original_text="  Paracetamol   500 mg ", jurisdiction="IN",
        extraction_run_id="run-123", extracted_at="2026-12-13T00:00:00+00:00")
    assert block["provenance_schema_version"] == PROVENANCE_SCHEMA_VERSION
    assert block["provenance_status"] == PROVENANCE_STATUS_CURRENT
    assert block["parser_name"] == "pib_annexure"
    assert block["parser_version"] == "1.1.0"
    assert block["document_sha256"] == DOC_SHA
    assert block["extraction_run_id"] == "run-123"
    assert block["extracted_at"] == "2026-12-13T00:00:00+00:00"
    # Original text preserved losslessly; hash uses canonical form.
    assert block["original_text"] == "  Paracetamol   500 mg "
    assert block["source_row_hash"] == source_row_hash(
        source_id="pib_pmbjp", locator="PIB annexure p.1 S.No.1",
        original_text="  Paracetamol   500 mg ", jurisdiction="IN")
    assert parser_identity("who_eml_2025") == ("structured_record", "1.1.0")


def test_legacy_marker_invents_nothing():
    block = legacy_extraction_provenance(source_id="pib_pmbjp", document_sha256=DOC_SHA)
    assert block["provenance_status"] == PROVENANCE_STATUS_LEGACY
    assert block["parser_name"] is None
    assert block["parser_version"] is None
    assert block["source_row_hash"] is None
    assert block["extraction_run_id"] is None


def test_adapter_stamps_future_extractions(tmp_path):
    from app.ingestion.document_adapters import build_adapter

    path = tmp_path / "annexure.txt"
    payload = "Paracetamol 500 mg Tablet\nIbuprofen 200 mg Tablet\n"
    path.write_bytes(payload.encode("utf-8"))
    result = build_adapter("pib_pmbjp").build(
        str(path), operator="provenance-test", source_url="https://example.invalid/doc.pdf")
    assert result.records, result.errors
    assert not result.license_restricted
    document_sha = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    run_ids = set()
    for record in result.records:
        extraction = record["sources"][0]["extraction"]
        assert extraction["provenance_status"] == PROVENANCE_STATUS_CURRENT
        assert extraction["source_id"] == "pib_pmbjp"
        assert extraction["document_sha256"] == document_sha
        assert extraction["parser_name"] == "pib_annexure"
        assert extraction["source_row_hash"]
        assert extraction["original_text"]
        assert extraction["jurisdiction"] == "IN"
        assert record["sources"][0]["jurisdiction"] == "IN"
        run_ids.add(extraction["extraction_run_id"])
    assert len(run_ids) == 1  # one run id per build() invocation
