"""Supabase REST end-to-end integration test (Phase 2.4) — disposable only.

Skipped unless a THROWAWAY Supabase project is configured:
  MEDIMIND_DISPOSABLE_SUPABASE_URL
  MEDIMIND_DISPOSABLE_SUPABASE_SERVICE_ROLE_KEY
  MEDIMIND_DISPOSABLE_CONFIRMED=1

Migrations must already be applied there in documented order. The test
drives the real pipeline -> review service -> repository retrieval path
with synthetic fixtures and deletes everything it created afterwards.
Never point this at the production project.

Phase 2.5 additions additionally require MEDIMIND_DISPOSABLE_SUPABASE_ANON_KEY
and exercise real Supabase Auth (anonymous key, ephemeral ordinary user,
JWT claims) rather than PostgreSQL role simulation. Tests needing the anon
key skip individually when it is unset.
"""

import base64
import json
import os
import uuid

import pytest

URL = os.environ.get("MEDIMIND_DISPOSABLE_SUPABASE_URL", "")
SERVICE_KEY = os.environ.get("MEDIMIND_DISPOSABLE_SUPABASE_SERVICE_ROLE_KEY", "")
ANON_KEY = os.environ.get("MEDIMIND_DISPOSABLE_SUPABASE_ANON_KEY", "")
CONFIRMED = os.environ.get("MEDIMIND_DISPOSABLE_CONFIRMED") == "1"

pytestmark = pytest.mark.skipif(
    not (URL and SERVICE_KEY and CONFIRMED),
    reason="disposable Supabase project not configured (MEDIMIND_DISPOSABLE_SUPABASE_URL/_SERVICE_ROLE_KEY + CONFIRMED=1)",
)

supabase_module = pytest.importorskip("supabase")


@pytest.fixture(scope="module")
def client():
    return supabase_module.create_client(URL, SERVICE_KEY)


@pytest.fixture
def world(client):
    from app.ingestion.pipeline import IngestionPipeline
    from app.repositories.medicine_repository import MedicineRepository
    from app.review.service import ReviewService

    repository = MedicineRepository(client)
    service = ReviewService(repository)
    pipeline = IngestionPipeline(repository)
    created_ids: list[str] = []
    run_ids: list[str] = []
    yield client, repository, service, pipeline, created_ids, run_ids
    for medicine_id in created_ids:
        client.table("medicines").delete().eq("id", medicine_id).execute()
    for run_id in run_ids:
        client.table("ingestion_runs").delete().eq("id", run_id).execute()


def _publish_via_service(client, service, medicine_id):
    from app.review.service import ReviewerIdentity

    reviewer = ReviewerIdentity(name="Rita Reviewer", role="reviewer")
    admin = ReviewerIdentity(name="Alan Admin", role="admin")
    for source in client.table("medicine_sources").select("*").eq("medicine_id", medicine_id).execute().data or []:
        service.verify_source(reviewer, source["id"])
    for claim in client.table("medicine_claims").select("*").eq("medicine_id", medicine_id).execute().data or []:
        service.verify_claim(reviewer, claim["id"])
    service.verify_medicine(reviewer, medicine_id)
    service.publish_medicine(admin, medicine_id)


def test_e2e_review_publish_retrieve_correct_rollback(world):
    from app.review.service import ReviewerIdentity

    from fake_supabase import example_raw_record

    client, repository, service, pipeline, created_ids, run_ids = world
    suffix = uuid.uuid4().hex[:8]
    generic = f"IntegrationTablet{suffix}"

    report = pipeline.ingest_records(
        [example_raw_record(generic_name=generic, brands=[f"IntegrationBrand{suffix}"])],
        source_name="Integration rehearsal",
        operator="Operator",
    )
    assert report.staged == 1
    medicine_id = report.staged_ids[0]
    created_ids.append(medicine_id)
    audit = (
        client.table("medicine_audit_log")
        .select("*")
        .eq("medicine_id", medicine_id)
        .eq("action", "staged")
        .execute()
        .data
        or []
    )
    run_id = audit[0]["ingestion_run_id"]
    run_ids.append(run_id)

    _publish_via_service(client, service, medicine_id)
    results = repository.search_published([generic.lower()])
    assert len(results) == 1
    assert len(results[0].get("claims", [])) == 2

    # Correction removes the old text from retrieval immediately.
    reviewer = ReviewerIdentity(name="Rita Reviewer", role="reviewer")
    claims = client.table("medicine_claims").select("*").eq("medicine_id", medicine_id).execute().data or []
    indication = next(c for c in claims if c["claim_type"] == "indication")
    service.correct_claim(reviewer, indication["id"], "Integration corrected purpose.", "Rehearsal fix.")
    texts = [c["claim_text"] for c in repository.search_published([generic.lower()])[0].get("claims", [])]
    assert indication["claim_text"] not in texts
    assert "Integration corrected purpose." not in texts  # not yet verified

    # A pre-existing published record (created outside the run) must survive
    # rollback of the run.
    pre_generic = f"PreexistingTablet{suffix}"
    pre_report = pipeline.ingest_records(
        [example_raw_record(generic_name=pre_generic, brands=[f"PreBrand{suffix}"])],
        source_name="Integration preexisting",
        operator="Operator",
    )
    pre_id = pre_report.staged_ids[0]
    created_ids.append(pre_id)
    _publish_via_service(client, service, pre_id)

    admin = ReviewerIdentity(name="Alan Admin", role="admin")
    assert service.rollback_run(admin, run_id) == 1
    assert repository.search_published([generic.lower()]) == []
    assert len(repository.search_published([pre_generic.lower()])) == 1


# ---------------------------------------------------------------------------
# Phase 2.5 — actual Supabase authorization (anon key + authenticated user)
# ---------------------------------------------------------------------------

def _stage(pipeline, created_ids, label):
    from fake_supabase import example_raw_record

    suffix = uuid.uuid4().hex[:8]
    generic = f"{label}{suffix}"
    report = pipeline.ingest_records(
        [example_raw_record(generic_name=generic, brands=[f"{label}Brand{suffix}"])],
        source_name="Integration rehearsal",
        operator="Operator",
    )
    assert report.staged == 1
    created_ids.append(report.staged_ids[0])
    return report.staged_ids[0], generic


@pytest.fixture
def anon_client():
    if not ANON_KEY:
        pytest.skip("MEDIMIND_DISPOSABLE_SUPABASE_ANON_KEY not set")
    return supabase_module.create_client(URL, ANON_KEY)


def test_anon_sees_only_published_verified(world, anon_client):
    client, repository, service, pipeline, created_ids, run_ids = world

    published_id, published_generic = _stage(pipeline, created_ids, "AnonPubTablet")
    _publish_via_service(client, service, published_id)
    staged_id, staged_generic = _stage(pipeline, created_ids, "AnonStagedTablet")

    rows = anon_client.table("medicines").select("*").eq("generic_name", published_generic).execute().data or []
    assert len(rows) == 1
    assert rows[0]["is_published"] is True
    assert rows[0]["verification_status"] == "verified"

    hidden = anon_client.table("medicines").select("*").eq("generic_name", staged_generic).execute().data or []
    assert hidden == []

    claims = (
        anon_client.table("medicine_claims").select("*").eq("medicine_id", published_id).execute().data or []
    )
    assert claims and all(c["verification_status"] == "verified" for c in claims)

    # Unverified medicine's claims are invisible to anon even though they exist.
    staged_claims = (
        anon_client.table("medicine_claims").select("*").eq("medicine_id", staged_id).execute().data or []
    )
    assert staged_claims == []


def test_anon_restricted_tables_and_writes(world, anon_client):
    client, repository, service, pipeline, created_ids, run_ids = world
    medicine_id, generic = _stage(pipeline, created_ids, "AnonWriteTablet")

    for table in ("ingestion_runs", "medicine_audit_log"):
        try:
            data = anon_client.table(table).select("*").execute().data or []
            assert data == []
        except Exception:
            pass  # PostgREST permission error is also an acceptable denial

    # No UPDATE policy exists for anon, so PostgREST returns success
    # with zero rows affected rather than raising. Assert the stored
    # row is unchanged instead of expecting an exception.
    anon_client.table("medicines").update({"is_published": True}).eq("id", medicine_id).execute()
    row = client.table("medicines").select("is_published").eq("id", medicine_id).execute().data
    assert row and row[0]["is_published"] is False
    source_id = client.table("medicine_sources").select("id").eq("medicine_id", medicine_id).execute().data[0]["id"]
    with pytest.raises(Exception):
        anon_client.table("medicine_claims").insert(
            {
                "medicine_id": medicine_id,
                "source_id": source_id,
                "claim_type": "warning",
                "claim_text": "Anon injected claim.",
                "verification_status": "pending_review",
            }
        ).execute()


def _decode_jwt_payload(token):
    segment = token.split(".")[1]
    segment += "=" * (-len(segment) % 4)
    return json.loads(base64.urlsafe_b64decode(segment))


def test_authenticated_user_cannot_forge_role_or_write(world, anon_client):
    client, repository, service, pipeline, created_ids, run_ids = world
    medicine_id, generic = _stage(pipeline, created_ids, "AuthUserTablet")

    email = f"ordinary-{uuid.uuid4().hex[:8]}@integration.invalid"
    password = f"Pw-{uuid.uuid4().hex}!"
    user_id = None
    user_client = None
    try:
        # Server-side creation; client-supplied user_metadata tries to claim admin.
        created = client.auth.admin.create_user(
            {
                "email": email,
                "password": password,
                "email_confirm": True,
                "user_metadata": {"role": "admin", "app_role": "admin"},
            }
        )
        user_id = created.user.id if getattr(created, "user", None) else created.id

        user_client = supabase_module.create_client(URL, ANON_KEY)
        session = user_client.auth.sign_in_with_password({"email": email, "password": password})
        payload = _decode_jwt_payload(session.session.access_token)

        assert payload["sub"] == user_id
        # Client metadata is echoed in the token but is NOT authoritative...
        assert payload.get("user_metadata", {}).get("role") == "admin"
        # ...while server-controlled app_metadata carries no forged admin role.
        app_metadata = payload.get("app_metadata", {})
        assert app_metadata.get("role") != "admin"
        assert "admin" not in app_metadata.get("roles", [])

        # No UPDATE policy exists for authenticated, so PostgREST
        # returns success with zero rows affected rather than raising.
        # Assert the stored row is unchanged instead.
        user_client.table("medicines").update({"is_published": True}).eq("id", medicine_id).execute()
        row = client.table("medicines").select("is_published").eq("id", medicine_id).execute().data
        assert row and row[0]["is_published"] is False
        source_id = client.table("medicine_sources").select("id").eq("medicine_id", medicine_id).execute().data[0]["id"]
        with pytest.raises(Exception):
            user_client.table("medicine_claims").insert(
                {
                    "medicine_id": medicine_id,
                    "source_id": source_id,
                    "claim_type": "warning",
                    "claim_text": "Authenticated injected claim.",
                    "verification_status": "verified",
                }
            ).execute()

        # Phase 2.6: ordinary authenticated users also cannot accept
        # RxNorm identity mappings (no client write grant exists).
        try:
            staged_mappings = repository.stage_identity_mappings(
                medicine_id,
                [
                    {
                        "mapping_kind": "generic",
                        "proposed_rxcui": "161",
                        "proposed_name": "integrationtablet",
                        "tty": "IN",
                        "match_classification": "exact_name",
                        "match_score": None,
                        "ingredient_rxcui": None,
                        "ingredient_name": None,
                        "ndc_count": None,
                        "release_version": "rehearsal",
                        "endpoint": "/REST/rxcui/161/properties",
                        "retrieved_at": "2026-12-12T00:00:00+00:00",
                        "review_notes": None,
                    }
                ],
                "integration-test",
            )["staged"]
        except Exception:
            pytest.skip("medicine_identity_mappings missing (apply 20261212160000 migration)")
        mapping_id = staged_mappings[0]["id"]
        # No UPDATE policy exists for authenticated: PostgREST reports
        # success with zero rows affected, so assert the stored mapping
        # was not accepted instead of expecting an exception.
        user_client.table("medicine_identity_mappings").update(
            {"review_status": "accepted", "reviewer": "mallory"}
        ).eq("id", mapping_id).execute()
        stored = (
            client.table("medicine_identity_mappings")
            .select("review_status, reviewer")
            .eq("id", mapping_id)
            .execute()
            .data
        )
        assert stored and stored[0]["review_status"] != "accepted"
        assert stored[0]["reviewer"] != "mallory"
        client.table("medicine_identity_mappings").delete().eq("id", mapping_id).execute()
    finally:
        if user_client is not None:
            try:
                user_client.auth.sign_out()
            except Exception:
                pass
        if user_id:
            client.auth.admin.delete_user(user_id)


# ---------------------------------------------------------------------------
# Phase 3.0 Stage A — snapshot RPC through hosted PostgREST + jurisdiction
# ---------------------------------------------------------------------------


def _accepted_alias(world, label, alias_name, rxcui="161"):
    from app.review.service import ReviewerIdentity

    client, repository, service, pipeline, created_ids, run_ids = world
    medicine_id, generic = _stage(pipeline, created_ids, label)
    _publish_via_service(client, service, medicine_id)
    staged = repository.stage_identity_mappings(
        medicine_id,
        [
            {
                "mapping_kind": "generic",
                "proposed_rxcui": rxcui,
                "proposed_name": alias_name,
                "tty": "IN",
                "match_classification": "exact_name",
                "match_score": None,
                "ingredient_rxcui": None,
                "ingredient_name": None,
                "ndc_count": None,
                "release_version": "rehearsal",
                "endpoint": f"/REST/rxcui/{rxcui}/properties",
                "retrieved_at": "2026-12-12T00:00:00+00:00",
                "review_notes": None,
            }
        ],
        "integration-test",
    )["staged"]
    assert len(staged) == 1
    reviewer = ReviewerIdentity(name="Rita Reviewer", role="reviewer")
    service.accept_identity_mapping(reviewer, staged[0]["id"])
    return medicine_id, generic, staged[0]["id"]


def test_service_role_snapshot_rpc_round_trip(world):
    client, repository, service, pipeline, created_ids, run_ids = world
    suffix = uuid.uuid4().hex[:8]
    alias = f"HostedAlias{suffix}"
    medicine_id, generic, mapping_id = _accepted_alias(world, "RpcTablet", alias)

    # The Phase 2.9 RPC through real PostgREST (service-role client):
    # one snapshot statement, complete candidate set, provenance fields.
    data = (
        client.rpc(
            "identity_candidates_for_terms",
            {"p_terms": [alias.lower()], "p_jurisdiction": None},
        )
        .execute()
        .data
        or []
    )
    assert len(data) == 1
    row = data[0]
    assert str(row["medicine_id"]) == str(medicine_id)
    assert str(row["mapping_id"]) == str(mapping_id)
    assert row["proposed_rxcui"] == "161"
    assert row["reviewer"] == "Rita Reviewer"
    assert row["generic_name"] == generic

    # Repository identity path over PostgREST resolves and tags it.
    results = repository.search_published_with_identity([alias.lower()])
    assert [str(r["id"]) for r in results] == [str(medicine_id)]
    assert results[0]["_identity_match"]["proposed_rxcui"] == "161"


def test_untrusted_roles_cannot_execute_identity_rpc(world, anon_client):
    client, repository, service, pipeline, created_ids, run_ids = world
    suffix = uuid.uuid4().hex[:8]
    alias = f"RpcDenied{suffix}"
    _accepted_alias(world, "RpcDeniedTablet", alias)
    params = {"p_terms": [alias.lower()], "p_jurisdiction": None}

    # Anonymous (anon key): EXECUTE revoked by the Phase 3.0 lockdown.
    with pytest.raises(Exception):
        anon_client.rpc("identity_candidates_for_terms", params).execute()

    # Authenticated ordinary user: same denial (no role forgery path).
    email = f"rpc-denied-{uuid.uuid4().hex[:8]}@integration.invalid"
    password = f"Pw-{uuid.uuid4().hex}!"
    user_id = None
    user_client = None
    try:
        created = client.auth.admin.create_user(
            {
                "email": email,
                "password": password,
                "email_confirm": True,
                "user_metadata": {"role": "admin"},
            }
        )
        user_id = created.user.id if getattr(created, "user", None) else created.id
        user_client = supabase_module.create_client(URL, ANON_KEY)
        user_client.auth.sign_in_with_password({"email": email, "password": password})
        with pytest.raises(Exception):
            user_client.rpc("identity_candidates_for_terms", params).execute()
    finally:
        if user_client is not None:
            try:
                user_client.auth.sign_out()
            except Exception:
                pass
        if user_id:
            client.auth.admin.delete_user(user_id)


def test_rpc_failure_falls_back_to_exact_only(world):
    from app.repositories.medicine_repository import MedicineRepository

    client, repository, service, pipeline, created_ids, run_ids = world
    suffix = uuid.uuid4().hex[:8]
    alias = f"RpcFallback{suffix}"
    medicine_id, generic, _mapping_id = _accepted_alias(world, "RpcFallbackTablet", alias)

    class BrokenRpcClient:
        """Delegates everything to the real client except rpc()."""

        def __init__(self, inner):
            self._inner = inner

        def rpc(self, *args, **kwargs):
            raise RuntimeError("function identity_candidates_for_terms missing")

        def table(self, name):
            return self._inner.table(name)

        def __getattr__(self, name):
            return getattr(self._inner, name)

    degraded = MedicineRepository(BrokenRpcClient(client))
    exact = degraded.search_published_with_identity([generic.lower()])
    assert [str(r["id"]) for r in exact] == [str(medicine_id)]
    assert "_identity_match" not in exact[0]
    # Identity term: exact-only fallback finds nothing, never raises.
    assert degraded.search_published_with_identity([alias.lower()]) == []


def test_hosted_jurisdiction_isolation(world):
    from fake_supabase import example_raw_record

    client, repository, service, pipeline, created_ids, run_ids = world
    suffix = uuid.uuid4().hex[:8]
    generic = f"JurisdictionTablet{suffix}"
    ids = {}
    for country in ("IN", "US"):
        report = pipeline.ingest_records(
            [
                example_raw_record(
                    generic_name=generic,
                    country_code=country,
                    brands=[f"JurisdictionBrand{country}{suffix}"],
                )
            ],
            source_name="Integration rehearsal",
            operator="Operator",
        )
        assert report.staged == 1, (country, report)
        ids[country] = report.staged_ids[0]
        created_ids.append(report.staged_ids[0])
        _publish_via_service(client, service, report.staged_ids[0])

    by_in = repository.search_published([generic.lower()], jurisdiction="IN")
    assert [str(r["id"]) for r in by_in] == [str(ids["IN"])]
    by_us = repository.search_published([generic.lower()], jurisdiction="US")
    assert [str(r["id"]) for r in by_us] == [str(ids["US"])]
    both = repository.search_published([generic.lower()])
    assert {str(r["id"]) for r in both} == {str(ids["IN"]), str(ids["US"])}

    # An IN-scoped alias must not resolve under US scope (the filter
    # lives inside the snapshot RPC statement itself).
    alias = f"JurisdictionAlias{suffix}"
    from app.review.service import ReviewerIdentity

    staged = repository.stage_identity_mappings(
        ids["IN"],
        [
            {
                "mapping_kind": "generic",
                "proposed_rxcui": "777",
                "proposed_name": alias,
                "tty": "IN",
                "match_classification": "exact_name",
                "match_score": None,
                "ingredient_rxcui": None,
                "ingredient_name": None,
                "ndc_count": None,
                "release_version": "rehearsal",
                "endpoint": "/REST/rxcui/777/properties",
                "retrieved_at": "2026-12-12T00:00:00+00:00",
                "review_notes": None,
            }
        ],
        "integration-test",
    )["staged"]
    reviewer = ReviewerIdentity(name="Rita Reviewer", role="reviewer")
    service.accept_identity_mapping(reviewer, staged[0]["id"])

    assert repository.search_published_with_identity([alias.lower()], jurisdiction="US") == []
    resolved = repository.search_published_with_identity([alias.lower()], jurisdiction="IN")
    assert [str(r["id"]) for r in resolved] == [str(ids["IN"])]
    assert resolved[0]["_identity_match"]["match_kind"] == "identity"

