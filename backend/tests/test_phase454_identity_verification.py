"""Phase 4.54 (identity verification) tests: authoritative reference
identifiers, structured-ingredient evidence, deterministic batch rules,
and the resumable dry-run/execute API.

Pure tests run without a database (synthetic fixtures only). API tests
require disposable PostgreSQL via MEDIMIND_ADMIN_TEST_DATABASE_URL and
synthetic accounts (root@example.org Super Admin fixture from Phase 4.23).
Identity verification is identity-only: claims are inventoried but
never verified/altered, regulatory state is never recorded, and
nothing is published by this pipeline.
"""

import hashlib
import json
import uuid

import pytest

from app.services.identity.batch_verifier import bucket_outcome, plan_chunk
from app.services.identity.evidence_ranker import is_eligible_source, rank_sources
from app.services.identity.normalizer import (
    ingredient_pairs,
    reference_fallback,
    reference_identifier_for_source,
    synthesize_source_text,
)
from app.services.identity.verification_rules import classify_identity
from test_phase423_clinical_review import (
    API_DSN,
    API_ORIGIN,
    _api_actors,
    _api_sql,
    clinical_client,
    clinical_service,
)


def _h(seed: str) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


def _medicine(**overrides):
    medicine = {
        "id": "11111111-1111-1111-1111-111111111111",
        "generic_name": "SYNTHETICIDIN",
        "strength_text": "10 mg",
        "dosage_form": "TABLET",
        "manufacturer": "Synthetic Laboratories",
        "country_code": "US",
        "verification_status": "pending_review",
        "is_published": False,
    }
    medicine.update(overrides)
    return medicine


def _source(**overrides):
    source = {
        "id": "22222222-2222-2222-2222-222222222222",
        "source_id": "openfda_drugsfda",
        "title": "openFDA Drugs@FDA (US) - synthetic-records.json",
        "publisher": "US Food and Drug Administration",
        "jurisdiction": "US",
        "licence_status": "permitted",
        "reference_identifier": None,
        "source_hash": _h("doc"),
        "source_row_hash": _h("row"),
        "extraction_meta": {
            "application_number": "NDA000001",
            "product_number": "001",
            "brand_name": "SYNBRAND",
            "manufacturer": "Synthetic Laboratories",
            "marketing_status": "Prescription",
            "route": "ORAL",
            "ingredients": [{"name": "SYNTHETICIDIN", "strength": "10MG"}],
        },
        "original_text": "SYNBRAND | Synthetic Laboratories | 10MG | TABLET | ORAL",
        "created_at": "2026-01-01T00:00:00+00:00",
    }
    source.update(overrides)
    return source


# -- reference_identifier derivation (authoritative, stored-only) ----------------


def test_stored_reference_wins():
    ref, how = reference_identifier_for_source(
        _source(reference_identifier="NDA000001|SYNBRAND"))
    assert ref == "NDA000001|SYNBRAND"
    assert how == "stored_reference_identifier"


def test_openfda_meta_application_and_product_number():
    ref, how = reference_identifier_for_source(_source())
    assert ref == "NDA000001|001"
    assert how == "extraction_meta:application_number+product_number"
    assert reference_fallback(_source()) == "NDA000001|001"


def test_openfda_meta_application_only():
    source = _source()
    source["extraction_meta"] = {"application_number": "ANDA000002"}
    ref, how = reference_identifier_for_source(source)
    assert ref == "ANDA000002"
    assert how == "extraction_meta:application_number"


def test_dailymed_meta_setid():
    source = _source(
        source_id="dailymed_spl", jurisdiction="US",
        extraction_meta={"setid": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                         "spl_version": 3})
    ref, how = reference_identifier_for_source(source)
    assert ref == "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    assert how == "extraction_meta:setid"


def test_cdsco_manual_certificate_number_from_stored_meta_only():
    source = _source(
        source_id="cdsco_manual", jurisdiction="IN",
        extraction_meta={"registration_certificate_no": "RC-EXAMPLE-1"})
    ref, how = reference_identifier_for_source(source)
    assert ref == "RC-EXAMPLE-1"
    assert how == "extraction_meta:registration_certificate_no"


def test_nppa_document_locator_with_serial():
    source = _source(
        source_id="nppa_prices", jurisdiction="IN",
        title="NPPA ceiling-price lists and Gazette orders - compendium-2022.pdf",
        extraction_meta=None,
        original_text="4.1 Benzoyl peroxide Gel 2.5% 1 gm 4.16 1499(E) 30.03.2022")
    ref, how = reference_identifier_for_source(source)
    assert ref == "compendium-2022.pdf S.No. 4.1"
    assert how == "document_locator:title_filename+serial"


def test_who_and_manufacturer_document_locators():
    who = _source(source_id="who_eml_2025", jurisdiction="GLOBAL",
                  title="WHO Model List of Essential Medicines 2025 (24th) - who-eml-2025.pdf",
                  extraction_meta=None, original_text="amiodarone Tablet: 100 mg; 200 mg.")
    assert reference_identifier_for_source(who) == (
        "who-eml-2025.pdf", "document_locator:title_filename")
    mfr = _source(source_id="sun_pharma", jurisdiction="IN",
                  title="Sun Pharmaceutical Industries - india-products.html",
                  extraction_meta={"layout": "structured"})
    assert reference_identifier_for_source(mfr) == (
        "india-products.html", "document_locator:title_filename")


def test_bare_row_without_stored_identifiers_gets_no_invented_reference():
    # A bare name-only row whose title carries no filename and whose
    # meta is empty must NOT gain a reference from its medicine name.
    source = _source(title="openFDA Drugs@FDA (US)", extraction_meta={},
                     original_text="SYNTHETICIDIN")
    assert reference_identifier_for_source(source) == (None, None)
    assert reference_fallback(source) is None


# -- structured ingredient evidence synthesis --------------------------------------


def test_synthesize_appends_ingredient_pairs_missing_from_pipe_text():
    # Brand pipe-format text drops the generic ingredient name; the
    # structured active_ingredients pair restores it (FDA field docs:
    # products[].active_ingredients[] name+strength).
    source = _source()
    text = synthesize_source_text(source)
    assert "SYNBRAND" in text
    assert "SYNTHETICIDIN 10MG" in text


def test_synthesize_does_not_duplicate_contiguous_ingredient_pair():
    source = _source(original_text="SYNTHETICIDIN 10MG TABLET")
    text = synthesize_source_text(source)
    assert text.count("SYNTHETICIDIN") == 1


def test_synthesize_without_original_text_renders_meta():
    source = _source(original_text=None)
    text = synthesize_source_text(source)
    assert "SYNTHETICIDIN" in text
    assert "10MG" in text


def test_ingredient_pairs_parsing():
    assert ingredient_pairs(_source()) == [("SYNTHETICIDIN", "10MG")]
    assert ingredient_pairs(_source(extraction_meta=None)) == []
    assert ingredient_pairs(_source(extraction_meta={"ingredients": ["A=5MG", "B"]})) == [
        ("A", "5MG"), ("B", None)]


# -- evidence ranking ---------------------------------------------------------------


def test_complete_openfda_row_outranks_bare_name_only_row():
    bare = _source(
        id="33333333-3333-3333-3333-333333333333", reference_identifier=None,
        extraction_meta={}, original_text="SYNTHETICIDIN",
        created_at="2025-01-01T00:00:00+00:00")  # bare row is OLDER
    complete = _source(created_at="2026-01-01T00:00:00+00:00")
    eligible, _ineligible = rank_sources(_medicine(), [bare, complete])
    assert eligible[0]["id"] == complete["id"]
    assert eligible[1]["id"] == bare["id"]


def test_ranking_prefers_manufacturer_match_within_complete_rows():
    other = _source(
        id="44444444-4444-4444-4444-444444444444",
        extraction_meta={**_source()["extraction_meta"],
                         "application_number": "ANDA999999",
                         "manufacturer": "Other Laboratories"},
        original_text="OTHERBRAND | Other Laboratories | 10MG | TABLET | ORAL",
        created_at="2025-01-01T00:00:00+00:00")
    eligible, _ = rank_sources(_medicine(), [other, _source()])
    assert eligible[0]["extraction_meta"]["application_number"] == "NDA000001"


def test_excluded_and_restricted_sources_are_ineligible():
    excluded = _source(source_id="cdsco_sugam_web")
    restricted = _source(licence_status="restricted")
    unknown = _source(licence_status="unknown")
    assert not is_eligible_source(excluded)
    assert not is_eligible_source(restricted)
    assert not is_eligible_source(unknown)
    eligible, ineligible = rank_sources(_medicine(), [excluded, restricted, unknown])
    assert eligible == []
    assert len(ineligible) == 3


# -- deterministic classification -----------------------------------------------------


def test_exact_corroboration_auto_verified_with_derived_reference():
    result = classify_identity(_medicine(strength_text="10MG"), [_source()])
    assert result["outcome"] == "auto_verified"
    assert result["classification"] == "exact_corroboration"
    assert result["reference_identifier"] == "NDA000001|001"
    assert result["reference_derivation"] == "extraction_meta:application_number+product_number"
    assert result["claims_used_for_identity"] is False


def test_normalization_equivalent_spacing_and_case():
    result = classify_identity(
        _medicine(strength_text="10 MG", generic_name="syntheticidin"), [_source()])
    assert result["outcome"] == "auto_verified"
    assert result["classification"] == "normalization_equivalent"


def test_unit_equivalent_exact_conversion():
    result = classify_identity(_medicine(strength_text="0.01 g"), [_source()])
    assert result["outcome"] == "auto_verified"
    assert result["classification"] == "unit_equivalent"


def test_denominator_preserved_conflict():
    # 10 mg is NOT 10 mg/mL: denominators are never dropped.
    result = classify_identity(_medicine(strength_text="10 mg/mL"), [_source()])
    assert result["outcome"] == "pending_manual"
    assert result["classification"] == "conflicting_evidence"
    assert result["comparison"]["strength"]["matched"] is False


def test_combination_components_from_structured_ingredients():
    source = _source(
        extraction_meta={
            "application_number": "NDA000003", "brand_name": "COMBO",
            "manufacturer": "Synthetic Laboratories",
            "ingredients": [
                {"name": "INGREDIENTONE", "strength": "5MG"},
                {"name": "INGREDIENTTWO", "strength": "20MG"}]},
        original_text="COMBO | Synthetic Laboratories | 5MG | TABLET | ORAL")
    record = _medicine(generic_name="INGREDIENTONE + INGREDIENTTWO",
                       strength_text="5 mg + 20 mg")
    result = classify_identity(record, [source])
    assert result["outcome"] == "auto_verified", result["reasons"]
    # Missing the second component is a conflict, never a pass.
    short = classify_identity(
        _medicine(generic_name="INGREDIENTONE + INGREDIENTTWO",
                  strength_text="5 mg + 99 mg"), [source])
    assert short["outcome"] == "pending_manual"
    assert short["classification"] == "conflicting_evidence"


def test_plural_generic_token_is_normalization_not_conflict():
    source = _source(
        extraction_meta={
            "application_number": "NDA000004", "brand_name": "PHOSPHATES",
            "manufacturer": "Synthetic Laboratories",
            "ingredients": [{"name": "POTASSIUM PHOSPHATE", "strength": "10MG"}]},
        original_text="POTASSIUM PHOSPHATES | Synthetic Laboratories | 10MG | SOLUTION | INTRAVENOUS")
    record = _medicine(generic_name="POTASSIUM PHOSPHATE", dosage_form="SOLUTION")
    result = classify_identity(record, [source])
    assert result["outcome"] == "auto_verified", result["reasons"]
    assert result["comparison"]["generic_name"]["in_source_row"] is True


def test_salt_variant_stays_pending():
    record = _medicine(generic_name="SYNTHETICIDIN HYDROCHLORIDE")
    result = classify_identity(record, [_source()])
    assert result["outcome"] == "pending_manual"
    assert result["classification"] == "salt_variant"


def test_missing_fields_partial_and_completable_only_for_single_source():
    record = _medicine(strength_text=None)
    single = classify_identity(record, [_source()])
    assert single["classification"] == "partial_match"
    assert single["completable"] is True
    bare = _source(id="55555555-5555-5555-5555-555555555555", extraction_meta={},
                   reference_identifier=None, original_text="SYNTHETICIDIN")
    multi = classify_identity(record, [_source(), bare])
    assert multi["completable"] is False


def test_duplicate_group_and_human_review_hold_pending():
    dup = classify_identity(_medicine(), [_source()], duplicate_group_size=2)
    assert dup["classification"] == "duplicate_candidates"
    held = classify_identity(_medicine(), [_source()], review_state="in_review")
    assert held["classification"] == "human_review_in_progress"


def test_no_evidence_and_no_permitted_evidence_defer():
    assert classify_identity(_medicine(), [])["outcome"] == "deferred"
    restricted = _source(licence_status="restricted")
    result = classify_identity(_medicine(), [restricted])
    assert result["outcome"] == "deferred"
    assert result["classification"] == "no_permitted_evidence"
    assert result["evidence"]["ineligible_sources"] == {"licence_restricted": 1}


def test_jurisdiction_conflict_stays_pending():
    foreign = _source(jurisdiction="IN")
    result = classify_identity(_medicine(), [foreign])
    assert result["outcome"] == "pending_manual"
    assert result["classification"] == "jurisdiction_conflict"


def test_other_source_strength_conflict_blocks_auto_verify():
    primary = _source()
    other = _source(
        id="66666666-6666-6666-6666-666666666666",
        extraction_meta={"application_number": "ANDA000005",
                         "ingredients": [{"name": "SYNTHETICIDIN", "strength": "99MG"}]},
        original_text="OTHER | Other Laboratories | 99MG | TABLET | ORAL")
    result = classify_identity(_medicine(), [primary, other])
    assert result["outcome"] == "pending_manual"
    assert result["classification"] == "conflicting_sources"


def test_already_verified_published_bucket_preserved():
    record = _medicine(verification_status="verified", is_published=True)
    result = classify_identity(record, [_source()])
    assert result["outcome"] == "already_verified"
    assert bucket_outcome(result, record) == "published_preserved"
    unpublished = _medicine(verification_status="verified", is_published=False)
    assert bucket_outcome(classify_identity(unpublished, [_source()]), unpublished) == "already_verified"


def test_plan_chunk_preserves_order_and_one_outcome_per_record():
    records = [
        {"medicine": _medicine(id="77777777-7777-7777-7777-777777777777"),
         "sources": [_source()], "duplicate_group_size": 1, "review_state": None},
        {"medicine": _medicine(id="88888888-8888-8888-8888-888888888888"),
         "sources": [], "duplicate_group_size": 1, "review_state": None},
    ]
    planned = plan_chunk(records)
    assert [p["medicine_id"] for p in planned] == [
        "77777777-7777-7777-7777-777777777777",
        "88888888-8888-8888-8888-888888888888"]
    assert planned[0]["outcome"] == "auto_verified"
    assert planned[1]["outcome"] == "deferred"


# -- ingestion adapters: precise references + claims boundaries ------------------------


def test_openfda_standalone_adapter_product_number_reference_and_no_claims():
    payload = json.dumps({"results": [{
        "application_number": "NDA123456",
        "sponsor_name": "Example Sponsor",
        "products": [{
            "product_number": "002",
            "brand_name": "EXAMPLEBRAND",
            "dosage_form": "TABLET",
            "route": "ORAL",
            "marketing_status": "Prescription",
            "active_ingredients": [
                {"name": "EXAMPLEINGREDIENT", "strength": "10MG"},
                {"name": "SECONDINGREDIENT", "strength": "5MG"}],
        }],
    }]})
    from app.ingestion.adapters.openfda import OpenFdaAdapter

    adapter = OpenFdaAdapter(fetch=lambda url: payload)
    records, errors = adapter.build_records(limit=10, skip=0)
    assert errors == []
    assert len(records) == 1
    record = records[0]
    assert record.claims == []
    assert record.product_number == "002"
    source = record.sources[0]
    assert source["reference_identifier"] == "NDA123456|002"
    meta = source["extraction_meta"]
    assert meta["application_number"] == "NDA123456"
    assert meta["product_number"] == "002"
    assert meta["ingredients"] == [
        {"name": "EXAMPLEINGREDIENT", "strength": "10MG"},
        {"name": "SECONDINGREDIENT", "strength": "5MG"}]
    # The flattened row text keeps only the first ingredient strength;
    # structured pairs carry the combination (synthesis restores it).
    text = synthesize_source_text(source)
    assert "SECONDINGREDIENT 5MG" in text


def test_openfda_document_adapter_captures_product_number(tmp_path):
    from app.ingestion.document_adapters import build_adapter

    row = {
        "generic_name": "EXAMPLEINGREDIENT",
        "brand_name": "EXAMPLEBRAND",
        "manufacturer": "Example Sponsor",
        "strength": "10MG",
        "dosage_form": "TABLET",
        "route": "ORAL",
        "country_code": "US",
        "application_number": "ANDA654321",
        "product_number": "007",
        "marketing_status": "Prescription",
        "ingredients": [{"name": "EXAMPLEINGREDIENT", "strength": "10MG"}],
        "source": {
            "title": "openFDA Drugs@FDA ANDA654321",
            "url": "https://api.fda.gov/drug/drugsfda.json?search=application_number:ANDA654321",
            "source_type": "regulatory_listing",
            "publisher": "US Food and Drug Administration",
            "reference_identifier": "ANDA654321",
            "jurisdiction": "US",
            "source_hash": _h("doc-007"),
            "licence_status": "permitted",
            "source_id": "openfda_drugsfda",
            "source_row_hash": _h("row-007"),
            "original_text": "EXAMPLEBRAND | Example Sponsor | 10MG | TABLET | ORAL",
            "parser_name": "structured_record",
            "parser_version": "1.1.0",
            "extraction_run_id": "synthetic-run",
            "extracted_at": "2026-12-15",
            "provenance_status": "current",
        },
    }
    path = tmp_path / "drugsfda.json"
    path.write_text(json.dumps([row]), encoding="utf-8")
    result = build_adapter("openfda_drugsfda").build(
        str(path), operator="Tester", licence_evidence="evidence",
        source_url="https://api.fda.gov/drug/drugsfda.json")
    assert result.errors == []
    assert len(result.records) == 1
    source = result.records[0]["sources"][0]
    assert source["reference_identifier"] == "ANDA654321|007"
    assert source["extraction_meta"]["product_number"] == "007"
    assert result.records[0]["claims"] == []


_COMBO_SPL_XML = """<?xml version="1.0" encoding="UTF-8"?>
<ClinicalDocument xmlns="urn:hl7-org:v3">
  <title>EXAMPLECOMBO SPL</title>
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
  </structuredBody></component>
  <componentOf><manufacturedProduct><manufacturedMedicine>
    <name>EXAMPLECOMBO</name>
    <ingredient classCode="activeIngredient"><ingredientSubstance>
      <name>first ingredient</name>
      <strength><numerator value="5" unit="mg"/><denominator value="1" unit="1"/></strength>
    </ingredientSubstance></ingredient>
    <ingredient classCode="activeIngredient"><ingredientSubstance>
      <name>second ingredient</name>
      <strength><numerator value="20" unit="mg"/><denominator value="1" unit="1"/></strength>
    </ingredientSubstance></ingredient>
    <ingredient classCode="inactiveIngredient"><ingredientSubstance>
      <name>inactive filler</name>
    </ingredientSubstance></ingredient>
    <dosageForm><routeCode code="C42953" displayName="TABLET"/></dosageForm>
    <routeCode code="C38555" displayName="ORAL"/>
    <manufacturerOrganization><name>Example Laboratories</name></manufacturerOrganization>
  </manufacturedMedicine></manufacturedProduct></componentOf>
</ClinicalDocument>
"""


def test_dailymed_combination_active_ingredients_and_setid_meta():
    from app.ingestion.adapters.dailymed import DailyMedAdapter

    record, _missing = DailyMedAdapter().parse_spl(
        _COMBO_SPL_XML, setid="example-setid-9", title="EXAMPLECOMBO tablet",
        spl_version="2", accessed_at="2026-12-15")
    assert record["generic_name"] == "first ingredient"
    assert record["ingredients"] == [
        {"name": "first ingredient", "strength": "5 mg"},
        {"name": "second ingredient", "strength": "20 mg"}]
    claim_types = [c["claim_type"] for c in record["claims"]]
    assert claim_types == ["indication"]
    assert not any("dosage" in c["text"].lower() for c in record["claims"])
    source = record["sources"][0]
    assert source["reference_identifier"] == "example-setid-9"
    assert source["extraction_meta"]["setid"] == "example-setid-9"
    assert source["extraction_meta"]["ingredients"] == record["ingredients"]


# -- gated API: dry-run / execute / resume / permissions -------------------------------


@pytest.fixture()
def idv_client(clinical_client):
    if not API_DSN:
        pytest.skip("MEDIMIND_ADMIN_TEST_DATABASE_URL not set (disposable PostgreSQL required)")
    from app.admin.identity_verification_router import get_identity_verification_service
    from app.admin.identity_verification_service import IdentityVerificationService
    from app.main import app

    app.dependency_overrides[get_identity_verification_service] = (
        lambda: IdentityVerificationService(API_DSN))
    try:
        yield clinical_client
    finally:
        app.dependency_overrides.pop(get_identity_verification_service, None)


def _idv_seed(*, with_claim=True):
    suffix = uuid.uuid4().hex[:8]
    generic = f"SyntheticIdv{suffix}"
    rows = _api_sql(
        "insert into public.medicines"
        " (generic_name, normalized_name, manufacturer, strength_text,"
        "  dosage_form, route_of_admin, country_code, regulatory_status,"
        "  verification_status, is_published)"
        " values (%s,%s,'Synthetic Laboratories',%s,'TABLET','ORAL',"
        "  'US','unknown','pending_review',false) returning id",
        (generic, generic.lower(), "10 mg"),
    )
    medicine_id = str(rows[0][0])
    # Bare name-only row FIRST (older, weakest evidence) ...
    _api_sql(
        "insert into public.medicine_sources"
        " (medicine_id, title, url, source_type, publisher, jurisdiction,"
        "  licence_status, verification_status, source_id, submitted_by,"
        "  extraction_meta, source_hash, original_text)"
        " values (%s,'openFDA Drugs@FDA (US) - synthetic.json',"
        "  'https://example.invalid/fda','regulator','Synthetic FDA','US',"
        "  'permitted','pending_review','openfda_drugsfda',"
        "  'submitter@example.org','{}'::jsonb,%s,%s) returning id",
        (medicine_id, _h(f"bare-{suffix}"), generic.upper()),
    )
    # ... then the complete structured Drugs@FDA row (no stored ref:
    # the application|product_number locator comes from meta).
    meta = json.dumps({
        "application_number": "NDA000001", "product_number": "001",
        "brand_name": "SYNBRAND", "manufacturer": "Synthetic Laboratories",
        "marketing_status": "Prescription", "route": "ORAL",
        "ingredients": [{"name": generic.upper(), "strength": "10MG"}]})
    rows = _api_sql(
        "insert into public.medicine_sources"
        " (medicine_id, title, url, source_type, publisher, jurisdiction,"
        "  licence_status, verification_status, source_id, submitted_by,"
        "  extraction_meta, source_hash, source_row_hash, original_text)"
        " values (%s,'openFDA Drugs@FDA (US) - synthetic.json',"
        "  'https://example.invalid/fda','regulator','Synthetic FDA','US',"
        "  'permitted','pending_review','openfda_drugsfda',"
        "  'submitter@example.org',%s::jsonb,%s,%s,%s) returning id",
        (medicine_id, meta, _h(f"doc-{suffix}"), _h(f"row-{suffix}"),
         f"SYNBRAND | Synthetic Laboratories | 10MG | TABLET | ORAL"),
    )
    source_id = str(rows[0][0])
    if with_claim:
        _api_sql(
            "insert into public.medicine_claims"
            " (medicine_id, source_id, claim_type, claim_text, jurisdiction,"
            "  verification_status, is_verified, evidence_locator, document_sha256,"
            "  parser_name, parser_version, extraction_run_id, evidence_classification)"
            " values (%s,%s,'indication','SyntheticIdv fixture indication text.','US',"
            "  'pending_review',false,'SyntheticIdv SPL section indication',%s,"
            "  'openfda_drugsfda','1.0.0','synthetic-idv-run','direct_extraction')",
            (medicine_id, source_id, _h(f"doc-{suffix}")),
        )
    return medicine_id, source_id


def _state(medicine_id):
    rows = _api_sql(
        "select verification_status, regulatory_status, is_published"
        " from public.medicines where id = %s", (medicine_id,))
    return rows[0]


def _outcomes(run_id):
    return _api_sql(
        "select outcome, classification, new_status, evidence_references, details"
        " from public.medicine_identity_verification_outcomes"
        " where run_id = %s order by medicine_id", (run_id,))


IDV_PAYLOAD = {
    "jurisdiction": "US", "batch_size": 100, "max_records": 100,
    "rationale": "Synthetic Phase 4.54 identity verification validation.",
}


def _actors(idv_client, clinical_service):
    return _api_actors(idv_client, clinical_service)


def _csrf_for(client):
    me = client.get("/api/admin/auth/me")
    assert me.status_code == 200, me.text
    return {**API_ORIGIN, "X-CSRF-Token": me.json()["csrf_token"]}


def test_idv_summary_shape(idv_client, clinical_service):
    _actors(idv_client, clinical_service)
    _idv_seed()
    resp = idv_client.get("/api/admin/identity-verification/summary")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["tables_present"] is True
    assert body["total_identities"] >= 1
    assert body["rule_set_version"] == "identity-rules 1.1.0"
    coverage = {r["source_id"]: r for r in body["reference_coverage_by_source"]}
    assert "openfda_drugsfda" in coverage


def test_idv_dry_run_writes_no_medicine_or_claim_changes(idv_client, clinical_service):
    actors = _actors(idv_client, clinical_service)
    root_client, _root_me = actors["root"]
    medicine_id, _source_id = _idv_seed()
    resp = root_client.post(
        "/api/admin/identity-verification/dry-run", json=IDV_PAYLOAD,
        headers=_csrf_for(root_client))
    assert resp.status_code == 200, resp.text
    run = resp.json()
    assert run["mode"] == "dry_run"
    assert run["status"] in ("running", "completed")
    outcomes = _outcomes(run["id"])
    mine = [o for o in outcomes]
    assert any(o[1] in ("exact_corroboration", "normalization_equivalent") for o in mine)
    auto = [o for o in outcomes if o[0] == "auto_verified"]
    assert len(auto) == 1
    evidence_refs = auto[0][3]
    flat = json.dumps(evidence_refs)
    assert "NDA000001|001" in flat
    assert "extraction_meta:application_number+product_number" in flat
    details = auto[0][4]
    assert details["claims"]["total"] == 1
    assert details["claims"]["used_for_identity"] is False
    # Dry-run changed nothing clinical.
    status, regulatory, published = _state(medicine_id)
    assert (status, regulatory, published) == ("pending_review", "unknown", False)
    claims = _api_sql(
        "select is_verified, verification_status from public.medicine_claims"
        " where medicine_id = %s", (medicine_id,))
    assert claims[0] == (False, "pending_review")


def test_idv_execute_verifies_identity_only(idv_client, clinical_service):
    actors = _actors(idv_client, clinical_service)
    root_client, _root_me = actors["root"]
    medicine_id, _source_id = _idv_seed()
    resp = root_client.post(
        "/api/admin/identity-verification/execute", json=IDV_PAYLOAD,
        headers=_csrf_for(root_client))
    assert resp.status_code == 200, resp.text
    run = resp.json()
    assert run["mode"] == "execute"
    status, regulatory, published = _state(medicine_id)
    assert status == "verified"
    # Identity-only: no regulatory approval recorded, nothing published,
    # and the clinical claim remains unverified/pending.
    assert regulatory == "unknown"
    assert published is False
    claims = _api_sql(
        "select is_verified, verification_status from public.medicine_claims"
        " where medicine_id = %s", (medicine_id,))
    assert claims[0] == (False, "pending_review")
    outcomes = _outcomes(run["id"])
    assert len(outcomes) == 1
    assert outcomes[0][0] == "auto_verified"
    assert outcomes[0][2] == "verified"


def test_idv_resume_completed_run_is_idempotent(idv_client, clinical_service):
    actors = _actors(idv_client, clinical_service)
    root_client, _root_me = actors["root"]
    medicine_id, _source_id = _idv_seed()
    payload = {**IDV_PAYLOAD, "max_records": 1}
    resp = root_client.post(
        "/api/admin/identity-verification/dry-run", json=payload,
        headers=_csrf_for(root_client))
    assert resp.status_code == 200, resp.text
    run = resp.json()
    assert run["processed_this_request"] == 1
    before = _api_sql(
        "select count(*) from public.medicine_identity_verification_outcomes"
        " where run_id = %s", (run["id"],))[0][0]
    resumed = root_client.post(
        f"/api/admin/identity-verification/runs/{run['id']}/resume",
        json={"batch_size": 100, "max_records": 100,
              "rationale": "Synthetic Phase 4.54 resume validation attempt."},
        headers=_csrf_for(root_client))
    assert resumed.status_code == 200, resumed.text
    body = resumed.json()
    # Resume continues the ORIGINAL dry-run mode (never upgraded).
    assert body["mode"] == "dry_run"
    assert body.get("already_completed") is True
    assert body["processed_this_request"] == 0
    after = _api_sql(
        "select count(*) from public.medicine_identity_verification_outcomes"
        " where run_id = %s", (run["id"],))[0][0]
    assert after == before == 1
    assert _state(medicine_id)[0] == "pending_review"


def test_idv_permission_denials(idv_client, clinical_service):
    actors = _actors(idv_client, clinical_service)
    _idv_seed()
    runs_before = _api_sql(
        "select count(*) from public.medicine_identity_verification_runs")[0][0]
    # Clinical Reviewer lacks review.identity.decide entirely.
    clinician_client, _clinician_me = actors["clinician"]
    resp = clinician_client.post(
        "/api/admin/identity-verification/execute", json=IDV_PAYLOAD,
        headers=_csrf_for(clinician_client))
    assert resp.status_code == 403, resp.text
    # Data Reviewer holds the permission but is not Super Admin:
    # run initiation is Super Admin-assigned only.
    data_client, _data_me = actors["data"]
    resp = data_client.post(
        "/api/admin/identity-verification/execute", json=IDV_PAYLOAD,
        headers=_csrf_for(data_client))
    assert resp.status_code == 403, resp.text
    assert "Super Admin" in resp.text
    # No new run was created by the denied attempts.
    rows = _api_sql(
        "select count(*) from public.medicine_identity_verification_runs")
    assert rows[0][0] == runs_before

