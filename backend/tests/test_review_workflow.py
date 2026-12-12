"""Phase 2.3 tests: review workflow, authorization, corrections, audit.

All fixtures are synthetic (example.invalid sources via
`fake_supabase.example_raw_record`); no network, live database, or real
medicine facts are involved.
"""

import pytest

from app.ingestion.validator import validate_record
from app.repositories.medicine_repository import MedicineRepository
from app.review.cli import load_actor
from app.review.service import ReviewService, ReviewerIdentity

from fake_supabase import InMemorySupabaseClient, example_raw_record

REVIEWER = ReviewerIdentity(name="Rita Reviewer", role="reviewer")
ADMIN = ReviewerIdentity(name="Alan Admin", role="admin")


@pytest.fixture
def world():
    client = InMemorySupabaseClient()
    repository = MedicineRepository(client)
    service = ReviewService(repository)
    staged, errors = validate_record(example_raw_record())
    assert errors == []
    medicine_id = repository.stage_record(staged)
    source_id = client.tables["medicine_sources"][0]["id"]
    claim_ids = [c["id"] for c in client.tables["medicine_claims"]]
    return client, repository, service, medicine_id, source_id, claim_ids


def _verify_all(service, source_id, claim_ids):
    service.verify_source(REVIEWER, source_id)
    for claim_id in claim_ids:
        service.verify_claim(REVIEWER, claim_id)


# -- authorization ---------------------------------------------------------------


def test_unauthorized_actors_cannot_verify_or_publish(world):
    _, repository, service, medicine_id, source_id, claim_ids = world

    with pytest.raises(ValueError):
        ReviewerIdentity(name="", role="reviewer")
    with pytest.raises(ValueError):
        ReviewerIdentity(name="Mallory", role="superuser")

    # A plain reviewer may review claims but may not publish or roll back.
    _verify_all(service, source_id, claim_ids)
    service.verify_medicine(REVIEWER, medicine_id)
    with pytest.raises(PermissionError):
        service.publish_medicine(REVIEWER, medicine_id)
    with pytest.raises(PermissionError):
        service.rollback_publication(REVIEWER, medicine_id, "test")
    assert client_row(repository, medicine_id)["is_published"] is False

    service.publish_medicine(ADMIN, medicine_id)
    assert client_row(repository, medicine_id)["is_published"] is True


def client_row(repository, medicine_id):
    return repository._fetch_one("medicines", medicine_id)


def test_cli_actor_requires_name_and_valid_role():
    with pytest.raises(ValueError):
        load_actor({})
    with pytest.raises(ValueError):
        load_actor({"MEDIMIND_REVIEWER_NAME": "Ada", "MEDIMIND_REVIEWER_ROLE": "root"})
    actor = load_actor({"MEDIMIND_REVIEWER_NAME": "Ada", "MEDIMIND_REVIEWER_ROLE": "admin"})
    assert (actor.name, actor.role) == ("Ada", "admin")


# -- claim/source separation -------------------------------------------------------


def test_verifying_one_claim_never_verifies_others_or_source(world):
    client, _, service, _, source_id, claim_ids = world

    with pytest.raises(ValueError, match="source is not verified"):
        service.verify_claim(REVIEWER, claim_ids[0])

    service.verify_source(REVIEWER, source_id)
    service.verify_claim(REVIEWER, claim_ids[0])

    first, second = client.tables["medicine_claims"]
    assert first["verification_status"] == "verified" and first["reviewer"] == "Rita Reviewer"
    assert second["verification_status"] == "pending_review"
    assert second["is_verified"] is False
    assert second.get("reviewer") is None


def test_source_verification_and_licence_are_separate_decisions(world):
    client, repository, service, _, source_id, _ = world

    result = service.set_source_licence(REVIEWER, source_id, "restricted", notes="licence pending")
    assert result["licence_status"] == "restricted"
    # Licence decision alone verifies nothing.
    row = client.tables["medicine_sources"][0]
    assert row["is_verified"] is False

    with pytest.raises(ValueError, match="licence is restricted"):
        service.verify_source(REVIEWER, source_id)

    service.set_source_licence(REVIEWER, source_id, "permitted")
    service.verify_source(REVIEWER, source_id)
    row = client.tables["medicine_sources"][0]
    assert row["verification_status"] == "verified" and row["licence_status"] == "permitted"
    assert repository._fetch_one("medicine_sources", source_id)["is_verified"] is True


def test_verify_claim_refuses_jurisdiction_mismatch(world):
    client, repository, service, medicine_id, source_id, claim_ids = world
    # Directly restamp the stored claim as US on an IN medicine.
    client.table("medicine_claims").update({"jurisdiction": "US"}).eq("id", claim_ids[0]).execute()
    service.verify_source(REVIEWER, source_id)

    with pytest.raises(ValueError, match="jurisdiction"):
        service.verify_claim(REVIEWER, claim_ids[0])
    assert repository.search_published(["exampletablet"]) == []


# -- publication requirements --------------------------------------------------------


def test_publication_fails_when_evidence_missing_or_undecided(world):
    _, _, service, medicine_id, source_id, claim_ids = world

    with pytest.raises(ValueError, match="no verified source"):
        service.verify_medicine(REVIEWER, medicine_id)

    service.verify_source(REVIEWER, source_id)
    service.verify_claim(REVIEWER, claim_ids[0])
    with pytest.raises(ValueError, match="undecided"):
        service.verify_medicine(REVIEWER, medicine_id)

    service.request_correction(REVIEWER, claim_ids[1], "Wording needs checking against label.")
    with pytest.raises(ValueError, match="undecided"):
        service.verify_medicine(REVIEWER, medicine_id)

    service.reject_claim(REVIEWER, claim_ids[1], "Not supported by the source text.")
    service.verify_medicine(REVIEWER, medicine_id)
    with pytest.raises(PermissionError):
        service.publish_medicine(REVIEWER, medicine_id)
    service.publish_medicine(ADMIN, medicine_id)


def test_publish_rechecks_evidence_after_verification(world):
    client, repository, service, medicine_id, source_id, claim_ids = world
    _verify_all(service, source_id, claim_ids)
    service.verify_medicine(REVIEWER, medicine_id)

    # A late correction request un-verifies a claim; publish must now refuse
    # even at repository level (not only via the service).
    service.request_correction(REVIEWER, claim_ids[0], "Recheck transcription.")
    with pytest.raises(ValueError, match="undecided"):
        repository.publish_medicine(medicine_id, actor="Alan Admin")
    assert client.tables["medicines"][0]["is_published"] is False


def test_pending_rejected_and_superseded_claims_never_served(world):
    client, repository, service, medicine_id, source_id, claim_ids = world
    _verify_all(service, source_id, claim_ids)
    service.verify_medicine(REVIEWER, medicine_id)
    service.publish_medicine(ADMIN, medicine_id)

    # Late-added pending and rejected claims stay invisible to retrieval.
    source_ct = client.tables["medicine_sources"][0]["id"]
    for text, status, flag in (
        ("Pending late claim must not appear.", "pending_review", False),
        ("Rejected late claim must not appear.", "rejected", False),
    ):
        client.table("medicine_claims").insert(
            {
                "medicine_id": medicine_id,
                "source_id": source_ct,
                "claim_type": "storage",
                "claim_text": text,
                "jurisdiction": "IN",
                "is_verified": flag,
                "verification_status": status,
                "data_version": 1,
            }
        ).execute()

    results = repository.search_published(["exampletablet"])
    texts = [c["claim_text"] for c in results[0].get("claims", [])]
    assert "Pending late claim must not appear." not in texts
    assert "Rejected late claim must not appear." not in texts
    assert len(texts) == 2  # only the two originally verified claims


def test_rejected_claim_excluded_after_publication(world):
    client, repository, service, medicine_id, source_id, claim_ids = world
    service.verify_source(REVIEWER, source_id)
    service.verify_claim(REVIEWER, claim_ids[0])
    service.reject_claim(REVIEWER, claim_ids[1], "Unsupported by source.")
    service.verify_medicine(REVIEWER, medicine_id)
    service.publish_medicine(ADMIN, medicine_id)

    results = repository.search_published(["exampletablet"])
    texts = [c["claim_text"] for c in results[0].get("claims", [])]
    assert texts == ["Used for an example verified purpose."]


def test_jurisdiction_mismatched_verified_claim_excluded_from_retrieval(world):
    client, repository, service, medicine_id, source_id, claim_ids = world
    _verify_all(service, source_id, claim_ids)
    service.verify_medicine(REVIEWER, medicine_id)
    service.publish_medicine(ADMIN, medicine_id)

    # Simulate legacy/foreign data inserted bypassing the service: retrieval
    # must still exclude a verified claim from another jurisdiction.
    client.table("medicine_claims").insert(
        {
            "medicine_id": medicine_id,
            "source_id": source_id,
            "claim_type": "storage",
            "claim_text": "Foreign jurisdiction claim must not appear.",
            "jurisdiction": "US",
            "is_verified": True,
            "verification_status": "verified",
            "data_version": 1,
        }
    ).execute()

    results = repository.search_published(["exampletablet"])
    texts = [c["claim_text"] for c in results[0].get("claims", [])]
    assert "Foreign jurisdiction claim must not appear." not in texts


# -- correction / supersession --------------------------------------------------------


def test_correction_preserves_history_and_reviewer_of_original(world):
    client, repository, service, medicine_id, source_id, claim_ids = world
    _verify_all(service, source_id, claim_ids)
    service.verify_claim(REVIEWER, claim_ids[0], notes="Checked against label p.1.")
    service.verify_medicine(REVIEWER, medicine_id)
    service.publish_medicine(ADMIN, medicine_id)

    corrected = service.correct_claim(
        REVIEWER, claim_ids[0], "Used for a corrected example purpose.", "Transcription fix."
    )

    claims = {c["id"]: c for c in repository.claims_for_medicine(medicine_id)}
    old = claims[claim_ids[0]]
    assert old["verification_status"] == "superseded"
    assert old["is_verified"] is False
    assert old["claim_text"] == "Used for an example verified purpose."  # history untouched
    assert old["reviewer"] == "Rita Reviewer"  # original verifier preserved
    assert old["superseded_by_claim_id"] == corrected["id"]

    new = claims[corrected["id"]]
    assert new["claim_text"] == "Used for a corrected example purpose."
    assert new["verification_status"] == "pending_review"
    assert new["data_version"] == 2
    assert new["supersedes_claim_id"] == claim_ids[0]

    # Superseded text leaves retrieval immediately; corrected text appears
    # only after its own verification (other claim still verified).
    texts = [c["claim_text"] for c in repository.search_published(["exampletablet"])[0].get("claims", [])]
    assert "Used for an example verified purpose." not in texts
    assert "Used for a corrected example purpose." not in texts

    service.verify_claim(REVIEWER, corrected["id"])
    texts = [c["claim_text"] for c in repository.search_published(["exampletablet"])[0].get("claims", [])]
    assert "Used for a corrected example purpose." in texts


def test_superseded_and_rejected_claims_cannot_be_reverified(world):
    _, _, service, medicine_id, source_id, claim_ids = world
    corrected = service.correct_claim(REVIEWER, claim_ids[0], "Corrected example text.", "Fix.")
    with pytest.raises(ValueError, match="superseded"):
        service.verify_claim(REVIEWER, claim_ids[0])
    with pytest.raises(ValueError, match="superseded"):
        service.correct_claim(REVIEWER, claim_ids[0], "Another fix.", "Fix again.")

    service.reject_claim(REVIEWER, claim_ids[1], "Unsupported.")
    with pytest.raises(ValueError, match="rejected"):
        service.verify_claim(REVIEWER, claim_ids[1])
    assert corrected["verification_status"] == "pending_review"


# -- queue / dossier -------------------------------------------------------------------


def test_review_queue_and_dossier_expose_conflicts_and_missing_metadata(world):
    client, _, service, medicine_id, source_id, claim_ids = world

    queue = service.list_pending_queue(REVIEWER, jurisdiction="IN")
    assert [row["generic_name"] for row in queue] == ["ExampleTablet"]
    assert service.list_pending_queue(REVIEWER, jurisdiction="US") == []

    # Add a conflicting second indication claim (same source).
    client.table("medicine_claims").insert(
        {
            "medicine_id": medicine_id,
            "source_id": source_id,
            "claim_type": "indication",
            "claim_text": "A conflicting example purpose.",
            "jurisdiction": "IN",
            "is_verified": False,
            "verification_status": "pending_review",
            "data_version": 1,
        }
    ).execute()

    dossier = service.get_medicine_dossier(REVIEWER, medicine_id)
    assert dossier["medicine"]["generic_name"] == "ExampleTablet"
    assert len(dossier["sources"]) == 1
    assert len(dossier["claims"]) == 3
    assert len(dossier["conflicts"]) == 1
    conflict = dossier["conflicts"][0]
    assert conflict["claim_type"] == "indication"
    assert "A conflicting example purpose." in conflict["texts"]
    # Example source has no licence decision yet -> surfaced as missing metadata.
    assert any(m["field"] == "licence_status" for m in dossier["missing_metadata"])


# -- audit ----------------------------------------------------------------------------


def test_every_review_and_publication_action_is_audited(world):
    client, _, service, medicine_id, source_id, claim_ids = world

    service.set_source_licence(REVIEWER, source_id, "permitted", notes="Gov label reuse OK.")
    service.verify_source(REVIEWER, source_id, notes="Authenticity checked.")
    service.verify_claim(REVIEWER, claim_ids[0], notes="Matches label.")
    service.request_correction(REVIEWER, claim_ids[1], "Check wording.")
    corrected = service.correct_claim(REVIEWER, claim_ids[1], "Example precaution, corrected.", "Wording fix.")
    service.verify_claim(REVIEWER, corrected["id"])
    service.verify_medicine(REVIEWER, medicine_id)
    service.publish_medicine(ADMIN, medicine_id)
    service.rollback_publication(ADMIN, medicine_id, "Audit test rollback.")

    audit = [r for r in client.tables["medicine_audit_log"] if r["medicine_id"] == medicine_id]
    actions = [r["action"] for r in audit]
    assert actions == [
        "staged",
        "updated",
        "source_verified",
        "claim_verified",
        "claim_correction_requested",
        "claim_corrected",
        "claim_verified",
        "verified",
        "published",
        "rolled_back",
    ]
    by_action = {r["action"]: r for r in audit}
    assert by_action["claim_verified"]["actor"] == "Rita Reviewer"
    assert by_action["claim_corrected"]["details"]["previous_text"] == "Example precaution recorded in the label."
    assert by_action["claim_corrected"]["details"]["new_text"] == "Example precaution, corrected."
    assert by_action["published"]["actor"] == "Alan Admin"
    assert by_action["rolled_back"]["details"]["reason"] == "Audit test rollback."
