"""Phase 4.12 R7: backend identity-staging gate (pure evaluator).

Identity staging from a stored corpus document is allowed only when
ALL of the following hold (Phase 4.11 remediation R7 / Phase 4.12
operator instruction):

1. the source is validly registered;
2. the artifact is validly linked to that source (source_id set);
3. artifact integrity is verified (status = verified, lifecycle
   active, stored bytes re-hash to the recorded SHA-256);
4. the source jurisdiction is resolved (a known jurisdiction value);
5. a documented human licence decision permits identity-only use;
6. the parser/format is supported for the source;
7. provenance is complete for the new extraction records;
8. no unresolved blocking source/data-quality issue is open;
9. an explicit operator/reviewer action initiated the staging.

This gate is deliberately separate from medicine verification,
clinical-claim readiness, and any automatic merge: passing it only
permits *staging* identity records for human review. Conflicts stay
unresolved until human review; nothing here verifies or publishes.

The evaluator is pure (dicts in, verdict out) so every blocker can be
unit-tested negatively. `SourceService.staging_readiness` loads the
context from PostgreSQL; this module never touches a database.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.ingestion.source_registry import USAGE_EXCLUDED, USAGE_MANUAL_ONLY

KNOWN_JURISDICTIONS = ("IN", "US", "GB", "EU", "GLOBAL")

# Formats the current adapters can actually parse per source class.
SUPPORTED_PARSER_FORMATS = ("pdf", "txt", "csv", "json", "xlsx")
# Identity staging targets the Indian pipeline only. GLOBAL/EU sources
# are supplementary presence evidence and never Indian identity staging.
STAGING_JURISDICTION = "IN"


@dataclass(frozen=True)
class StagingRequest:
    source_id: str
    artifact_id: str | None
    artifact_format: str | None  # "pdf" | "xlsx" | ... (source format)
    operator_action: str  # explicit action token supplied by a human
    expected_jurisdiction: str = STAGING_JURISDICTION


@dataclass
class StagingContext:
    source_registered: bool = False
    source_usage: str | None = None
    source_jurisdiction: str | None = None
    artifact_linked_source_id: str | None = None
    artifact_status: str | None = None  # stored|verified|hash_mismatch|missing|rejected
    artifact_lifecycle: str | None = None  # active|pending_removal|removal_failed|removed
    identity_only_licence: str | None = None  # latest decision: permitted|not_permitted|None
    parser_supported: bool = False
    provenance_complete: bool = False
    blocking_issues: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class GateResult:
    eligible: bool
    blockers: tuple[str, ...]

    def to_dict(self) -> dict:
        return {"eligible": self.eligible, "blockers": list(self.blockers)}


def evaluate_identity_staging(request: StagingRequest, context: StagingContext) -> GateResult:
    """Fail closed: every unmet condition becomes a named blocker."""
    blockers: list[str] = []

    # 1. Valid registered source.
    if not context.source_registered:
        blockers.append("source_not_registered")
    if context.source_usage == USAGE_EXCLUDED:
        blockers.append("source_excluded")
    elif context.source_usage == USAGE_MANUAL_ONLY:
        blockers.append("source_manual_only")

    # 2. Valid linked artifact for exactly this source.
    if not request.artifact_id:
        blockers.append("artifact_missing")
    elif context.artifact_linked_source_id is None:
        blockers.append("artifact_source_unresolved")
    elif context.artifact_linked_source_id != request.source_id:
        blockers.append("artifact_source_mismatch")

    # 3. Verified integrity on an active artifact.
    if context.artifact_status != "verified":
        blockers.append("artifact_not_verified")
    if context.artifact_lifecycle != "active":
        blockers.append("artifact_not_active")

    # 4. Resolved jurisdiction, matching the staging pipeline.
    if context.source_jurisdiction not in KNOWN_JURISDICTIONS:
        blockers.append("jurisdiction_unresolved")
    elif context.source_jurisdiction != request.expected_jurisdiction:
        blockers.append("jurisdiction_mismatch")

    # 5. Documented human decision permitting identity-only use.
    if context.identity_only_licence != "permitted":
        blockers.append("identity_licence_not_permitted")

    # 6. Supported parser/format.
    fmt = (request.artifact_format or "").strip().lower()
    if not context.parser_supported or fmt not in SUPPORTED_PARSER_FORMATS:
        blockers.append("parser_format_unsupported")

    # 7. Complete provenance for the new records.
    if not context.provenance_complete:
        blockers.append("provenance_incomplete")

    # 8. No unresolved blocking source/data-quality issue.
    if context.blocking_issues:
        blockers.append("blocking_issues_open")

    # 9. Explicit operator/reviewer action.
    if not (request.operator_action or "").strip():
        blockers.append("operator_action_missing")

    return GateResult(eligible=not blockers, blockers=tuple(blockers))
