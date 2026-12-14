"""Phase 4.32 pure tests: deterministic identity corroboration matcher.

No database. Pins every classification, exact-rational unit conversion,
denominator preservation, combination component matching, salt variants,
jurisdiction isolation, provenance completeness, and the rule that
missing fields never count as matching.
"""

from app.admin.identity_matching import (
    ALGORITHM_VERSION,
    CLASS_CONFLICT,
    CLASS_EXACT,
    CLASS_INSUFFICIENT,
    CLASS_NORMALIZATION,
    CLASS_PARTIAL,
    CLASS_SALT,
    CLASS_UNIT,
    classify_medicine,
    match_components,
    parse_components,
)


def _med(**over):
    med = {
        "id": "11111111-1111-1111-1111-111111111111",
        "generic_name": "Aceclofenac",
        "strength_text": "100 mg",
        "dosage_form": "Tablet",
        "country_code": "IN",
        "verification_status": "pending_review",
    }
    med.update(over)
    return med


def _src(original="Aceclofenac Tablets IP 100 mg", **over):
    src = {
        "source_id": "pib_pmbjp",
        "jurisdiction": "IN",
        "reference_identifier": "PIB annexure p.1 S.No.2 DrugCode.2",
        "source_hash": "f" * 64,
        "source_row_hash": "a" * 64,
        "artifact_id": "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee",
        "parser_name": "pib_annexure",
        "parser_version": "1.1.0",
        "licence_status": "permitted",
        "original_text": original,
    }
    src.update(over)
    return src


def _item(item_type="conflict", latest="acknowledge", **payload_over):
    display = {"tier_label": "strength_mismatch"}
    display.update(payload_over)
    return {"item_id": "CONF-0001", "item_type": item_type,
            "payload": {"display": display}, "latest_decision": latest}


def test_exact_corroboration_verbatim():
    res = classify_medicine(_med(), [_src()], [])
    assert res["classification"] == CLASS_EXACT
    assert res["ready_for_batch"] is True
    assert res["algorithm"] == ALGORITHM_VERSION
    assert res["evidence"]["reference_identifier"].startswith("PIB annexure")
    # Phase 4.33 §2: own-row matching is source correspondence.
    assert res["evidence_basis"] == "source_correspondence"
    assert "not independent corroboration" in res["evidence_basis_note"]


def test_normalization_equivalent_hyphen_plural_case():
    med = _med(generic_name="Diclofenac", strength_text="50 mg",
               dosage_form="Gastro Resistant Tablet")
    src = _src(original="Diclofenac Gastro-Resistant Tablets IP 50 mg")
    res = classify_medicine(med, [src], [])
    assert res["classification"] == CLASS_NORMALIZATION
    assert res["ready_for_batch"] is True


def test_case_variant_strength_is_normalization_not_exact():
    med = _med(generic_name="Prednisolone", strength_text="15Mg/5Ml", dosage_form="Syrup")
    src = _src(original="Prednisolone (15 mg/5 mL) Syrup")
    res = classify_medicine(med, [src], [])
    assert res["classification"] == CLASS_NORMALIZATION


def test_unit_equivalent_exact_g_to_mg():
    med = _med(generic_name="Ifosfamide", strength_text="1 gm", dosage_form="Injection")
    src = _src(original="Ifosfamide Injection IP 1000 mg")
    res = classify_medicine(med, [src], [])
    assert res["classification"] == CLASS_UNIT
    assert res["ready_for_batch"] is True


def test_unit_equivalent_exact_rational_not_approximate():
    med = _med(strength_text="0.15 g")
    src = _src(original="Aceclofenac Tablets IP 150 mg")
    assert classify_medicine(med, [src], [])["classification"] == CLASS_UNIT
    med_bad = _med(strength_text="151 mg")
    src_bad = _src(original="Aceclofenac Tablets IP 0.15 g")
    res = classify_medicine(med_bad, [src_bad], [])
    assert res["classification"] == CLASS_CONFLICT
    assert res["ready_for_batch"] is False


def test_denominator_never_dropped():
    # 100 mg/5 mL must not collapse to plain 100 mg in either direction.
    med = _med(strength_text="100mg/5ml")
    src = _src(original="Aceclofenac Tablets IP 100 mg")
    assert classify_medicine(med, [src], [])["classification"] == CLASS_CONFLICT
    # per-ml near miss (Phase 4.30 class): candidate lacks the denominator.
    med2 = _med(strength_text="5mg per ml")
    src2 = _src(original="Aceclofenac Tablets IP 5 mg")
    assert classify_medicine(med2, [src2], [])["classification"] == CLASS_CONFLICT
    # Same denominator with exact conversion is legitimate.
    med3 = _med(strength_text="100mg/5ml")
    src3 = _src(original="Aceclofenac Suspension 0.1 g/5 mL")
    med3 = {**med3, "dosage_form": "Suspension"}
    assert classify_medicine(med3, [src3], [])["classification"] == CLASS_UNIT


def test_combination_components_matched_as_a_whole():
    med = _med(generic_name="Aceclofenac 100mg and Paracetamol 325mg",
               strength_text="100mg, 325mg")
    src = _src(original="Aceclofenac 100mg and Paracetamol 325mg Tablets")
    res = classify_medicine(med, [src], [])
    assert res["classification"] == CLASS_EXACT
    src_partial = _src(original="Aceclofenac 100mg Tablets")
    res2 = classify_medicine(med, [src_partial], [])
    assert res2["classification"] == CLASS_CONFLICT
    assert "paracetamol" in res2["comparison"]["generic_name"]["missing_tokens"]


def test_salt_variant_classified_not_ready():
    med = _med(generic_name="Cetirizine hydrochloride")
    src = _src(original="Cetirizine Tablets IP 100 mg")
    res = classify_medicine(med, [src], [])
    assert res["classification"] == CLASS_SALT
    assert res["ready_for_batch"] is False


def test_jurisdiction_mismatch_is_insufficient_not_ready():
    src = _src(jurisdiction="US")
    res = classify_medicine(_med(), [src], [])
    assert res["classification"] == CLASS_INSUFFICIENT
    assert res["ready_for_batch"] is False
    assert any("jurisdiction" in r for r in res["reasons"])


def test_provenance_incomplete_is_insufficient():
    for field in ("source_hash", "reference_identifier", "source_row_hash", "original_text"):
        res = classify_medicine(_med(), [_src(**{field: None})], [])
        assert res["classification"] == CLASS_INSUFFICIENT, field
    res = classify_medicine(_med(), [_src(licence_status="permission_required")], [])
    assert res["classification"] == CLASS_INSUFFICIENT
    res = classify_medicine(_med(), [], [])
    assert res["classification"] == CLASS_INSUFFICIENT


def test_missing_fields_are_partial_never_matching():
    res = classify_medicine(_med(strength_text=None), [_src()], [])
    assert res["classification"] == CLASS_PARTIAL
    res = classify_medicine(_med(dosage_form="  "), [_src()], [])
    assert res["classification"] == CLASS_PARTIAL
    res = classify_medicine(_med(strength_text=None, dosage_form=None), [_src()], [])
    assert res["classification"] == CLASS_PARTIAL
    assert res["ready_for_batch"] is False


def test_linked_conflict_item_blocks_even_perfect_fields():
    res = classify_medicine(_med(), [_src()], [_item()])
    assert res["classification"] == CLASS_CONFLICT
    assert res["ready_for_batch"] is False


def test_approved_proposal_not_applied_blocks():
    item = _item(item_type="proposal", latest="approve", item_id="PROP-001",
                 field="generic_name", original_value="Aceclofenac per",
                 proposed_value="Aceclofenac")
    res = classify_medicine(_med(generic_name="Aceclofenac per"), [_src()], [item])
    assert res["classification"] == CLASS_CONFLICT
    # When the record already equals the approved proposal, it corroborates.
    res_ok = classify_medicine(_med(), [_src()], [item])
    assert res_ok["ready_for_batch"] is True


def test_deferred_proposal_blocks():
    item = _item(item_type="proposal", latest="defer", item_id="PROP-032",
                 field="generic_name", original_value="X per", proposed_value="X")
    res = classify_medicine(_med(), [_src()], [item])
    assert res["classification"] == CLASS_CONFLICT


def test_duplicate_group_is_insufficient():
    item = _item(item_type="duplicate_group", latest="exact_duplicate", item_id="DUP-1")
    res = classify_medicine(_med(), [_src()], [item])
    assert res["classification"] == CLASS_INSUFFICIENT


def test_strength_absent_from_source_row_conflicts():
    med = _med(strength_text="250 mg")
    res = classify_medicine(med, [_src()], [])
    assert res["classification"] == CLASS_CONFLICT
    assert res["comparison"]["strength"]["unmatched_components"] == ["250 mg"]


def test_form_absent_from_source_row_conflicts():
    med = _med(dosage_form="Capsule")
    res = classify_medicine(med, [_src()], [])
    assert res["classification"] == CLASS_CONFLICT


def test_already_verified_is_not_a_candidate():
    res = classify_medicine(_med(verification_status="verified"), [_src()], [])
    assert res["classification"] == "already_verified"
    assert res["ready_for_batch"] is False


def test_component_parser_and_matcher_units():
    comps = parse_components("100mg/5ml and 1 gm and 2.5gm per ml")
    assert [(str(c["value"]), c["unit"], str(c["denom_value"])) for c in comps] == [
        ("100", "mg", "5"), ("1", "g", "None"), ("5/2", "g", "1"),
    ]
    assert match_components(parse_components("1 gm"), parse_components("1000 mg"))["needs_conversion"]
    assert match_components(parse_components("150 mg"), parse_components("0.15g"))["matched"]
    assert not match_components(parse_components("150 mg"), parse_components("75 mg"))["matched"]
