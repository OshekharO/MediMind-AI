"""Phase 4.30 regression tests: Evidence QA proposal/record agreement.

Pins the three-way outcome of ``proposal_original_matches_record``:
record == original (pass, decision pending), record == proposed
(pass + ``already_applied`` classification, correction already reflected),
record == neither (genuine drift failure). Comparison is case/whitespace
insensitive, so ingestion-normalized storage (``2.5gm`` -> ``2.5 gm``)
does not read as drift, while numeric/unit differences still fail.

Synthetic fixtures only. Pure functions; no database required.
"""

from app.ingestion.review_queue import _qa_same_value, automated_evidence_qa

REF = "PIB annexure p.1 S.No.1 DrugCode.1"
SHA = "a" * 64


def _record(**overrides):
    record = {
        "generic_name": "Examplecin per",
        "strength": "250 mg",
        "dosage_form": "Tablet",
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
            "reference_identifier": REF,
            "accessed_at": "2026-12-12",
            "jurisdiction": "IN",
            "source_hash": "e" * 64,
            "licence_status": "unknown",
        }],
    }
    record.update(overrides)
    return record


def _proposal(**overrides):
    proposal = {
        "field": "generic_name",
        "original_value": "Examplecin per",
        "proposed_value": "Examplecin",
        "evidence_class": "official_indian_confirmed",
        "reason": "parser_artifact_cleanup:suspect_tail_word:per",
        "status": "proposed",
        "reference_identifier": REF,
        "source_id": "nlem2022",
        "source_url": "https://cdsco.gov.in/fixture-nlem.pdf",
        "source_organisation": "CDSCO, Government of India",
        "document_title": "National List of Essential Medicines 2022",
        "publication_date": "2022-09-13",
        "retrieved_at": "2026-12-12",
        "locator": "NLEM 2022 p.1 1.1.1",
        "sha256": SHA,
        "jurisdiction": "IN",
        "source_type": "regulator",
    }
    proposal.update(overrides)
    return proposal


def _queue(*proposals, ref=REF):
    return {"results": [{"reference_identifier": ref, "proposals": list(proposals)}]}


def _qa(record, *proposals, ref=REF):
    return automated_evidence_qa(_queue(*proposals, ref=ref), {ref: record}, {})


def test_qa_same_value_normalization_rules():
    assert _qa_same_value("2.5 gm", "2.5gm") is True
    assert _qa_same_value("Zoledronic acid", "zoledronic  ACID") is True
    assert _qa_same_value(None, None) is True
    assert _qa_same_value(None, "x") is False
    # Numeric/unit differences are NOT formatting: must stay distinct.
    assert _qa_same_value("150 mg", "0.15g") is False
    assert _qa_same_value("150 mg", "75 mg") is False


def test_original_match_passes_without_already_applied():
    report = _qa(_record(), _proposal())
    assert report["total"] == 7
    assert report["passed"] == 7 and report["failed"] == 0
    assert report["already_applied"] == 0 and report["already_applied_items"] == []
    assert report["automated_qa_not_human_approval"] is True


def test_proposed_match_is_classified_already_applied_not_failure():
    report = _qa(_record(generic_name="Examplecin"), _proposal())
    assert report["total"] == 7
    assert report["passed"] == 7 and report["failed"] == 0 and report["failures"] == []
    assert report["already_applied"] == 1
    (item,) = report["already_applied_items"]
    assert item["check"] == "proposal_original_matches_record"
    assert item["reference"] == REF
    assert "Examplecin" in item["detail"] and "already reflected" in item["detail"]


def test_whitespace_variant_proposed_match_counts_as_already_applied():
    record = _record(strength="2.5 gm")
    proposal = _proposal(field="strength", original_value=None, proposed_value="2.5gm")
    report = _qa(record, proposal)
    assert report["failed"] == 0 and report["already_applied"] == 1


def test_case_variant_proposed_match_counts_as_already_applied():
    record = _record(generic_name="Zoledronic acid")
    proposal = _proposal(original_value="Zoledronic Acid per",
                         proposed_value="Zoledronic acid")
    report = _qa(record, proposal)
    assert report["failed"] == 0 and report["already_applied"] == 1


def test_record_matching_neither_is_genuine_drift_failure():
    report = _qa(_record(generic_name="Examplecin"), _proposal(proposed_value="Examplecin sulfate"))
    assert report["failed"] == 1 and report["already_applied"] == 0
    (failure,) = report["failures"]
    assert failure["check"] == "proposal_original_matches_record"
    # Legacy failure detail format preserved verbatim.
    assert failure["detail"] == "record='Examplecin' proposal_original='Examplecin per'"


def test_unit_different_proposed_value_is_still_drift():
    record = _record(strength="150 mg")
    proposal = _proposal(field="strength", original_value="75 mg", proposed_value="0.15g")
    report = _qa(record, proposal)
    assert report["failed"] == 1 and report["already_applied"] == 0


def test_combination_already_applied_and_drift_detail():
    proposal = _proposal(field="combination_components",
                         original_value="Alpha and Beta", proposed_value="Alpha, Beta")
    applied = _qa(_record(generic_name="Alpha, Beta"), proposal)
    assert applied["failed"] == 0 and applied["already_applied"] == 1

    drifted = _qa(_record(generic_name="Gamma and Delta"), proposal)
    assert drifted["failed"] == 1
    assert drifted["failures"][0]["detail"] == "combination original mismatch"


def test_dosage_form_already_applied():
    record = _record(dosage_form="Tablet Dispersible")
    proposal = _proposal(field="dosage_form", original_value="Tablet (Dispersible",
                         proposed_value="Tablet Dispersible")
    report = _qa(record, proposal)
    assert report["failed"] == 0 and report["already_applied"] == 1


def test_already_applied_items_capped_at_20_but_count_exact():
    results = []
    records = {}
    for i in range(25):
        ref = f"PIB annexure p.1 S.No.{i + 1} DrugCode.{i + 1}"
        results.append({"reference_identifier": ref,
                        "proposals": [_proposal(reference_identifier=ref)]})
        records[ref] = _record(generic_name="Examplecin")
    report = automated_evidence_qa({"results": results}, records, {})
    assert report["total"] == 25 * 7
    assert report["passed"] == 25 * 7 and report["failed"] == 0
    assert report["already_applied"] == 25
    assert len(report["already_applied_items"]) == 20
