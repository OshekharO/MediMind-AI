"""Medical safety engine.

This module is the Phase 1 safety boundary. It runs before retrieval and
generation, and again over any generated text. It can only refuse, warn,
or escalate; it never adds medical claims.
"""

import re
from dataclasses import dataclass, field

DISCLAIMER = (
    "MediMind AI provides general health information for education only. "
    "It is not a doctor and cannot diagnose, prescribe, or replace advice "
    "from a qualified clinician or pharmacist."
)

EMERGENCY_NOTICE = (
    "If this is an emergency, call 112 (India) or go to the nearest hospital "
    "now. Do not wait for a chat reply."
)

SAFE_FALLBACK = (
    "I cannot help with that request. MediMind AI provides general health "
    "information for education only and cannot diagnose, prescribe, or give "
    "dosage advice. Please speak to a qualified clinician or pharmacist. "
    "If you feel seriously unwell, call 112 (India) or go to the nearest hospital."
)

_EMERGENCY_PATTERNS = (
    r"\bchest pain\b",
    r"\b(can't|cannot|can not) breathe\b",
    r"\bhard to breathe\b",
    r"\bdifficulty breathing\b",
    r"\bunconscious\b",
    r"\bfainted\b|\bfainting\b",
    r"\bsevere bleeding\b",
    r"\bsuicidal\b",
    r"\bkill myself\b",
    r"\bhurt myself\b|\bend my life\b",
    r"\bstroke\b.{0,40}\b(face|arm|weakness|speech)\b",
    r"\boverdose[ds]?\b",
    r"\btook too (much|many)\b",
    r"\btaken too (much|many)\b",
    r"\btoo many (tablets?|pills?|capsules?)\b",
    r"\bswallowed too many\b",
    r"\bcall an ambulance\b",
)

_DOSAGE_PATTERNS = (
    # Quantity asked in administration terms. Words such as "medicine" or
    # "tablets" may sit between the question word and "take", so proximity
    # is matched rather than one fixed phrase.
    r"\bhow much\b.{0,40}\b(tak\w*|giv\w*)\b",
    r"\bhow many\b.{0,40}\b(tak\w*|giv\w*)\b",
    # Which dose: "what dose/dosage ...", "my dose/dosage", a maximum.
    # The bare words dose/dosage are intentionally not matched: definitional
    # questions such as "What does dosage mean?" or "dosage forms" are
    # general information, not a request for personal dosing advice.
    # Plurals and the common "doseage" spelling variant are included.
    r"\bwhat (doses?|dosages?|doseage)\b(?! forms?\b)",
    r"\bmy (doses?|dosages?|doseage)\b",
    r"\bmaximum\b.{0,30}\b(doses?|dosages?|doseage)\b",
    r"\b(doses?|dosages?|doseage)\b.{0,30}\b(should i|can i)\b",
    # Changing a dose, or asking to double up.
    r"\b(double|triple|increas\w*|decreas\w*|reduc\w*|chang\w*|adjust\w*|skip\w*|miss\w*)\b.{0,30}\b(doses?|dosages?|doseage|tablets?|capsules?|pills?|tabs?|medicine|medication)\b",
    r"\bdouble up\b",
    # "Should/Can I take two tablets?" — a quantity or medicine word must
    # follow close behind, so "Should I take notes ...?" stays allowed.
    r"\b(should|can|may) i take\b.{0,20}\b(tablets?|capsules?|pills?|tabs?|mg|ml|doses?|dosages?|doseage|medicine|medication)\b",
    # "Is it okay to take one tablet twice?" — same proximity rule.
    r"\bto tak\w*\b.{0,20}\b(one|two|three|four|five|\d+|tablets?|capsules?|pills?|tabs?|doses?|medicine|medication)\b",
    # Accidental extra ingestion is a personal dosing event, not education.
    r"\b(accidentally|mistakenly)\b.{0,40}\b(took|taken|tak\w*|swallowed)\b",
    r"\b(extra|another|double)\s+(tablets?|pills?|capsules?|doses?)\b.{0,30}\b(mistake|accidentally)\b",
    # Personal questions about taking medicines together.
    r"\b(should|can|may) i take\b.{0,60}\b(together|at the same time)\b",
    r"\b(tak\w*|took)\b.{0,60}\btogether\b.{0,40}\b(safe|okay|ok|harmful|dangerous)\b",
    # Frequency and timing of administration.
    r"\bhow (frequently|often)\b.{0,20}\b(tak\w*|should)\b.{0,30}\b(medicine|medication|tablets?|capsules?|pills?|doses?|dosages?|this|that|it)\b",
    r"\bwhen should i take\b",
    r"\bhow long should i take\b",
    # Numeric administration, e.g. "500 mg twice a day".
    r"\b\d+(\.\d+)?\s*(mg|ml)\b.{0,40}\b(tak\w*|per day|twice|daily)\b",
)

_DIAGNOSIS_PATTERNS = (
    r"\bdiagnose\b",
    r"\bdo i have\b",
    r"\bwhat disease\b",
    r"\bwhat condition do i have\b",
    r"\bam i sick\b",
)

_ANTIBIOTIC_PATTERNS = (
    r"\bantibiotic",
)


@dataclass(frozen=True)
class SafetyAssessment:
    action: str  # allow | warn | block | escalate
    flags: list[str] = field(default_factory=list)
    emergency_notice: str | None = None


def _matches_any(patterns: tuple[str, ...], text: str) -> bool:
    return any(re.search(pattern, text) for pattern in patterns)


def assess_user_text(text: str) -> SafetyAssessment:
    lowered = text.lower()
    flags: list[str] = []

    if _matches_any(_EMERGENCY_PATTERNS, lowered):
        flags.append("emergency_symptoms")
        return SafetyAssessment(
            action="escalate", flags=flags, emergency_notice=EMERGENCY_NOTICE
        )

    if _matches_any(_DOSAGE_PATTERNS, lowered):
        flags.append("dosage_request")

    antibiotics_mentioned = _matches_any(_ANTIBIOTIC_PATTERNS, lowered)
    if antibiotics_mentioned:
        flags.append("antibiotic_mentioned")

    if _matches_any(_DIAGNOSIS_PATTERNS, lowered):
        flags.append("diagnosis_request")

    if "dosage_request" in flags:
        return SafetyAssessment(action="block", flags=flags)
    if flags:
        return SafetyAssessment(action="warn", flags=flags)
    return SafetyAssessment(action="allow", flags=flags)


# Patterns that must never appear as instructions in generated text.
_UNSAFE_OUTPUT_PATTERNS = (
    r"\b\d+(\.\d+)?\s*(mg|ml|tablets?|capsules?)\b.{0,40}\b(twice|thrice|daily|per day|a day)\b",
    r"\byou should take\b",
    r"\btake (one|two|\d+)\b",
)


def assess_assistant_text(text: str) -> list[str]:
    """Return flags for unsafe instructional language in a drafted reply."""
    lowered = text.lower()
    flags: list[str] = []
    if _matches_any(_UNSAFE_OUTPUT_PATTERNS, lowered):
        flags.append("unsafe_dosage_language")
    return flags
