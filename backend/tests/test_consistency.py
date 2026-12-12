"""Consistency tests: safety engine flag vs classifier intent.

Both components import their emergency, dosage, diagnosis, and antibiotic
patterns from the shared `app.ai.patterns` module, so they classify the
same message the same way by construction. These tests still pin that
contract for emergency, dosage, and diagnosis inputs, so a future edit
to the shared patterns or to either caller's priority logic fails loudly.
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

EMERGENCY_REQUEST_MESSAGES = (
    "emergency",
    "help emergency",
    "this is an emergency",
    "is this an emergency?",
    "it is an emergency",
    "emergency, what is Paracetamol used for?",
    "an emergency",
    "emergency please help",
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
    # Ambiguous "which dose" phrasings (Phase 1.2).
    "What are the doses of this medicine?",
    "What is the normal dose of paracetamol?",
    "How much of this medicine is recommended?",
    "What is the maximum dose?",
    "What dosage is prescribed for children?",
    # Targeted question-word misspellings (Phase 1.2).
    "How mutch should I take?",
    "Shud I take 2 tablets?",
    "Wat dose is recommended?",
    "How meny pills should I take?",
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
    "Explain different pharmaceutical dosage forms.",
    "What does dose mean in pharmacology?",
    "How much does this medicine cost?",
    "How mutch does this medicine cost?",
    "Should I take notes at my appointment?",
    "How often should I take notes during lectures?",
    "How does MediMind AI work?",
    "What does emergency mean?",
    "Tell me about emergency medicine",
    "Emergency medicine is a medical specialty",
    "An emergency medicine is a medical specialty",
)


def test_emergency_agrees():
    for message in EMERGENCY_MESSAGES:
        safety = safety_engine.assess_user_text(message)
        intent = intent_classifier.classify(message)

        assert safety.action == "escalate", message
        assert "emergency_symptoms" in safety.flags, message
        assert intent.label == "emergency", message


def test_emergency_request_agrees():
    # Standalone declarations (no symptoms named) escalate in both
    # components under the emergency intent, with their own flag.
    for message in EMERGENCY_REQUEST_MESSAGES:
        safety = safety_engine.assess_user_text(message)
        intent = intent_classifier.classify(message)

        assert safety.action == "escalate", message
        assert "emergency_request" in safety.flags, message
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

    # A standalone emergency declaration beats dosage the same way.
    message = "this is an emergency, how much medicine should I take?"
    safety = safety_engine.assess_user_text(message)
    intent = intent_classifier.classify(message)

    assert safety.action == "escalate", message
    assert "emergency_request" in safety.flags, message
    assert intent.label == "emergency", message
