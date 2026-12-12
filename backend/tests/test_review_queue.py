"""Phase 4.6 human-review workflow tests.

All medicine names are invented structural fixtures (Examplecin,
Examplemycin). They pin decision validation, jurisdiction isolation,
provenance-append, idempotency, and atomicity behaviour only.
No reviewer identity is invented: decision tests pass explicit fixture
reviewer strings through the public API exactly as an operator would.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.ingestion.review_queue import (
    apply_approved,
    automated_evidence_qa,
    build_review_items,
    load_decisions,
    record_decision,
    summarize_decisions,
    validate_decision,
)

ROOT = Path(__file__).resolve().parents[2]
REF = "PIB annexure p.1 S.No.1 DrugCode.1"
SHA = "a" * 64


def _record(generic_name="Examplecin per", strength="250 mg", dosage_form="Tablet"):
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
            "reference_identifier": REF,
            "accessed_at": "2026-12-12",
            "jurisdiction": "IN",
            "source_hash": "e" * 64,
            "licence_status": "unknown",
        }],
    }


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


def _queue(proposals=None, conflicts=None, unresolved=None):
    return {
        "summary": {},
        "formulation_counts": {},
        "duplicate_groups": [{
            "identity_key": ["examplecin", "250 mg", "tablet"],
            "serials": [1, 2],
            "drug_codes": ["1", "2"],
            "raw_names": ["Examplecin"],
            "official_strength_candidates": ["250 mg"],
            "official_form_candidates": ["Tablet"],
            "classification": "exact_repeat_after_normalization",
        }],
        "non_medicine_candidates": [{
            "generic_name": "Example Malt Based Food",
            "strength": "500gm",
            "dosage_form": None,
            "reference": "PIB annexure p.9 S.No.9 DrugCode.9",
            "label": "source_describes_food_product",
            "reason": "pib_source_cell_describes_non_medicine_product",
        }, {
            "generic_name": "Hand Sanitizer",
            "strength": None,
            "dosage_form": None,
            "reference": "PIB annexure p.9 S.No.10 DrugCode.10",
            "label": "borderline_antiseptic_review",
            "reason": "pib_source_cell_describes_non_medicine_product",
        }],
        "results": [{
            "reference_identifier": REF,
            "generic_name": "Examplecin per",
            "strength": "250 mg",
            "dosage_form": "Tablet",
            "is_combination": False,
            "ingredient_parts": [],
            "proposals": proposals if proposals is not None else [_proposal()],
            "evidence": [],
            "conflicts": conflicts if conflicts is not None else [{
                "field": "strength",
                "reason": "official_sources_list_name_but_no_matching_strength",
                "candidate_values": ["500 mg"],
            }],
            "unresolved": unresolved if unresolved is not None else [
                {"field": "strength", "reason": "not_found_in_official_indian_sources"},
            ],
        }],
    }


def _built(queue=None):
    return build_review_items(queue or _queue())


def _item(built, item_id):
    return next(i for i in built["items"] if i["item_id"] == item_id)


def test_build_review_items_counts_and_ids():
    built = _built()
    by_type = built["summary"]["by_type"]
    assert by_type == {"proposal": 1, "conflict": 1, "duplicate_group": 1,
                       "non_medicine": 2, "unresolved_group": 1}
    assert _item(built, "PROP-001")["display"]["proposed_value"] == "Examplecin"
    conflict = _item(built, "CONF-0001")
    assert conflict["tier_label"] == "strength_mismatch" and conflict["priority"] == 1
    dup = _item(built, "DUP-01")
    assert dup["display"]["proposed_classification"] == "exact_duplicate"
    assert _item(built, "NONMED-01")["display"]["proposed_decision"] == "exclude"
    assert _item(built, "NONMED-02")["display"]["proposed_decision"] == "defer"
    assert _item(built, "UNRES-01")["display"]["entry_count"] == 1


def test_validate_decision_requires_real_reviewer_and_reason():
    item = _item(_built(), "PROP-001")
    with pytest.raises(ValueError):
        validate_decision(item, "approve", "Al", "checked the source")
    with pytest.raises(ValueError):
        validate_decision(item, "approve", "  ", "checked the source")
    with pytest.raises(ValueError):
        validate_decision(item, "approve", "Fixture Reviewer", "   ")
    with pytest.raises(ValueError):
        validate_decision(item, "exclude", "Fixture Reviewer", "wrong vocabulary")
    # lawful decision passes
    validate_decision(item, "approve", "Fixture Reviewer", "matched locator in source")


def test_record_and_load_latest_wins(tmp_path):
    built = _built()
    items_by_id = {i["item_id"]: i for i in built["items"]}
    path = tmp_path / "decisions.jsonl"
    record_decision(path, items_by_id, "PROP-001", "defer", "Fixture Reviewer",
                    "need more evidence", "2026-12-12T00:00:00+00:00")
    record_decision(path, items_by_id, "PROP-001", "approve", "Fixture Reviewer",
                    "checked locator", "2026-12-12T01:00:00+00:00")
    loaded = load_decisions(path)
    assert loaded["PROP-001"]["decision"] == "approve"
    summary = summarize_decisions(built["items"], loaded)
    assert summary["counts_by_decision"]["approve"] == 1
    assert summary["pending"] == summary["total_items"] - 1


def test_apply_approved_appends_provenance_and_preserves_originals():
    built = _built()
    record = _record()
    decisions = {"PROP-001": {"decision": "approve"}}
    updated, report = apply_approved([record], built["items"], decisions)
    assert report["status"] == "applied" and len(report["applied"]) == 1
    changed = updated[0]
    assert changed["generic_name"] == "Examplecin"
    # original PIB source preserved first; evidence source appended, licence unknown
    assert changed["sources"][0]["reference_identifier"] == REF
    assert changed["sources"][1]["source_hash"] == SHA
    assert changed["sources"][1]["licence_status"] == "unknown"
    assert changed["sources"][1]["jurisdiction"] == "IN"
    # input record untouched
    assert record["generic_name"] == "Examplecin per" and len(record["sources"]) == 1


def test_apply_approved_idempotent_second_run():
    built = _built()
    decisions = {"PROP-001": {"decision": "approve"}}
    once, _ = apply_approved([_record()], built["items"], decisions)
    twice, report = apply_approved(once, built["items"], decisions)
    assert report["status"] == "no_changes"
    assert len(report["skipped_already"]) == 1
    assert len(twice[0]["sources"]) == 2


def test_apply_rejected_and_deferred_are_not_applied():
    built = _built()
    for decision in ("reject", "defer", "request_more_evidence"):
        updated, report = apply_approved([_record()], built["items"], {"PROP-001": {"decision": decision}})
        assert report["status"] in ("no_changes", "applied") and report["applied"] == []
        assert updated[0]["generic_name"] == "Examplecin per"


def test_apply_non_indian_proposal_fails_atomically():
    queue = _queue(proposals=[_proposal(
        evidence_class="official_international_confirmed", jurisdiction="GLOBAL",
    )])
    built = build_review_items(queue)
    record = _record()
    updated, report = apply_approved([record], built["items"], {"PROP-001": {"decision": "approve"}})
    assert report["status"] == "failed"
    assert updated[0]["generic_name"] == "Examplecin per" and len(updated[0]["sources"]) == 1


def test_apply_invalid_value_fails_atomically():
    queue = _queue(proposals=[_proposal(proposed_value="")])
    built = build_review_items(queue)
    updated, report = apply_approved([_record()], built["items"], {"PROP-001": {"decision": "approve"}})
    assert report["status"] == "failed"
    assert updated[0]["generic_name"] == "Examplecin per"


def test_automated_qa_is_not_human_approval():
    queue = _queue()
    record = _record()
    report = automated_evidence_qa(queue, {REF: record}, {"nlem2022": SHA})
    assert report["failed"] == 0 and report["automated_qa_not_human_approval"] is True
    bad = _queue(proposals=[_proposal(jurisdiction="US")])
    report2 = automated_evidence_qa(bad, {REF: record}, {"nlem2022": SHA})
    assert report2["failed"] >= 1


def test_cli_build_status_and_decide_refusals(tmp_path):
    queue_path = tmp_path / "review_queue.json"
    queue_path.write_text(json.dumps(_queue()), encoding="utf-8")
    items_path = tmp_path / "review_items.json"
    decisions_path = tmp_path / "decisions.jsonl"
    script = str(ROOT / "scripts" / "phase46_review.py")
    base = [sys.executable, script, "--queue", str(queue_path),
            "--items", str(items_path), "--decisions", str(decisions_path)]

    built = subprocess.run(base + ["build"], capture_output=True, text=True)
    assert built.returncode == 0, built.stderr
    assert decisions_path.read_text(encoding="utf-8") == ""

    status = subprocess.run(base + ["status"], capture_output=True, text=True)
    assert status.returncode == 0, status.stderr
    summary = json.loads(status.stdout)
    assert summary["decisions"]["pending"] == summary["decisions"]["total_items"]

    # short reviewer must be refused; nothing recorded
    refused = subprocess.run(
        base + ["decide", "PROP-001", "--decision", "approve",
                "--reviewer", "Al", "--reason", "checked"],
        capture_output=True, text=True)
    assert refused.returncode == 2
    assert decisions_path.read_text(encoding="utf-8") == ""

    # a complete operator decision is recorded verbatim
    ok = subprocess.run(
        base + ["decide", "PROP-001", "--decision", "defer",
                "--reviewer", "Fixture Reviewer", "--reason", "needs human check"],
        capture_output=True, text=True)
    assert ok.returncode == 0, ok.stderr
    entry = json.loads(ok.stdout)["recorded"]
    assert entry["reviewer"] == "Fixture Reviewer" and entry["decided_at"]
