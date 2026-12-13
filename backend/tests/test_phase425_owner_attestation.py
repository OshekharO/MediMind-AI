"""Phase 4.25 focused tests: licence permission is independent from
verification/publication approval.

Background: Phase 4.25 recorded all seven DailyMed licence scopes as
`permitted` on the project owner's attestation (evidence handling
`external_written_consent_not_stored`; the consent itself is never stored
in this system). These synthetic tests pin the invariant that a permitted
publish licence alone neither verifies anything nor publishes anything:
the verification gates (verified source, no undecided claims, verified
claims resting on verified sources) still block publication, and the
publish-licence gate still fails closed when the latest publish decision
is not permitted. Synthetic fixtures only (in-memory client).
"""

import uuid

import pytest

from test_phase423_clinical_review import _pipeline, _us_record


def _supersede_publish(client, decision, created_at):
    client.tables["source_licence_decisions"].append({
        "id": str(uuid.uuid4()),
        "source_id": "dailymed_spl",
        "scope": "publish",
        "decision": decision,
        "evidence_reference": "synthetic fixture licence decision",
        "reason": "Synthetic fixture.",
        "restrictions": None,
        "reviewer_id": None,
        "created_at": created_at,
    })


def test_permitted_publish_licence_passes_licence_gate_but_not_verification_gates():
    client, pipeline = _pipeline()
    repo = pipeline._repository
    pipeline.ingest_records([_us_record()], source_name="Synthetic SPL", operator="T")
    med_id = client.tables["medicines"][0]["id"]
    # Verify only the claim: source and medicine stay unverified, exactly
    # the production candidate posture after a licence-only change.
    repo.verify_claim(client.tables["medicine_claims"][0]["id"], "ClinicalReviewer")

    # Licence gate: seeded latest publish decision is permitted -> passes.
    repo._assert_publish_licence(med_id)

    # Verification/publication gates: still blocked, licence notwithstanding.
    medicine = client.tables["medicines"][0]
    with pytest.raises(ValueError, match="no verified source"):
        repo._assert_publishable(medicine)
    with pytest.raises(ValueError, match="only verified medicines can be published"):
        repo.publish_medicine(med_id, "PublisherOperator")
    assert client.tables["medicines"][0]["is_published"] is False


def test_publish_licence_gate_fails_closed_when_latest_not_permitted():
    client, pipeline = _pipeline()
    repo = pipeline._repository
    pipeline.ingest_records([_us_record()], source_name="Synthetic SPL", operator="T")
    med_id = client.tables["medicines"][0]["id"]
    repo.verify_claim(client.tables["medicine_claims"][0]["id"], "ClinicalReviewer")

    _supersede_publish(client, "deferred", "2027-06-01T00:00:00+00:00")
    with pytest.raises(ValueError, match="licence scope publish"):
        repo._assert_publish_licence(med_id)

    # A later permitted decision (append-only supersession) reopens the
    # licence gate only; verification gates remain independently in force.
    _supersede_publish(client, "permitted", "2027-07-01T00:00:00+00:00")
    repo._assert_publish_licence(med_id)
    with pytest.raises(ValueError, match="no verified source"):
        repo._assert_publishable(client.tables["medicines"][0])
    with pytest.raises(ValueError, match="only verified medicines can be published"):
        repo.publish_medicine(med_id, "PublisherOperator")
    assert client.tables["medicines"][0]["is_published"] is False
