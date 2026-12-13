"""Phase 2.2 tests: source adapters, jurisdiction, conflicts, rollback.

All fixtures are synthetic example documents (no real medicine facts) and
all transports are fakes, so no network or live database is involved.
"""

import copy
import json

import pytest

from app.ingestion.adapters.base import AdapterError
from app.ingestion.adapters.cdsco import CDSCOAdapter
from app.ingestion.adapters.dailymed import DailyMedAdapter
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.validator import validate_record
from app.repositories.medicine_repository import MedicineRepository

from fake_supabase import InMemorySupabaseClient, example_raw_record, stage_and_publish

SETID = "example-setid-1"

SPL_XML = """<?xml version="1.0" encoding="UTF-8"?>
<ClinicalDocument xmlns="urn:hl7-org:v3">
  <title>EXAMPLEBRAND SPL</title>
  <component><structuredBody>
    <component><section>
      <code code="34067-9"/>
      <title>Indications and Usage</title>
      <text><paragraph>Used for an example verified purpose.</paragraph></text>
    </section></component>
    <component><section>
      <code code="34068-7"/>
      <title>Dosage and Administration</title>
      <text><paragraph>Example dosage text that must never become a claim.</paragraph></text>
    </section></component>
    <component><section>
      <code code="34084-4"/>
      <title>Adverse Reactions</title>
      <text><paragraph>Example side effect recorded in the label.</paragraph></text>
    </section></component>
    <component><section>
      <code code="44425-7"/>
      <title>Storage and Handling</title>
      <text><paragraph>Store at controlled room temperature.</paragraph></text>
    </section></component>
  </structuredBody></component>
  <componentOf><manufacturedProduct><manufacturedMedicine>
    <name>EXAMPLEBRAND</name>
    <ingredient><ingredientSubstance>
      <name>example ingredient</name>
      <strength><numerator value="500" unit="mg"/><denominator value="1" unit="1"/></strength>
    </ingredientSubstance></ingredient>
    <dosageForm><routeCode code="C42953" displayName="TABLET"/></dosageForm>
    <routeCode code="C38555" displayName="ORAL"/>
    <manufacturerOrganization><name>Example Laboratories</name></manufacturerOrganization>
  </manufacturedMedicine></manufacturedProduct></componentOf>
</ClinicalDocument>
"""

SEARCH_JSON = json.dumps(
    {
        "metadata": {"total": 1},
        "data": [
            {"setid": SETID, "title": "EXAMPLEBRAND tablet - Example Laboratories", "published_date": "2026-01-01", "spl_version": "3"}
        ],
    }
)


def _fake_fetch(responses, failing=()):
    def fetch(url):
        if url in failing:
            raise AdapterError("download failed (URLError)")
        if url not in responses:
            raise AdapterError(f"unexpected URL {url}")
        return responses[url]

    return fetch


def _dailymed_adapter(failing=()):
    base = "https://dailymed.nlm.nih.gov/dailymed/services/v2"
    responses = {
        f"{base}/spls.json?drug_name=example": SEARCH_JSON,
        f"{base}/spls/{SETID}.xml": SPL_XML,
    }
    return DailyMedAdapter(fetch=_fake_fetch(responses, failing))


def _us_variant():
    record = example_raw_record()
    record["country_code"] = "US"
    record["sources"][0]["jurisdiction"] = "US"
    for claim in record["claims"]:
        claim["jurisdiction"] = "US"
    return record


def _cdsco_submission(**overrides):
    submission = {
        "generic_name": "ExampleTablet",
        "document_title": "Example CDSCO approval document",
        "document_url": "https://example.invalid/cdsco/document",
        "submitted_by": "Operator",
        "licence_attestation": True,
        "manufacturer": "Example Laboratories",
        "strength": "500 mg",
        "dosage_form": "tablet",
        "route": "oral",
        "claims": [{"claim_type": "indication", "text": "Used for an example verified purpose."}],
        "accessed_at": "2026-12-12",
    }
    submission.update(overrides)
    return submission


# -- DailyMed adapter ---------------------------------------------------------


def test_dailymed_parse_maps_sections_and_never_stores_dosage():
    adapter = DailyMedAdapter()
    record, missing = adapter.parse_spl(
        SPL_XML, setid=SETID, title="EXAMPLEBRAND tablet - Example Laboratories", accessed_at="2026-12-12"
    )

    assert record["generic_name"] == "example ingredient"
    assert record["strength"] == "500 mg"
    assert record["dosage_form"] == "tablet"
    assert record["route"] == "oral"
    assert record["manufacturer"] == "Example Laboratories"
    assert record["country_code"] == "US"
    # Label presence is not an approval claim.
    assert record["regulatory_status"] == "unknown"

    claim_types = [claim["claim_type"] for claim in record["claims"]]
    assert claim_types == ["indication", "side_effect", "storage"]
    assert all(claim["jurisdiction"] == "US" for claim in record["claims"])
    assert not any("dosage text" in claim["text"] for claim in record["claims"])

    source = record["sources"][0]
    assert source["jurisdiction"] == "US"
    assert source["source_type"] == "official_label"
    assert SETID in source["url"]

    missing_fields = {entry["field"] for entry in missing}
    assert {"contraindication", "warning", "interaction"} <= missing_fields


def test_dailymed_build_records_through_fake_transport():
    result = _dailymed_adapter().build_records("example")

    assert result.errors == []
    assert len(result.records) == 1
    assert result.records[0]["sources"][0]["data_version"] == 3
    # Parsed records pass the same validator as every other ingestion path.
    staged, errors = validate_record(result.records[0])
    assert errors == []
    assert staged.medicine.country_code == "US"
    assert staged.claims[0].jurisdiction == "US"


def test_dailymed_download_and_search_failures_are_reported():
    base = "https://dailymed.nlm.nih.gov/dailymed/services/v2"
    download_failed = _dailymed_adapter(failing={f"{base}/spls/{SETID}.xml"}).build_records("example")
    assert download_failed.records == []
    assert download_failed.errors[0]["stage"] == "download"
    assert download_failed.errors[0]["setid"] == SETID

    search_failed = _dailymed_adapter(failing={f"{base}/spls.json?drug_name=example"}).build_records("example")
    assert search_failed.records == []
    assert search_failed.errors[0]["stage"] == "search"


def test_dailymed_malformed_xml_is_an_adapter_error():
    adapter = DailyMedAdapter()
    with pytest.raises(AdapterError, match="malformed SPL XML"):
        adapter.parse_spl("<ClinicalDocument><unclosed>", setid=SETID)

    base = "https://dailymed.nlm.nih.gov/dailymed/services/v2"
    responses = {
        f"{base}/spls.json?drug_name=example": SEARCH_JSON,
        f"{base}/spls/{SETID}.xml": "<ClinicalDocument><unclosed>",
    }
    result = DailyMedAdapter(fetch=_fake_fetch(responses)).build_records("example")
    assert result.records == []
    assert result.errors[0]["stage"] == "parse"


def test_dailymed_reingestion_is_idempotent():
    client = InMemorySupabaseClient()
    pipeline = IngestionPipeline(MedicineRepository(client))
    result = _dailymed_adapter().build_records("example")

    first = pipeline.ingest_adapter_result(result, source_name="DailyMed", operator="Operator")
    assert (first.staged, first.duplicates, first.conflicts) == (1, 0, [])

    second = pipeline.ingest_adapter_result(result, source_name="DailyMed", operator="Operator")
    assert (second.staged, second.duplicates, second.conflicts) == (0, 1, [])
    assert len(client.tables["medicines"]) == 1
    assert len(client.tables["medicine_claims"]) == 3


# -- CDSCO manual-submission adapter ------------------------------------------


def test_cdsco_record_is_indian_and_stages_pending_review():
    client = InMemorySupabaseClient()
    pipeline = IngestionPipeline(MedicineRepository(client))
    result = CDSCOAdapter().build_records([_cdsco_submission()])

    assert result.errors == []
    assert result.records[0]["country_code"] == "IN"
    assert result.records[0]["sources"][0]["source_type"] == "regulator"
    assert result.records[0]["sources"][0]["publisher"] == "CDSCO"

    report = pipeline.ingest_adapter_result(result, source_name="CDSCO manual", operator="Operator")
    assert report.staged == 1
    medicine = client.tables["medicines"][0]
    assert medicine["verification_status"] == "pending_review"
    assert medicine["is_published"] is False
    assert client.tables["medicine_sources"][0]["jurisdiction"] == "IN"
    assert client.tables["medicine_claims"][0]["jurisdiction"] == "IN"


def test_cdsco_missing_required_fields_and_attestation_are_reported():
    no_attestation = _cdsco_submission()
    del no_attestation["licence_attestation"]
    no_generic = _cdsco_submission(generic_name="")

    result = CDSCOAdapter().build_records([no_attestation, no_generic])

    assert result.records == []
    assert len(result.errors) == 2
    assert "licence_attestation" in result.errors[0]["error"]
    assert "generic_name" in result.errors[1]["error"]


def test_cdsco_uk_emc_source_is_license_restricted():
    submission = _cdsco_submission(document_url="https://www.medicines.org.uk/emc/product/1/smpc")
    adapter = CDSCOAdapter()
    result = adapter.build_records([submission])

    assert result.records == []
    assert len(result.license_restricted) == 1
    assert "copyright" in result.license_restricted[0]["reason"]

    client = InMemorySupabaseClient()
    pipeline = IngestionPipeline(MedicineRepository(client))
    report = pipeline.ingest_adapter_result(result, source_name="CDSCO manual", operator="Operator")
    assert report.staged == 0
    assert len(report.license_restricted) == 1


def test_cdsco_malformed_pdf_attachment_is_reported():
    result = CDSCOAdapter().build_records([_cdsco_submission(pdf_bytes=b"not a pdf")])

    assert result.records == []
    assert len(result.errors) == 1
    assert "PDF" in result.errors[0]["error"]


# -- jurisdiction: validator, identity, retrieval ------------------------------


def test_validator_resolves_jurisdiction_defaults_and_rejects_unknown():
    staged, errors = validate_record(example_raw_record())
    assert errors == []
    assert staged.sources[0].jurisdiction == "IN"
    assert staged.claims[0].jurisdiction == "IN"

    raw = example_raw_record()
    raw["sources"][0]["jurisdiction"] = "XX"
    staged, errors = validate_record(raw)
    assert staged is None
    assert any("jurisdiction" in error for error in errors)


def test_pipeline_identity_is_jurisdiction_aware():
    client = InMemorySupabaseClient()
    pipeline = IngestionPipeline(MedicineRepository(client))

    report = pipeline.ingest_records(
        [example_raw_record(), _us_variant()],
        source_name="Mixed jurisdictions",
        operator="Operator",
    )
    # Same name/strength/form/route in IN and US are different products.
    assert (report.staged, report.duplicates) == (2, 0)
    assert {row["country_code"] for row in client.tables["medicines"]} == {"IN", "US"}

    again = pipeline.ingest_records([_us_variant()], source_name="US retry", operator="Operator")
    assert (again.staged, again.duplicates) == (0, 1)


def test_search_published_can_filter_by_jurisdiction():
    client = InMemorySupabaseClient()
    stage_and_publish(client, example_raw_record())
    stage_and_publish(client, _us_variant())
    repository = MedicineRepository(client)

    indian = repository.search_published(["exampletablet"], jurisdiction="IN")
    american = repository.search_published(["exampletablet"], jurisdiction="US")
    both = repository.search_published(["exampletablet"])

    assert [row["country_code"] for row in indian] == ["IN"]
    assert [row["country_code"] for row in american] == ["US"]
    assert {row["country_code"] for row in both} == {"IN", "US"}


def test_claims_for_medicine_returns_attributed_claims():
    client = InMemorySupabaseClient()
    repository = MedicineRepository(client)
    staged, errors = validate_record(_us_variant())
    assert errors == []
    medicine_id = repository.stage_record(staged)

    claims = repository.claims_for_medicine(medicine_id)

    assert len(claims) == 2
    assert claims[0]["jurisdiction"] == "US"
    assert claims[0]["source"]["title"] == "Example Regulator Label"


# -- conflicts and rollback -----------------------------------------------------


def test_pipeline_reports_conflicting_duplicate_claims_without_overwriting():
    client = InMemorySupabaseClient()
    pipeline = IngestionPipeline(MedicineRepository(client))
    pipeline.ingest_records([example_raw_record()], source_name="Example Regulator", operator="Operator")

    conflicting = example_raw_record()
    conflicting["claims"] = [
        {"claim_type": "indication", "text": "A different example purpose.", "source_index": 0},
        {"claim_type": "warning", "text": "Example precaution recorded in the label.", "source_index": 0},
    ]
    report = pipeline.ingest_records([conflicting], source_name="Example Regulator", operator="Operator")

    assert (report.staged, report.duplicates) == (0, 1)
    assert len(report.conflicts) == 1
    conflict = report.conflicts[0]
    assert conflict["claim_type"] == "indication"
    assert conflict["incoming_text"] == "A different example purpose."
    assert conflict["existing_texts"] == ["Used for an example verified purpose."]
    # Phase 4.23 §4: the conflicting passage is no longer discarded -- it
    # is attached as a new pending-review claim (the identical warning
    # from the same source dedupes). The originally stored claims and the
    # medicine row itself are never overwritten.
    assert len(client.tables["medicines"]) == 1
    assert client.tables["medicines"][0]["data_version"] == 1
    texts = {c["claim_text"] for c in client.tables["medicine_claims"]}
    assert texts == {
        "Used for an example verified purpose.",
        "Example precaution recorded in the label.",
        "A different example purpose.",
    }
    attached = [
        c for c in client.tables["medicine_claims"]
        if c["claim_text"] == "A different example purpose."
    ]
    assert len(attached) == 1
    assert attached[0]["verification_status"] == "pending_review"
    assert attached[0]["is_verified"] is False


def test_rollback_run_unpublishes_records_staged_by_that_run():
    client = InMemorySupabaseClient()
    repository = MedicineRepository(client)
    pipeline = IngestionPipeline(repository)
    pipeline.ingest_records([example_raw_record()], source_name="Example Regulator", operator="Operator")

    run_id = client.tables["ingestion_runs"][0]["id"]
    medicine_id = client.tables["medicines"][0]["id"]
    repository.verify_source(client.tables["medicine_sources"][0]["id"], "Reviewer")
    for claim in client.tables["medicine_claims"]:
        repository.verify_claim(claim["id"])
    repository.verify_medicine(medicine_id, "Reviewer")
    repository.publish_medicine(medicine_id, "Operator")
    assert repository.search_published(["exampletablet"]) != []

    rolled_back = repository.rollback_run(run_id, actor="Operator")

    assert rolled_back == 1
    assert repository.search_published(["exampletablet"]) == []
    row = client.tables["medicines"][0]
    assert row["is_published"] is False
    assert row["verification_status"] == "pending_review"
    assert client.tables["ingestion_runs"][0]["status"] == "rolled_back"
    actions = [r["action"] for r in client.tables["medicine_audit_log"]]
    assert actions[-1] == "rolled_back"


def test_ingest_documents_carries_adapter_diagnostics_into_report():
    client = InMemorySupabaseClient()
    pipeline = IngestionPipeline(MedicineRepository(client))
    result = _dailymed_adapter(failing={"https://dailymed.nlm.nih.gov/dailymed/services/v2/spls/bad.xml"}).build_records("example")
    result.errors.append({"stage": "download", "setid": "missing-setid", "error": "download failed (URLError)"})
    result.missing_fields.append({"setid": "missing-setid", "field": "warning"})

    report = pipeline.ingest_documents(
        result.records,
        source_name="DailyMed",
        adapter_result=result,
        operator="Operator",
    )

    assert report.staged == 1
    assert report.received == 2  # one record + one failed download
    assert report.adapter_errors[-1]["setid"] == "missing-setid"
    assert {"setid": "missing-setid", "field": "warning"} in report.missing_fields
    # Deep-copied source records keep the pipeline from mutating adapter data.
    assert copy.deepcopy(result.records[0])["generic_name"] == "example ingredient"
