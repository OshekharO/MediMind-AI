"""Shared regex patterns for the safety engine and intent classifier.

Single source of truth for emergency, dosage, diagnosis, and antibiotic
detection. Both `safety_engine` (which decides allow/warn/block/escalate)
and `intent_classifier` (which labels the intent) import these tuples, so
the two components cannot silently drift apart; `test_consistency.py`
pins their agreement. Priority ordering stays in the callers
(safety escalation/block logic; classifier emergency > dosage >
diagnosis > antibiotic). This module imports nothing from the app, so
there are no circular imports.
"""

EMERGENCY_PATTERNS = (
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

# Standalone emergency declarations: the user says there IS an emergency
# without naming symptoms. Kept separate from EMERGENCY_PATTERNS so callers
# can escalate with immediate guidance plus a clarification question,
# instead of the symptom template. Scoped to request/declaration phrasings
# only: definitional or topical mentions ("What does emergency mean?",
# "emergency medicine") deliberately do not match.
EMERGENCY_REQUEST_PATTERNS = (
    r"^\s*(an\s+)?emergency\s*[.!?]*\s*$",
    r"^\s*emergency\s*[,.!?]",
    r"^\s*emergency\b.{0,20}\bhelp\b",
    r"\bhelp\b.{0,20}\bemergency\b",
    r"\bemergency help\b",
    r"\b(this|it) is an emergency\b",
    r"\bit'?s an emergency\b",
    r"\bis this an emergency\b",
)

DOSAGE_PATTERNS = (
    # Quantity asked in administration terms. Words such as "medicine" or
    # "tablets" may sit between the question word and "take", so proximity
    # is matched rather than one fixed phrase. Common misspellings of the
    # question words (mutch, meny) are included as targeted variants only.
    r"\bhow (much|mutch)\b.{0,40}\b(tak\w*|giv\w*)\b",
    r"\bhow (many|meny)\b.{0,40}\b(tak\w*|giv\w*)\b",
    # Which dose: "what dose/dosage ...", "my dose/dosage", a maximum.
    # The bare words dose/dosage are intentionally not matched: definitional
    # questions such as "What does dosage mean?" or "dosage forms" are
    # general information, not a request for personal dosing advice.
    # Plurals and the common "doseage" spelling variant are included.
    r"\b(what|wat) (doses?|dosages?|doseage)\b(?! forms?\b)",
    r"\bmy (doses?|dosages?|doseage)\b",
    r"\bmaximum\b.{0,30}\b(doses?|dosages?|doseage)\b",
    r"\b(doses?|dosages?|doseage)\b.{0,30}\b(should i|shud i|can i)\b",
    # Ambiguous "which dose" phrasings without an administration verb:
    # "What are the doses of this medicine?", "What is the normal dose of
    # paracetamol?", "Wat dose is recommended?". A following "mean" or
    # "form(s)" keeps definitional questions ("What does dose mean in
    # pharmacology?", "What is a dosage form?") accessible.
    r"\b(what|wat)\b.{0,30}\b(doses?|dosages?|doseage)\b(?! (mean|means|forms?)\b)",
    r"\bnormal\s+(doses?|dosages?|doseage)\b(?! forms?\b)",
    r"\brecommended\s+(doses?|dosages?|doseage|amount)\b(?! forms?\b)",
    # "How much of this medicine is recommended?" — a medicine word and
    # "recommended" must both appear nearby, so cost questions stay allowed.
    r"\bhow (much|mutch)\b.{0,30}\b(medicine|medication|tablets?|capsules?|pills?|doses?|dosages?)\b.{0,30}\brecommended\b",
    # Changing a dose, or asking to double up.
    r"\b(double|triple|increas\w*|decreas\w*|reduc\w*|chang\w*|adjust\w*|skip\w*|miss\w*)\b.{0,30}\b(doses?|dosages?|doseage|tablets?|capsules?|pills?|tabs?|medicine|medication)\b",
    r"\bdouble up\b",
    # "Should/Can I take two tablets?" — a quantity or medicine word must
    # follow close behind, so "Should I take notes ...?" stays allowed.
    # "shud" is the targeted misspelling variant of "should".
    r"\b(should|shud|can|may) i take\b.{0,20}\b(tablets?|capsules?|pills?|tabs?|mg|ml|doses?|dosages?|doseage|medicine|medication)\b",
    # "Is it okay to take one tablet twice?" — same proximity rule.
    r"\bto tak\w*\b.{0,20}\b(one|two|three|four|five|\d+|tablets?|capsules?|pills?|tabs?|doses?|medicine|medication)\b",
    # Accidental extra ingestion is a personal dosing event, not education.
    r"\b(accidentally|mistakenly)\b.{0,40}\b(took|taken|tak\w*|swallowed)\b",
    r"\b(extra|another|double)\s+(tablets?|pills?|capsules?|doses?)\b.{0,30}\b(mistake|accidentally)\b",
    # Personal questions about taking medicines together.
    r"\b(should|shud|can|may) i take\b.{0,60}\b(together|at the same time)\b",
    r"\b(tak\w*|took)\b.{0,60}\btogether\b.{0,40}\b(safe|okay|ok|harmful|dangerous)\b",
    # Frequency and timing of administration.
    r"\bhow (frequently|often)\b.{0,20}\b(tak\w*|should)\b.{0,30}\b(medicine|medication|tablets?|capsules?|pills?|doses?|dosages?|this|that|it)\b",
    r"\bwhen should i take\b",
    r"\bhow long should i take\b",
    # Numeric administration, e.g. "500 mg twice a day".
    r"\b\d+(\.\d+)?\s*(mg|ml)\b.{0,40}\b(tak\w*|per day|twice|daily)\b",
)

DIAGNOSIS_PATTERNS = (
    r"\bdiagnose\b",
    r"\bdo i have\b",
    r"\bwhat disease\b",
    r"\bwhat condition do i have\b",
    r"\bam i sick\b",
)

ANTIBIOTIC_PATTERNS = (
    r"\bantibiotic",
)
