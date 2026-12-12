"""Retrieval-to-reply attribution tests (generator + chat service)."""

from app.ai.medicine_retriever import MedicineRetriever
from app.ai.response_generator import generate_response
from app.ai.safety_engine import SafetyAssessment, assess_assistant_text
from app.schemas import ChatRequest
from app.services.chat_service import ChatService

from fake_supabase import InMemorySupabaseClient, example_raw_record, stage_and_publish


def _allow():
    return SafetyAssessment(action="allow", flags=[])


def test_generator_renders_conflicting_claims_with_both_sources():
    raw = example_raw_record(
        sources=[
            {
                "title": "Example Regulator Label",
                "url": "https://example.invalid/label-a",
                "source_type": "official_label",
                "accessed_at": "2026-12-12",
            },
            {
                "title": "Example Pharmacopoeia Monograph",
                "url": "https://example.invalid/mono-b",
                "source_type": "pharmacopoeia",
                "accessed_at": "2026-12-12",
            },
        ],
        claims=[
            {"claim_type": "indication", "text": "Purpose according to source A.", "source_index": 0},
            {"claim_type": "indication", "text": "Purpose according to source B.", "source_index": 1},
        ],
    )
    client = InMemorySupabaseClient()
    stage_and_publish(client, raw)
    retrieved = MedicineRetriever(client).search(["exampletablet"])

    reply = generate_response("medicine_info", _allow(), {}, retrieved)

    assert "Purpose according to source A." in reply
    assert "Purpose according to source B." in reply
    assert "Example Regulator Label" in reply
    assert "Example Pharmacopoeia Monograph" in reply
    assert "https://example.invalid/label-a" in reply
    assert assess_assistant_text(reply) == []


def test_generator_drops_unattributed_and_unknown_claim_types():
    retrieved = [
        {
            "generic_name": "ExampleTablet",
            "claims": [
                {"claim_type": "indication", "claim_text": "Unattributed statement.", "source": None},
                {
                    "claim_type": "dosage",
                    "claim_text": "Dosage-like statement that must not render.",
                    "source": {"title": "Example Source", "url": "https://example.invalid/x"},
                },
                {
                    "claim_type": "warning",
                    "text": None,
                    "claim_text": "Example precaution.",
                    "source": {"title": "Example Source", "url": "https://example.invalid/x"},
                },
            ],
        }
    ]

    reply = generate_response("medicine_info", _allow(), {}, retrieved)

    assert "Example precaution." in reply
    assert "Unattributed statement." not in reply
    assert "Dosage-like statement" not in reply


def test_chat_service_end_to_end_shows_attributed_claims():
    client = InMemorySupabaseClient()
    stage_and_publish(client, example_raw_record())
    service = ChatService(retriever=MedicineRetriever(client))

    response = service.handle(
        ChatRequest(message="What is the medicine 'ExampleTablet' used for?")
    )

    assert "Used for an example verified purpose." in response.reply
    assert "Example Regulator Label" in response.reply
    assert "https://example.invalid/label" in response.reply
    assert "gives no dosage" in response.reply
    assert response.safety_flags == []


def test_chat_service_empty_database_stays_honest():
    service = ChatService(retriever=MedicineRetriever(InMemorySupabaseClient()))

    response = service.handle(
        ChatRequest(message="What is the medicine 'ExampleTablet' used for?")
    )

    assert "no verified, published records" in response.reply
