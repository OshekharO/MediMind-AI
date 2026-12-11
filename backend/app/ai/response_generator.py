"""Response generation.

Phase 1 returns safe, template-based placeholder responses. It never
diagnoses, prescribes, or states a dosage. A future generator (trained
models plus retrieval over verified sources) must keep the safety engine
in front of it and keep this module free of invented medical facts.
"""

from app.ai.safety_engine import EMERGENCY_NOTICE, SafetyAssessment


def generate_response(
    intent_label: str,
    safety: SafetyAssessment,
    entities: dict | None = None,
    retrieved: list[dict] | None = None,
) -> str:
    entities = entities or {}
    retrieved = retrieved or []

    if safety.action == "escalate":
        return (
            "This sounds urgent. " + EMERGENCY_NOTICE + " "
            "MediMind AI cannot assess emergency symptoms. Please get "
            "in-person help immediately."
        )

    if "dosage_request" in safety.flags:
        return (
            "I cannot provide a dosage. How much of a medicine to take "
            "depends on the individual prescription, so only your prescribing "
            "clinician or pharmacist can advise on that. Please check your "
            "prescription label or ask them directly, and do not change a "
            "dose based on a chat message."
        )

    if "diagnosis_request" in safety.flags:
        return (
            "I cannot diagnose you. MediMind AI is an educational information "
            "assistant, not a doctor. For advice about your own symptoms, "
            "please see a qualified clinician who can examine you and review "
            "your history. If you feel seriously unwell, call 112 (India) or "
            "go to the nearest hospital."
        )

    if "antibiotic_mentioned" in safety.flags:
        return (
            "I cannot advise on taking an antibiotic. "
            "Antibiotics should only be started, stopped, or changed after "
            "assessment by a qualified clinician. In Phase 1, MediMind AI has "
            "no verified medicine records to draw on, so it cannot confirm "
            "details about any specific medicine either. Please consult a "
            "clinician or pharmacist for personal advice."
        )

    if intent_label == "greeting":
        return (
            "Hello. I am MediMind AI, an educational health information "
            "assistant. I cannot diagnose or prescribe. In this Phase 1 demo "
            "I can explain what MediMind will do once its verified medicine "
            "database is populated. What would you like to know?"
        )

    if intent_label == "medicine_info":
        terms = entities.get("quoted_terms") or entities.get("capitalised_phrases") or []
        subject = f" about '{terms[0]}'" if terms else ""
        if retrieved:
            names = ", ".join(
                str(row.get("generic_name", "")).strip()
                for row in retrieved
                if str(row.get("generic_name", "")).strip()
            )
            return (
                f"I found published record(s) matching your question{subject}: "
                f"{names}. Phase 1 shows names only and gives no dosage or "
                "treatment advice. Please confirm details with the medicine "
                "label, a pharmacist, or your clinician."
            )
        return (
            f"I cannot confirm details{subject} yet. The Phase 1 medicine "
            "database contains no verified, published records, so there is "
            "nothing reliable for me to look up. Please check the official "
            "medicine label or ask a pharmacist or clinician. I will not "
            "guess at medicine facts."
        )

    return (
        "This is a Phase 1 placeholder response. MediMind AI is being built "
        "to answer general questions about medicines in India using verified "
        "sources, with safety checks on every reply. It is not a doctor, "
        "cannot diagnose or prescribe, and gives no dosage advice. Could you "
        "tell me what general medicine information you are looking for?"
    )
