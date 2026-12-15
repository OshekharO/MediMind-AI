"""Phase 4.36 tests: public verified-identity directory.

Env-gated (disposable PostgreSQL via the Phase 4.23 fixtures). Proves the
public surface serves only identity-verified medicines, exposes clinical
claims only when the medicine is published AND the claim is verified, and
404s pending records without leaking their existence.
"""

import uuid

import pytest

from app.public_router import PublicDirectoryService, get_public_directory_service
from test_phase423_clinical_review import (
    API_DSN,
    _api_sql,
    clinical_client,
    clinical_service,
)

pytestmark = pytest.mark.skipif(
    not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set (disposable PostgreSQL required)"
)

SHA = "f" * 64


@pytest.fixture()
def public_client(clinical_client):
    from app.main import app

    app.dependency_overrides[get_public_directory_service] = (
        lambda: PublicDirectoryService(API_DSN)
    )
    try:
        yield clinical_client
    finally:
        app.dependency_overrides.pop(get_public_directory_service, None)


def _seed_public(*, generic, status="verified", published=False,
                 country="IN", claim_status=None):
    suffix = uuid.uuid4().hex[:8]
    rows = _api_sql(
        "insert into public.medicines"
        " (generic_name, normalized_name, strength_text, dosage_form,"
        "  country_code, regulatory_status, verification_status, is_published)"
        " values (%s,%s,'500 mg','Tablet',%s,'unknown',%s,%s) returning id",
        (generic, generic.lower(), country, status, published),
    )
    medicine_id = str(rows[0][0])
    src = _api_sql(
        "insert into public.medicine_sources"
        " (medicine_id, title, url, source_type, publisher, jurisdiction, source_hash,"
        "  licence_status, verification_status, source_id,"
        "  reference_identifier, source_row_hash, original_text)"
        " values (%s,'Synthetic PIB','https://example.invalid/pib-pub.pdf','regulator',"
        "  'Press Information Bureau, Government of India',"
        "  %s,%s,'permitted','pending_review','pib_pmbjp',%s,%s,%s) returning id",
        (medicine_id, country, SHA, f"PIB-PUB-{suffix}", "a" * 64,
         f"{generic} 500 mg Tablet"),
    )
    source_row_id = str(src[0][0])
    ing = _api_sql(
        "insert into public.ingredients (name, normalized_name)"
        " values (%s,%s) returning id",
        (f"{generic} ingredient", f"{generic} ingredient".lower()),
    )
    _api_sql(
        "insert into public.medicine_ingredients"
        " (medicine_id, ingredient_id, strength_text) values (%s,%s,'500 mg')",
        (medicine_id, str(ing[0][0])),
    )
    if claim_status is not None:
        from datetime import datetime, timezone

        verified = claim_status == "verified"
        _api_sql(
            "insert into public.medicine_claims"
            " (medicine_id, source_id, claim_type, claim_text, jurisdiction,"
            "  is_verified, verification_status, reviewer, reviewed_at,"
            "  review_notes, evidence_locator, document_sha256, parser_name,"
            "  parser_version, extraction_run_id, evidence_classification)"
            " values (%s,%s,'indication','Synthetic verified indication text.',%s,"
            "  %s,%s,%s,%s,%s,'Synthetic section',%s,'dailymed_spl','1.2.0',"
            "  'synthetic-run-436','direct_extraction')",
            (medicine_id, source_row_id, country, verified, claim_status,
             "clinician@example.org" if verified else None,
             datetime.now(timezone.utc) if verified else None,
             "Seeded verified counterpart (fixture)." if verified else None,
             SHA),
        )
    return medicine_id


def test_public_list_only_verified_with_search(public_client):
    verified_id = _seed_public(generic="Paracetamolpub")
    _seed_public(generic="Pendingpubmed", status="pending_review")

    resp = public_client.get("/api/public/medicines?q=paracetamolpub")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 1 and len(body["items"]) == 1
    item = body["items"][0]
    assert item["id"] == verified_id
    assert item["strength_text"] == "500 mg" and item["dosage_form"] == "Tablet"
    assert item["jurisdiction"] == "IN"
    assert item["ingredients"] == [
        {"name": "Paracetamolpub ingredient", "strength_text": "500 mg"}]
    assert item["source"]["publisher"] == "Press Information Bureau, Government of India"
    assert item["clinical_status"] == "unavailable"
    assert item["published_claims_count"] == 0

    resp_all = public_client.get("/api/public/medicines")
    assert resp_all.status_code == 200
    names = [it["generic_name"] for it in resp_all.json()["items"]]
    assert "Pendingpubmed" not in names


def test_public_detail_claims_require_publication(public_client):
    unpublished_id = _seed_public(
        generic="Unpublishedpub", published=False, claim_status="verified")
    published_id = _seed_public(
        generic="Publishedpub", published=True, claim_status="verified")
    _api_sql(
        "insert into public.medicine_claims"
        " (medicine_id, source_id, claim_type, claim_text, is_verified,"
        "  verification_status)"
        " select medicine_id, id, 'warning', 'Synthetic pending warning.', false,"
        " 'pending_review' from public.medicine_sources"
        " where medicine_id = %s",
        (published_id,),
    )

    detail = public_client.get(f"/api/public/medicines/{unpublished_id}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["claims"] == []
    assert body["clinical_status"] == "unavailable"

    detail = public_client.get(f"/api/public/medicines/{published_id}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["clinical_status"] == "available"
    assert len(body["claims"]) == 1
    assert body["claims"][0]["claim_type"] == "indication"
    assert body["claims"][0]["source_reference"]


def test_public_detail_pending_404_and_jurisdiction_filter(public_client):
    pending_id = _seed_public(generic="Hiddenpubmed", status="pending_review")
    _seed_public(generic="Americanpub", country="US")

    resp = public_client.get(f"/api/public/medicines/{pending_id}")
    assert resp.status_code == 404, resp.text

    resp = public_client.get("/api/public/medicines?jurisdiction=US")
    assert resp.status_code == 200
    names = [it["generic_name"] for it in resp.json()["items"]]
    assert names == ["Americanpub"]

    resp = public_client.get("/api/public/medicines?jurisdiction=XX")
    assert resp.status_code == 422


def test_public_brand_search_and_brands_payload(public_client):
    # Phase 4.48: directory search matches brand names, and list/detail
    # payloads carry the recorded brands for the verified identity.
    med_id = _seed_public(generic="Brandsearchpub")
    _api_sql(
        "insert into public.medicine_brands"
        " (medicine_id, brand_name, normalized_brand_name, country_code)"
        " values (%s,'EXAMPLEBRANDPUB','examplebrandpub','IN')",
        (med_id,),
    )

    resp = public_client.get("/api/public/medicines?q=examplebrandpub")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 1 and len(body["items"]) == 1
    item = body["items"][0]
    assert item["id"] == med_id
    assert item["brands"] == ["EXAMPLEBRANDPUB"]

    detail = public_client.get(f"/api/public/medicines/{med_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["brands"] == ["EXAMPLEBRANDPUB"]
