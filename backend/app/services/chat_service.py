"""Chat orchestration service.

Pipeline: classify intent, extract entities, run the safety engine on the
user text, retrieve only when safe, generate a placeholder reply, run the
safety engine again over the reply, then persist best-effort.
"""

import uuid

from app import db
from app.ai import entity_extractor, intent_classifier, safety_engine
from app.ai.medicine_retriever import MedicineRetriever
from app.ai.response_generator import generate_response
from app.schemas import ChatRequest, ChatResponse


class ChatService:
    def __init__(self, retriever: MedicineRetriever | None = None):
        self._retriever = retriever

    @property
    def retriever(self) -> MedicineRetriever:
        if self._retriever is None:
            self._retriever = MedicineRetriever(db.get_supabase_client())
        return self._retriever

    def handle(self, request: ChatRequest) -> ChatResponse:
        text = request.message
        intent = intent_classifier.classify(text)
        entities = entity_extractor.extract(text)
        safety = safety_engine.assess_user_text(text)

        retrieved: list[dict] = []
        if safety.action == "allow" and intent.label == "medicine_info":
            retrieved = self.retriever.search(entities.search_terms())

        reply = generate_response(intent.label, safety, entities.as_dict(), retrieved)

        flags = list(safety.flags)
        output_flags = safety_engine.assess_assistant_text(reply)
        if output_flags:
            reply = safety_engine.SAFE_FALLBACK
            flags.extend(flag for flag in output_flags if flag not in flags)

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
            is_placeholder=True,
        )


_service: ChatService | None = None


def get_chat_service() -> ChatService:
    global _service
    if _service is None:
        _service = ChatService()
    return _service
