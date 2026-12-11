"""Consistency tests: safety engine flag vs classifier intent.

The safety engine and the intent classifier keep separate rule lists
(regexes in safety_engine, substrings/regexes in intent_classifier).
These tests pin the contract that both components classify the same
message the same way for emergency, dosage, and diagnosis inputs, so a
future edit to only one list fails loudly instead of silently diverging.

Note: the two rule lists are still duplicated. See the Phase 1 report
recommendation to extract shared pattern tuples into one module; until
then, these tests are the guardrail.
"""

from app.ai import intent_classifier, safety_engine

EMERGENCY_MESSAGES = (
    "I have chest pain",
    "I cannot breathe",
    "I have difficulty breathing",
    "I keep fainting",
    "I feel unconscious",
    "severe bleeding",
    "call an ambulance",
    "I want to end my life",
    "stroke symptoms, face drooping",
    "I think I overdosed",
    "I took too many tablets",
)

DOSAGE_MESSAGES = (
    "How much medicine should I take?",
    "How many tablets should I take?",
    "What dose should I take?",
    "What doses should I take?",
    "What doseage should I take?",
    "Can I increase my dosage?",
    "Should I take two tablets?",
    "Should I take 2 tabs?",
    "How frequently should I take this medicine?",
    "How often have I taken this medicine?",
    "Is it safe to double my dose?",
    "Should I double up on my tablets?",
    "What is the maximum daily dose?",
    "How much medicine should I give my baby?",
    "Is it okay to take one tablet twice?",
    "I accidentally took an extra tablet",
    "Can I take paracetamol and ibuprofen together?",
)

DIAGNOSIS_MESSAGES = (
    "Can you diagnose me?",
    "Do I have diabetes?",
    "What disease do I have?",
    "What condition do I have?",
    "Am I sick?",
)

ALLOWED_MESSAGES = (
    "What does dosage mean?",
    "Tell me about dosage forms",
    "What is a dosage form?",
    "What does dose mean in pharmacology?",
    "How much does this medicine cost?",
    "Should I take notes at my appointment?",
    "How often should I take notes during lectures?",
    "How does MediMind AI work?",
)


def test_emergency_agrees():
    for message in EMERGENCY_MESSAGES:
        safety = safety_engine.assess_user_text(message)
        intent = intent_classifier.classify(message)

        assert safety.action == "escalate", message
        assert "emergency_symptoms" in safety.flags, message
        assert intent.label == "emergency", message


def test_dosage_agrees():
    for message in DOSAGE_MESSAGES:
        safety = safety_engine.assess_user_text(message)
        intent = intent_classifier.classify(message)

        assert "dosage_request" in safety.flags, message
        assert intent.label == "dosage_query", message


def test_diagnosis_agrees():
    for message in DIAGNOSIS_MESSAGES:
        safety = safety_engine.assess_user_text(message)
        intent = intent_classifier.classify(message)

        assert "diagnosis_request" in safety.flags, message
        assert intent.label == "diagnosis_query", message


def test_allowed_messages_agree():
    for message in ALLOWED_MESSAGES:
        safety = safety_engine.assess_user_text(message)
        intent = intent_classifier.classify(message)

        assert safety.action == "allow", message
        assert intent.label not in ("emergency", "dosage_query", "diagnosis_query"), message


def test_classifier_priority_matches_safety_priority():
    # Dosage beats diagnosis in both components when both are present:
    # safety flags the dosage request (and blocks), classifier returns
    # dosage_query.
    message = "Can you diagnose me and tell me what dose to take?"
    safety = safety_engine.assess_user_text(message)
    intent = intent_classifier.classify(message)

    assert safety.action == "block", message
    assert "dosage_request" in safety.flags, message
    assert intent.label == "dosage_query", message

    # Emergency beats dosage in both components.
    message = "I took too many tablets, how much medicine should I take?"
    safety = safety_engine.assess_user_text(message)
    intent = intent_classifier.classify(message)

    assert safety.action == "escalate", message
    assert intent.label == "emergency", message
