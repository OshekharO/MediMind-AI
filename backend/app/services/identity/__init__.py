"""Deterministic automated identity verification (Phase 4.54).

Pure rule components over plain dicts: normalization/source-text
synthesis, evidence ranking, conflict detection, verification rules,
batch planning, and reconciliation reporting. Database orchestration
lives in ``app.admin.identity_verification_service`` and reuses the
existing identity-verification audit path; nothing here verifies
clinical claims, records regulatory approvals, or publishes.
"""

from app.services.identity.normalizer import (  # noqa: F401
    reference_fallback,
    synthesize_source_text,
)
from app.services.identity.verification_rules import (  # noqa: F401
    RULE_SET_VERSION,
    classify_identity,
)
