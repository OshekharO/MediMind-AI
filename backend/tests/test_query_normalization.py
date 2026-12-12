"""Phase 2.9: safe punctuation normalization + exact-equality search.

Covers benchmark acceptance case C5 (punctuation around a term must
not change identity), negative cases for meaningful punctuation and
strength expressions (decimals and percentages must never collapse
into a different strength), and the substring-matching assessment:
exact search is normalized equality, so partial terms and base-brand
terms can no longer return qualified-variant records. Also covers the
RPC snapshot path's failure mode (RPC failure -> exact-only) and
ambiguity suppression through the RPC.
"""

import pytest

from app.repositories.medicine_repository import MedicineRepository, _safe_term
from app.review.service import ReviewService, ReviewerIdentity
from fake_supabase import InMemorySupabaseClient, example_raw_record, stage_and_publish


@pytest.fixture
def world():
    client = InMemorySupabaseClient()
    repository = MedicineRepository(client)
    review = ReviewService(repository)
    reviewer = ReviewerIdentity(name="Quinn Reviewer", role="reviewer")
    return client, repository, review, reviewer


def publish(client, **overrides):
    overrides.setdefault("brands", [])
    overrides.setdefault("ingredients", [])
    return stage_and_publish(client, example_raw_record(**overrides))


def accept_mapping(repo, review, reviewer, medicine_id, *, rxcui="161", name="aliasterm"):
    staged = repo.stage_identity_mappings(
        medicine_id,
        [
            {
                "mapping_kind": "generic",
                "proposed_rxcui": rxcui,
                "proposed_name": name,
                "tty": "IN",
                "match_classification": "exact_name",
                "match_score": None,
                "ingredient_rxcui": None,
                "ingredient_name": None,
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
    review.accept_identity_mapping(reviewer, staged[0]["id"])
    return staged[0]


# --- _safe_term unit behaviour --------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Zorvaxin!!", "zorvaxin"),          # C5 acceptance: trailing punctuation
        ("  zorvaxin  ", "zorvaxin"),        # surrounding whitespace
        ("ZORVAXIN", "zorvaxin"),            # case
        ("%zorvaxin%", "zorvaxin"),          # wildcards cannot widen
        ("zorvaxin...", "zorvaxin"),
        ("zorva-xin", "zorva xin"),          # internal punctuation splits tokens
        ("1.5 mg", "1.5 mg"),                # decimal point protected
        ("15 mg", "15 mg"),                  # ...distinct from 1.5 mg
        ("5%", "5"),                         # % neutralized (wildcard), length-guarded by callers
        ("co-amoxiclav", "co amoxiclav"),    # matches stored normalize_name form
        ("a_b", "a b"),                      # underscore wildcard neutralized
    ],
)
def test_safe_term_normalization(raw, expected):
    assert _safe_term(raw) == expected


# --- Punctuation acceptance at repository level ---------------------------


def test_punctuation_around_term_still_resolves(world):
    client, repo, review, reviewer = world
    mid = publish(client, generic_name="ExampleTablet", brands=["ExampleBrand"])

    for term in ("exampletablet!!", "ExampleTablet??", "  exampletablet  ", "%exampletablet%"):
        results = repo.search_published([term])
        assert [r["id"] for r in results] == [mid], term


def test_internal_punctuation_does_not_create_match(world):
    client, repo, review, reviewer = world
    publish(client, generic_name="ExampleTablet")
    # Token-splitting punctuation inside the name is a different term.
    assert repo.search_published(["example-tablet"]) == []
    assert repo.search_published(["example.tablet"]) == []


def test_decimal_strengths_do_not_collapse(world):
    client, repo, review, reviewer = world
    decimal_id = publish(client, generic_name="DecimalTablet", strength="1.5 mg")
    plain_id = publish(client, generic_name="DecimalTablet", strength="15 mg")

    by_decimal = repo.search_published(["1.5 mg"])
    assert [r["id"] for r in by_decimal] == [decimal_id]
    assert by_decimal[0]["strength_text"] == "1.5 mg"

    by_plain = repo.search_published(["15 mg"])
    assert [r["id"] for r in by_plain] == [plain_id]


def test_percentage_terms_cannot_match_other_strengths(world):
    client, repo, review, reviewer = world
    publish(client, generic_name="PercentTablet", strength="5 mg")
    publish(client, generic_name="PercentTablet", strength="500 mg")
    # '5%' reduces to '5' (length-guarded); '500%' reduces to '500',
    # which equals no stored strength_normalized ('500 mg') under
    # exact equality — percentages must not become other strengths.
    assert repo.search_published(["5%"]) == []
    assert repo.search_published(["500%"]) == []
    # The real strengths still resolve exactly.
    assert len(repo.search_published(["5 mg"])) == 1
    assert len(repo.search_published(["500 mg"])) == 1


# --- Exact equality instead of substring -----------------------------------


def test_partial_terms_return_no_match(world):
    client, repo, review, reviewer = world
    publish(client, generic_name="ExampleTablet", brands=["ExampleBrand"])
    assert repo.search_published(["example"]) == []
    assert repo.search_published(["exam"]) == []
    assert repo.search_published(["brand"]) == []


def test_base_brand_does_not_return_qualified_variant(world):
    client, repo, review, reviewer = world
    base_id = publish(client, generic_name="BaseTablet", brands=["BaseBrand"])
    publish(client, generic_name="ForteTablet", brands=["BaseBrand Forte"])

    results = repo.search_published(["basebrand"])
    assert [r["id"] for r in results] == [base_id]

    forte = repo.search_published(["basebrand forte"])
    assert [r["generic_name"] for r in forte] == ["ForteTablet"]


def test_similar_generic_names_stay_distinct(world):
    client, repo, review, reviewer = world
    publish(client, generic_name="Ostrelin")
    publish(client, generic_name="Ostrelan")
    assert [r["generic_name"] for r in repo.search_published(["ostrelin"])] == ["Ostrelin"]
    assert [r["generic_name"] for r in repo.search_published(["ostrelan"])] == ["Ostrelan"]
    # A truncation of a similar name is not identity evidence either.
    assert repo.search_published(["ostreli"]) == []


def test_generic_term_returns_all_strengths_without_narrowing(world):
    client, repo, review, reviewer = world
    publish(client, generic_name="MultiTablet", strength="250 mg")
    publish(client, generic_name="MultiTablet", strength="500 mg")
    results = repo.search_published(["multitablet"])
    assert {r["strength_text"] for r in results} == {"250 mg", "500 mg"}


# --- RPC snapshot path failure modes ----------------------------------------


def test_rpc_failure_degrades_to_exact_only(world):
    client, repo, review, reviewer = world
    mid = publish(client, generic_name="Paracetamol")
    accept_mapping(repo, review, reviewer, mid, name="acetaminophen")

    class RpcFailingClient(InMemorySupabaseClient):
        def rpc(self, fn_name, params=None):
            raise RuntimeError("function identity_candidates_for_terms does not exist")

    failing = RpcFailingClient()
    failing.tables = client.tables
    degraded = MedicineRepository(failing)

    # Exact still works; identity is simply off. Nothing raises.
    exact = degraded.search_published_with_identity(["paracetamol"])
    assert [r["id"] for r in exact] == [mid]
    assert "_identity_match" not in exact[0]
    assert degraded.search_published_with_identity(["acetaminophen"]) == []


def test_rpc_junk_rows_are_reverified_and_dropped(world):
    client, repo, review, reviewer = world
    mid = publish(client, generic_name="Paracetamol")
    accept_mapping(repo, review, reviewer, mid, name="acetaminophen")

    class JunkRpcClient(InMemorySupabaseClient):
        """Returns a well-formed row whose mapping does not match the term."""

        def rpc(self, fn_name, params=None):
            outer = self

            class Query:
                def execute(self):
                    class Response:
                        data = [
                            {
                                "mapping_id": "junk-1",
                                "medicine_id": mid,
                                "mapping_kind": "generic",
                                "proposed_rxcui": "999",
                                "proposed_name": "unrelatedterm",
                                "tty": "IN",
                                "match_classification": "exact_name",
                                "release_version": "07-Dec-2026",
                                "endpoint": "/REST/rxcui/999/properties",
                                "reviewer": "Mallory",
                                "reviewed_at": "2026-01-01T00:00:00+00:00",
                                "generic_name": "Paracetamol",
                                "strength_text": "500 mg",
                                "dosage_form": "tablet",
                                "route_of_admin": "oral",
                                "country_code": "IN",
                            }
                        ]

                    return Response()

            return Query()

    junk_repo = MedicineRepository(JunkRpcClient())
    junk_repo._client.tables = client.tables
    assert junk_repo.search_published_with_identity(["acetaminophen"]) == []


def test_rpc_ambiguity_still_suppressed(world):
    client, repo, review, reviewer = world
    first = publish(client, generic_name="FirstTablet", strength="250 mg")
    second = publish(client, generic_name="SecondTablet", strength="500 mg")
    accept_mapping(repo, review, reviewer, first, rxcui="555", name="sharedalias")
    accept_mapping(repo, review, reviewer, second, rxcui="555", name="sharedalias")

    # Two distinct medicines share the identity: suppress, never guess.
    assert repo.search_published_with_identity(["sharedalias"]) == []


def test_fake_rpc_reads_one_consistent_snapshot_at_execute(world):
    client, repo, review, reviewer = world
    mid = publish(client, generic_name="Paracetamol")
    mapping = accept_mapping(repo, review, reviewer, mid, name="acetaminophen")

    def call():
        return client.rpc(
            "identity_candidates_for_terms",
            {"p_terms": ["acetaminophen"], "p_jurisdiction": None},
        ).execute().data

    assert [r["medicine_id"] for r in call()] == [mid]

    # Flip both acceptance and publication between rpc() creation and
    # execute(): the executed snapshot sees both flips together.
    query = client.rpc(
        "identity_candidates_for_terms",
        {"p_terms": ["acetaminophen"], "p_jurisdiction": None},
    )
    for row in client.tables["medicine_identity_mappings"]:
        if row["id"] == mapping["id"]:
            row["review_status"] = "rejected"
    for row in client.tables["medicines"]:
        if str(row["id"]) == str(mid):
            row["is_published"] = False
    assert query.execute().data == []
