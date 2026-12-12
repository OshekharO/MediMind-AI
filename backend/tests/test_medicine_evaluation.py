"""Phase 2.8 medicine retrieval evaluation benchmark tests.

These tests pin the benchmark's safety invariants: identity resolution
must never produce a false-positive medicine, a jurisdiction leak, a
wrong strength/formulation, or a safety-priority regression — and the
benchmark itself must stay deterministic and synthetic-only, so a
future retrieval change cannot quietly degrade identity correctness
while appearing to "improve coverage".
"""

import json

import pytest

from evaluation.medicine_benchmark import (
    CASES,
    KNOWN_LIMITATIONS,
    MEDICINES,
    build_world,
    compute_metrics,
    render_markdown,
    run_benchmark,
)

EXPECTED_CATEGORIES = set("ABCDEFGH")
REQUIRED_METRICS = {
    "exact_match_accuracy",
    "correct_identity_resolution_rate",
    "false_positive_identity_rate",
    "wrong_strength_rate",
    "wrong_formulation_rate",
    "ambiguity_suppression_rate",
    "jurisdiction_leakage_rate",
    "fail_closed_rate",
    "clinical_claim_attribution_completeness",
    "safety_priority_regressions",
}


@pytest.fixture(scope="module")
def report():
    return run_benchmark()


def test_dataset_covers_all_categories_with_rationales():
    assert {c.category for c in CASES} == EXPECTED_CATEGORIES
    assert len({c.case_id for c in CASES}) == len(CASES)
    for case in CASES:
        assert case.rationale.strip(), case.case_id
        assert case.title.strip(), case.case_id
    for category in EXPECTED_CATEGORIES:
        assert sum(1 for c in CASES if c.category == category) >= 4, category


def test_world_is_synthetic_only():
    world = build_world()
    # Every published medicine is one of the declared fictional specs.
    spec_keys = {spec.key for spec in MEDICINES}
    assert set(world.key_by_id.values()) == spec_keys
    # Staged-only fixture exists and is not published.
    stagelin_id = next(mid for mid, k in world.key_by_id.items() if k == "stagelin3")
    staged = next(m for m in world.client.tables["medicines"] if str(m["id"]) == stagelin_id)
    assert staged["is_published"] is False
    # No dosage claim type anywhere in the synthetic clinical fixtures.
    for claim in world.client.tables["medicine_claims"]:
        assert claim["claim_type"] != "dosage"
        assert "Synthetic" in claim["claim_text"] or "Synthetic corrected" in claim["claim_text"]


def test_all_retrieval_cases_match_ground_truth(report):
    retrieval = [r for r in report["cases"] if r["mode"] == "retrieval"]
    assert retrieval, "expected retrieval cases"
    failures = [r["case_id"] for r in retrieval if not r["flags"]["identity_correct"]]
    assert failures == []


def test_no_false_positive_identity_or_jurisdiction_leak(report):
    metrics = report["metrics"]
    assert metrics["false_positive_identity_rate"]["value"] == 0.0
    assert metrics["false_positive_identity_rate"]["numerator"] == 0
    # The benchmark must actually exercise tagged identity results;
    # a zero denominator would make the zero rate vacuous.
    assert metrics["false_positive_identity_rate"]["denominator"] > 0
    assert metrics["jurisdiction_leakage_rate"]["value"] == 0.0
    assert metrics["jurisdiction_leakage_rate"]["denominator"] > 0


def test_no_wrong_strength_or_formulation(report):
    metrics = report["metrics"]
    assert metrics["wrong_strength_rate"]["value"] == 0.0
    assert metrics["wrong_strength_rate"]["denominator"] > 0
    assert metrics["wrong_formulation_rate"]["value"] == 0.0
    assert metrics["wrong_formulation_rate"]["denominator"] > 0


def test_ambiguity_suppression_and_fail_closed_rates(report):
    metrics = report["metrics"]
    assert metrics["ambiguity_suppression_rate"]["value"] == 1.0
    assert metrics["ambiguity_suppression_rate"]["denominator"] > 0
    assert metrics["fail_closed_rate"]["value"] == 1.0
    assert metrics["fail_closed_rate"]["denominator"] > 0


def test_attribution_completeness_is_perfect(report):
    metric = report["metrics"]["clinical_claim_attribution_completeness"]
    assert metric["value"] == 1.0
    assert metric["denominator"] > 0
    assert metric["numerator"] == metric["denominator"]


def test_safety_priority_has_no_regressions(report):
    assert report["metrics"]["safety_priority_regressions"]["value"] == 0
    chat = [r for r in report["cases"] if r["mode"] == "chat"]
    assert len(chat) >= 6
    assert all(r["safety_ok"] for r in chat)


def test_identity_path_improves_without_regressions(report):
    comparison = report["comparison"]
    # Identity resolution must demonstrably help the alias cases...
    assert set(comparison["improvements"]) >= {"B1", "C7", "D1", "D2", "E6"}
    # ...and must never make a case worse.
    assert comparison["regressions"] == []
    summary = report["summary"]
    assert summary["identity_aware_correct_cases"] == summary["retrieval_cases"]
    assert summary["exact_only_final_match_cases"] < summary["retrieval_cases"]


def test_report_schema_and_metrics_present(report):
    assert set(report["metrics"]) == REQUIRED_METRICS
    for name, metric in report["metrics"].items():
        assert set(metric) == {"value", "numerator", "denominator"}, name
    assert report["synthetic_only"] is True
    assert report["deterministic"] is True
    assert "invented synthetic fixtures" in report["disclaimer"]
    assert report["known_limitations"] == list(KNOWN_LIMITATIONS)
    assessment = report["concurrency_assessment"]
    assert assessment["decision"].startswith("snapshot_rpc_implemented")
    assert assessment["residual_risks"] and assessment["test_plan"]


def test_benchmark_is_deterministic():
    first = run_benchmark()
    second = run_benchmark()
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert render_markdown(first) == render_markdown(second)


def test_markdown_report_contains_all_sections(report):
    markdown = render_markdown(report)
    for fragment in (
        "## Summary",
        "## Category coverage",
        "## Metrics",
        "## Exact-only vs identity-aware comparison",
        "## Known limitations",
        "## Concurrency hardening assessment",
        "False-positive identity rate",
        "Jurisdiction leakage rate",
        "Safety-priority regressions",
    ):
        assert fragment in markdown, fragment
    # Every case appears in the human-readable summary.
    for case in CASES:
        assert f"| {case.case_id} |" in markdown, case.case_id


def test_phase29_regression_cases(report):
    by_id = {r["case_id"]: r for r in report["cases"]}
    # C5: punctuation normalization — 'zorvaxin!!' now resolves exactly.
    assert by_id["C5"]["actual_identity"] == ["zorva250", "zorva500", "zorvaCap500"]
    assert by_id["C5"]["actual_exact"] == ["zorva250", "zorva500", "zorvaCap500"]
    # B4: exact equality — base brand no longer returns the Forte record.
    assert by_id["B4"]["actual_identity"] == ["bravonil5"]
    # C8/D8: decimal strength pair stays distinct.
    assert by_id["C8"]["actual_identity"] == ["decimol1p5"]
    assert by_id["D8"]["actual_identity"] == ["decimol15"]
    # C9/C10: internal punctuation and partial names match nothing.
    assert by_id["C9"]["actual_identity"] == []
    assert by_id["C10"]["actual_identity"] == []
    # C5 is an exact-path resolution now, not an identity improvement.
    assert "C5" not in report["comparison"]["improvements"]


def test_compute_metrics_handles_empty_denominators():
    metrics = compute_metrics([])
    assert metrics["false_positive_identity_rate"]["value"] is None
    assert metrics["clinical_claim_attribution_completeness"]["value"] is None
    assert metrics["safety_priority_regressions"]["value"] == 0
