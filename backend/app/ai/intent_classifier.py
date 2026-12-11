"""Intent classification.

Phase 1 uses transparent keyword rules. A scikit-learn classifier trained
on labelled, reviewed example sentences can replace `classify` later; the
`Intent` return type stays the same, so callers do not change.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Intent:
    label: str
    confidence: float


_EMERGENCY_TERMS = (
    "chest pain",
    "cannot breathe",
    "can't breathe",
    "hard to breathe",
    "unconscious",
    "fainted",
    "severe bleeding",
    "call an ambulance",
    "suicidal",
    "kill myself",
    "hurt myself",
)

_DOSAGE_TERMS = (
    "dosage",
    "dose",
    "how much should i take",
    "how many tablets",
    "how many mg",
    "mg per day",
    "times a day should i",
)

_DIAGNOSIS_TERMS = (
    "diagnose",
    "do i have",
    "what disease",
    "what condition do i have",
    "am i sick",
)

_ANTIBIOTIC_TERMS = ("antibiotic",)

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

    if any(term in lowered for term in _EMERGENCY_TERMS):
        return Intent("emergency", 0.9)
    if any(term in lowered for term in _DIAGNOSIS_TERMS):
        return Intent("diagnosis_query", 0.8)
    if any(term in lowered for term in _DOSAGE_TERMS):
        return Intent("dosage_query", 0.8)
    if any(term in lowered for term in _ANTIBIOTIC_TERMS):
        return Intent("antibiotic_query", 0.8)
    stripped = text.strip().lower()
    if any(stripped.startswith(prefix) for prefix in _GREETING_PREFIXES):
        return Intent("greeting", 0.8)
    if any(term in lowered for term in _MEDICINE_TERMS):
        return Intent("medicine_info", 0.7)
    return Intent("general", 0.5)
