"""Identity-aware retrieval tests (Phase 2.7).

Accepted RxNorm mappings (manually reviewed in Phase 2.6) resolve
terminology to published+verified medicines; pending/rejected and
non-authoritative classifications never do. Covers strength/form
distinctness, jurisdiction isolation, ambiguity suppression,
fail-closed behavior, chat safety priority, and the rule that RxNorm
is never a clinical source.
"""

import pytest

from app.ai.medicine_retriever import MedicineRetriever
from app.models import CLAIM_TYPES
from app.repositories.medicine_repository import MedicineRepository
from app.review.service import ReviewService, ReviewerIdentity
from app.schemas import ChatRequest
from app.services.chat_service import ChatService
from fake_supabase import InMemorySupabaseClient, example_raw_record, stage_and_publish


@pytest.fixture
def world():
    client = InMemorySupabaseClient()
    repository = MedicineRepository(client)
    review = ReviewService(repository)
    reviewer = ReviewerIdentity(name="Rita Reviewer", role="reviewer")
    return client, repository, review, reviewer


def publish(client, **overrides):
    overrides.setdefault("brands", [])
    overrides.setdefault("ingredients", [])
    return stage_and_publish(client, example_raw_record(**overrides))


def add_mapping(repo, review, reviewer, medicine_id, *, kind="generic", rxcui="161",
                name="acetaminophen", classification="exact_name", decision="accepted"):
    staged = repo.stage_identity_mappings(
        medicine_id,
        [
            {
                "mapping_kind": kind,
                "proposed_rxcui": rxcui,
                "proposed_name": name,
                "tty": "IN" if kind != "brand" else "SBD",
                "match_classification": classification,
                "match_score": None,
                "ingredient_rxcui": rxcui if kind == "ingredient" else None,
                "ingredient_name": name if kind == "ingredient" else None,
                "ndc_count": None,
                "release_version": "07-Dec-2026",
                "endpoint": "/REST/rxcui/161/properties",
                "retrieved_at": "2026-12-12T00:00:00+00:00",
                "review_notes": None,
            }
        ],
        actor="test-enrichment",
    )["staged"]
    assert len(staged) == 1
    if decision == "accepted":
        review.accept_identity_mapping(reviewer, staged[0]["id"])
    elif decision == "rejected":
        review.reject_identity_mapping(reviewer, staged[0]["id"], "not authoritative in test")
    return staged[0]


def test_accepted_mapping_improves_lookup(world):
    client, repo, review, reviewer = world
    mid = publish(client, generic_name="Paracetamol")
    add_mapping(repo, review, reviewer, mid)

    # Control: exact-name search alone cannot find it via the RxNorm name.
    assert repo.search_published(["acetaminophen"]) == []

    results = repo.search_published_with_identity(["acetaminophen"])
    assert len(results) == 1
    assert results[0]["generic_name"] == "Paracetamol"
    info = results[0]["_identity_match"]
    assert info["match_kind"] == "identity"
    assert info["proposed_rxcui"] == "161"
    assert info["reviewer"] == "Rita Reviewer"
    assert info["release_version"] == "07-Dec-2026"
    # Clinical content still comes from the verified label claims.
    assert results[0].get("claims")

    # The retriever (chat path) exposes the same behavior.
    via_retriever = MedicineRetriever(client).search(["acetaminophen"])
    assert [r["generic_name"] for r in via_retriever] == ["Paracetamol"]


def test_pending_and_rejected_mappings_do_not_affect_lookup(world):
    client, repo, review, reviewer = world
    mid = publish(client, generic_name="Paracetamol")

    add_mapping(repo, review, reviewer, mid, decision="pending")
    assert repo.search_published_with_identity(["acetaminophen"]) == []

    # Reject the pending row, then search again.
    pending = repo.identity_mappings_for_medicine(mid)[0]
    review.reject_identity_mapping(reviewer, pending["id"], "wrong concept")
    assert repo.search_published_with_identity(["acetaminophen"]) == []


@pytest.mark.parametrize("classification", ["approximate", "ambiguous", "strength_form_mismatch", "deprecated_remapped"])
def test_non_authoritative_classifications_never_resolve(world, classification):
    client, repo, review, reviewer = world
    mid = publish(client, generic_name="Paracetamol")
    # Even a human-accepted row with a non-authoritative classification
    # must not act as identity evidence in retrieval.
    add_mapping(repo, review, reviewer, mid, classification=classification, decision="accepted")
    assert repo.search_published_with_identity(["acetaminophen"]) == []


def test_different_strengths_stay_distinct(world):
    client, repo, review, reviewer = world
    med500 = publish(client, generic_name="Paracetamol", strength="500 mg")
    med250 = publish(client, generic_name="Paracetamol", strength="250 mg")
    add_mapping(repo, review, reviewer, med500)
    add_mapping(repo, review, reviewer, med250)

    # Identity path resolves to two distinct strengths -> suppressed
    # (ambiguous), never returned as an exact or guessed match.
    assert repo.search_published_with_identity(["acetaminophen"]) == []

    # Exact path still returns both, strengths intact and distinct.
    exact = repo.search_published_with_identity(["paracetamol"])
    assert {r["strength_text"] for r in exact} == {"500 mg", "250 mg"}
    assert all("_identity_match" not in r for r in exact)


def test_jurisdiction_isolation(world):
    client, repo, review, reviewer = world
    in_id = publish(client, generic_name="Paracetamol", country_code="IN")
    us_id = publish(client, generic_name="Acetaminophen", country_code="US")
    add_mapping(repo, review, reviewer, in_id)

    in_results = repo.search_published_with_identity(["acetaminophen"], jurisdiction="IN")
    assert [r["id"] for r in in_results] == [in_id]
    assert in_results[0]["_identity_match"]["match_kind"] == "identity"

    us_results = repo.search_published_with_identity(["acetaminophen"], jurisdiction="US")
    assert [r["id"] for r in us_results] == [us_id]
    assert "_identity_match" not in us_results[0]


def test_brand_bracket_lookup_via_accepted_mapping(world):
    client, repo, review, reviewer = world
    mid = publish(client, generic_name="Paracetamol", brands=["OtherBrand"])
    add_mapping(
        repo, review, reviewer, mid,
        kind="brand", rxcui="900",
        name="paracetamol 500 mg oral tablet [ParaBrand]",
    )

    # Not in stored brands/generic: exact search cannot find it.
    assert repo.search_published(["parabrand"]) == []

    results = repo.search_published_with_identity(["parabrand"])
    assert len(results) == 1
    assert results[0]["_identity_match"]["mapping_kind"] == "brand"
    assert results[0]["_identity_match"]["proposed_rxcui"] == "900"


def test_multiple_distinct_identity_candidates_suppressed(world):
    client, repo, review, reviewer = world
    med_a = publish(client, generic_name="ParaOne")
    med_b = publish(client, generic_name="ParaTwo")
    add_mapping(repo, review, reviewer, med_a)
    add_mapping(repo, review, reviewer, med_b)

    assert repo.search_published_with_identity(["acetaminophen"]) == []


def test_missing_and_unpublished_mappings(world):
    client, repo, review, reviewer = world
    mid = publish(client, generic_name="Paracetamol")
    # No mappings at all: identity path adds nothing, exact still works.
    assert repo.search_published_with_identity(["nonexistentterm"]) == []
    assert len(repo.search_published_with_identity(["paracetamol"])) == 1

    # Accepted mapping on an UNPUBLISHED staged medicine: never returned.
    from app.ingestion.pipeline import IngestionPipeline

    pipeline = IngestionPipeline(repo)
    report = pipeline.ingest_records(
        [example_raw_record(generic_name="StagedOnly", brands=[], ingredients=[])],
        source_name="test",
        operator="Operator",
    )
    staged_id = report.staged_ids[0]
    add_mapping(repo, review, reviewer, staged_id)
    assert repo.search_published_with_identity(["acetaminophen"]) == []


def test_database_errors_fail_closed(world):
    client, repo, review, reviewer = world
    failing = InMemorySupabaseClient(fail=True)
    assert MedicineRetriever(failing).search(["acetaminophen"]) == []
    assert MedicineRepository(None).search_published_with_identity(["acetaminophen"]) == []


def test_identity_table_failure_degrades_to_exact(world):
    client, repo, review, reviewer = world
    mid = publish(client, generic_name="Paracetamol")

    class IdentityTableFailingClient(InMemorySupabaseClient):
        # rpc hidden so this exercises the keyset fallback failing on
        # the missing table (the RPC failure mode is covered separately).
        rpc = None

        def table(self, name):
            if name == "medicine_identity_mappings":
                raise RuntimeError("relation does not exist")
            return super().table(name)

    failing = IdentityTableFailingClient()
    failing.tables = client.tables  # share the published data
    degraded_repo = MedicineRepository(failing)

    # Exact results survive an identity-path failure; nothing crashes.
    results = degraded_repo.search_published_with_identity(["paracetamol"])
    assert [r["id"] for r in results] == [mid]
    assert degraded_repo.search_published_with_identity(["acetaminophen"]) == []


def test_no_rxnorm_clinical_content(world):
    client, repo, review, reviewer = world
    mid = publish(client, generic_name="Paracetamol")
    add_mapping(repo, review, reviewer, mid)

    results = repo.search_published_with_identity(["acetaminophen"])
    assert len(results) == 1
    claims = results[0].get("claims") or []
    assert claims, "verified fixture claims expected"
    for claim in claims:
        assert claim["claim_type"] in CLAIM_TYPES
        assert "161" not in claim["claim_text"]
        assert "RxNorm" not in claim["claim_text"]
        assert claim["source"]["title"] == "Example Regulator Label"


def test_chat_safety_priority_and_identity_rendering(world):
    client, repo, review, reviewer = world
    mid = publish(client, generic_name="Paracetamol")
    add_mapping(repo, review, reviewer, mid)
    chat = ChatService(retriever=MedicineRetriever(client))

    info = chat.handle(ChatRequest(message='Tell me about the medicine "acetaminophen"'))
    assert info.intent == "medicine_info"
    assert "Matched through accepted RxNorm identity" in info.reply
    assert "RxCUI 161" in info.reply
    assert "(Source: Example Regulator Label" in info.reply
    assert "Example Regulator Label" in info.reply

    dosage = chat.handle(
        ChatRequest(message='What dosage of the medicine "acetaminophen" should I take?')
    )
    assert "I cannot provide a dosage" in dosage.reply
    assert "RxCUI" not in dosage.reply
    assert "Example Regulator Label" not in dosage.reply

    diagnosis = chat.handle(ChatRequest(message="Please diagnose my illness"))
    assert "I cannot diagnose" in diagnosis.reply

    emergency = chat.handle(ChatRequest(message="I overdosed on acetaminophen tablets"))
    assert "112" in emergency.reply
    assert emergency.emergency_notice
    assert "RxCUI" not in emergency.reply


# --- Phase 2.7.1: no scan-cap ambiguity --------------------------------------
#
# Former implementation scanned accepted mappings with limit(500) and
# matched in Python, so candidates beyond row 500 (in arbitrary DB
# order) were silently invisible — including for ambiguity detection.
# These regressions insert 600+ accepted filler mappings around the
# real ones; term-scoped indexed lookup must be unaffected.


def _filler_mappings(count, *, start=0):
    rows = []
    for i in range(start, start + count):
        rows.append(
            {
                "id": f"filler-{i:06d}",
                "medicine_id": f"filler-med-{i:06d}",
                "mapping_kind": "generic",
                "proposed_rxcui": str(900000 + i),
                "proposed_name": f"fillerdrug {i}",
                "proposed_name_normalized": f"fillerdrug {i}",
                "ingredient_name_normalized": None,
                "brand_name_normalized": None,
                "tty": "IN",
                "match_classification": "exact_name",
                "match_score": None,
                "ingredient_rxcui": None,
                "ingredient_name": None,
                "ndc_count": None,
                "release_version": "07-Dec-2026",
                "endpoint": "/REST/rxcui/161/properties",
                "retrieved_at": "2026-12-12T00:00:00+00:00",
                "review_status": "accepted",
                "reviewer": "Filler Reviewer",
                "reviewed_at": "2026-12-12T00:00:00+00:00",
                "review_notes": None,
                "created_at": "2026-12-12T00:00:00+00:00",
            }
        )
    return rows


def test_unique_candidate_after_former_500_boundary_is_found(world):
    client, repo, review, reviewer = world
    mid = publish(client, generic_name="Paracetamol")
    table = client.tables.setdefault("medicine_identity_mappings", [])
    table.extend(_filler_mappings(600))
    # Real mapping lands after row 600 in insertion order.
    add_mapping(repo, review, reviewer, mid)

    results = repo.search_published_with_identity(["acetaminophen"])

    assert len(results) == 1
    assert results[0]["_identity_match"]["match_kind"] == "identity"
    assert results[0]["_identity_match"]["proposed_rxcui"] == "161"


def test_ambiguity_across_former_boundary_is_suppressed(world):
    client, repo, review, reviewer = world
    med_a = publish(client, generic_name="ParaOne")
    med_b = publish(client, generic_name="ParaTwo")
    table = client.tables.setdefault("medicine_identity_mappings", [])

    add_mapping(repo, review, reviewer, med_a)  # candidate before the boundary
    table.extend(_filler_mappings(600))
    add_mapping(repo, review, reviewer, med_b)  # candidate after the boundary

    # Complete candidate set sees both distinct medicines -> suppressed.
    candidates = repo._accepted_identity_candidates(["acetaminophen"])
    assert {str(row["id"]) for row, _ in candidates} == {med_a, med_b}
    assert repo.search_published_with_identity(["acetaminophen"]) == []


def test_many_same_term_candidates_paginate_completely(world):
    client, repo, review, reviewer = world
    mid = publish(client, generic_name="Paracetamol")
    table = client.tables.setdefault("medicine_identity_mappings", [])
    # 250 accepted mappings sharing the search term (> one 200-row page),
    # attached to nonexistent medicines, plus the one real target.
    for i in range(250):
        row = _filler_mappings(1, start=1000 + i)[0]
        row["proposed_name"] = "acetaminophen"
        row["proposed_name_normalized"] = "acetaminophen"
        table.append(row)
    add_mapping(repo, review, reviewer, mid)

    results = repo.search_published_with_identity(["acetaminophen"])

    assert [r["id"] for r in results] == [mid]
    assert results[0]["_identity_match"]["match_kind"] == "identity"


def test_pagination_count_mismatch_fails_closed_to_exact(world):
    client, repo, review, reviewer = world
    mid = publish(client, generic_name="Paracetamol")
    add_mapping(repo, review, reviewer, mid)

    class LyingCountClient(InMemorySupabaseClient):
        # rpc hidden: this test targets the keyset fallback's recount.
        rpc = None

        def table(self, name):
            query = super().table(name)
            if name == "medicine_identity_mappings":
                original_execute = query.execute

                def execute_with_lie(_orig=original_execute):
                    response = _orig()
                    response.count = (response.count or 0) + 5000
                    return response

                query.execute = execute_with_lie
            return query

    lying = LyingCountClient()
    lying.tables = client.tables
    degraded_repo = MedicineRepository(lying)

    # Incomplete candidate set (count mismatch) -> identity path off,
    # exact results preserved, no exception escapes.
    exact = degraded_repo.search_published_with_identity(["paracetamol"])
    assert [r["id"] for r in exact] == [mid]
    assert "_identity_match" not in exact[0]
    assert degraded_repo.search_published_with_identity(["acetaminophen"]) == []


def test_insert_during_pagination_fails_closed_to_exact(world):
    client, repo, review, reviewer = world
    mid = publish(client, generic_name="Paracetamol")
    table = client.tables.setdefault("medicine_identity_mappings", [])
    # 250 accepted mappings sharing the search term (> one 200-row page),
    # attached to nonexistent medicines, plus the one real target.
    for i in range(250):
        row = _filler_mappings(1, start=1000 + i)[0]
        row["proposed_name"] = "acetaminophen"
        row["proposed_name_normalized"] = "acetaminophen"
        table.append(row)
    add_mapping(repo, review, reviewer, mid)

    class InsertingClient(InMemorySupabaseClient):
        """Inserts a matching row behind the keyset cursor after page 1."""

        # rpc hidden: this test targets the keyset fallback's drift detection.
        rpc = None

        def __init__(self):
            super().__init__()
            self.inserted = False

        def table(self, name):
            query = super().table(name)
            if name == "medicine_identity_mappings":
                original_execute = query.execute

                def execute_with_insert(_orig=original_execute):
                    response = _orig()
                    if not self.inserted and response.data:
                        self.inserted = True
                        # id sorts before every filler/uuid id, i.e. behind
                        # the cursor once page 1 has been fetched: keyset
                        # pagination will miss it, so only the recount can
                        # (and must) catch the drift.
                        late = _filler_mappings(1, start=2000)[0]
                        late["id"] = "00000000-0000-0000-0000-000000000001"
                        late["medicine_id"] = mid
                        late["proposed_name"] = "acetaminophen"
                        late["proposed_name_normalized"] = "acetaminophen"
                        self.tables["medicine_identity_mappings"].append(late)
                    return response

                query.execute = execute_with_insert
            return query

    inserting = InsertingClient()
    inserting.tables = client.tables
    degraded_repo = MedicineRepository(inserting)

    # Drift detected (recount != collected) -> raise, fail closed.
    with pytest.raises(RuntimeError, match="incomplete identity candidate set"):
        degraded_repo._fetch_accepted_mappings_for_field("proposed_name_normalized", "acetaminophen")
    assert inserting.inserted is True

    # Remove the late row and re-arm the one-time insert so the public
    # path replays the same mid-pagination drift from a clean state.
    rows = client.tables["medicine_identity_mappings"]
    rows[:] = [r for r in rows if r.get("id") != "00000000-0000-0000-0000-000000000001"]
    inserting.inserted = False

    # Through the public path: identity off, exact results preserved.
    assert degraded_repo.search_published_with_identity(["acetaminophen"]) == []
    inserting.inserted = False
    rows[:] = [r for r in rows if r.get("id") != "00000000-0000-0000-0000-000000000001"]
    exact = degraded_repo.search_published_with_identity(["paracetamol"])
    assert [r["id"] for r in exact] == [mid]
    assert "_identity_match" not in exact[0]
