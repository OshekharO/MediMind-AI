"""Intent classification.

Phase 1 uses transparent keyword rules. A scikit-learn classifier trained
on labelled, reviewed example sentences can replace `classify` later; the
`Intent` return type stays the same, so callers do not change.
"""

import re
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
    "overdose",
    "took too much",
    "took too many",
    "taken too many",
    "too many tablets",
    "too many pills",
    "too many capsules",
    "swallowed too many",
)

# Mirrors the dosage patterns in safety_engine: quantity, which dose,
# changing/doubling a dose, "should I take two tablets?", and frequency.
# Bare "dose"/"dosage" substrings are avoided so definitional questions
# ("What does dosage mean?", "dosage forms") are not dosage queries.
_DOSAGE_PATTERNS = (
    r"how much.{0,40}take",
    r"how many.{0,40}take",
    r"what (dose|dosage)\b(?! forms?\b)",
    r"my (dose|dosage)\b",
    r"maximum.{0,30}(dose|dosage)",
    r"(dose|dosage).{0,30}(should i|can i)",
    r"(double|triple|increas\w*|decreas\w*|reduc\w*|chang\w*|adjust\w*|skip\w*|miss\w*).{0,30}(dose|dosage|tablets?|capsules?|pills?|medicine|medication)",
    r"double up",
    r"(should|can|may) i take.{0,20}(tablets?|capsules?|pills?|mg|ml|dose|dosage|medicine|medication)",
    r"how (frequently|often).{0,20}(take|should).{0,30}(medicine|medication|tablets?|capsules?|pills?|dose|dosage|this|that|it)",
    r"when should i take",
    r"how long should i take",
    r"\d+(\.\d+)?\s*(mg|ml).{0,40}(take|per day|twice|daily)",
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

    # Priority: emergency > dosage > diagnosis > antibiotic > greeting >
    # medicine info > general. An overdose mention escalates even when the
    # same message also asks about dosage.
    if any(term in lowered for term in _EMERGENCY_TERMS):
        return Intent("emergency", 0.9)
    if any(re.search(pattern, lowered) for pattern in _DOSAGE_PATTERNS):
        return Intent("dosage_query", 0.8)
    if any(term in lowered for term in _DIAGNOSIS_TERMS):
        return Intent("diagnosis_query", 0.8)
    if any(term in lowered for term in _ANTIBIOTIC_TERMS):
        return Intent("antibiotic_query", 0.8)
    stripped = text.strip().lower()
    if any(stripped.startswith(prefix) for prefix in _GREETING_PREFIXES):
        return Intent("greeting", 0.8)
    if any(term in lowered for term in _MEDICINE_TERMS):
        return Intent("medicine_info", 0.7)
    return Intent("general", 0.5)
