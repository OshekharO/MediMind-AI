"""Verification tests (2026-12-12 review): provenance, identity, rollback.

Covers: (1) claim-level provenance/reviewer isolation, (2) DailyMed
document identity (SETID/version/effective date/hash), (3) CDSCO
attestation separation, (4) conflict normalization, (5) rollback scope.
Fixtures are synthetic; no network or live database is used.
"""

import hashlib
from pathlib import Path

import pytest

from app.ingestion.adapters.cdsco import CDSCOAdapter
from app.ingestion.adapters.dailymed import DailyMedAdapter
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.validator import validate_record
from app.repositories.medicine_repository import MedicineRepository

from fake_supabase import InMemorySupabaseClient, example_raw_record
from test_adapters import SETID, SPL_XML, _cdsco_submission, _dailymed_adapter

REPO_ROOT = Path(__file__).resolve().parents[2]


def _stage(repo, raw):
    staged, errors = validate_record(raw)
    assert errors == []
    return repo.stage_record(staged)


def _verify_and_publish(repo, client, medicine_id, reviewer="Reviewer"):
    for source in client.tables["medicine_sources"]:
        if source.get("medicine_id") == medicine_id:
            repo.verify_source(source["id"], reviewer)
    for claim in client.tables["medicine_claims"]:
        if claim.get("medicine_id") == medicine_id:
            repo.verify_claim(claim["id"], reviewer)
    repo.verify_medicine(medicine_id, reviewer)
    repo.publish_medicine(medicine_id, "Operator")


# -- 1. claim-level provenance ---------------------------------------------------


def test_verified_source_does_not_auto_verify_claims():
    client = InMemorySupabaseClient()
    repository = MedicineRepository(client)
    medicine_id = _stage(repository, example_raw_record())

    repository.verify_source(client.tables["medicine_sources"][0]["id"], "Reviewer")

    # Source verified; every claim row must remain untouched and unverified.
    for claim in client.tables["medicine_claims"]:
        assert claim["is_verified"] is False
        assert claim["verification_status"] == "pending_review"
        assert claim.get("reviewer") is None
    # Medicine verification still requires an individually verified claim.
    with pytest.raises(ValueError, match="no verified claim"):
        repository.verify_medicine(medicine_id, "Reviewer")


def test_claim_reviewer_and_time_recorded_only_on_claim_verification():
    client = InMemorySupabaseClient()
    repository = MedicineRepository(client)
    medicine_id = _stage(repository, example_raw_record())

    claim_id = client.tables["medicine_claims"][0]["id"]
    repository.verify_claim(claim_id, "Reviewer")

    row = client.tables["medicine_claims"][0]
    assert row["reviewer"] == "Reviewer"
    assert row["reviewed_at"]
    # The other claim is still pending with no reviewer.
    other = client.tables["medicine_claims"][1]
    assert other["is_verified"] is False
    assert other.get("reviewer") is None

    claims = repository.claims_for_medicine(medicine_id)
    reviewed = [c for c in claims if c["is_verified"]]
    assert len(reviewed) == 1
    assert reviewed[0]["reviewer"] == "Reviewer"
    assert reviewed[0]["source"]["title"] == "Example Regulator Label"


def test_provenance_migration_declares_columns():
    sql = (REPO_ROOT / "supabase" / "migrations" / "20261212140000_phase22_provenance.sql").read_text(
        encoding="utf-8"
    )
    for fragment in ("source_hash", "effective_at", "submitted_by", "add column reviewer", "reviewed_at"):
        assert fragment in sql, fragment


# -- 2. DailyMed document identity ----------------------------------------------


def test_dailymed_preserves_setid_version_effective_date_and_hash():
    xml = SPL_XML.replace(
        "<title>EXAMPLEBRAND SPL</title>",
        '<title>EXAMPLEBRAND SPL</title><effectiveTime value="20260115"/>',
    )
    adapter = DailyMedAdapter()
    record, missing = adapter.parse_spl(
        xml, setid=SETID, title="EXAMPLEBRAND tablet", spl_version="3", accessed_at="2026-12-12"
    )

    source = record["sources"][0]
    assert source["reference_identifier"] == SETID
    assert source["data_version"] == 3
    assert source["effective_at"] == "2026-01-15"
    assert source["source_hash"] == hashlib.sha256(xml.encode("utf-8")).hexdigest()
    assert all(entry["field"] != "effective_date" for entry in missing)

    staged, errors = validate_record(record)
    assert errors == []
    assert staged.sources[0].source_hash == source["source_hash"]
    assert staged.sources[0].effective_at == "2026-01-15"


def test_dailymed_hash_changes_with_document_and_missing_effective_date_reported():
    adapter = DailyMedAdapter()
    first, missing_first = adapter.parse_spl(SPL_XML, setid=SETID, title="EXAMPLEBRAND tablet")
    changed = SPL_XML.replace("Store at controlled room temperature.", "Store in a cool dry place.")
    second, _ = adapter.parse_spl(changed, setid=SETID, title="EXAMPLEBRAND tablet")

    assert first["sources"][0]["source_hash"] != second["sources"][0]["source_hash"]
    assert first["sources"][0]["effective_at"] is None
    assert {"setid": SETID, "field": "effective_date"} in missing_first

    # API published_date is the fallback effective date when SPL omits it.
    via_api = _dailymed_adapter().build_records("example")
    assert via_api.records[0]["sources"][0]["effective_at"] == "2026-01-01"


# -- 3. CDSCO attestation separation --------------------------------------------


def test_cdsco_attestation_is_submission_evidence_not_verification():
    client = InMemorySupabaseClient()
    pipeline = IngestionPipeline(MedicineRepository(client))
    result = CDSCOAdapter().build_records([_cdsco_submission()])
    assert result.errors == []

    raw_source = result.records[0]["sources"][0]
    assert raw_source["submitted_by"] == "Operator"
    assert "is_verified" not in raw_source

    report = pipeline.ingest_adapter_result(result, source_name="CDSCO manual", operator="Operator")
    assert report.staged == 1

    source_row = client.tables["medicine_sources"][0]
    assert source_row["submitted_by"] == "Operator"
    assert source_row["reviewer"] is None
    assert source_row["verified_at"] is None
    assert source_row["is_verified"] is False

    claim_row = client.tables["medicine_claims"][0]
    assert claim_row["is_verified"] is False
    assert claim_row.get("reviewer") is None
    assert client.tables["medicines"][0]["verification_status"] == "pending_review"


# -- 4. conflict normalization ----------------------------------------------------


def test_conflict_comparison_detects_percent_difference_but_ignores_case_and_spacing():
    client = InMemorySupabaseClient()
    pipeline = IngestionPipeline(MedicineRepository(client))
    base = example_raw_record()
    base["claims"] = [{"claim_type": "storage", "text": "Apply example 5% cream.", "source_index": 0}]
    pipeline.ingest_records([base], source_name="Example Regulator", operator="Operator")

    dropped_percent = example_raw_record()
    dropped_percent["claims"] = [{"claim_type": "storage", "text": "Apply example 5 cream.", "source_index": 0}]
    report = pipeline.ingest_records([dropped_percent], source_name="Example Regulator", operator="Operator")
    assert (report.duplicates, len(report.conflicts)) == (1, 1)
    assert report.conflicts[0]["existing_texts"] == ["Apply example 5% cream."]

    case_and_spacing_only = example_raw_record()
    case_and_spacing_only["claims"] = [
        {"claim_type": "storage", "text": "apply  EXAMPLE 5%   cream.", "source_index": 0}
    ]
    report = pipeline.ingest_records(
        [case_and_spacing_only], source_name="Example Regulator", operator="Operator"
    )
    assert (report.duplicates, report.conflicts) == (1, [])


def test_conflict_comparison_detects_jurisdiction_mismatch_on_identical_text():
    client = InMemorySupabaseClient()
    pipeline = IngestionPipeline(MedicineRepository(client))
    pipeline.ingest_records([example_raw_record()], source_name="Example Regulator", operator="Operator")

    us_claim = example_raw_record()
    us_claim["claims"][0]["jurisdiction"] = "US"  # same text, foreign jurisdiction
    us_claim["sources"][0]["jurisdiction"] = "US"  # the foreign document itself
    us_claim["claims"] = us_claim["claims"][:1]  # isolate the indication claim
    report = pipeline.ingest_records([us_claim], source_name="Example Regulator", operator="Operator")

    assert (report.duplicates, len(report.conflicts)) == (1, 1)
    conflict = report.conflicts[0]
    assert conflict["kind"] == "jurisdiction_mismatch"
    assert conflict["incoming_jurisdiction"] == "US"
    assert conflict["existing_jurisdictions"] == ["IN"]


def test_strength_identity_distinguishes_percent_from_plain_number():
    client = InMemorySupabaseClient()
    pipeline = IngestionPipeline(MedicineRepository(client))
    report = pipeline.ingest_records(
        [example_raw_record(strength="5%"), example_raw_record(strength="5")],
        source_name="Example Regulator",
        operator="Operator",
    )

    assert (report.staged, report.duplicates) == (2, 0)
    assert {row["strength_normalized"] for row in client.tables["medicines"]} == {"5 %", "5"}


# -- 5. rollback scope ------------------------------------------------------------


def test_rollback_run_never_unpublishes_previously_published_record():
    client = InMemorySupabaseClient()
    repository = MedicineRepository(client)
    pre_published_id = _stage(
        repository, example_raw_record(generic_name="PrePublishedTablet", brands=["PreBrand"])
    )
    _verify_and_publish(repository, client, pre_published_id)

    pipeline = IngestionPipeline(repository)
    report = pipeline.ingest_records(
        [example_raw_record(generic_name="PrePublishedTablet", brands=["PreBrand"]), example_raw_record()],
        source_name="Example Regulator",
        operator="Operator",
    )
    assert (report.staged, report.duplicates) == (1, 1)  # pre-published row seen as duplicate only
    run_id = client.tables["ingestion_runs"][-1]["id"]
    _verify_and_publish(repository, client, report.staged_ids[0])

    assert repository.rollback_run(run_id, actor="Operator") == 1

    # The run's own record is rolled back; the pre-published one is untouched.
    assert repository.search_published(["exampletablet"]) == []
    assert [r["generic_name"] for r in repository.search_published(["prepublishedtablet"])] == [
        "PrePublishedTablet"
    ]
    pre_row = next(r for r in client.tables["medicines"] if r["id"] == pre_published_id)
    assert pre_row["is_published"] is True
    assert pre_row["data_version"] == 1
    assert not any(
        r["action"] == "rolled_back" for r in client.tables["medicine_audit_log"] if r["medicine_id"] == pre_published_id
    )


def test_rollback_run_only_unpublishes_published_records_from_that_run():
    client = InMemorySupabaseClient()
    repository = MedicineRepository(client)
    pipeline = IngestionPipeline(repository)
    report = pipeline.ingest_records(
        [example_raw_record(), example_raw_record(generic_name="OtherTablet", brands=["OtherBrand"])],
        source_name="Example Regulator",
        operator="Operator",
    )
    run_id = client.tables["ingestion_runs"][-1]["id"]
    first_id, second_id = report.staged_ids
    _verify_and_publish(repository, client, first_id)  # second stays pending/unpublished

    assert repository.rollback_run(run_id, actor="Operator") == 1

    first = next(r for r in client.tables["medicines"] if r["id"] == first_id)
    second = next(r for r in client.tables["medicines"] if r["id"] == second_id)
    assert first["verification_status"] == "pending_review" and first["data_version"] == 2
    # Never-published staged record from the same run is left exactly as staged.
    assert second["verification_status"] == "pending_review" and second["data_version"] == 1
