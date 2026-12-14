"""Phase 4.30 gated API tests: hosted medicine identity verification.

Covers ``POST /api/admin/review/medicines/{id}/identity-verification``:
session-derived actor, ``review.identity.decide`` permission, CSRF,
mandatory rationale, pending_review-only transition, forged-field
rejection, dual audit, and the invariant that identity verification alone
never publishes and never completes publication eligibility. Also covers
the Phase 4.30 publication-list ``source_id`` filter.

Env-gated on MEDIMIND_ADMIN_TEST_DATABASE_URL (disposable PostgreSQL via
the Phase 4.23 fixtures). Synthetic fixtures only.
"""

import uuid

import pytest

from test_phase423_clinical_review import (
    API_DSN,
    API_ORIGIN,
    _api_actors,
    _api_sql,
    clinical_client,
    clinical_service,
)

pytestmark = pytest.mark.skipif(
    not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set (disposable PostgreSQL required)"
)


@pytest.fixture()
def identity_client(clinical_client):
    if not API_DSN:
        pytest.skip("MEDIMIND_ADMIN_TEST_DATABASE_URL not set (disposable PostgreSQL required)")
    from app.admin.publication_router import get_publication_service
    from app.admin.publication_service import PublicationService
    from app.admin.review_router import get_review_service
    from app.admin.review_service import ReviewService
    from app.main import app

    app.dependency_overrides[get_review_service] = lambda: ReviewService(API_DSN)
    app.dependency_overrides[get_publication_service] = lambda: PublicationService(API_DSN)
    try:
        yield clinical_client
    finally:
        app.dependency_overrides.pop(get_review_service, None)
        app.dependency_overrides.pop(get_publication_service, None)


def _seed_medicine(status="pending_review", with_pib_source=False):
    suffix = uuid.uuid4().hex[:8]
    generic = f"Synthetic430{suffix}"
    rows = _api_sql(
        "insert into public.medicines"
        " (generic_name, normalized_name, country_code, regulatory_status,"
        "  verification_status, is_published)"
        " values (%s, %s, 'IN', 'unknown', %s, false) returning id",
        (generic, generic.lower(), status),
    )
    medicine_id = str(rows[0][0])
    if with_pib_source:
        _api_sql(
            "insert into public.medicine_sources"
            " (medicine_id, title, url, source_type, publisher, jurisdiction,"
            "  source_hash, licence_status, verification_status, source_id,"
            "  reference_identifier)"
            " values (%s,'Synthetic PIB fixture','https://example.invalid/pib.pdf',"
            "  'regulator','PIB','IN',%s,'permitted','pending_review','pib_pmbjp',%s)",
            (medicine_id, "b" * 64, f"PIB annexure synthetic {suffix}"),
        )
    return medicine_id


def _csrf(client):
    me = client.get("/api/admin/auth/me")
    assert me.status_code == 200, me.text
    return {**API_ORIGIN, "X-CSRF-Token": me.json()["csrf_token"]}


def _verify(client, medicine_id, rationale="Synthetic identity evidence matches the record exactly.",
            evidence="CONF-9999", extra=None):
    body = {"rationale": rationale, "evidence_reference": evidence}
    if extra:
        body.update(extra)
    return client.post(
        f"/api/admin/review/medicines/{medicine_id}/identity-verification",
        json=body, headers=_csrf(client),
    )


def test_identity_verify_root_success_dual_audit_unpublished(identity_client, clinical_service):
    actors = _api_actors(identity_client, clinical_service)
    root_client, _me = actors["root"]
    medicine_id = _seed_medicine()

    resp = _verify(root_client, medicine_id)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["medicine_id"] == medicine_id
    assert body["verification_status"] == "verified"
    assert body["verified_by"] == "root@example.org"
    assert body["jurisdiction"] == "IN"
    assert body["evidence_reference"] == "CONF-9999"

    rows = _api_sql(
        "select verification_status, verified_by, verified_at is not null,"
        " is_published from public.medicines where id = %s", (medicine_id,),
    )
    assert rows == [("verified", "root@example.org", True, False)]
    audit = _api_sql(
        "select event_type from public.admin_audit_logs"
        " where target_type='medicine' and target_id=%s"
        " and event_type='medicine_identity_verified'", (medicine_id,),
    )
    assert audit == [("medicine_identity_verified",)]
    med_audit = _api_sql(
        "select action, actor from public.medicine_audit_log"
        " where medicine_id=%s and action='verified'", (medicine_id,),
    )
    assert med_audit == [("verified", "root@example.org")]


def test_identity_verify_data_reviewer_allowed_clinician_denied(identity_client, clinical_service):
    actors = _api_actors(identity_client, clinical_service)
    data_client, _ = actors["data"]
    clinician_client, _ = actors["clinician"]

    allowed_id = _seed_medicine()
    assert _verify(data_client, allowed_id).status_code == 200

    denied_id = _seed_medicine()
    refused = _verify(clinician_client, denied_id)
    assert refused.status_code == 403, refused.text
    rows = _api_sql(
        "select verification_status from public.medicines where id=%s", (denied_id,),
    )
    assert rows == [("pending_review",)]


def test_identity_verify_requires_csrf_and_rationale(identity_client, clinical_service):
    actors = _api_actors(identity_client, clinical_service)
    root_client, _ = actors["root"]
    medicine_id = _seed_medicine()

    no_csrf = root_client.post(
        f"/api/admin/review/medicines/{medicine_id}/identity-verification",
        json={"rationale": "Synthetic rationale for CSRF check purposes."},
        headers=API_ORIGIN,
    )
    assert no_csrf.status_code == 403, no_csrf.text

    short = _verify(root_client, medicine_id, rationale="ab")
    assert short.status_code == 422, short.text

    missing = root_client.post(
        f"/api/admin/review/medicines/{medicine_id}/identity-verification",
        json={}, headers=_csrf(root_client),
    )
    assert missing.status_code == 422, missing.text


def test_identity_verify_unknown_malformed_and_conflicts(identity_client, clinical_service):
    actors = _api_actors(identity_client, clinical_service)
    root_client, _ = actors["root"]

    assert _verify(root_client, str(uuid.uuid4())).status_code == 404
    assert _verify(root_client, "not-a-uuid").status_code == 404

    medicine_id = _seed_medicine()
    assert _verify(root_client, medicine_id).status_code == 200
    assert _verify(root_client, medicine_id).status_code == 409

    rejected_id = _seed_medicine(status="rejected")
    assert _verify(root_client, rejected_id).status_code == 409


def test_identity_verify_forged_actor_fields_ignored(identity_client, clinical_service):
    actors = _api_actors(identity_client, clinical_service)
    root_client, _ = actors["root"]
    medicine_id = _seed_medicine()

    resp = _verify(root_client, medicine_id, extra={
        "verified_by": "forged@example.org",
        "verification_status": "rejected",
        "is_published": True,
    })
    assert resp.status_code == 200, resp.text
    assert resp.json()["verified_by"] == "root@example.org"
    rows = _api_sql(
        "select verified_by, is_published from public.medicines where id=%s",
        (medicine_id,),
    )
    assert rows == [("root@example.org", False)]


def test_identity_verify_alone_never_publishes_or_completes_gates(identity_client, clinical_service):
    actors = _api_actors(identity_client, clinical_service)
    root_client, _ = actors["root"]
    medicine_id = _seed_medicine()
    assert _verify(root_client, medicine_id).status_code == 200

    eligibility = root_client.get(
        f"/api/admin/publication/medicines/{medicine_id}/eligibility"
    )
    assert eligibility.status_code == 200, eligibility.text
    body = eligibility.json()
    gates = {g["id"]: g["status"] for g in body["gates"]}
    assert gates["medicine_identity"] == "passed"
    # Identity verification completes only the identity gate: with no
    # sources/claims and unknown regulatory status the medicine stays
    # ineligible on the remaining gates.
    assert gates["clinical_verification"] == "blocked"
    assert body["eligible"] is False
    assert body["super_admin_bypass"] is True

    # The verification itself published nothing.
    rows = _api_sql("select is_published from public.medicines where id=%s", (medicine_id,))
    assert rows == [(False,)]

    # Phase 4.34: an explicit publish POST by the Super Admin now succeeds
    # via the audited gate bypass. That does not change the invariant
    # above -- identity verification alone neither publishes nor completes
    # the other gates; the bypassed remainder is recorded in both audits.
    publish = root_client.post(
        f"/api/admin/publication/medicines/{medicine_id}/publish",
        json={"rationale": "Synthetic publish attempt after identity-only verification."},
        headers=_csrf(root_client),
    )
    assert publish.status_code == 200, publish.text
    out = publish.json()
    assert out["super_admin_bypass"] is True
    assert "medicine_identity" not in out["bypassed_gate_ids"]
    assert "clinical_verification" in out["bypassed_gate_ids"]
    rows = _api_sql("select is_published from public.medicines where id=%s", (medicine_id,))
    assert rows == [(True,)]


def test_publication_list_source_filter(identity_client, clinical_service):
    actors = _api_actors(identity_client, clinical_service)
    root_client, _ = actors["root"]
    with_source = _seed_medicine(with_pib_source=True)
    without_source = _seed_medicine(with_pib_source=False)

    filtered = root_client.get(
        "/api/admin/publication/medicines?source_id=pib_pmbjp&limit=50"
    )
    assert filtered.status_code == 200, filtered.text
    ids = {item["id"] for item in filtered.json()["items"]}
    assert with_source in ids
    assert without_source not in ids

    unfiltered = root_client.get("/api/admin/publication/medicines?limit=50")
    assert unfiltered.status_code == 200, unfiltered.text
    all_ids = {item["id"] for item in unfiltered.json()["items"]}
    assert {with_source, without_source} <= all_ids
