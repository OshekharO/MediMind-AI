"""Intent classification.

Phase 1 uses transparent keyword rules. A scikit-learn classifier trained
on labelled, reviewed example sentences can replace `classify` later; the
`Intent` return type stays the same, so callers do not change.
"""

import re
from dataclasses import dataclass

from app.ai.patterns import (
    ANTIBIOTIC_PATTERNS,
    DIAGNOSIS_PATTERNS,
    DOSAGE_PATTERNS,
    EMERGENCY_PATTERNS,
    EMERGENCY_REQUEST_PATTERNS,
)


@dataclass(frozen=True)
class Intent:
    label: str
    confidence: float


# Emergency, dosage, diagnosis, and antibiotic patterns are defined once
# in app/ai/patterns.py and shared with safety_engine.py, so the intent
# label and the safety decision cannot silently drift apart.

_MEDICINE_TERMS = (
    "medicine",
    "medication",
    "tablet",
    "capsule",
    "drug",
    "prescription",
    "generic",
    "brand name",
    "used for",
    "side effect",
    "interaction",
)

_GREETING_PREFIXES = ("hello", "hi", "hey", "namaste", "good morning", "good evening")


def classify(text: str) -> Intent:
    lowered = f" {text.strip().lower()} "

    # Priority: emergency symptoms/overdose > standalone emergency
    # declaration > dosage > diagnosis > antibiotic > greeting >
    # medicine info > general. An overdose mention escalates even when the
    # same message also asks about dosage.
    if any(re.search(pattern, lowered) for pattern in EMERGENCY_PATTERNS):
        return Intent("emergency", 0.9)
    if any(re.search(pattern, lowered) for pattern in EMERGENCY_REQUEST_PATTERNS):
        return Intent("emergency", 0.8)
    if any(re.search(pattern, lowered) for pattern in DOSAGE_PATTERNS):
        return Intent("dosage_query", 0.8)
    if any(re.search(pattern, lowered) for pattern in DIAGNOSIS_PATTERNS):
        return Intent("diagnosis_query", 0.8)
    if any(re.search(pattern, lowered) for pattern in ANTIBIOTIC_PATTERNS):
        return Intent("antibiotic_query", 0.8)
    stripped = text.strip().lower()
    if any(stripped.startswith(prefix) for prefix in _GREETING_PREFIXES):
        return Intent("greeting", 0.8)
    if any(term in lowered for term in _MEDICINE_TERMS):
        return Intent("medicine_info", 0.7)
    return Intent("general", 0.5)
