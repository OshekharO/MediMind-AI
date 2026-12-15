"""Chat orchestration service.

Pipeline: classify intent, extract entities, run the safety engine on the
user text, retrieve only when safe, generate a reply, run the safety
engine again over the reply, then persist best-effort.

Phase 4.53: when Gemini is configured and enabled, it may draft the
reply ONLY on the safety-allow path — medicine answers grounded in
verified retrieval evidence with backend citations, or general
educational answers clearly marked as such (including medicine
questions with no verified records matched, which stay marked
evidence-unavailable and may not state specific-medicine facts).
Emergency, dosage, diagnosis and antibiotic handling never reach
the LLM, and any provider or validation failure falls back to the
deterministic template reply. With LLM_ENABLED=false (default)
behavior is exactly the deterministic pipeline.
"""

import logging
import re
import uuid

from app import db
from app.ai import entity_extractor, intent_classifier, safety_engine
from app.ai.evidence_grounding import (
    SYSTEM_INSTRUCTION_GENERAL,
    SYSTEM_INSTRUCTION_MEDICINE,
    build_medicine_evidence,
)
from app.ai.gemini_provider import GeminiError, provider_from_settings
from app.ai.medicine_retriever import MedicineRetriever
from app.ai.response_generator import _attributed_claim_lines, generate_response
from app.ai.response_validator import validate_llm_text
from app.config import get_settings
from app.schemas import ChatRequest, ChatResponse

logger = logging.getLogger(__name__)

_CITATION_RE = re.compile(r"\[(E\d+)\]")
_NOT_LISTED_FOOTER = (
    "Information not listed above was not found in verified "
    "sources; absence from verified sources does not mean a "
    "medicine is safe. Please confirm details with the medicine "
    "label, a pharmacist, or your clinician."
)


class ChatService:
    def __init__(self, retriever: MedicineRetriever | None = None,
                 llm_provider=None):
        self._retriever = retriever
        # Default: build from backend settings (disabled unless
        # LLM_ENABLED + provider + key + model are all configured).
        self._llm_provider = (
            llm_provider if llm_provider is not None
            else provider_from_settings(get_settings()))

    @property
    def retriever(self) -> MedicineRetriever:
        if self._retriever is None:
            self._retriever = MedicineRetriever(db.get_supabase_client())
        return self._retriever

    def _llm_ready(self) -> bool:
        try:
            return bool(self._llm_provider.ready)
        except Exception:
            return False

    def _draft_with_llm(self, *, intent_label: str, text: str,
                        retrieved: list[dict]) -> dict | None:
        """Return LLM reply parts on validated success, else None.

        None means "use the deterministic reply" (provider error or
        validation rejection); the caller records the matching flag.
        """
        if intent_label == "medicine_info" and retrieved:
            evidence_text, citations, jurisdictions = build_medicine_evidence(
                retrieved)
            system = SYSTEM_INSTRUCTION_MEDICINE
            user_text = (
                "Verified MediMind evidence for this turn:\n"
                f"{evidence_text}\n\n"
                f"User question: {text}"
            )
            allowed = {c["id"] for c in citations}
        else:
            # General educational path: plain general questions, and
            # medicine questions with no verified records matched. The
            # general instruction forbids specific-medicine facts from
            # memory; the caller marks evidence_unavailable for the
            # medicine case so the UI can say so plainly.
            citations, jurisdictions, allowed = [], set(), set()
            system = SYSTEM_INSTRUCTION_GENERAL
            user_text = text
            if intent_label == "medicine_info":
                user_text = (
                    f"{text}\n\n"
                    "(Note: no published, verified MediMind records "
                    "matched this turn. Do not state facts about any "
                    "specific medicine; general educational information "
                    "only, and say verified evidence is needed for "
                    "medicine-specific details.)"
                )

        try:
            result = self._llm_provider.generate(system, user_text)
        except GeminiError as exc:
            logger.warning("llm draft failed kind=%s", type(exc).__name__)
            return {"error_flag": "llm_unavailable",
                    "error_kind": type(exc).__name__}
        except Exception as exc:  # provider bug: never break chat safety
            logger.warning("llm draft failed kind=%s", type(exc).__name__)
            return {"error_flag": "llm_unavailable",
                    "error_kind": type(exc).__name__}

        accepted, reasons = validate_llm_text(
            result.text,
            allowed_citation_ids=allowed,
            evidence_jurisdictions=jurisdictions,
        )
        if not accepted:
            logger.warning("llm draft rejected reasons=%s", ",".join(reasons))
            return {"error_flag": "llm_response_rejected"}

        reply = result.text.strip()
        cited_ids = set(_CITATION_RE.findall(reply))
        used_citations = [c for c in citations if c["id"] in cited_ids]
        if intent_label == "medicine_info":
            claim_lines = _attributed_claim_lines(retrieved)
            if claim_lines:
                reply = reply + "\n" + "\n".join(claim_lines)
                reply = reply + "\n" + _NOT_LISTED_FOOTER
        return {
            "reply": reply,
            "provider": getattr(self._llm_provider, "provider_name", "gemini"),
            "citations": used_citations,
            "is_general_educational": intent_label != "medicine_info" or not retrieved,
        }

    def handle(self, request: ChatRequest) -> ChatResponse:
        text = request.message
        correlation_id = uuid.uuid4().hex
        intent = intent_classifier.classify(text)
        entities = entity_extractor.extract(text)
        safety = safety_engine.assess_user_text(text)

        retrieved: list[dict] = []
        if safety.action == "allow" and intent.label == "medicine_info":
            retrieved = self.retriever.search(entities.search_terms())

        flags = list(safety.flags)
        provider_name: str | None = None
        citations: list[dict] = []
        is_general_educational = False
        is_placeholder = True
        evidence_unavailable = bool(
            safety.action == "allow"
            and intent.label == "medicine_info"
            and not retrieved)

        llm_draft = None
        # The deterministic safety engine stays authoritative: the LLM
        # is consulted only after an "allow" decision — grounded for
        # medicine_info with retrieved evidence, general-educational
        # otherwise (including medicine_info with no verified records,
        # which keeps evidence_unavailable=true in the response).
        if safety.action == "allow" and self._llm_ready() and intent.label in (
                "general", "medicine_info"):
            llm_draft = self._draft_with_llm(
                intent_label=intent.label, text=text, retrieved=retrieved)

        if llm_draft and "reply" in llm_draft:
            reply = llm_draft["reply"]
            provider_name = llm_draft["provider"]
            citations = llm_draft["citations"]
            is_general_educational = llm_draft["is_general_educational"]
            is_placeholder = False
        else:
            if llm_draft and llm_draft.get("error_flag") not in flags:
                flags.append(llm_draft["error_flag"])
            # Sanitized provider failure kind (class name only, never
            # provider payloads or credentials) for operator diagnosis.
            error_kind = llm_draft.get("error_kind") if llm_draft else None
            if error_kind and f"llm_error:{error_kind}" not in flags:
                flags.append(f"llm_error:{error_kind}")
            reply = generate_response(
                intent.label, safety, entities.as_dict(), retrieved)

        output_flags = safety_engine.assess_assistant_text(reply)
        if output_flags:
            reply = safety_engine.SAFE_FALLBACK
            flags.extend(flag for flag in output_flags if flag not in flags)
            # The deterministic safe fallback is not an LLM reply.
            provider_name = None
            citations = []
            is_general_educational = False
            is_placeholder = True

        session_id = request.session_id or uuid.uuid4()
        db.store_chat_turn(
            session_id=session_id,
            anonymous_id=request.anonymous_id,
            user_text=text,
            assistant_text=reply,
            intent=intent.label,
            entities=entities.as_dict(),
            safety_flags=flags,
        )

        return ChatResponse(
            session_id=session_id,
            reply=reply,
            intent=intent.label,
            entities=entities.as_dict(),
            safety_flags=flags,
            disclaimer=safety_engine.DISCLAIMER,
            emergency_notice=(
                safety_engine.EMERGENCY_NOTICE if safety.action == "escalate" else None
            ),
            is_placeholder=is_placeholder,
            provider=provider_name,
            citations=citations,
            is_general_educational=is_general_educational,
            evidence_unavailable=evidence_unavailable,
            correlation_id=correlation_id,
        )


_service: ChatService | None = None


def get_chat_service() -> ChatService:
    global _service
    if _service is None:
        _service = ChatService()
    return _service
