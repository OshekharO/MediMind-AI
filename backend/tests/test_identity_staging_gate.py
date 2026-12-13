"""Phase 4.12 R7: identity-staging gate, one negative test per blocker."""

import dataclasses

import pytest

from app.ingestion.staging_gate import (
    StagingContext,
    StagingRequest,
    evaluate_identity_staging,
)


def _request(**overrides):
    values = dict(source_id="gujarat_edl", artifact_id="artifact-1",
                  artifact_format="pdf", operator_action="operator:stage-run-1")
    values.update(overrides)
    return StagingRequest(**values)


def _context(**overrides):
    values = dict(
        source_registered=True,
        source_usage="permission_required",
        source_jurisdiction="IN",
        artifact_linked_source_id="gujarat_edl",
        artifact_status="verified",
        artifact_lifecycle="active",
        identity_only_licence="permitted",
        parser_supported=True,
        provenance_complete=True,
        blocking_issues=[],
    )
    values.update(overrides)
    return StagingContext(**values)


def test_all_conditions_met_is_eligible():
    result = evaluate_identity_staging(_request(), _context())
    assert result.eligible is True
    assert result.blockers == ()


@pytest.mark.parametrize("mutate,blocker", [
    (lambda c: dataclasses.replace(c, source_registered=False), "source_not_registered"),
    (lambda c: dataclasses.replace(c, source_usage="excluded"), "source_excluded"),
    (lambda c: dataclasses.replace(c, source_usage="manual_only"), "source_manual_only"),
    (lambda c: dataclasses.replace(c, artifact_linked_source_id=None), "artifact_source_unresolved"),
    (lambda c: dataclasses.replace(c, artifact_linked_source_id="nlem"), "artifact_source_mismatch"),
    (lambda c: dataclasses.replace(c, artifact_status="stored"), "artifact_not_verified"),
    (lambda c: dataclasses.replace(c, artifact_status="hash_mismatch"), "artifact_not_verified"),
    (lambda c: dataclasses.replace(c, artifact_lifecycle="removed"), "artifact_not_active"),
    (lambda c: dataclasses.replace(c, source_jurisdiction=None), "jurisdiction_unresolved"),
    (lambda c: dataclasses.replace(c, source_jurisdiction="GLOBAL"), "jurisdiction_mismatch"),
    (lambda c: dataclasses.replace(c, source_jurisdiction="EU"), "jurisdiction_mismatch"),
    (lambda c: dataclasses.replace(c, identity_only_licence=None), "identity_licence_not_permitted"),
    (lambda c: dataclasses.replace(c, identity_only_licence="not_permitted"), "identity_licence_not_permitted"),
    # Phase 4.16: restricted approval and deferral are recorded states,
    # but only an exact `permitted` satisfies the staging gate.
    (lambda c: dataclasses.replace(c, identity_only_licence="permitted_with_restrictions"), "identity_licence_not_permitted"),
    (lambda c: dataclasses.replace(c, identity_only_licence="deferred"), "identity_licence_not_permitted"),
    (lambda c: dataclasses.replace(c, parser_supported=False), "parser_format_unsupported"),
    (lambda c: dataclasses.replace(c, provenance_complete=False), "provenance_incomplete"),
    (lambda c: dataclasses.replace(c, blocking_issues=["licence_unresolved"]), "blocking_issues_open"),
])
def test_each_context_blocker_fails_closed(mutate, blocker):
    result = evaluate_identity_staging(_request(), mutate(_context()))
    assert result.eligible is False
    assert blocker in result.blockers


@pytest.mark.parametrize("request_overrides,blocker", [
    ({"artifact_id": None}, "artifact_missing"),
    ({"artifact_format": "exe"}, "parser_format_unsupported"),
    ({"artifact_format": None}, "parser_format_unsupported"),
    ({"operator_action": ""}, "operator_action_missing"),
    ({"operator_action": "   "}, "operator_action_missing"),
])
def test_each_request_blocker_fails_closed(request_overrides, blocker):
    result = evaluate_identity_staging(_request(**request_overrides), _context())
    assert result.eligible is False
    assert blocker in result.blockers


def test_permission_required_usage_alone_does_not_block_when_licence_permitted():
    # Condition 5 is the documented human decision; usage class alone is
    # not a blocker once that decision exists.
    result = evaluate_identity_staging(_request(), _context(source_usage="permission_required"))
    assert result.eligible is True


def test_supported_usage_without_licence_decision_still_blocks():
    # Even a "supported" registry posture needs the recorded decision
    # for corpus identity staging (Phase 4.12 condition 5).
    result = evaluate_identity_staging(
        _request(), _context(source_usage="supported", identity_only_licence=None))
    assert result.eligible is False
    assert "identity_licence_not_permitted" in result.blockers
