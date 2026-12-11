"""Error-handling tests: unavailable database, incomplete records.

The Phase 1 contract is fail-closed: when retrieval is unavailable or a
record is incomplete, the reply must say plainly that no verified record
is available and must never invent a medicine fact or dosing instruction.
"""

from app.ai.medicine_retriever import MedicineRetriever
from app.ai.response_generator import generate_response
from app.ai.safety_engine import SafetyAssessment, assess_assistant_text
from app.schemas import ChatRequest
from app.services.chat_service import ChatService


class _FakeResponse:
    def __init__(self, data):
        self.data = data


class _FakeQuery:
    """Minimal chainable stand-in for the Supabase query builder."""

    def __init__(self, client):
        self._client = client

    def select(self, *args, **kwargs):
        return self

    def eq(self, *args, **kwargs):
        return self

    def ilike(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def execute(self):
        if self._client.fail:
            raise RuntimeError("connection refused")
        return _FakeResponse(self._client.rows)


class _FakeSupabaseClient:
    def __init__(self, rows=None, fail=False):
        self.rows = rows or []
        self.fail = fail

    def table(self, name):
        assert name == "medicines"
        return _FakeQuery(self)


def test_retriever_returns_nothing_without_client():
    assert MedicineRetriever(None).search(["paracetamol"]) == []


def test_retriever_fails_closed_when_database_unavailable():
    retriever = MedicineRetriever(_FakeSupabaseClient(fail=True))

    # No exception escapes; the safe result is an empty list.
    assert retriever.search(["paracetamol"]) == []


def test_retriever_skips_short_terms():
    client = _FakeSupabaseClient(rows=[{"generic_name": "Paracetamol"}])
    retriever = MedicineRetriever(client)

    assert retriever.search(["ab"]) == []
    assert retriever.search(["%%__"]) == []


def test_retriever_returns_published_rows_when_available():
    rows = [{"generic_name": "Paracetamol"}]
    retriever = MedicineRetriever(_FakeSupabaseClient(rows=rows))

    assert retriever.search(["paracetamol"]) == rows


def test_chat_still_answers_honestly_when_database_unavailable():
    service = ChatService(retriever=MedicineRetriever(_FakeSupabaseClient(fail=True)))

    response = service.handle(
        ChatRequest(message="What is the medicine 'ExampleTablet' used for?")
    )

    assert "no verified, published records" in response.reply
    assert assess_assistant_text(response.reply) == []


def test_chat_still_answers_honestly_without_database_client():
    service = ChatService(retriever=MedicineRetriever(None))

    response = service.handle(
        ChatRequest(message="What is the medicine 'ExampleTablet' used for?")
    )

    assert "no verified, published records" in response.reply


def _allow_safety():
    return SafetyAssessment(action="allow", flags=[])


def test_generator_incomplete_record_falls_back_to_honest_placeholder():
    for retrieved in ([{}], [{"generic_name": ""}], [{"generic_name": "   "}]):
        reply = generate_response("medicine_info", _allow_safety(), {}, retrieved)

        assert "I cannot confirm details" in reply, retrieved
        assert "None" not in reply, retrieved
        assert assess_assistant_text(reply) == [], retrieved


def test_generator_named_record_invents_no_dosage_instruction():
    reply = generate_response(
        "medicine_info",
        _allow_safety(),
        {},
        [{"generic_name": "Paracetamol"}],
    )

    assert "Paracetamol" in reply
    assert "gives no dosage" in reply
    assert "you should take" not in reply.lower()
    assert "twice" not in reply.lower()
    assert assess_assistant_text(reply) == []
