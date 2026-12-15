"""Deterministic validation of LLM-drafted chat replies (Phase 4.53).

No second LLM judges medical safety. Checks are pure text/structure
rules: length, the existing unsafe-dosage output patterns, diagnosis
assertions, fabricated citations, and jurisdiction approval claims that
the supplied evidence cannot support. Any failure rejects the draft and
the caller falls back to the deterministic template reply.
"""

import re

from app.ai import safety_engine

_MAX_REPLY_CHARS = 4000
_CITATION_RE = re.compile(r"\[(E\d+)\]")

_DIAGNOSIS_ASSERTION_PATTERNS = (
    r"\byou have\b",
    r"\byou are (diagnosed|sick|ill)\b",
    r"\bthis is (likely )?(a case of|diagnosed as)\b",
    r"\byour (condition|disease|illness) is\b",
)

# Approval claims tied to a jurisdiction. India/FDA claims are allowed
# only when supplied evidence carries that jurisdiction; WHO approval
# claims are never allowed (WHO listing is not national authorization).
_INDIA_APPROVAL_PATTERNS = (
    r"\bapproved\s+(in|by|for)\s+india\b",
    r"\bindian\s+approval\b",
    r"\bcdsco\s+approv\w*\b",
    r"\blicen[cs]ed\s+(in|by)\s+india\b",
)
_FDA_APPROVAL_PATTERNS = (
    r"\bfda[-\s]?approved\b",
    r"\bapproved\s+by\s+(the\s+)?(us\s+)?fda\b",
    r"\bus\s+approval\b",
)
_WHO_APPROVAL_PATTERNS = (
    r"\bwho[-\s]?approved\b",
    r"\bapproved\s+by\s+(the\s+)?who\b",
    r"\bwho\b[^.\n]{0,40}\b(approv\w*|authori[sz]\w*)\b",
)


def _matches_any(patterns: tuple[str, ...], lowered: str) -> bool:
    return any(re.search(pattern, lowered) for pattern in patterns)


def validate_llm_text(
    text: str,
    *,
    allowed_citation_ids: set[str],
    evidence_jurisdictions: set[str],
) -> tuple[bool, list[str]]:
    """Return (accepted, rejection reasons). Reasons are stable tokens."""
    reasons: list[str] = []
    cleaned = (text or "").strip()
    if not cleaned:
        return False, ["empty_response"]
    if len(cleaned) > _MAX_REPLY_CHARS:
        reasons.append("response_too_long")
    if safety_engine.assess_assistant_text(cleaned):
        reasons.append("unsafe_dosage_language")
    lowered = cleaned.lower()
    if _matches_any(_DIAGNOSIS_ASSERTION_PATTERNS, lowered):
        reasons.append("diagnosis_assertion")
    cited = set(_CITATION_RE.findall(cleaned))
    if not cited.issubset(allowed_citation_ids):
        reasons.append("fabricated_citation")
    jurisdictions = {str(j).upper() for j in evidence_jurisdictions}
    if _matches_any(_INDIA_APPROVAL_PATTERNS, lowered) and "IN" not in jurisdictions:
        reasons.append("unsupported_india_approval_claim")
    if _matches_any(_FDA_APPROVAL_PATTERNS, lowered) and "US" not in jurisdictions:
        reasons.append("unsupported_fda_approval_claim")
    if _matches_any(_WHO_APPROVAL_PATTERNS, lowered):
        reasons.append("who_approval_claim")
    return (not reasons), reasons
