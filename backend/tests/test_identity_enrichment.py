"""RxNorm identity-enrichment service tests (Phase 2.6).

Uses a stub adapter (duck-typed, canned concepts) and the in-memory
Supabase fake. Covers: exact/ambiguous/no-match proposals, deprecated
RxCUIs, strength mismatch, brand/generic and ingredient relationships,
idempotent re-enrichment, protection of manually accepted identities,
jurisdiction separation, review decisions — and the hard boundaries:
enrichment creates no claims and never verifies or publishes medicines.
"""

import pytest

from app.ingestion.adapters.base import AdapterError
from app.ingestion.adapters.rxnorm import (
    RxCuiHistory,
    RxNormCandidate,
    RxNormConcept,
)
from app.ingestion.identity_enrichment import IdentityEnrichmentService
from app.ingestion.pipeline import IngestionPipeline
from app.repositories.medicine_repository import MedicineRepository
from app.review.service import ReviewService, ReviewerIdentity
from fake_supabase import InMemorySupabaseClient, example_raw_record

ACTIVE = RxCuiHistory(status="Active", is_current=True, remapped_date=None)


class FakeRxNorm:
    def __init__(self):
        self.version_value = "07-Dec-2026"
        self.exact: dict[str, list[str]] = {}
        self.properties: dict[str, RxNormConcept] = {}
        self.history: dict[str, RxCuiHistory] = {}
        self.drugs: dict[str, list[RxNormConcept]] = {}
        self.approx: dict[str, list[RxNormCandidate]] = {}
        self.related_map: dict[str, list[RxNormConcept]] = {}
        self.generic_map: dict[str, list[RxNormConcept]] = {}
        self.fail: set[str] = set()
        self.calls: list[str] = []

    def _gate(self, stage):
        self.calls.append(stage)
        if stage in self.fail:
            raise AdapterError(f"stub failure: {stage}")

    def get_version(self):
        self._gate("version")
        return self.version_value

    def find_by_exact_name(self, name):
        self._gate("exact_name")
        return list(self.exact.get(name, []))

    def get_properties(self, rxcui):
        self._gate("properties")
        return self.properties[rxcui]

    def get_history_status(self, rxcui):
        self._gate("historystatus")
        return self.history.get(rxcui, ACTIVE)

    def approximate(self, term, max_entries=5):
        self._gate("approximate")
        return list(self.approx.get(term, []))

    def drugs_by_name(self, name):
        self._gate("drugs")
        return list(self.drugs.get(name, []))

    def related(self, rxcui, ttys):
        self._gate("related")
        return list(self.related_map.get(rxcui, []))

    def generic_concepts(self, rxcui):
        self._gate("generic")
        return list(self.generic_map.get(rxcui, []))

    def ndc_count(self, rxcui):
        self._gate("ndcs")
        return 3


@pytest.fixture
def world():
    client = InMemorySupabaseClient()
    repository = MedicineRepository(client)
    pipeline = IngestionPipeline(repository)
    adapter = FakeRxNorm()
    service = IdentityEnrichmentService(repository, adapter)
    return client, repository, pipeline, adapter, service


def stage(pipeline, **overrides):
    overrides.setdefault("brands", [])
    overrides.setdefault("ingredients", [])
    report = pipeline.ingest_records(
        [example_raw_record(**overrides)],
        source_name="RxNorm test",
        operator="Operator",
    )
    assert report.staged == 1, report.rejections
    return report.staged_ids[0]


def concept(rxcui, name, tty="IN", synonym=""):
    return RxNormConcept(rxcui=rxcui, name=name, tty=tty, synonym=synonym)


def test_exact_generic_proposal_staged_pending_with_provenance(world):
    client, repo, pipeline, adapter, service = world
    mid = stage(pipeline)
    adapter.exact["ExampleTablet"] = ["161"]
    adapter.properties["161"] = concept("161", "exampletablet")

    report = service.enrich_medicine(mid)

    assert len(report.staged) == 1
    row = report.staged[0]
    assert row["mapping_kind"] == "generic"
    assert row["proposed_rxcui"] == "161"
    assert row["match_classification"] == "exact_name"
    assert row["review_status"] == "pending_review"
    assert row["reviewer"] is None and row["reviewed_at"] is None
    assert row["release_version"] == "07-Dec-2026"
    assert row["endpoint"] == "/REST/rxcui/161/properties"
    assert row["retrieved_at"]
    assert repo.accepted_identity_rxcui(mid) is None


def test_no_match_stages_nothing(world):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline)
    report = service.enrich_medicine(mid)
    assert report.staged == []
    assert "ExampleTablet" in report.no_match_terms
    assert repo.identity_mappings_for_medicine(mid) == []


def test_ambiguous_exact_matches(world):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline)
    adapter.exact["ExampleTablet"] = ["161", "162"]
    adapter.properties["161"] = concept("161", "exampletablet")
    adapter.properties["162"] = concept("162", "exampletablet")

    report = service.enrich_medicine(mid)

    assert len(report.staged) == 2
    assert {r["match_classification"] for r in report.staged} == {"ambiguous"}
    assert report.ambiguous and report.ambiguous[0]["rxcuis"] == ["161", "162"]


def test_approximate_fallback_stores_raw_score(world):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline)
    adapter.approx["ExampleTablet"] = [RxNormCandidate("161", "exampletablet", 7.5)]
    adapter.properties["161"] = concept("161", "exampletablet")

    report = service.enrich_medicine(mid)

    assert len(report.staged) == 1
    assert report.staged[0]["match_classification"] == "approximate"
    assert report.staged[0]["match_score"] == 7.5


def test_deprecated_rxcui_classified_remapped(world):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline)
    adapter.exact["ExampleTablet"] = ["161"]
    adapter.properties["161"] = concept("161", "exampletablet")
    adapter.history["161"] = RxCuiHistory(
        status="Remapped", is_current=True, remapped_date="012010", remapped_rxcui="999"
    )

    report = service.enrich_medicine(mid)

    assert report.staged[0]["match_classification"] == "deprecated_remapped"
    assert "999" in (report.staged[0]["review_notes"] or "")


def test_strength_mismatch_on_product_concept(world):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline)  # fixture strength is 500 mg, form tablet
    adapter.exact["ExampleTablet"] = ["301"]
    adapter.properties["301"] = concept("301", "exampletablet 250 mg oral tablet", tty="SCD")

    report = service.enrich_medicine(mid)

    assert report.staged[0]["match_classification"] == "strength_form_mismatch"


def test_brand_and_related_generic_proposals(world):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline, brands=["ExampleBrand"])
    sbd = concept(
        "900",
        "exampletablet 500 mg oral tablet [ExampleBrand]",
        tty="SBD",
        synonym="ExampleBrand",
    )
    adapter.drugs["ExampleBrand"] = [sbd]
    adapter.generic_map["900"] = [concept("161", "exampletablet")]

    report = service.enrich_medicine(mid)

    by_kind = {r["mapping_kind"]: r for r in report.staged}
    assert by_kind["brand"]["proposed_rxcui"] == "900"
    assert by_kind["brand"]["match_classification"] == "exact_name"
    assert by_kind["generic"]["proposed_rxcui"] == "161"
    assert by_kind["generic"]["match_classification"] == "related"
    assert by_kind["brand"]["ndc_count"] == 3  # stub count for product concepts


def test_ingredient_mapping_exact(world):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline, ingredients=[{"name": "example ingredient", "strength": "500 mg"}])
    adapter.exact["example ingredient"] = ["55"]
    adapter.properties["55"] = concept("55", "example ingredient")

    report = service.enrich_medicine(mid)

    ingredients = [r for r in report.staged if r["mapping_kind"] == "ingredient"]
    assert len(ingredients) == 1
    assert ingredients[0]["proposed_rxcui"] == "55"
    assert ingredients[0]["ingredient_rxcui"] == "55"
    assert ingredients[0]["ingredient_name"] == "example ingredient"


def test_duplicate_enrichment_is_idempotent(world):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline)
    adapter.exact["ExampleTablet"] = ["161"]
    adapter.properties["161"] = concept("161", "exampletablet")

    first = service.enrich_medicine(mid)
    second = service.enrich_medicine(mid)

    assert len(first.staged) == 1
    assert second.staged == []
    assert second.skipped_existing == 1
    assert len(repo.identity_mappings_for_medicine(mid)) == 1


def test_accepted_mapping_protects_identity_from_reenrichment(world):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline)
    adapter.exact["ExampleTablet"] = ["161"]
    adapter.properties["161"] = concept("161", "exampletablet")
    staged = service.enrich_medicine(mid).staged
    reviewer = ReviewerIdentity(name="Rita Reviewer", role="reviewer")
    ReviewService(repo).accept_identity_mapping(reviewer, staged[0]["id"])

    calls_before = len(adapter.calls)
    adapter.exact["ExampleTablet"] = ["777"]  # would-be new automated answer
    adapter.properties["777"] = concept("777", "exampletablet")
    report = service.enrich_medicine(mid)

    assert report.protected is True
    assert report.staged == []
    assert len(adapter.calls) == calls_before  # no API calls at all
    rows = repo.identity_mappings_for_medicine(mid)
    assert len(rows) == 1 and rows[0]["review_status"] == "accepted"
    assert repo.accepted_identity_rxcui(mid) == "161"


def test_jurisdiction_separation(world):
    _, repo, pipeline, adapter, service = world
    in_id = stage(pipeline, generic_name="JurisTablet", country_code="IN")
    us_id = stage(pipeline, generic_name="JurisTablet", country_code="US")
    adapter.exact["JurisTablet"] = ["161"]
    adapter.properties["161"] = concept("161", "juristablet")

    service.enrich_medicine(in_id)

    assert len(repo.identity_mappings_for_medicine(in_id)) == 1
    assert repo.identity_mappings_for_medicine(us_id) == []

    service.enrich_medicine(us_id)
    assert len(repo.identity_mappings_for_medicine(us_id)) == 1
    assert len(repo.identity_mappings_for_medicine(in_id)) == 1


def test_no_claims_created_and_no_verify_or_publish(world):
    client, repo, pipeline, adapter, service = world
    mid = stage(pipeline)
    adapter.exact["ExampleTablet"] = ["161"]
    adapter.properties["161"] = concept("161", "exampletablet")
    claims_before = len(client.tables.get("medicine_claims", []))

    service.enrich_medicine(mid)

    assert len(client.tables.get("medicine_claims", [])) == claims_before
    medicine = repo._fetch_one("medicines", mid)
    assert medicine["verification_status"] == "pending_review"
    assert medicine["is_published"] is False


def test_review_accept_reject_workflow(world):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline)
    adapter.exact["ExampleTablet"] = ["161", "162"]
    adapter.properties["161"] = concept("161", "exampletablet")
    adapter.properties["162"] = concept("162", "exampletablet")
    rows = service.enrich_medicine(mid).staged
    review = ReviewService(repo)
    reviewer = ReviewerIdentity(name="Rita Reviewer", role="reviewer")

    with pytest.raises(ValueError):
        review.reject_identity_mapping(reviewer, rows[0]["id"], "  ")
    rejected = review.reject_identity_mapping(reviewer, rows[0]["id"], "wrong concept")
    assert rejected["review_status"] == "rejected"
    assert rejected["reviewer"] == "Rita Reviewer"
    assert rejected["reviewed_at"] and rejected["review_notes"] == "wrong concept"
    with pytest.raises(ValueError):
        review.accept_identity_mapping(reviewer, rows[0]["id"])

    accepted = review.accept_identity_mapping(reviewer, rows[1]["id"])
    assert accepted["review_status"] == "accepted"
    assert accepted["reviewer"] == "Rita Reviewer"


def test_partial_api_failure_still_stages_other_proposals(world):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline, brands=["ExampleBrand"])
    adapter.exact["ExampleTablet"] = ["161"]
    adapter.properties["161"] = concept("161", "exampletablet")
    adapter.fail.add("drugs")

    report = service.enrich_medicine(mid)

    assert len(report.staged) == 1
    assert any(e["stage"] == "drugs" for e in report.errors)


def test_version_failure_stages_nothing(world):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline)
    adapter.fail.add("version")

    report = service.enrich_medicine(mid)

    assert report.staged == []
    assert any(e["stage"] == "version" for e in report.errors)
    assert repo.identity_mappings_for_medicine(mid) == []


# --- Targeted verification points (Phase 2.6 follow-up) ---------------------


def _two_generic_candidates(world):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline)
    adapter.exact["ExampleTablet"] = ["161", "162"]
    adapter.properties["161"] = concept("161", "exampletablet")
    adapter.properties["162"] = concept("162", "exampletablet")
    rows = service.enrich_medicine(mid).staged
    assert len(rows) == 2
    return mid, rows


def test_stale_proposal_cannot_replace_accepted_via_service_repo_or_cli(world):
    _, repo, pipeline, adapter, service = world
    mid, rows = _two_generic_candidates(world)
    review = ReviewService(repo)
    reviewer = ReviewerIdentity(name="Rita Reviewer", role="reviewer")
    accepted = review.accept_identity_mapping(reviewer, rows[0]["id"])
    assert accepted["review_status"] == "accepted"

    # Via review service (the CLI path goes through this): blocked.
    with pytest.raises(ValueError):
        review.accept_identity_mapping(reviewer, rows[1]["id"])
    # Via direct repository method (bypassing the service): also blocked.
    with pytest.raises(ValueError):
        repo.review_identity_mapping(rows[1]["id"], "Direct Caller", "accepted")

    # Via CLI dispatch: blocked.
    from types import SimpleNamespace

    from app.review.cli import _run

    with pytest.raises(ValueError):
        _run(review, reviewer, SimpleNamespace(command="accept-mapping", mapping_id=rows[1]["id"]))

    # Accepted row untouched; stale row still pending. Rejecting the
    # stale row afterwards is allowed cleanup and does not touch it.
    current = {r["id"]: r for r in repo.identity_mappings_for_medicine(mid)}
    assert current[rows[0]["id"]]["review_status"] == "accepted"
    assert current[rows[0]["id"]]["reviewer"] == "Rita Reviewer"
    assert current[rows[1]["id"]]["review_status"] == "pending_review"
    review.reject_identity_mapping(reviewer, rows[1]["id"], "stale duplicate")
    assert repo.accepted_identity_rxcui(mid) == "161"


def test_rejected_proposal_cannot_be_accepted_or_revived(world):
    _, repo, pipeline, adapter, service = world
    mid, rows = _two_generic_candidates(world)
    review = ReviewService(repo)
    reviewer = ReviewerIdentity(name="Rita Reviewer", role="reviewer")
    review.reject_identity_mapping(reviewer, rows[0]["id"], "wrong concept")

    with pytest.raises(ValueError):
        review.accept_identity_mapping(reviewer, rows[0]["id"])

    # Re-enrichment neither duplicates nor revives the rejected row.
    report = service.enrich_medicine(mid)
    assert report.staged == []
    by_rxcui = {r["proposed_rxcui"]: r for r in repo.identity_mappings_for_medicine(mid)}
    assert by_rxcui["161"]["review_status"] == "rejected"


def test_high_score_approximate_is_never_auto_accepted(world):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline)
    adapter.approx["ExampleTablet"] = [RxNormCandidate("161", "exampletablet", 999.0)]
    adapter.properties["161"] = concept("161", "exampletablet")

    report = service.enrich_medicine(mid)

    assert report.staged[0]["match_classification"] == "approximate"
    assert report.staged[0]["match_score"] == 999.0
    assert report.staged[0]["review_status"] == "pending_review"
    assert repo.accepted_identity_rxcui(mid) is None


@pytest.mark.parametrize(
    "candidate_name,overrides",
    [
        ("exampletablet 250 mg oral tablet", {}),  # strength mismatch
        ("exampletablet 500 mg oral capsule", {}),  # form mismatch only
        ("exampletablet 5 oral tablet", {"strength": "5%"}),  # %-strength lexical gap
    ],
)
def test_lexical_mismatches_stay_visible(world, candidate_name, overrides):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline, **overrides)
    adapter.exact["ExampleTablet"] = ["301"]
    adapter.properties["301"] = concept("301", candidate_name, tty="SCD")

    report = service.enrich_medicine(mid)

    assert report.staged[0]["match_classification"] == "strength_form_mismatch"
    assert report.staged[0]["review_status"] == "pending_review"
    # The stored medicine identity itself is never rewritten by enrichment.
    medicine = repo._fetch_one("medicines", mid)
    assert medicine["verification_status"] == "pending_review"
    assert medicine["is_published"] is False


def test_matching_strength_and_form_is_not_mismatch(world):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline)
    adapter.exact["ExampleTablet"] = ["301"]
    adapter.properties["301"] = concept("301", "exampletablet 500 mg oral tablet", tty="SCD")

    report = service.enrich_medicine(mid)

    assert report.staged[0]["match_classification"] == "exact_name"


def test_new_release_never_replaces_accepted_mapping(world):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline)
    adapter.exact["ExampleTablet"] = ["161"]
    adapter.properties["161"] = concept("161", "exampletablet")
    rows = service.enrich_medicine(mid).staged
    reviewer = ReviewerIdentity(name="Rita Reviewer", role="reviewer")
    ReviewService(repo).accept_identity_mapping(reviewer, rows[0]["id"])

    adapter.version_value = "08-Jan-2027"
    adapter.exact["ExampleTablet"] = ["777"]
    adapter.properties["777"] = concept("777", "exampletablet")
    report = service.enrich_medicine(mid)

    assert report.protected is True
    all_rows = repo.identity_mappings_for_medicine(mid)
    assert len(all_rows) == 1
    assert all_rows[0]["proposed_rxcui"] == "161"
    assert all_rows[0]["release_version"] == "07-Dec-2026"
    assert repo.accepted_identity_rxcui(mid) == "161"


def test_new_release_pending_cannot_create_duplicate_accepted(world):
    _, repo, pipeline, adapter, service = world
    mid = stage(pipeline)
    adapter.exact["ExampleTablet"] = ["161"]
    adapter.properties["161"] = concept("161", "exampletablet")
    old_rows = service.enrich_medicine(mid).staged

    adapter.version_value = "08-Jan-2027"
    adapter.exact["ExampleTablet"] = ["777"]
    adapter.properties["777"] = concept("777", "exampletablet")
    new_rows = service.enrich_medicine(mid).staged
    assert len(new_rows) == 1 and new_rows[0]["release_version"] == "08-Jan-2027"

    review = ReviewService(repo)
    reviewer = ReviewerIdentity(name="Rita Reviewer", role="reviewer")
    review.accept_identity_mapping(reviewer, old_rows[0]["id"])
    with pytest.raises(ValueError):
        review.accept_identity_mapping(reviewer, new_rows[0]["id"])

    accepted = [
        r for r in repo.identity_mappings_for_medicine(mid) if r["review_status"] == "accepted"
    ]
    assert len(accepted) == 1 and accepted[0]["proposed_rxcui"] == "161"
