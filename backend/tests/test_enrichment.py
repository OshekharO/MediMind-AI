"""Phase 4.5 enrichment tests.

All medicine names are invented structural fixtures (Examplecin,
Examplemycin, Examplemol, Exampleformin). They pin matching,
evidence, and provenance behaviour only.
"""

from app.ingestion.enrichment import (
    apply_proposals,
    classify_non_medicine,
    enrich_dataset,
    enrich_record,
    formulation_index,
    parse_gujarat_pages,
    parse_nlem_pages,
    parse_nppa_pages,
)
from app.ingestion.validator import validate_record

META = {
    "nlem2022": {
        "url": "https://cdsco.gov.in/opencms/resources/UploadCDSCOWeb/2018/UploadConsumer/nlem2022.pdf",
        "organisation": "CDSCO, Government of India",
        "title": "National List of Essential Medicines 2022",
        "publication_date": "2022",
        "retrieved_at": "2026-12-12",
        "sha256": "a" * 64,
        "jurisdiction": "IN",
        "source_type": "regulator",
    },
    "gujarat_edl": {
        "url": "https://gmscl.gujarat.gov.in/images/pdf/EDL_2025_2026.pdf",
        "organisation": "GMSCL, Government of Gujarat",
        "title": "Essential Drugs List 2025-26",
        "publication_date": "2026",
        "retrieved_at": "2026-12-12",
        "sha256": "b" * 64,
        "jurisdiction": "IN",
        "source_type": "regulator",
    },
    "nppa_compendium": {
        "url": "https://nppa.gov.in/storage/uploads/pdf/compendium.pdf",
        "organisation": "NPPA, Government of India",
        "title": "Compendium of Ceiling Prices 2022",
        "publication_date": "2022-08-10",
        "retrieved_at": "2026-12-12",
        "sha256": "c" * 64,
        "jurisdiction": "IN",
        "source_type": "regulator",
    },
    "who_eml_2025": {
        "url": "https://iris.who.int/server/api/core/bitstreams/x/content",
        "organisation": "World Health Organization",
        "title": "WHO Model List of Essential Medicines, 24th list (2025)",
        "publication_date": "2025",
        "retrieved_at": "2026-12-12",
        "sha256": "d" * 64,
        "jurisdiction": "GLOBAL",
        "source_type": "clinical_guideline",
    },
}


def _form(name, ingredients, strengths, form, source_id="gujarat_edl", locator="TEST p.1"):
    return {
        "name": name,
        "ingredients": ingredients,
        "strengths": strengths,
        "form": form,
        "source_id": source_id,
        "locator": locator,
        "per_ingredient_strengths": None,
    }


def _record(generic_name, strength=None, dosage_form=None):
    return {
        "generic_name": generic_name,
        "strength": strength,
        "dosage_form": dosage_form,
        "country_code": "IN",
        "regulatory_status": "unknown",
        "brands": [],
        "ingredients": [],
        "claims": [],
        "sources": [{
            "title": "PIB annexure - fixture.pdf",
            "url": "https://static.pib.gov.in/fixture.pdf",
            "source_type": "regulator",
            "publisher": "PIB",
            "reference_identifier": "PIB annexure p.1 S.No.1 DrugCode.1",
            "accessed_at": "2026-12-12",
            "jurisdiction": "IN",
            "source_hash": "e" * 64,
            "licence_status": "unknown",
        }],
    }


def test_parse_nlem_pages():
    pages = [
        "Section 1 Heading 1.1- Sub 1.1.1 Examplecillin P,S,T Injection 250 mg "
        "Injection 500 mg 1.1.2 Examplemol S,T Syrup 5 mg/5 ml"
    ]
    formulations = parse_nlem_pages(pages)
    assert len(formulations) == 3
    first = formulations[0]
    assert first["name"] == "Examplecillin"
    assert first["strengths"] == ["250 mg"]
    assert first["form"] == "Injection"
    assert "1.1.1" in first["locator"]
    assert formulations[2]["strengths"] == ["5 mg/5 ml"]


def test_parse_gujarat_pages():
    pages = [
        "1 1 1001 Tablet Examplecin 250 mg T S P Some Group\n"
        "2 2 1002 Capsule Examplecin 500 mg + Examplemycin 125 mg T S P Group\n"
        "3 3 1003 Tablet Examplemol 10 mg T Group\n"
        "continued group words\n"
    ]
    formulations = parse_gujarat_pages(pages)
    assert len(formulations) == 3
    assert formulations[0]["strengths"] == ["250 mg"]
    assert formulations[0]["form"] == "Tablet"
    assert "ItemCode.1001" in formulations[0]["locator"]
    combo = formulations[1]
    assert combo["ingredients"] == ["examplecin", "examplemycin"]
    assert combo["per_ingredient_strengths"] == {"examplecin": "500 mg", "examplemycin": "125 mg"}


def test_parse_nppa_pages():
    pages = [
        "Section of Medicines Dosage form and strength Unit/Pack size Ceiling Price (Rs.)\n"
        "1.1.1 Examplecillin\n"
        "Tablet 250 mg 1 Tablet 1.50 1499(E) 30.03.2022\n"
    ]
    formulations = parse_nppa_pages(pages)
    assert len(formulations) == 1
    assert formulations[0]["name"] == "Examplecillin"
    assert formulations[0]["strengths"] == ["250 mg"]
    assert formulations[0]["form"] == "Tablet"
    assert "1.1.1" in formulations[0]["locator"]


def test_missing_form_proposal():
    index = formulation_index([_form("Examplecin", ["examplecin"], ["250 mg"], "Tablet")])
    result = enrich_record(_record("Examplecin", "250 mg", None), index, META)
    proposals = [p for p in result["proposals"] if p["field"] == "dosage_form"]
    assert len(proposals) == 1
    assert proposals[0]["proposed_value"] == "Tablet"
    assert proposals[0]["evidence_class"] == "official_indian_confirmed"
    assert proposals[0]["sha256"] == "b" * 64
    assert any(e["status"] == "corroborated" for e in result["evidence"])


def test_missing_strength_single_candidate():
    formulations = [
        _form("Examplecin", ["examplecin"], ["250 mg"], "Tablet"),
        _form("Examplecin", ["examplecin"], ["250 mg"], "Tablet", source_id="nlem2022"),
    ]
    result = enrich_record(_record("Examplecin", None, "Tablet"), formulation_index(formulations), META)
    strength_proposals = [p for p in result["proposals"] if p["field"] == "strength"]
    assert len(strength_proposals) == 1
    assert strength_proposals[0]["proposed_value"] == "250 mg"


def test_missing_strength_multiple_candidates_unresolved():
    formulations = [
        _form("Examplecin", ["examplecin"], ["250 mg"], "Tablet"),
        _form("Examplecin", ["examplecin"], ["500 mg"], "Tablet"),
    ]
    result = enrich_record(_record("Examplecin", None, "Tablet"), formulation_index(formulations), META)
    assert not [p for p in result["proposals"] if p["field"] == "strength"]
    assert any(u["reason"] == "multiple_official_strength_candidates" for u in result["unresolved"])


def test_strength_conflict_no_proposal():
    index = formulation_index([_form("Examplecin", ["examplecin"], ["250 mg"], "Tablet")])
    result = enrich_record(_record("Examplecin", "750 mg", "Tablet"), index, META)
    assert result["proposals"] == []
    assert len(result["conflicts"]) == 1
    assert result["conflicts"][0]["evidence_class"] == "conflicting_sources"


def test_salt_variant_not_applied():
    index = formulation_index([_form("Exampleformin", ["exampleformin"], ["500 mg"], "Tablet")])
    result = enrich_record(_record("Exampleformin Hydrochloride", "500 mg", "Tablet"), index, META)
    assert result["proposals"] == []
    assert any(u["reason"] == "salt_or_spelling_variant_only" for u in result["unresolved"])


def test_combo_interleaved_strengths():
    combo = _form(
        "Examplecin + Examplemycin", ["examplecin", "examplemycin"], ["500 mg", "125 mg"], "Capsule",
    )
    combo["per_ingredient_strengths"] = {"examplecin": "500 mg", "examplemycin": "125 mg"}
    result = enrich_record(
        _record("Examplecin and Examplemycin", "500 mg, 125 mg", "Capsule"),
        formulation_index([combo]), META,
    )
    fields = [p["field"] for p in result["proposals"]]
    assert "combination_components" in fields
    assert "ingredient_strength:examplecin" in fields
    assert "ingredient_strength:examplemycin" in fields


def test_combo_unaligned_strengths_unresolved():
    combo = _form(
        "Examplecin + Examplemycin", ["examplecin", "examplemycin"], ["500 mg", "125 mg"], "Capsule",
        source_id="nlem2022",
    )
    result = enrich_record(
        _record("Examplecin and Examplemycin", "500 mg, 125 mg", "Capsule"),
        formulation_index([combo]), META,
    )
    assert any(p["field"] == "combination_components" for p in result["proposals"])
    assert any(u["reason"] == "official_component_strengths_not_aligned_to_ingredients"
               for u in result["unresolved"])


def test_partial_combo_overlap_conflict():
    partial = _form("Examplecin + Otherdrug", ["examplecin", "otherdrug"], ["500 mg"], "Tablet")
    result = enrich_record(
        _record("Examplecin and Examplemycin", "500 mg, 125 mg", "Tablet"),
        formulation_index([partial]), META,
    )
    assert result["proposals"] == []
    assert any(c["reason"] == "partial_official_combination_overlap_only" for c in result["conflicts"])


def test_artifact_cleanup_proposal():
    index = formulation_index([_form("Examplecin", ["examplecin"], ["250 mg"], "Tablet")])
    result = enrich_record(_record("Examplecin per", "250 mg", "Tablet"), index, META)
    proposals = [p for p in result["proposals"] if p["field"] == "generic_name"]
    assert len(proposals) == 1
    assert proposals[0]["proposed_value"] == "Examplecin"
    assert proposals[0]["reason"].startswith("parser_artifact_cleanup")


def test_who_supplementary_only():
    result = enrich_record(
        _record("Examplecin", "250 mg", "Tablet"), formulation_index([]), META,
        who_joined="examplecin tablets 250 mg",
    )
    assert result["proposals"] == []
    assert any(
        e["evidence_class"] == "official_international_confirmed" and e["status"] == "supplementary_only"
        for e in result["evidence"]
    )


def test_apply_proposals_keeps_pending_and_validates():
    index = formulation_index([_form("Examplecin", ["examplecin"], ["250 mg"], "Tablet")])
    record = _record("Examplecin", "250 mg", None)
    result = enrich_record(record, index, META)
    updated = apply_proposals(record, result)
    assert updated["dosage_form"] == "Tablet"
    assert len(updated["sources"]) == 2
    assert updated["sources"][1]["source_hash"] == "b" * 64
    assert updated["sources"][1]["licence_status"] == "unknown"
    staged, errors = validate_record(updated)
    assert errors == [] and staged is not None
    assert list(staged.claims) == []


def test_non_medicine_classification():
    assert classify_non_medicine("Example Malt Based Food")[0] == "source_describes_food_product"
    assert classify_non_medicine("Insulin Pen")[0] == "device_not_medicine"
    assert classify_non_medicine("Hand Sanitizer")[0] == "borderline_antiseptic_review"
    assert classify_non_medicine("Examplecin Tablet") is None


def test_enrich_dataset_idempotent():
    formulations = [_form("Examplecin", ["examplecin"], ["250 mg"], "Tablet")]
    records = [_record("Examplecin", "250 mg", None), _record("Unknownmycin", "10 mg", "Tablet")]
    first = enrich_dataset(records, formulations, META)
    second = enrich_dataset(records, formulations, META)
    assert first["summary"] == second["summary"]
    assert first["summary"]["records_researched"] == 2
    assert first["summary"]["records_with_proposals"] == 1
