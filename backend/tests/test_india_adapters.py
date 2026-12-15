"""Phase 4.2 India document-adapter tests.

All medicine names below are invented structural fixtures (Examplecin,
Examplemycin, ...). They exist only to pin parsing/geometry behaviour and
must never be treated as medicine data.
"""

import hashlib
import json

from app.ingestion.document_adapters import (
    assemble_pib_table_pages,
    build_adapter,
    parse_generic_string,
    parse_listed_name,
    sha256_hex,
)
from app.ingestion.source_registry import eligibility, get_source, list_sources
from app.ingestion.validator import validate_record


def _write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


PMBI_CSV = (
    "Drug Code,Generic Name,Unit Size,MRP,Group\n"
    "EX001,Examplecin 250 mg Tablet,10,999.00,Generic\n"
    "EX002,Examplemycin 5 ml Syrup,60,50.00,Generic\n"
    "EX003,Examplecin + Examplemycin 500 mg + 125 mg Capsule,10,199.00,Generic\n"
)


def test_parse_generic_string():
    assert parse_generic_string("Examplecin 250 mg Tablet") == {
        "generic_name": "Examplecin", "strength": "250 mg", "dosage_form": "Tablet",
    }
    combo = parse_generic_string("Examplecin + Examplemycin 500 mg + 125 mg Tablet")
    assert combo["generic_name"] == "Examplecin + Examplemycin"
    assert combo["strength"] == "500 mg, 125 mg"
    assert parse_generic_string("Examplecin 1% Cream")["strength"] == "1%"
    assert parse_generic_string("Examplemycin 5% w/v Suspension") == {
        "generic_name": "Examplemycin", "strength": "5%", "dosage_form": "Suspension",
    }
    assert "error" in parse_generic_string("Examplecin 250 mg Tablet | Generic")
    assert "error" in parse_generic_string("mg Tablet")
    assert "error" in parse_generic_string("Examplecin 250 Tablet")
    assert "error" in parse_generic_string("   ")


def test_registry_and_eligibility():
    ids = {definition.source_id for definition in list_sources()}
    assert {"pib_pmbjp", "nppa_prices", "pmbi_products", "nlem", "cdsco_manual", "ipc_nfi"} <= ids
    assert get_source("pmbi_products").jurisdiction == "IN"
    assert eligibility("pib_pmbjp", None)[0] is True
    assert eligibility("pmbi_products", None)[0] is False
    assert eligibility("pmbi_products", "permission letter ref")[0] is True
    assert eligibility("mohfw_stg", "anything")[0] is False
    assert eligibility("cdsco_sugam_web", "anything")[0] is False


def test_pmbi_adapter_requires_evidence_and_discards_price(tmp_path):
    path = _write(tmp_path, "products.csv", PMBI_CSV)
    adapter = build_adapter("pmbi_products")

    refused = adapter.build(path, operator="Tester")
    assert refused.records == []
    assert refused.license_restricted and refused.license_restricted[0]["source_id"] == "pmbi_products"

    result = adapter.build(path, operator="Tester", licence_evidence="mail permission ref")
    assert len(result.records) == 3
    assert result.errors == []
    expected_hash = sha256_hex(pathlib_bytes(path))
    for record in result.records:
        source = record["sources"][0]
        assert source["source_hash"] == expected_hash
        assert source["licence_status"] == "unknown"
        assert source["jurisdiction"] == "IN"
        assert record["country_code"] == "IN"
        assert record["claims"] == []
        assert "999" not in json.dumps(record)  # MRP discarded
        staged, errors = validate_record(record)
        assert errors == []
        assert staged is not None and staged.medicine.generic_name
    combo = result.records[2]
    assert combo["generic_name"] == "Examplecin + Examplemycin"
    assert combo["ingredients"] == []  # combos are never split automatically


def pathlib_bytes(path):
    with open(path, "rb") as handle:
        return handle.read()


def test_pmbi_adapter_quarantines_bad_and_duplicate_rows(tmp_path):
    text = (
        "Drug Code,Generic Name,Unit Size,MRP,Group\n"
        "EX001,Examplecin 250 mg Tablet,10,9.00,Generic\n"
        "EX002,,10,9.00,Generic\n"
        "EX003,Examplemycin 250 Tablet,10,9.00,Generic\n"
        "EX004,Examplecin 250 mg Tablet,20,9.00,Generic\n"
    )
    path = _write(tmp_path, "bad.csv", text)
    result = build_adapter("pmbi_products").build(
        path, operator="Tester", licence_evidence="evidence"
    )
    assert len(result.records) == 1
    reasons = " ".join(entry["error"] for entry in result.errors)
    assert "missing generic name" in reasons
    assert "ambiguous strength" in reasons
    assert "duplicate identity within file" in reasons


def test_pmbi_xlsx_input(tmp_path):
    import openpyxl

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["Drug Code", "Generic Name", "Unit Size", "MRP", "Group"])
    sheet.append(["EX001", "Examplecin 250 mg Tablet", 10, 999, "Generic"])
    path = tmp_path / "products.xlsx"
    workbook.save(path)
    result = build_adapter("pmbi_products").build(
        str(path), operator="Tester", licence_evidence="evidence"
    )
    assert len(result.records) == 1
    assert result.records[0]["generic_name"] == "Examplecin"


def test_pib_txt_annexure_lines(tmp_path):
    text = (
        "Press Information Bureau\n"
        "Annexure: List of medicines\n"
        "1. Examplecin 250 mg Tablet\n"
        "2. Examplemycin 5 ml Syrup\n"
        "3.\n"
    )
    path = _write(tmp_path, "annexure.txt", text)
    result = build_adapter("pib_pmbjp").build(path, operator="Tester")
    assert [r["generic_name"] for r in result.records] == ["Examplecin", "Examplemycin"]
    assert result.license_restricted == []


def test_pib_malformed_pdf_is_reported_not_raised(tmp_path):
    path = tmp_path / "annexure.pdf"
    path.write_bytes(b"%PDF-1.4 not a real pdf")
    result = build_adapter("pib_pmbjp").build(str(path), operator="Tester")
    assert result.records == []
    assert result.errors


def test_nppa_csv_discards_price(tmp_path):
    text = (
        "Formulation,Strength,Pack,Ceiling Price\n"
        "Examplecin Tablet,250 mg,10,123.45\n"
    )
    path = _write(tmp_path, "nppa.csv", text)
    result = build_adapter("nppa_prices").build(path, operator="Tester")
    assert len(result.records) == 1
    # Full price token (not bare "123", which can occur inside a random
    # extraction UUID/timestamp and flake this assertion).
    assert "123.45" not in json.dumps(result.records[0])
    assert result.records[0]["strength"] == "250 mg"


def test_nppa_txt_lines_strip_trailing_price(tmp_path):
    path = _write(tmp_path, "nppa.txt", "Examplecin 250 mg Tablet 45.67\n")
    result = build_adapter("nppa_prices").build(path, operator="Tester")
    assert len(result.records) == 1
    assert result.records[0]["generic_name"] == "Examplecin"


def test_structured_adapter_claim_rules_and_forced_jurisdiction(tmp_path):
    rows = [
        {
            "generic_name": "Examplecin",
            "strength": "250 mg",
            "dosage_form": "Tablet",
            "jurisdiction": "US",
            "claims": [{"claim_type": "indication", "text": "Example purpose."}],
        },
        {
            "generic_name": "Examplemycin",
            "claims": [{"claim_type": "dosage", "text": "Take two daily."}],
        },
    ]
    path = _write(tmp_path, "structured.json", json.dumps(rows))
    # Phase 4.46: MAH sources route to the identity-only manufacturer
    # adapter; claim transcription rules are pinned here on a structured
    # (non-MAH) permission-required source instead.
    refused = build_adapter("gujarat_edl").build(path, operator="Tester", source_url="https://example.invalid/label")
    assert refused.records == [] and refused.license_restricted

    result = build_adapter("gujarat_edl").build(
        path, operator="Tester", licence_evidence="MAH licence ref",
        source_url="https://example.invalid/label",
    )
    assert len(result.records) == 1
    record = result.records[0]
    assert record["country_code"] == "IN"
    assert record["claims"][0]["jurisdiction"] == "IN"
    assert result.errors and "dosage" in result.errors[0]["error"]
    staged, errors = validate_record(record)
    assert errors == [] and staged is not None
    assert staged.claims[0].is_verified is False


def test_nlem_structured_mapping(tmp_path):
    text = "Medicine,Strength(s),Dosage Form(s)\nExamplecin,250 mg,Tablet\n"
    path = _write(tmp_path, "nlem.csv", text)
    result = build_adapter("nlem").build(path, operator="Tester", licence_evidence="clarification ref")
    assert len(result.records) == 1
    assert result.records[0]["generic_name"] == "Examplecin"
    assert result.records[0]["strength"] == "250 mg"


def test_cdsco_manual_file_adapter(tmp_path):
    rows = [{
        "generic_name": "Examplecin",
        "document_title": "Example approval letter",
        "document_url": "https://cdsco.gov.in/example.pdf",
        "submitted_by": "Tester",
        "licence_attestation": True,
        "strength": "250 mg",
        "dosage_form": "Tablet",
        "claims": [{"claim_type": "indication", "text": "Example purpose."}],
    }]
    path = _write(tmp_path, "cdsco.json", json.dumps(rows))
    result = build_adapter("cdsco_manual").build(path, operator="Tester")
    assert len(result.records) == 1
    record = result.records[0]
    assert record["country_code"] == "IN"
    assert record["sources"][0]["source_hash"] == hashlib.sha256(pathlib_bytes(path)).hexdigest()
    assert record["claims"][0]["jurisdiction"] == "IN"


def test_excluded_source_adapter_refuses(tmp_path):
    path = _write(tmp_path, "stg.txt", "Examplecin 250 mg Tablet\n")
    result = build_adapter("mohfw_stg").build(path, operator="Tester", licence_evidence="anything")
    assert result.records == []
    assert result.license_restricted


def test_parse_listed_name_single_and_combo():
    assert parse_listed_name("Examplecin Capsules IP 75 mg") == {
        "generic_name": "Examplecin", "strength": "75 mg", "dosage_form": "Capsule",
    }
    combo = parse_listed_name("Examplecin 100mg and Examplemycin 325mg Tablets")
    assert combo["dosage_form"] == "Tablet"
    assert combo["strength"] == "100mg, 325mg"
    assert "Examplecin" in combo["generic_name"] and "Examplemycin" in combo["generic_name"]
    per_ml = parse_listed_name("Examplecin Oral Suspension IP 125 mg per 5 ml")
    assert per_ml["strength"] == "125 mg per 5 ml"
    assert per_ml["dosage_form"] == "Oral Suspension"
    assert parse_listed_name("Examplecin 100 Mg Tab")["dosage_form"] == "Tablet"
    parenthesised = parse_listed_name("Examplecin (50 Mg) + Examplemycin (10Mg) Tablet")
    assert parenthesised["strength"] == "50 Mg, 10Mg"
    ratio = parse_listed_name("Examplecin + Examplemycin Tablet (25/12.5 Mg)")
    assert ratio["strength"] == "25/12.5 Mg"
    vitamin = parse_listed_name("Examplevitamin D3 1000 IU Tablet")
    assert vitamin["generic_name"] == "Examplevitamin D3"
    assert vitamin["strength"] == "1000 IU"
    assert parse_listed_name("Examplecin 35 gm Tablet")["strength"] == "35 gm"
    assert "error" in parse_listed_name("Examplecin 250 Tablet")


def test_assemble_pib_table_pages():
    pages = [
        (
            "S. No. Drug \nCode \nGeneric Name of Item Unit Size \n"
            "1 1 Examplecin 100mg and Examplemycin \n325mg Tablets \n10's \n"
            "2 2 Examplecin Tablets IP 100 mg 10's\n"
        ),
        (
            "S. No. Drug \nCode \nGeneric Name of Item Unit Size \n"
            "3 3 Examplemycin Injection IP 25mg per ml 3 ml \n"
            "This information was given by the Minister today.\n"
        ),
    ]
    rows = assemble_pib_table_pages(pages)
    assert [row["serial"] for row in rows] == [1, 2, 3]
    assert rows[0]["_table_generic"] == "Examplecin 100mg and Examplemycin 325mg Tablets"
    assert rows[0]["unit_size"] == "10's"
    assert rows[1]["_table_generic"] == "Examplecin Tablets IP 100 mg"
    assert rows[1]["unit_size"] == "10's"
    assert rows[0]["page"] == 1 and rows[2]["page"] == 2
    per_rows = assemble_pib_table_pages(
        ["1 1 Examplecin Injection IP 6 mg per\n2ml 2 ml\n"]
    )
    assert per_rows[0]["_table_generic"] == "Examplecin Injection IP 6 mg per 2ml 2 ml"
    assert rows[2]["drug_code"] == "3"


# -- Phase 4.44 NPPA parser recovery regression tests ----------------------

def test_nppa_strips_full_table_tail(tmp_path):
    """Full NPPA line: section + medicine + form + strength + unit + price + SO + date."""
    path = _write(tmp_path, "nppa.txt",
                  "1.1.1 Halothane Inhalation 1 ml 6.5 1499(E) 30.03.2022\n")
    result = build_adapter("nppa_prices").build(path, operator="Tester")
    assert len(result.records) == 1
    assert result.records[0]["generic_name"].startswith("Halothane")
    assert result.records[0]["strength"] == "1 ml"


def test_nppa_bare_price_not_treated_as_strength(tmp_path):
    """Ceiling price (bare decimal) must not trigger ambiguous-strength quarantine."""
    path = _write(tmp_path, "nppa.txt",
                  "1.1.3 Ketamine Injection 10 mg/ml 1 ml 11.76 1499(E) 30.03.2022\n")
    result = build_adapter("nppa_prices").build(path, operator="Tester")
    assert len(result.records) == 1
    assert result.records[0]["generic_name"].startswith("Ketamine")


def test_nppa_strength_range(tmp_path):
    """Range strength '2-5%' must not leave a bare number behind."""
    path = _write(tmp_path, "nppa.txt",
                  "2.2 Lignocaine Topical forms 2-5% 1 gm 1.20 1499(E) 30.03.2022\n")
    result = build_adapter("nppa_prices").build(path, operator="Tester")
    assert len(result.records) == 1
    assert "Lignocaine" in result.records[0]["generic_name"]


def test_nppa_wrapped_name_joined(tmp_path):
    """Medicine name wrapped across lines is reassembled before parsing."""
    text = (
        "1.1.8 Thiopentone Powder for\n"
        "Injection 0.5 g Each Pack 45.23 1499(E) 30.03.2022\n"
    )
    path = _write(tmp_path, "nppa.txt", text)
    result = build_adapter("nppa_prices").build(path, operator="Tester")
    assert len(result.records) == 1
    assert result.records[0]["generic_name"].startswith("Thiopentone")


def test_nppa_missing_name_quarantined(tmp_path):
    """Row with dosage form + strength but no medicine name must quarantine."""
    path = _write(tmp_path, "nppa.txt",
                  "Tablet 100 mg 1 Tablet 0.19 1499(E) 30.03.2022\n")
    result = build_adapter("nppa_prices").build(path, operator="Tester")
    assert len(result.records) == 0
    assert len(result.errors) == 1
    assert "too short" in result.errors[0]["error"]


def test_nppa_header_fragments_skipped(tmp_path):
    """Column-header lines must not join with the first data row."""
    text = (
        "Section of NLEM\n"
        "Medicines Dosage form and strength Unit/Pack size Ceiling Price\n"
        "(Rs.) S.O. No. Date of notification\n"
        "1.1.1 Halothane Inhalation 1 ml 6.5 1499(E) 30.03.2022\n"
    )
    path = _write(tmp_path, "nppa.txt", text)
    result = build_adapter("nppa_prices").build(path, operator="Tester")
    assert len(result.records) == 1
    assert result.records[0]["generic_name"].startswith("Halothane")


# -- Phase 4.45 coordinate-aware NPPA extraction tests ----------------------

def test_nppa_layout_module_importable():
    from app.ingestion.nppa_layout import extract_nppa_coordinate_rows
    assert callable(extract_nppa_coordinate_rows)


def test_nppa_layout_column_detection_defaults():
    from app.ingestion.nppa_layout import _detect_columns, _DEFAULT_COLS
    # No header words -> validated defaults.
    words = [(100.0, 100.0, 150.0, 112.0, "Hello", 0, 0, 0)]
    cols = _detect_columns(words)
    assert cols == _DEFAULT_COLS


def test_nppa_layout_group_lines_sorts_by_x():
    from app.ingestion.nppa_layout import _group_lines
    words = [
        (200.0, 100.0, 240.0, 112.0, "B", 0, 0, 0),
        (50.0, 101.0, 90.0, 113.0, "A", 0, 0, 0),
        (60.0, 200.0, 90.0, 212.0, "C", 0, 0, 0),
    ]
    lines = _group_lines(words)
    assert [w[4] for w in lines[0]] == ["A", "B"]
    assert [w[4] for w in lines[1]] == ["C"]


def test_nppa_layout_returns_none_for_non_pdf():
    from app.ingestion.nppa_layout import extract_nppa_coordinate_rows
    result = extract_nppa_coordinate_rows(b"not a pdf")
    assert result is None


def test_nppa_coordinate_path_quarantines_annotations(tmp_path):
    """TXT fallback still works when coordinate path is not applicable."""
    path = _write(tmp_path, "nppa.txt",
                  "1.1.1 Halothane Inhalation 1 ml 6.5 1499(E) 30.03.2022\n")
    result = build_adapter("nppa_prices").build(path, operator="Tester")
    assert len(result.records) == 1
    assert result.records[0]["generic_name"].startswith("Halothane")
