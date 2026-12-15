"""Phase 4.48 tests: OpenFDA product-level recovery, evidence attach
brand merging, and fail-fast unconfigured database handling.

Synthetic fixtures only (invented names/hashes). No network, no real
database, no production data.
"""

import hashlib
import json

import pytest

from app.db_pool import pooled_connection
from app.ingestion.document_adapters import build_adapter
from app.ingestion.validator import validate_record
from app.public_router import PublicDirectoryService
from test_phase423_clinical_review import SHA_A, SHA_B, _pipeline, _us_record


def _h(seed: str) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


def _openfda_row(*, brand, application, manufacturer, row_seed, marketing="Prescription"):
    return {
        "generic_name": "EXAMLECIN",
        "brand_name": brand,
        "manufacturer": manufacturer,
        "strength": "10 mg",
        "dosage_form": "Tablet",
        "route": "Oral",
        "country_code": "US",
        "application_number": application,
        "marketing_status": marketing,
        "ingredients": [{"name": "EXAMLECIN", "strength": "10 mg"}],
        "source": {
            "title": f"openFDA Drugs@FDA {application}",
            "url": f"https://api.fda.gov/drug/drugsfda.json?search=application_number:{application}",
            "source_type": "regulatory_listing",
            "publisher": "US Food and Drug Administration",
            "reference_identifier": application,
            "jurisdiction": "US",
            "source_hash": _h(f"doc-{row_seed}"),
            "licence_status": "permitted",
            "source_id": "openfda_drugsfda",
            "source_row_hash": _h(f"row-{row_seed}"),
            "original_text": f"{brand} | {manufacturer} | 10 mg | Tablet | Oral",
            "parser_name": "structured_record",
            "parser_version": "1.1.0",
            "extraction_run_id": "synthetic-extraction-run",
            "extracted_at": "2026-12-14",
            "provenance_status": "current",
        },
    }


def _write_json(tmp_path, name, rows):
    path = tmp_path / name
    path.write_text(json.dumps(rows), encoding="utf-8")
    return str(path)


# -- OpenFDA product-level dedupe + enrichment ------------------------------------


def test_openfda_distinct_products_same_identity_all_emitted(tmp_path):
    rows = [
        _openfda_row(brand="BRANDA", application="ANDA000001",
                     manufacturer="Example Labs A", row_seed="a"),
        _openfda_row(brand="BRANDB", application="ANDA000002",
                     manufacturer="Example Labs B", row_seed="b"),
        _openfda_row(brand="BRANDA; BRAND A", application="ANDA000001",
                     manufacturer="Example Labs A", row_seed="c"),
    ]
    path = _write_json(tmp_path, "drugsfda.json", rows)
    result = build_adapter("openfda_drugsfda").build(
        path, operator="Tester", licence_evidence="evidence",
        source_url="https://api.fda.gov/drug/drugsfda.json",
    )
    assert result.errors == []
    assert len(result.records) == 3
    brands = [r["brands"] for r in result.records]
    assert brands[0] == ["BRANDA"]
    assert brands[1] == ["BRANDB"]
    assert brands[2] == ["BRANDA", "BRAND A"]  # ";" split like the artifact


def test_openfda_repeat_observation_quarantined(tmp_path):
    row = _openfda_row(brand="BRANDA", application="ANDA000001",
                       manufacturer="Example Labs A", row_seed="a")
    path = _write_json(tmp_path, "drugsfda.json", [row, dict(row)])
    result = build_adapter("openfda_drugsfda").build(
        path, operator="Tester", licence_evidence="evidence",
        source_url="https://api.fda.gov/drug/drugsfda.json",
    )
    assert len(result.records) == 1
    assert [e["error"] for e in result.errors] == ["duplicate identity within file"]


def test_openfda_product_provenance_preserved(tmp_path):
    rows = [_openfda_row(brand="BRANDA", application="ANDA000001",
                         manufacturer="Example Labs A", row_seed="a")]
    path = _write_json(tmp_path, "drugsfda.json", rows)
    result = build_adapter("openfda_drugsfda").build(
        path, operator="Tester", licence_evidence="evidence",
        source_url="https://api.fda.gov/drug/drugsfda.json",
    )
    assert len(result.records) == 1
    record = result.records[0]
    src = record["sources"][0]
    assert src["reference_identifier"] == "ANDA000001|BRANDA"
    assert len(src["reference_identifier"]) <= 120
    assert src["source_row_hash"] == _h("row-a")
    assert src["source_hash"] == _h("doc-a")
    assert src["original_text"] == "BRANDA | Example Labs A | 10 mg | Tablet | Oral"
    assert src["extraction_run_id"] == "synthetic-extraction-run"
    meta = src["extraction_meta"]
    assert meta["application_number"] == "ANDA000001"
    assert meta["brand_name"] == "BRANDA"
    assert meta["manufacturer"] == "Example Labs A"
    assert meta["marketing_status"] == "Prescription"
    assert meta["route"] == "Oral"
    assert meta["ingredients"] == [{"name": "EXAMLECIN", "strength": "10 mg"}]
    staged, errors = validate_record(record)
    assert errors == [] and staged is not None
    assert staged.medicine.brand_names == ("BRANDA",)
    assert staged.sources[0].source_row_hash == _h("row-a")
    assert staged.sources[0].extraction_meta["application_number"] == "ANDA000001"


def test_structured_identity_dedupe_unchanged_for_other_sources(tmp_path):
    # Non-OpenFDA structured sources keep Phase 4.41 identity dedupe:
    # same generic+strength+form rows quarantine even with other brands.
    rows = [
        {"generic_name": "EXAMLECIN", "strength": "10 mg",
         "dosage_form": "Tablet", "brand_name": "BRANDA"},
        {"generic_name": "EXAMLECIN", "strength": "10 mg",
         "dosage_form": "Tablet", "brand_name": "BRANDB"},
    ]
    path = _write_json(tmp_path, "records.json", rows)
    result = build_adapter("cipla").build(
        path, operator="Tester", licence_evidence="evidence",
        source_url="https://example.invalid/list.json",
    )
    assert len(result.records) == 1
    assert [e["error"] for e in result.errors] == ["duplicate identity within file"]
    # brand_name is still captured for ordinary structured sources.
    assert result.records[0]["brands"] == ["BRANDA"]


# -- Attach-time brand merging (repository) ----------------------------------------


def _record_with_brands(setid, sha, brands):
    record = _us_record(setid=setid, sha=sha, claims=[])
    record["brands"] = brands
    return record


def test_attach_merges_new_brands_idempotently():
    client, pipeline = _pipeline()
    pipeline.ingest_records(
        [_record_with_brands("setid-a", SHA_A, ["BRANDA"])],
        source_name="Synthetic SPL", operator="T",
    )
    med_id = client.tables["medicines"][0]["id"]
    names = {r["normalized_brand_name"] for r in client.tables["medicine_brands"]}
    assert names == {"branda"}

    # Duplicate identity, second product observation carrying a new brand.
    pipeline.ingest_records(
        [_record_with_brands("setid-b", SHA_B, ["BRANDA", "BRANDB"])],
        source_name="Synthetic SPL", operator="T",
    )
    assert len(client.tables["medicines"]) == 1  # identity deduped
    names = {
        r["normalized_brand_name"] for r in client.tables["medicine_brands"]
        if r["medicine_id"] == med_id
    }
    assert names == {"branda", "brandb"}
    brand_rows = [r for r in client.tables["medicine_brands"] if r["medicine_id"] == med_id]
    assert len(brand_rows) == 2

    # Re-attaching the same observation changes nothing.
    pipeline.ingest_records(
        [_record_with_brands("setid-b", SHA_B, ["BRANDA", "BRANDB"])],
        source_name="Synthetic SPL", operator="T",
    )
    assert len(client.tables["medicine_brands"]) == 2


# -- Fail-fast when unconfigured ----------------------------------------------------


def test_pooled_connection_rejects_empty_dsn():
    with pytest.raises(ValueError, match="not configured"):
        pooled_connection("")


def test_public_directory_unconfigured_fails_fast(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    service = PublicDirectoryService("")
    with pytest.raises(ValueError, match="not configured"):
        service.list_medicines()
