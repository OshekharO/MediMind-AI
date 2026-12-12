"""Medicine repository tests: lifecycle, filtering, rollback, failures."""

import pytest

from app.ingestion.validator import validate_record
from app.repositories.medicine_repository import MedicineRepository

from fake_supabase import InMemorySupabaseClient, example_raw_record, stage_and_publish


def _stage(client, raw=None):
    repository = MedicineRepository(client)
    staged, errors = validate_record(raw or example_raw_record())
    assert errors == []
    return repository, repository.stage_record(staged)


def test_publish_requires_verification_first():
    client = InMemorySupabaseClient()
    repository, medicine_id = _stage(client)

    with pytest.raises(ValueError):
        repository.publish_medicine(medicine_id)  # still pending_review
    with pytest.raises(ValueError):
        repository.verify_medicine(medicine_id, "Reviewer")  # nothing verified yet

    source_id = client.tables["medicine_sources"][0]["id"]
    repository.verify_source(source_id, "Reviewer")
    with pytest.raises(ValueError):
        repository.verify_medicine(medicine_id, "Reviewer")  # no verified claim yet

    claim_id = client.tables["medicine_claims"][0]["id"]
    repository.verify_claim(claim_id, "Reviewer")
    # Phase 2.3: one verified claim is not enough while another is undecided.
    with pytest.raises(ValueError, match="undecided"):
        repository.verify_medicine(medicine_id, "Reviewer")
    repository.verify_claim(client.tables["medicine_claims"][1]["id"], "Reviewer")
    repository.verify_medicine(medicine_id, "Reviewer")
    repository.publish_medicine(medicine_id, "Operator")

    published = client.tables["medicines"][0]
    assert published["is_published"] is True
    assert published["verification_status"] == "verified"
    actions = [row["action"] for row in client.tables["medicine_audit_log"]]
    assert actions == [
        "staged",
        "source_verified",
        "claim_verified",
        "claim_verified",
        "verified",
        "published",
    ]


def test_search_matches_generic_brand_and_ingredient():
    client = InMemorySupabaseClient()
    stage_and_publish(client, example_raw_record())
    repository = MedicineRepository(client)

    by_generic = repository.search_published(["exampletablet"])
    assert [row["generic_name"] for row in by_generic] == ["ExampleTablet"]
    assert by_generic[0]["brands"][0]["brand_name"] == "ExampleBrand"
    assert by_generic[0]["ingredients"][0]["name"] == "example ingredient"
    assert by_generic[0]["claims"][0]["source"]["title"] == "Example Regulator Label"

    by_brand = repository.search_published(["examplebrand"])
    assert [row["generic_name"] for row in by_brand] == ["ExampleTablet"]

    # Phase 2.9: exact normalized equality — a partial ingredient term
    # no longer substring-matches (see test_query_normalization.py).
    by_ingredient = repository.search_published(["example ingredient"])
    assert [row["generic_name"] for row in by_ingredient] == ["ExampleTablet"]


def test_search_excludes_unpublished_pending_and_rejected():
    client = InMemorySupabaseClient()
    repository, pending_id = _stage(client)
    published_id = stage_and_publish(
        client, example_raw_record(generic_name="OtherTablet", brands=["OtherBrand"])
    )
    repository.reject_medicine(published_id, actor="Operator", reason="source withdrawn")

    results = repository.search_published(["exampletablet", "othertablet"])
    assert results == []

    staged_raw = example_raw_record(generic_name="ThirdTablet")
    third_id = stage_and_publish(client, staged_raw)
    repository.rollback_publication(third_id, actor="Operator", reason="recheck")
    assert repository.search_published(["thirdtablet"]) == []
    row = next(r for r in client.tables["medicines"] if r["id"] == third_id)
    assert row["verification_status"] == "pending_review"
    assert row["is_published"] is False
    assert row["data_version"] == 2
    actions = [r["action"] for r in client.tables["medicine_audit_log"] if r["medicine_id"] == third_id]
    assert actions == [
        "staged",
        "source_verified",
        "claim_verified",
        "claim_verified",
        "verified",
        "published",
        "rolled_back",
    ]
    assert pending_id != third_id


def test_search_fails_closed_when_database_unavailable():
    assert MedicineRepository(InMemorySupabaseClient(fail=True)).search_published(["exampletablet"]) == []
    assert MedicineRepository(None).search_published(["exampletablet"]) == []


def test_unverified_claims_are_not_returned():
    client = InMemorySupabaseClient()
    medicine_id = stage_and_publish(client, example_raw_record())
    # Add a new, still-pending claim after publication: must stay invisible.
    source_id = client.tables["medicine_sources"][0]["id"]
    client.table("medicine_claims").insert(
        {
            "medicine_id": medicine_id,
            "source_id": source_id,
            "claim_type": "storage",
            "claim_text": "Unreviewed storage note that must not appear.",
            "is_verified": False,
            "verification_status": "pending_review",
            "data_version": 1,
        }
    ).execute()

    repository = MedicineRepository(client)
    results = repository.search_published(["exampletablet"])
    claim_texts = [c["claim_text"] for c in results[0].get("claims", [])]
    assert "Unreviewed storage note that must not appear." not in claim_texts
    assert len(claim_texts) == 2
