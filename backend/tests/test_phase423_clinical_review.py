"""Phase 4.23 focused tests: DailyMed registration, transactional staging,
evidence-level dedupe, salt classifier, hosted clinical review, and
publication gates.

Synthetic fixtures only (in-memory client + disposable-PostgreSQL-gated
API tests). Nothing here touches production or real documents.
"""

import dataclasses
import hashlib
import os
import uuid
from pathlib import Path

import pytest

from app.ingestion.acquisition import (
    MATCH_EXACT,
    MATCH_NONE,
    MATCH_SALT_VARIANT,
    classify_ingredient_match,
    evaluate_acquisition,
    ingredient_identity_match,
)
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.provenance import build_extraction_provenance
from app.ingestion.source_registry import get_source
from app.ingestion.validator import validate_record
from app.repositories.medicine_repository import MedicineRepository

from fake_supabase import InMemorySupabaseClient

ROOT = Path(__file__).resolve().parents[2]
SHA_A = hashlib.sha256(b"synthetic-phase423-spl-a").hexdigest()
SHA_B = hashlib.sha256(b"synthetic-phase423-spl-b").hexdigest()
SHA_C = hashlib.sha256(b"synthetic-phase423-spl-c").hexdigest()


def _pipeline():
    client = InMemorySupabaseClient()
    return client, IngestionPipeline(MedicineRepository(client))


def _us_record(setid="setid-a", sha=SHA_A, claims=None):
    return {
        "generic_name": "Examplecin",
        "manufacturer": "Example Laboratories (synthetic)",
        "strength": "500 mg",
        "dosage_form": "Tablet",
        "route": "oral",
        "country_code": "US",
        "regulatory_status": "unknown",
        "ingredients": [{"name": "examplecin", "strength": "500 mg"}],
        "sources": [{
            "title": f"Synthetic SPL demo {setid}",
            "url": f"https://example.invalid/{setid}.xml",
            "source_type": "official_label",
            "publisher": "US National Library of Medicine (DailyMed)",
            "reference_identifier": setid,
            "data_version": 3,
            "accessed_at": "2026-12-13",
            "jurisdiction": "US",
            "source_hash": sha,
            "licence_status": "permitted",
            "extraction": build_extraction_provenance(
                source_id="dailymed_spl", document_sha256=sha,
                locator=f"Synthetic SPL setid {setid}",
                original_text=f"Synthetic SPL title {setid}",
                jurisdiction="US", extraction_run_id=f"synthetic-{setid}",
                extracted_at="2026-12-13T00:00:00+00:00",
            ),
        }],
        "claims": claims if claims is not None else [{
            "claim_type": "indication",
            "text": "Synthetic fixture indication text.",
            "source_index": 0,
            "jurisdiction": "US",
            "evidence_locator": f"Synthetic SPL section {setid} indication",
            "document_sha256": sha,
            "parser_name": "dailymed_spl",
            "parser_version": "1.1.0",
            "extraction_run_id": f"synthetic-{setid}",
            "evidence_classification": "direct_extraction",
        }],
    }


def _claim(claim_type, text, setid, sha):
    return {
        "claim_type": claim_type,
        "text": text,
        "source_index": 0,
        "jurisdiction": "US",
        "evidence_locator": f"Synthetic SPL section {setid} {claim_type}",
        "document_sha256": sha,
        "parser_name": "dailymed_spl",
        "parser_version": "1.1.0",
        "extraction_run_id": f"synthetic-{setid}",
        "evidence_classification": "direct_extraction",
    }


def _staged(record=None):
    staged, errors = validate_record(record or _us_record())
    assert errors == [], errors
    return staged


def _seed_artifact(client, sha=SHA_A, **overrides):
    row = {
        "id": str(uuid.uuid4()),
        "source_id": "dailymed_spl",
        "status": "verified",
        "lifecycle_status": "active",
        "jurisdiction": "US",
        "sha256": sha,
    }
    row.update(overrides)
    client.tables.setdefault("evidence_artifacts", []).append(row)
    return row["id"]


# -- §2 registration + acquisition ----------------------------------------------


def test_dailymed_registered_us_permission_required():
    definition = get_source("dailymed_spl")
    assert definition.jurisdiction == "US"
    assert definition.usage == "permission_required"
    assert definition.source_type == "official_label"


def test_dailymed_acquisition_requires_recorded_permitted_decisions():
    for scope in ("store", "extract"):
        blocked = evaluate_acquisition("dailymed_spl", scope=scope)
        assert blocked.allowed is False
        assert "licence_not_permitted" in blocked.blockers
        assert blocked.jurisdiction == "US"
        for decision_value in ("deferred", "not_permitted", "permitted_with_restrictions"):
            refused = evaluate_acquisition(
                "dailymed_spl", scope=scope, latest_licence_decision=decision_value
            )
            assert refused.allowed is False, (scope, decision_value)
        allowed = evaluate_acquisition(
            "dailymed_spl", scope=scope, latest_licence_decision="permitted"
        )
        assert allowed.allowed is True


def test_dailymed_jurisdiction_never_rewritten_to_in():
    decision = evaluate_acquisition(
        "dailymed_spl", scope="store", latest_licence_decision="permitted",
        document_jurisdiction="IN",
    )
    assert decision.allowed is False
    assert decision.jurisdiction == "US"
    assert "jurisdiction_mismatch" in decision.blockers


def test_phase423_migration_text_declares_registration_and_backfill():
    sql = (
        ROOT / "supabase/migrations/20261212310000_phase423_dailymed_registration.sql"
    ).read_text(encoding="utf-8")
    for needle in ("dailymed_spl", "permission_required", "source_assigned",
                   "claim_deferred", "parser_name = 'dailymed_spl'"):
        assert needle in sql, needle
    # B7 tombstone hash must stay unmatched (source_id NULL by design).
    assert "2dfe898f53119c2321d02facfe062fde259ab0a0739fd2d960a932752c384fdf" not in sql


# -- §5 salt classifier ------------------------------------------------------------


def test_salt_classifier_exact_salt_variant_and_no_match():
    exact = classify_ingredient_match("IBUPROFEN", ["ibuprofen"])
    assert exact.classification == MATCH_EXACT
    assert exact.salt_tokens == ()

    cetirizine = classify_ingredient_match("CETIRIZINE HYDROCHLORIDE", ["cetirizine"])
    assert cetirizine.classification == MATCH_SALT_VARIANT
    assert "hydrochloride" in cetirizine.salt_tokens
    # Original SPL expression preserved verbatim for the human reviewer.
    assert cetirizine.spl_ingredient_name == "CETIRIZINE HYDROCHLORIDE"
    assert cetirizine.matched_candidate == "cetirizine"

    atorvastatin = classify_ingredient_match(
        "ATORVASTATIN CALCIUM TRIHYDRATE", ["atorvastatin"]
    )
    assert atorvastatin.classification == MATCH_SALT_VARIANT
    assert set(atorvastatin.salt_tokens) == {"calcium", "trihydrate"}

    none = classify_ingredient_match("ASPIRIN", ["paracetamol"])
    assert none.classification == MATCH_NONE
    assert none.matched_candidate is None

    assert classify_ingredient_match(None, ["ibuprofen"]).classification == MATCH_NONE
    assert classify_ingredient_match("  ", ["ibuprofen"]).classification == MATCH_NONE


def test_salt_variant_never_auto_attaches():
    # Strict association (existing Phase 4.22 contract) is unchanged.
    assert ingredient_identity_match("CETIRIZINE HYDROCHLORIDE", ["cetirizine"]) is False
    assert ingredient_identity_match("ATORVASTATIN CALCIUM", ["atorvastatin"]) is False
    assert ingredient_identity_match("IBUPROFEN", ["ibuprofen"]) is True


# -- §3 pre-insert validation --------------------------------------------------------


def test_stage_unknown_source_blocked_before_any_write():
    client, _pipeline_obj = _pipeline()
    repo = MedicineRepository(client)
    staged = _staged()
    bad_source = dataclasses.replace(staged.sources[0], source_id="bogus_source")
    staged = dataclasses.replace(staged, sources=(bad_source,))
    with pytest.raises(ValueError, match="not a registered source"):
        repo.stage_record(staged)
    assert client.tables.get("medicines", []) == []
    assert client.tables.get("medicine_sources", []) == []


def test_stage_jurisdiction_mismatch_blocked():
    client, _pipeline_obj = _pipeline()
    repo = MedicineRepository(client)
    staged = _staged()
    bad_source = dataclasses.replace(staged.sources[0], jurisdiction="IN")
    staged = dataclasses.replace(staged, sources=(bad_source,))
    with pytest.raises(ValueError, match="registered jurisdiction"):
        repo.stage_record(staged)
    assert client.tables.get("medicines", []) == []


def test_stage_missing_licence_blocked():
    client, _pipeline_obj = _pipeline()
    repo = MedicineRepository(client)
    client.tables["source_licence_decisions"] = [
        row for row in client.tables["source_licence_decisions"]
        if row["source_id"] != "dailymed_spl"
    ]
    with pytest.raises(ValueError, match="licence scope store"):
        repo.stage_record(_staged())
    assert client.tables.get("medicines", []) == []


def test_stage_superseded_licence_blocked():
    client, _pipeline_obj = _pipeline()
    repo = MedicineRepository(client)
    client.tables["source_licence_decisions"].append({
        "id": str(uuid.uuid4()),
        "source_id": "dailymed_spl",
        "scope": "extract",
        "decision": "not_permitted",
        "evidence_reference": "synthetic superseding decision",
        "reason": "Synthetic fixture.",
        "restrictions": None,
        "reviewer_id": None,
        "created_at": "2027-01-01T00:00:00+00:00",
    })
    with pytest.raises(ValueError, match="licence scope extract"):
        repo.stage_record(_staged())
    assert client.tables.get("medicines", []) == []


def test_stage_unknown_licence_decision_id_blocked():
    client, _pipeline_obj = _pipeline()
    repo = MedicineRepository(client)
    staged = _staged()
    bad_source = dataclasses.replace(
        staged.sources[0], licence_decision_id=str(uuid.uuid4())
    )
    staged = dataclasses.replace(staged, sources=(bad_source,))
    with pytest.raises(ValueError, match="licence_decision_id does not exist"):
        repo.stage_record(staged)
    assert client.tables.get("medicines", []) == []


def test_stage_valid_artifact_reference_accepted():
    client, _pipeline_obj = _pipeline()
    repo = MedicineRepository(client)
    artifact_id = _seed_artifact(client)
    staged = _staged()
    source = dataclasses.replace(staged.sources[0], artifact_id=artifact_id)
    staged = dataclasses.replace(staged, sources=(source,))
    medicine_id = repo.stage_record(staged)
    assert client.tables["medicines"][0]["id"] == medicine_id
    assert client.tables["medicine_sources"][0]["artifact_id"] == artifact_id


def test_stage_invalid_and_mismatched_artifact_blocked():
    client, _pipeline_obj = _pipeline()
    repo = MedicineRepository(client)
    staged = _staged()
    missing = dataclasses.replace(
        staged, sources=(dataclasses.replace(staged.sources[0], artifact_id=str(uuid.uuid4())),)
    )
    with pytest.raises(ValueError, match="was not found"):
        repo.stage_record(missing)

    seeded = _seed_artifact(client, sha=SHA_B)  # staging source hash is SHA_A
    mismatched = dataclasses.replace(
        staged, sources=(dataclasses.replace(staged.sources[0], artifact_id=seeded),)
    )
    with pytest.raises(ValueError, match="does not match artifact sha256"):
        repo.stage_record(mismatched)
    assert client.tables.get("medicines", []) == []


def test_stage_claim_jurisdiction_and_index_mismatch_blocked():
    client, _pipeline_obj = _pipeline()
    repo = MedicineRepository(client)
    staged = _staged()
    bad_claim = dataclasses.replace(
        staged, claims=(dataclasses.replace(staged.claims[0], jurisdiction="IN"),)
    )
    with pytest.raises(ValueError, match="does not match source jurisdiction"):
        repo.stage_record(bad_claim)

    bad_index = dataclasses.replace(
        staged, claims=(dataclasses.replace(staged.claims[0], source_index=5),)
    )
    with pytest.raises(ValueError, match="out of range"):
        repo.stage_record(bad_index)
    assert client.tables.get("medicines", []) == []


# -- §3 compensating rollback ---------------------------------------------------------


def test_stage_midway_failure_rolls_back_and_retry_succeeds():
    client, _pipeline_obj = _pipeline()
    repo = MedicineRepository(client)
    staged = _staged()
    original_table = client.table

    def flaky_table(name):
        query = original_table(name)
        if name == "medicine_claims":
            def boom():
                raise RuntimeError("synthetic midway failure")
            query.execute = boom
        return query

    client.table = flaky_table
    with pytest.raises(RuntimeError, match="synthetic midway failure"):
        repo.stage_record(staged)
    # No orphans: medicine, links, sources, claims, created ingredient all gone.
    for table in ("medicines", "medicine_sources", "medicine_claims",
                  "medicine_brands", "medicine_ingredients", "ingredients"):
        assert client.tables.get(table, []) == [], table

    client.table = original_table
    medicine_id = repo.stage_record(staged)
    assert client.tables["medicines"][0]["id"] == medicine_id
    assert len(client.tables["medicine_sources"]) == 1
    assert len(client.tables["medicine_claims"]) == 1


# -- §4 evidence-level dedupe -----------------------------------------------------------


def test_second_document_attaches_distinct_evidence_idempotently():
    client, pipeline = _pipeline()
    first = _us_record(setid="setid-a", sha=SHA_A, claims=[
        _claim("indication", "Synthetic fixture indication text.", "setid-a", SHA_A),
        _claim("storage", "Synthetic fixture storage text.", "setid-a", SHA_A),
    ])
    report1 = pipeline.ingest_records([first], source_name="Synthetic SPL A", operator="T")
    assert (report1.staged, report1.rejected) == (1, 0)

    second = _us_record(setid="setid-b", sha=SHA_B, claims=[
        # Same indication text from a distinct document/version: supporting
        # evidence that must be retained under its own source row.
        _claim("indication", "Synthetic fixture indication text.", "setid-b", SHA_B),
        _claim("warning", "Synthetic fixture warning text.", "setid-b", SHA_B),
    ])
    report2 = pipeline.ingest_records([second], source_name="Synthetic SPL B", operator="T")
    assert (report2.staged, report2.duplicates) == (0, 1)
    assert (report2.sources_attached, report2.claims_attached) == (1, 2)
    # Still one medicine identity; two source documents; four claims.
    assert len(client.tables["medicines"]) == 1
    assert len(client.tables["medicine_sources"]) == 2
    assert len(client.tables["medicine_claims"]) == 4
    indication_sources = {
        c["source_id"] for c in client.tables["medicine_claims"]
        if c["claim_type"] == "indication"
    }
    assert len(indication_sources) == 2
    assert all(
        c["verification_status"] == "pending_review" and not c["is_verified"]
        for c in client.tables["medicine_claims"]
    )

    # Re-ingesting the identical document attaches nothing (idempotent).
    report3 = pipeline.ingest_records(
        [_us_record(setid="setid-b", sha=SHA_B, claims=[
            _claim("indication", "Synthetic fixture indication text.", "setid-b", SHA_B),
            _claim("warning", "Synthetic fixture warning text.", "setid-b", SHA_B),
        ])],
        source_name="Synthetic SPL B repeat", operator="T",
    )
    assert (report3.duplicates, report3.sources_attached, report3.claims_attached) == (1, 0, 0)
    assert len(client.tables["medicine_sources"]) == 2
    assert len(client.tables["medicine_claims"]) == 4

    # Attach is audited exactly once (the no-op re-ingest wrote no audit).
    actions = [row["action"] for row in client.tables.get("medicine_audit_log", [])]
    assert actions.count("source_added") == 1


def test_conflicting_claim_texts_are_both_retained_pending():
    client, pipeline = _pipeline()
    pipeline.ingest_records([_us_record(setid="setid-a", sha=SHA_A)], source_name="Synthetic", operator="T")
    conflicting = _us_record(setid="setid-c", sha=SHA_C, claims=[
        _claim("indication", "Synthetic conflicting indication text.", "setid-c", SHA_C),
    ])
    report = pipeline.ingest_records([conflicting], source_name="Synthetic C", operator="T")
    assert report.claims_attached == 1
    texts = {c["claim_text"] for c in client.tables["medicine_claims"]}
    assert texts == {
        "Synthetic fixture indication text.",
        "Synthetic conflicting indication text.",
    }
    assert all(c["verification_status"] == "pending_review" for c in client.tables["medicine_claims"])


# -- §8 publication gates -----------------------------------------------------------------


def test_extraction_alone_is_not_publishable_and_publisher_cannot_bypass():
    client, pipeline = _pipeline()
    repo = pipeline._repository
    pipeline.ingest_records([_us_record()], source_name="Synthetic SPL", operator="T")
    med_id = client.tables["medicines"][0]["id"]
    with pytest.raises(ValueError):
        repo.publish_medicine(med_id, "PublisherOperator")
    with pytest.raises(ValueError, match="no verified claim"):
        repo.verify_medicine(med_id, "Reviewer")


def test_claim_verification_alone_does_not_bypass_source_or_publisher():
    client, pipeline = _pipeline()
    repo = pipeline._repository
    pipeline.ingest_records([_us_record()], source_name="Synthetic SPL", operator="T")
    med_id = client.tables["medicines"][0]["id"]
    claim_id = client.tables["medicine_claims"][0]["id"]
    source_id = client.tables["medicine_sources"][0]["id"]

    repo.verify_claim(claim_id, "ClinicalReviewer")
    # Source still unverified: medicine verification and publication block.
    with pytest.raises(ValueError):
        repo.publish_medicine(med_id, "PublisherOperator")
    with pytest.raises(ValueError):
        repo.verify_medicine(med_id, "ClinicalReviewer")

    repo.verify_source(source_id, "ClinicalReviewer")
    repo.verify_medicine(med_id, "ClinicalReviewer")
    # Only now may the separate publisher step run (synthetic chain only).
    assert client.tables["medicines"][0]["is_published"] is False
    published = repo.publish_medicine(med_id, "PublisherOperator")
    assert published["is_published"] is True


def test_undecided_attached_claim_blocks_publication():
    client, pipeline = _pipeline()
    repo = pipeline._repository
    pipeline.ingest_records([_us_record(setid="setid-a", sha=SHA_A)], source_name="Synthetic", operator="T")
    second = _us_record(setid="setid-b", sha=SHA_B, claims=[
        _claim("warning", "Synthetic fixture warning text.", "setid-b", SHA_B),
    ])
    pipeline.ingest_records([second], source_name="Synthetic B", operator="T")
    med_id = client.tables["medicines"][0]["id"]
    # Verify everything except the newly attached warning claim.
    for source in client.tables["medicine_sources"]:
        repo.verify_source(source["id"], "Reviewer")
    for claim in client.tables["medicine_claims"]:
        if claim["claim_type"] != "warning":
            repo.verify_claim(claim["id"], "Reviewer")
    with pytest.raises(ValueError, match="undecided"):
        repo.verify_medicine(med_id, "Reviewer")


def test_foreign_evidence_never_satisfies_indian_publication():
    client, pipeline = _pipeline()
    repo = pipeline._repository
    record = _us_record()
    record["country_code"] = "IN"  # caller tries to reframe US evidence as Indian
    record["sources"][0]["extraction"] = dict(
        record["sources"][0]["extraction"], jurisdiction="US"
    )
    report = pipeline.ingest_records([record], source_name="Synthetic", operator="T")
    assert report.staged == 1
    med = client.tables["medicines"][0]
    assert med["country_code"] == "IN"
    assert med["regulatory_status"] == "unknown"  # never Indian approval
    repo.verify_source(client.tables["medicine_sources"][0]["id"], "Reviewer")
    repo.verify_claim(client.tables["medicine_claims"][0]["id"], "Reviewer")
    with pytest.raises(ValueError, match="jurisdiction"):
        repo.verify_medicine(med["id"], "Reviewer")


def test_dosage_claim_type_unrepresentable_even_with_evidence():
    record = _us_record(claims=[{
        "claim_type": "dosage",
        "text": "Synthetic dosage fixture text.",
        "source_index": 0,
        "evidence_locator": "Synthetic section",
        "document_sha256": SHA_A,
        "evidence_classification": "direct_extraction",
    }])
    _staged_obj, errors = validate_record(record)
    assert errors and any("dosage" in e for e in errors)


# -- §6 hosted clinical review API (disposable PostgreSQL only) ---------------------------

API_DSN = os.environ.get("MEDIMIND_ADMIN_TEST_DATABASE_URL")
API_ORIGIN = {"Origin": "http://localhost:5173"}
API_SUPER_PW = "SuperAdmin-Horse-9!"
API_USER_PW = "Reviewer-Horse-9!"


@pytest.fixture(scope="module")
def clinical_service():
    if not API_DSN:
        pytest.skip("MEDIMIND_ADMIN_TEST_DATABASE_URL not set (disposable PostgreSQL required)")
    import psycopg

    from app.admin.service import AdminAuthService

    with psycopg.connect(API_DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "do $$ begin"
                " if not exists (select 1 from pg_roles where rolname='anon') then create role anon nologin; end if;"
                " if not exists (select 1 from pg_roles where rolname='authenticated') then create role authenticated nologin; end if;"
                " if not exists (select 1 from pg_roles where rolname='service_role') then create role service_role nologin bypassrls; end if;"
                " end $$"
            )
            cur.execute("create extension if not exists pgcrypto")
            cur.execute("create extension if not exists pg_trgm")
            cur.execute("create schema if not exists auth")
            cur.execute("create table if not exists auth.users (id uuid primary key)")
            cur.execute(
                "create or replace function auth.uid() returns uuid language sql immutable as $$ select null::uuid $$"
            )
            cur.execute(
                "select tablename from pg_tables where schemaname='public'"
            )
            tables = [r[0] for r in cur.fetchall()]
            if tables:
                cur.execute(
                    "drop table if exists "
                    + ", ".join("public." + t for t in tables)
                    + " cascade"
                )
            for fn in ("evidence_artifact_events_append_only",
                       "medicine_sources_provenance_immutable",
                       "admin_audit_logs_append_only",
                       "admin_review_decisions_append_only",
                       "source_licence_decisions_append_only"):
                cur.execute(f"drop function if exists public.{fn}() cascade")
            # Apply the full migration chain in order (mirrors the
            # disposable rehearsal; later migrations depend on earlier
            # constraints/columns across the whole chain).
            for path in sorted((ROOT / "supabase" / "migrations").glob("*.sql")):
                cur.execute(path.read_text(encoding="utf-8"))
    return AdminAuthService(API_DSN)


def _reset_clinical_db():
    """Function-scoped reset, invoked only by the API client fixture so
    the pure unit tests above never depend on a database."""
    import psycopg

    from app.ingestion.source_registry import list_sources

    with psycopg.connect(API_DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "truncate public.evidence_artifact_events, public.evidence_artifact_links,"
                " public.evidence_artifacts, public.source_licence_decisions,"
                " public.admin_review_decisions, public.admin_review_items,"
                " public.admin_sessions, public.admin_password_reset_tokens,"
                " public.admin_invitations, public.admin_user_roles,"
                " public.admin_users, public.admin_audit_logs cascade"
            )
            cur.execute("truncate public.medicines cascade")
            for d in list_sources():
                cur.execute(
                    "insert into public.sources"
                    " (source_id, display_name, publisher, jurisdiction, source_type,"
                    "  usage, licence_basis, formats, homepage, canonical_url, notes)"
                    " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
                    " on conflict (source_id) do nothing",
                    (d.source_id, d.display_name, d.publisher, d.jurisdiction,
                     d.source_type, d.usage, d.licence_basis, list(d.formats),
                     d.homepage, d.homepage, d.notes),
                )


@pytest.fixture()
def clinical_client(clinical_service):
    if not API_DSN:
        pytest.skip("MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
    _reset_clinical_db()
    from fastapi.testclient import TestClient

    from app.admin.clinical_router import get_clinical_service
    from app.admin.router import get_admin_service
    from app.admin.clinical_service import ClinicalReviewService
    from app.main import app

    app.dependency_overrides[get_admin_service] = lambda: clinical_service
    app.dependency_overrides[get_clinical_service] = lambda: ClinicalReviewService(API_DSN)
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_admin_service, None)
        app.dependency_overrides.pop(get_clinical_service, None)


def _api_login(client, email, password):
    resp = client.post(
        "/api/admin/auth/login", json={"email": email, "password": password}, headers=API_ORIGIN
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _api_invite(root_client, email, role):
    from fastapi.testclient import TestClient

    from app.main import app

    root_me = root_client.get("/api/admin/auth/me")
    assert root_me.status_code == 200, root_me.text
    created = root_client.post(
        "/api/admin/auth/invitations", json={"email": email, "roles": [role]},
        headers={**API_ORIGIN, "X-CSRF-Token": root_me.json()["csrf_token"]},
    )
    assert created.status_code == 201, created.text
    fresh = TestClient(app)
    accepted = fresh.post(
        "/api/admin/auth/accept-invitation",
        json={"email": email, "token": created.json()["invitation_token"], "password": API_USER_PW},
        headers=API_ORIGIN,
    )
    assert accepted.status_code == 200, accepted.text
    return fresh, _api_login(fresh, email, API_USER_PW)


def _api_actors(clinical_client, clinical_service):
    clinical_service.bootstrap_first_super_admin("root@example.org", API_SUPER_PW, "Root")
    root_me = _api_login(clinical_client, "root@example.org", API_SUPER_PW)
    clinician_client, clinician_me = _api_invite(
        clinical_client, "clinician@example.org", "Clinical Reviewer"
    )
    data_client, data_me = _api_invite(
        clinical_client, "data423@example.org", "Data Reviewer"
    )
    return {
        "root": (clinical_client, root_me),
        "clinician": (clinician_client, clinician_me),
        "data": (data_client, data_me),
    }


def _api_seed_claim(with_evidence=True):
    import psycopg

    suffix = uuid.uuid4().hex[:8]
    generic = f"Syntheticclin{suffix}"
    with psycopg.connect(API_DSN) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "insert into public.medicines"
                " (generic_name, normalized_name, country_code, regulatory_status,"
                "  verification_status, is_published)"
                " values (%s, %s, 'US', 'unknown', 'pending_review', false) returning id",
                (generic, generic.lower()),
            )
            medicine_id = str(cur.fetchone()[0])
            cur.execute(
                "insert into public.medicine_sources"
                " (medicine_id, title, url, source_type, publisher, jurisdiction,"
                "  source_hash, licence_status, verification_status, source_id,"
                "  reference_identifier, data_version, parser_name, parser_version,"
                "  extraction_run_id)"
                " values (%s,'Synthetic SPL demo','https://example.invalid/spl.xml',"
                "  'official_label','US National Library of Medicine (DailyMed)','US',"
                "  %s,'permitted','pending_review','dailymed_spl','synthetic-setid',3,"
                "  'dailymed_spl','1.1.0','synthetic-run') returning id",
                (medicine_id, SHA_A),
            )
            source_id = str(cur.fetchone()[0])
            cur.execute(
                "insert into public.medicine_claims"
                " (medicine_id, source_id, claim_type, claim_text, jurisdiction,"
                "  verification_status, is_verified, evidence_locator, document_sha256,"
                "  parser_name, parser_version, extraction_run_id, evidence_classification)"
                " values (%s,%s,'indication','Synthetic fixture indication text.','US',"
                "  'pending_review',false,%s,%s,%s,%s,%s,'direct_extraction') returning id",
                (
                    medicine_id, source_id,
                    "Synthetic SPL section indication",
                    SHA_A if with_evidence else None,
                    "dailymed_spl" if with_evidence else None,
                    "1.1.0" if with_evidence else None,
                    "synthetic-run" if with_evidence else None,
                ),
            )
            claim_id = str(cur.fetchone()[0])
        conn.commit()
    return claim_id


def _api_sql(statement, params=()):
    import psycopg

    with psycopg.connect(API_DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(statement, params)
            return cur.fetchall() if cur.description else []


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_clinical_api_anonymous_and_permission_gates(clinical_client, clinical_service):
    from fastapi.testclient import TestClient

    from app.main import app

    # Anonymous check must use a fresh client (the shared fixture client
    # receives session cookies when the actors below log in).
    assert TestClient(app).get("/api/admin/clinical/claims").status_code == 401

    actors = _api_actors(clinical_client, clinical_service)
    claim_id = _api_seed_claim()

    data_client, _data_me = actors["data"]
    listed = data_client.get("/api/admin/clinical/claims")
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1

    me = data_client.get("/api/admin/auth/me").json()
    refused = data_client.post(
        f"/api/admin/clinical/claims/{claim_id}/decision",
        json={"decision": "defer", "reason": "synthetic"},
        headers={**API_ORIGIN, "X-CSRF-Token": me["csrf_token"]},
    )
    assert refused.status_code == 403, refused.text


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_clinical_api_defer_keeps_pending_and_audits(clinical_client, clinical_service):
    actors = _api_actors(clinical_client, clinical_service)
    claim_id = _api_seed_claim()
    clinician_client, _me = actors["clinician"]
    me = clinician_client.get("/api/admin/auth/me").json()
    resp = clinician_client.post(
        f"/api/admin/clinical/claims/{claim_id}/decision",
        json={"decision": "defer", "reason": "Synthetic fidelity check only; awaiting independent review."},
        headers={**API_ORIGIN, "X-CSRF-Token": me["csrf_token"]},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "pending_review"
    assert body["is_verified"] is False
    assert body["reviewer"] == "clinician@example.org"
    rows = _api_sql(
        "select action, actor from public.medicine_audit_log"
        " where medicine_id in (select medicine_id from public.medicine_claims where id=%s)"
        " and action='claim_deferred'",
        (claim_id,),
    )
    assert rows == [("claim_deferred", "clinician@example.org")]
    audit = _api_sql(
        "select event_type from public.admin_audit_logs where target_id=%s", (claim_id,)
    )
    assert audit == [("clinical_claim_decision",)]


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_clinical_api_verify_requires_traceability_then_immutable(
    clinical_client, clinical_service
):
    actors = _api_actors(clinical_client, clinical_service)
    clinician_client, _me = actors["clinician"]
    me = clinician_client.get("/api/admin/auth/me").json()
    headers = {**API_ORIGIN, "X-CSRF-Token": me["csrf_token"]}

    untraceable_id = _api_seed_claim(with_evidence=False)
    refused = clinician_client.post(
        f"/api/admin/clinical/claims/{untraceable_id}/decision",
        json={"decision": "verify"}, headers=headers,
    )
    assert refused.status_code == 422, refused.text

    claim_id = _api_seed_claim(with_evidence=True)
    # Phase 4.27: verify now also requires a rationale at the API level.
    no_reason = clinician_client.post(
        f"/api/admin/clinical/claims/{claim_id}/decision",
        json={"decision": "verify"}, headers=headers,
    )
    assert no_reason.status_code == 422, no_reason.text
    verified = clinician_client.post(
        f"/api/admin/clinical/claims/{claim_id}/decision",
        json={"decision": "verify", "reason": "synthetic fidelity verified"}, headers=headers,
    )
    assert verified.status_code == 200, verified.text
    assert verified.json()["status"] == "verified"
    assert verified.json()["is_verified"] is True

    again = clinician_client.post(
        f"/api/admin/clinical/claims/{claim_id}/decision",
        json={"decision": "reject", "reason": "synthetic"}, headers=headers,
    )
    assert again.status_code == 409, again.text


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_clinical_api_reject_requires_reason_and_detail_chain(
    clinical_client, clinical_service
):
    actors = _api_actors(clinical_client, clinical_service)
    clinician_client, _me = actors["clinician"]
    me = clinician_client.get("/api/admin/auth/me").json()
    claim_id = _api_seed_claim()

    no_reason = clinician_client.post(
        f"/api/admin/clinical/claims/{claim_id}/decision",
        json={"decision": "reject"},
        headers={**API_ORIGIN, "X-CSRF-Token": me["csrf_token"]},
    )
    assert no_reason.status_code == 422, no_reason.text

    detail = clinician_client.get(f"/api/admin/clinical/claims/{claim_id}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["claim"]["evidence_locator"] == "Synthetic SPL section indication"
    assert body["claim"]["registered_source_id"] == "dailymed_spl"
    assert body["claim"]["source_reference_identifier"] == "synthetic-setid"
    assert len(body["medicine_sources"]) == 1
    assert clinician_client.get(
        "/api/admin/clinical/claims/00000000-0000-0000-0000-000000000000"
    ).status_code == 404
