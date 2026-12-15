"""Response generation.

Returns deterministic, template-based replies. It never diagnoses,
prescribes, or states a dosage. Medicine answers are built only from
retrieved rows that the repository already filtered to published +
verified records, and every rendered claim carries its source
attribution. The safety engine runs in front of this module and over
its output, and this module contains no invented medical facts.
"""

from app.ai.safety_engine import EMERGENCY_NOTICE, SafetyAssessment
from app.models import CLAIM_TYPES

_CLAIM_SECTIONS = (
    ("indication", "Verified uses (from cited sources)"),
    ("contraindication", "Contraindications (from cited sources)"),
    ("warning", "Warnings and precautions (from cited sources)"),
    ("interaction", "Known interactions (from cited sources)"),
    ("side_effect", "Side effects recorded in verified sources"),
    ("storage", "Storage (from cited sources)"),
)


def _attributed_claim_lines(retrieved: list[dict]) -> list[str]:
    """Render verified claims grouped by type, each with its source.

    Only claims whose type is in CLAIM_TYPES and that carry a source with
    a title and URL are rendered; anything else (unattributed rows, unknown
    or dosage-like types) is dropped. Conflicting claims from different
    sources are all kept, each with its own attribution.
    """
    grouped: dict[str, list[str]] = {}
    for row in retrieved:
        for claim in row.get("claims") or []:
            claim_type = claim.get("claim_type")
            if claim_type not in CLAIM_TYPES:
                continue
            # Defense in depth: the repository already filters to
            # verified claims, but an explicitly unverified claim must
            # never render even if a caller passes unfiltered rows.
            if claim.get("is_verified") is False:
                continue
            status = claim.get("verification_status")
            if status is not None and str(status) != "verified":
                continue
            text = str(claim.get("claim_text", "")).strip()
            source = claim.get("source") or {}
            title = str(source.get("title", "")).strip()
            url = str(source.get("url", "")).strip()
            if not text or not title or not url:
                continue
            grouped.setdefault(claim_type, []).append(f"- {text} (Source: {title} — {url})")
    lines: list[str] = []
    for claim_type, heading in _CLAIM_SECTIONS:
        items = grouped.get(claim_type)
        if items:
            lines.append(f"{heading}:")
            lines.extend(items)
    return lines


def generate_response(
    intent_label: str,
    safety: SafetyAssessment,
    entities: dict | None = None,
    retrieved: list[dict] | None = None,
) -> str:
    entities = entities or {}
    retrieved = retrieved or []

    if safety.action == "escalate":
        if "emergency_request" in safety.flags:
            # Standalone declaration with no symptoms named: lead with
            # immediate emergency guidance, then ask what is happening.
            return (
                "This may be an emergency. " + EMERGENCY_NOTICE + " "
                "Please tell me what is happening right now so I can point "
                "you to the right help, but do not wait for a chat reply "
                "if someone may be in immediate danger."
            )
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
            "assessment by a qualified clinician. MediMind AI shows only "
            "published, verified medicine records and cannot confirm "
            "details about any specific medicine beyond those records. "
            "Please consult a clinician or pharmacist for personal advice."
        )

    if intent_label == "greeting":
        return (
            "Hello. I am MediMind AI, an educational health information "
            "assistant for India. I am designed to help answer general "
            "health and wellness questions to help you better understand "
            "health topics, and to look up published, verified medicine "
            "records. Please note that I cannot diagnose medical "
            "conditions, prescribe treatments, or provide personalized "
            "advice for specific health situations. For any personal "
            "medical concerns, please consult a qualified doctor or "
            "healthcare professional. What would you like to know?"
        )

    if intent_label == "medicine_info":
        terms = entities.get("quoted_terms") or entities.get("capitalised_phrases") or []
        subject = f" about '{terms[0]}'" if terms else ""
        names = ", ".join(
            str(row.get("generic_name", "")).strip()
            for row in retrieved
            if str(row.get("generic_name", "")).strip()
        )
        if names:
            lines = [
                f"I found published, verified record(s) matching your question{subject}: "
                f"{names}. MediMind shows only information backed by the cited "
                "verified sources and gives no dosage or treatment advice."
            ]
            # Identity provenance is reported separately from clinical
            # sources: an RxNorm mapping explains *why* this record was
            # matched; it is never evidence for any claim below.
            identity_rows = [
                row
                for row in retrieved
                if (row.get("_identity_match") or {}).get("match_kind") == "identity"
            ]
            if identity_rows:
                lines.append(
                    "Matched through accepted RxNorm identity (terminology only — "
                    "RxNorm is not a clinical source; any details below come only "
                    "from the cited verified sources):"
                )
                for row in identity_rows:
                    info = row.get("_identity_match") or {}
                    lines.append(
                        f"- {str(row.get('generic_name', '')).strip()} — RxCUI "
                        f"{info.get('proposed_rxcui')} \"{info.get('proposed_name')}\" "
                        f"({info.get('mapping_kind')} mapping, accepted by "
                        f"{info.get('reviewer')}, RxNorm release {info.get('release_version')})"
                    )
            claim_lines = _attributed_claim_lines(retrieved)
            if claim_lines:
                lines.extend(claim_lines)
                lines.append(
                    "Information not listed above was not found in verified "
                    "sources; absence from verified sources does not mean a "
                    "medicine is safe. Please confirm details with the medicine "
                    "label, a pharmacist, or your clinician."
                )
            else:
                lines.append(
                    "Please confirm details with the medicine label, a "
                    "pharmacist, or your clinician."
                )
            return "\n".join(lines)
        return (
            f"I cannot confirm details{subject} from verified records yet. "
            "MediMind has no verified, published records matching that "
            "search, so there is nothing reliable for me to look up. "
            "Please check the official medicine label or ask a "
            "pharmacist or clinician. I will not guess at medicine facts."
        )

    return (
        "I can provide general educational information about health "
        "topics, and I can look up published, verified medicine records "
        "for medicine-specific questions. MediMind AI is not a doctor, "
        "cannot diagnose or prescribe, and gives no dosage advice. "
        "Could you tell me what general medicine information you are "
        "looking for?"
    )
