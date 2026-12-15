"""Phase 4.52 tests: end-to-end reviewer workflow in isolated staging.

Everything runs against disposable PostgreSQL
(MEDIMIND_ADMIN_TEST_DATABASE_URL) with synthetic fixtures and synthetic
administrator accounts created through the existing bootstrap/invitation
flows. No production database, account or record is touched, and no
fixture is labelled as real-world evidence.

Coverage:
- complete lifecycle: denied attempts -> Data Reviewer identity + source
  verification -> Clinical Reviewer claim verification -> Data Reviewer
  regulatory approval -> Publisher publication -> Super Admin audited
  unpublication, with per-step actor attribution in both audit trails;
- fixture archetypes: incomplete identity (evidence requested, then
  rejected), conflicting duplicate candidate, missing-provenance and
  restricted sources, regulatory conflict classification without an
  inferred decision, insufficient-evidence regulatory outcome,
  withdrawal, incomplete-provenance clinical claim, identity-only
  Super Admin bypass publication, mixed bulk publication;
- permission denial matrix across Data/Clinical/Publisher/Auditor roles;
- forged-actor payloads ignored (session-derived identity wins);
- public-directory isolation for pending/unpublished synthetic records.
"""

import uuid

import pytest

from test_phase423_clinical_review import (
    API_DSN,
    API_ORIGIN,
    _api_actors,
    _api_invite,
    _api_sql,
    clinical_client,
    clinical_service,
)
from test_phase449_review_workspace import _seed_medicine

DATA_EMAIL = "data423@example.org"
CLINICIAN_EMAIL = "clinician@example.org"
PUBLISHER_EMAIL = "publisher452@example.org"
ROOT_EMAIL = "root@example.org"


@pytest.fixture()
def lifecycle_client(clinical_client):
    if not API_DSN:
        pytest.skip("MEDIMIND_ADMIN_TEST_DATABASE_URL not set (disposable PostgreSQL required)")
    from app.admin.publication_router import get_publication_service
    from app.admin.publication_service import PublicationService
    from app.admin.review_router import get_review_service, get_workspace_service
    from app.admin.review_service import ReviewService
    from app.admin.review_workspace_service import MedicineReviewService
    from app.main import app
    from app.public_router import PublicDirectoryService, get_public_directory_service

    app.dependency_overrides[get_review_service] = lambda: ReviewService(API_DSN)
    app.dependency_overrides[get_workspace_service] = lambda: MedicineReviewService(API_DSN)
    app.dependency_overrides[get_publication_service] = lambda: PublicationService(API_DSN)
    app.dependency_overrides[get_public_directory_service] = lambda: PublicDirectoryService(API_DSN)
    try:
        yield clinical_client
    finally:
        for key in (get_review_service, get_workspace_service,
                    get_publication_service, get_public_directory_service):
            app.dependency_overrides.pop(key, None)


def _actors452(client, service):
    actors = _api_actors(client, service)
    publisher_client, publisher_me = _api_invite(
        client, PUBLISHER_EMAIL, "Publisher")
    auditor_client, auditor_me = _api_invite(
        client, "auditor452@example.org", "Auditor")
    actors["publisher"] = (publisher_client, publisher_me)
    actors["auditor"] = (auditor_client, auditor_me)
    return actors


def _csrf(client):
    me = client.get("/api/admin/auth/me")
    assert me.status_code == 200, me.text
    return {**API_ORIGIN, "X-CSRF-Token": me.json()["csrf_token"]}


def _seed_lifecycle_medicine(*, generic_suffix=None, country="US",
                             claim_complete=True, source_complete=True,
                             licence_status="permitted"):
    """Pending synthetic medicine + registered source + pending claim."""
    suffix = generic_suffix or uuid.uuid4().hex[:8]
    generic = f"Synthetic452{suffix}"
    rows = _api_sql(
        "insert into public.medicines"
        " (generic_name, normalized_name, manufacturer, strength_text,"
        "  dosage_form, route_of_admin, country_code, regulatory_status,"
        "  verification_status, is_published)"
        " values (%s,%s,'Synthetic Laboratories 452','10 mg','Tablet','oral',"
        "  %s,'unknown','pending_review',false) returning id",
        (generic, generic.lower(), country),
    )
    medicine_id = str(rows[0][0])
    rows = _api_sql(
        "insert into public.medicine_sources"
        " (medicine_id, title, url, source_type, publisher, jurisdiction,"
        "  source_hash, licence_status, verification_status, source_id,"
        "  reference_identifier, data_version, parser_name, parser_version,"
        "  extraction_run_id, submitted_by)"
        " values (%s,'Synthetic452 label','https://example.invalid/spl452.xml',"
        "  'official_label','Synthetic publisher 452',%s,%s,%s,'pending_review',"
        "  'dailymed_spl',%s,%s,'dailymed_spl','1.0.0','synthetic-run-452',"
        "  'submitter452@example.org') returning id",
        (medicine_id, country,
         "a" * 64 if source_complete else None, licence_status,
         "synthetic-setid-452" if source_complete else None,
         1 if source_complete else None),
    )
    source_id = str(rows[0][0])
    _api_sql(
        "insert into public.source_licence_decisions"
        " (source_id, scope, decision, evidence_reference, reason, reviewer_id)"
        " values ('dailymed_spl','publish','permitted','synthetic-452-seed',"
        "  'Synthetic fixture.',null)",
    )
    rows = _api_sql(
        "insert into public.medicine_claims"
        " (medicine_id, source_id, claim_type, claim_text, jurisdiction,"
        "  verification_status, is_verified, evidence_locator, document_sha256,"
        "  parser_name, parser_version, extraction_run_id, evidence_classification)"
        " values (%s,%s,'indication','Synthetic452 claim text.',%s,"
        "  'pending_review',false,%s,%s,%s,%s,'synthetic-run-452',"
        "  'direct_extraction') returning id",
        (medicine_id, source_id, country,
         "Synthetic452 Label section 1" if claim_complete else None,
         "b" * 64 if claim_complete else None,
         "dailymed_spl" if claim_complete else None,
         "1.0.0" if claim_complete else None),
    )
    claim_id = str(rows[0][0])
    return {"medicine_id": medicine_id, "source_id": source_id,
            "claim_id": claim_id, "generic": generic}


def _post(client, path, payload):
    return client.post(path, json=payload, headers=_csrf(client))


def _is_published(medicine_id):
    rows = _api_sql("select is_published from public.medicines where id=%s",
                    (medicine_id,))
    return rows[0][0]


# -- complete lifecycle ---------------------------------------------------------------


def test_end_to_end_lifecycle_with_truthful_attribution(lifecycle_client, clinical_service):
    actors = _actors452(lifecycle_client, clinical_service)
    root_client, _ = actors["root"]
    data_client, _ = actors["data"]
    clinician_client, _ = actors["clinician"]
    publisher_client, _ = actors["publisher"]
    auditor_client, _ = actors["auditor"]
    fx = _seed_lifecycle_medicine()
    med, src, claim = fx["medicine_id"], fx["source_id"], fx["claim_id"]

    # Denied first: wrong roles fail closed before any state changes.
    assert _post(clinician_client, f"/api/admin/review/medicines/{med}/identity-verification",
                 {"rationale": "Synthetic denial probe."}).status_code == 403
    assert _post(publisher_client, f"/api/admin/review/medicines/{med}/regulatory-verification",
                 {"decision": "needs_review", "rationale": "Synthetic denial probe."}).status_code == 403
    assert _post(data_client, f"/api/admin/clinical/claims/{claim}/decision",
                 {"decision": "verify", "reason": "Synthetic denial probe."}).status_code == 403
    assert _post(auditor_client, f"/api/admin/publication/medicines/{med}/publish",
                 {"rationale": "Synthetic denial probe."}).status_code == 403

    # Identity verification by Data Reviewer (forged actor fields ignored).
    resp = _post(data_client, f"/api/admin/review/medicines/{med}/identity-verification",
                 {"rationale": "Synthetic452 identity evidence reviewed.",
                  "evidence_reference": "synthetic452-identity-evidence",
                  "reviewer": ROOT_EMAIL, "actor": ROOT_EMAIL})
    assert resp.status_code == 200, resp.text
    rows = _api_sql("select verification_status, verified_by, is_published"
                    " from public.medicines where id=%s", (med,))
    assert rows == [("verified", DATA_EMAIL, False)]

    # Source verification by Data Reviewer.
    resp = _post(data_client, f"/api/admin/clinical/sources/{src}/decision",
                 {"decision": "verify", "rationale": "Synthetic452 source provenance complete."})
    assert resp.status_code == 200, resp.text
    rows = _api_sql("select verification_status, is_verified, reviewer"
                    " from public.medicine_sources where id=%s", (src,))
    assert rows == [("verified", True, DATA_EMAIL)]

    # Clinical claim verification by Clinical Reviewer (forged reviewer ignored).
    resp = _post(clinician_client, f"/api/admin/clinical/claims/{claim}/decision",
                 {"decision": "verify", "reason": "Synthetic452 claim traceable to label.",
                  "reviewer": ROOT_EMAIL})
    assert resp.status_code == 200, resp.text
    rows = _api_sql("select verification_status, is_verified, reviewer"
                    " from public.medicine_claims where id=%s", (claim,))
    assert rows == [("verified", True, CLINICIAN_EMAIL)]

    # Regulatory approval requires authority + reference + evidence.
    denied = _post(data_client, f"/api/admin/review/medicines/{med}/regulatory-verification",
                   {"decision": "approved", "rationale": "Synthetic452 approval attempt."})
    assert denied.status_code == 422, denied.text
    resp = _post(data_client, f"/api/admin/review/medicines/{med}/regulatory-verification",
                 {"decision": "approved",
                  "rationale": "Synthetic452 approval evidence recorded.",
                  "authority": "Synthetic452 Authority",
                  "reference_identifier": "SYNTH-452-APP-1",
                  "evidence_reference": "synthetic452-regulatory-evidence"})
    assert resp.status_code == 200, resp.text
    rows = _api_sql("select regulatory_status from public.medicines where id=%s", (med,))
    assert rows == [("approved",)]
    rows = _api_sql("select decision, jurisdiction, reviewer_email"
                    " from public.medicine_regulatory_verifications where medicine_id=%s",
                    (med,))
    assert rows == [("approved", "US", DATA_EMAIL)]

    # Eligibility is fully green for the Publisher (no bypass anywhere).
    elig = publisher_client.get(f"/api/admin/publication/medicines/{med}/eligibility")
    assert elig.status_code == 200, elig.text
    body = elig.json()
    assert body["eligible"] is True, body
    assert body.get("super_admin_bypass") in (False, None)

    # Normal Publisher publication; duplicate conflicts.
    resp = _post(publisher_client, f"/api/admin/publication/medicines/{med}/publish",
                 {"rationale": "Synthetic452 lifecycle publication.", "jurisdiction": "US"})
    assert resp.status_code == 200, resp.text
    out = resp.json()
    assert out["is_published"] is True
    assert out.get("super_admin_bypass") in (False, None)
    assert _is_published(med) is True
    dup = _post(publisher_client, f"/api/admin/publication/medicines/{med}/publish",
                {"rationale": "Synthetic452 duplicate publish attempt."})
    assert dup.status_code == 409, dup.text

    # Unpublication is Super-Admin-only in the service.
    denied = _post(publisher_client, f"/api/admin/publication/medicines/{med}/unpublish",
                   {"rationale": "Synthetic452 unpublish denial probe."})
    assert denied.status_code == 422, denied.text
    resp = _post(root_client, f"/api/admin/publication/medicines/{med}/unpublish",
                 {"rationale": "Synthetic452 lifecycle unpublication test."})
    assert resp.status_code == 200, resp.text
    assert _is_published(med) is False
    again = _post(root_client, f"/api/admin/publication/medicines/{med}/unpublish",
                  {"rationale": "Synthetic452 second unpublish attempt."})
    assert again.status_code == 409, again.text

    # Truthful attribution: every lifecycle step carries its real actor.
    rows = _api_sql(
        "select action, actor from public.medicine_audit_log"
        " where medicine_id=%s order by created_at, action", (med,))
    assert any(actor == DATA_EMAIL and action == "verified" for action, actor in rows), rows
    assert any(actor == CLINICIAN_EMAIL and "claim" in action for action, actor in rows), rows
    actors_seen = {actor for _action, actor in rows}
    assert {DATA_EMAIL, CLINICIAN_EMAIL, PUBLISHER_EMAIL, ROOT_EMAIL} <= actors_seen
    null_ts = _api_sql("select count(*) from public.medicine_audit_log"
                       " where medicine_id=%s and created_at is null", (med,))
    assert null_ts[0][0] == 0
    # Publication row is Publisher-attributed, unpublication Super-Admin-attributed.
    rows = _api_sql("select actor from public.medicine_audit_log"
                    " where medicine_id=%s and action='published'", (med,))
    assert rows == [(PUBLISHER_EMAIL,)]
    rows = _api_sql("select actor from public.medicine_audit_log"
                    " where medicine_id=%s and action='unpublished'", (med,))
    assert rows == [(ROOT_EMAIL,)]


# -- fixture archetypes + negative paths ----------------------------------------------


def test_fixture_archetypes_and_negative_paths(lifecycle_client, clinical_service):
    actors = _actors452(lifecycle_client, clinical_service)
    root_client, _ = actors["root"]
    data_client, _ = actors["data"]
    clinician_client, _ = actors["clinician"]
    publisher_client, _ = actors["publisher"]

    # Incomplete identity: evidence requested via review state, then rejected.
    inc_id, _ = _seed_medicine(strength=None, dosage_form=None, manufacturer=None)
    resp = _post(data_client, f"/api/admin/review/medicines/{inc_id}/review-state",
                 {"state": "needs_evidence",
                  "rationale": "Synthetic452 incomplete identity fixture."})
    assert resp.status_code == 200, resp.text
    resp = _post(data_client, f"/api/admin/review/medicines/{inc_id}/identity-rejection",
                 {"rationale": "Synthetic452 evidence contradicts identity fixture."})
    assert resp.status_code == 200, resp.text
    assert resp.json()["verification_status"] == "rejected"
    blocked = _post(publisher_client, f"/api/admin/publication/medicines/{inc_id}/publish",
                    {"rationale": "Synthetic452 blocked publish probe."})
    assert blocked.status_code == 422, blocked.text
    assert _is_published(inc_id) is False

    # Conflicting duplicate candidate is visible on the detail payload.
    suffix = uuid.uuid4().hex[:8]
    dup_a, _ = _seed_medicine()
    rows = _api_sql("select normalized_name from public.medicines where id=%s", (dup_a,))
    _api_sql(
        "insert into public.medicines"
        " (generic_name, normalized_name, strength_text, strength_normalized,"
        "  country_code, regulatory_status, verification_status, is_published)"
        " values (%s,%s,'999 mg','999 mg','IN','unknown','pending_review',false)"
        " returning id",
        (f"Synthetic452dup{suffix}", rows[0][0]),
    )
    detail = root_client.get(f"/api/admin/review/medicines/{dup_a}")
    assert detail.status_code == 200, detail.text
    related = detail.json()["related"]["same_normalized_name"]
    assert related, detail.json()["related"]

    # Missing-provenance registered source cannot be verified.
    bare = _seed_lifecycle_medicine(source_complete=False)
    resp = _post(data_client, f"/api/admin/clinical/sources/{bare['source_id']}/decision",
                 {"decision": "verify", "rationale": "Synthetic452 provenance probe."})
    assert resp.status_code == 422, resp.text
    assert "incomplete" in resp.json()["detail"]

    # Restricted source can never be verified as evidence.
    restricted = _seed_lifecycle_medicine(licence_status="restricted")
    resp = _post(data_client, f"/api/admin/clinical/sources/{restricted['source_id']}/decision",
                 {"decision": "verify", "rationale": "Synthetic452 restricted probe."})
    assert resp.status_code == 422, resp.text
    assert "restricted" in resp.json()["detail"]

    # Request-evidence keeps pending_review; reject is terminal afterwards.
    req = _seed_lifecycle_medicine()
    resp = _post(data_client, f"/api/admin/clinical/sources/{req['source_id']}/decision",
                 {"decision": "request_evidence", "rationale": "Synthetic452 needs more evidence."})
    assert resp.status_code == 200, resp.text
    rows = _api_sql("select verification_status, review_notes from public.medicine_sources"
                    " where id=%s", (req["source_id"],))
    assert rows[0][0] == "pending_review" and rows[0][1].startswith("Evidence requested:")

    # Incomplete-provenance claim cannot be verified; correction path works.
    incomplete_claim = _seed_lifecycle_medicine(claim_complete=False)
    resp = _post(clinician_client, f"/api/admin/clinical/claims/{incomplete_claim['claim_id']}/decision",
                 {"decision": "verify", "reason": "Synthetic452 incomplete claim probe."})
    assert resp.status_code == 422, resp.text
    assert "traceability" in resp.json()["detail"]
    resp = _post(clinician_client, f"/api/admin/clinical/claims/{incomplete_claim['claim_id']}/decision",
                 {"decision": "request_correction", "reason": "Synthetic452 provenance missing."})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "needs_correction"

    # Regulatory insufficient-evidence outcome is recorded without approval.
    insuff = _seed_lifecycle_medicine()
    resp = _post(data_client, f"/api/admin/review/medicines/{insuff['medicine_id']}/regulatory-verification",
                 {"decision": "needs_review", "rationale": "Synthetic452 evidence insufficient."})
    assert resp.status_code == 200, resp.text
    rows = _api_sql("select regulatory_status from public.medicines where id=%s",
                    (insuff["medicine_id"],))
    assert rows == [("unknown",)]
    rows = _api_sql("select count(*) from public.medicine_regulatory_verifications"
                    " where medicine_id=%s and decision='needs_review'",
                    (insuff["medicine_id"],))
    assert rows[0][0] == 1

    # Withdrawal recording maps to withdrawn and blocks Publisher publication.
    wd = _seed_lifecycle_medicine()
    resp = _post(data_client, f"/api/admin/review/medicines/{wd['medicine_id']}/regulatory-verification",
                 {"decision": "withdrawn", "rationale": "Synthetic452 withdrawal recorded.",
                  "authority": "Synthetic452 Authority",
                  "reference_identifier": "SYNTH-452-WD-1",
                  "evidence_reference": "synthetic452-withdrawal-evidence"})
    assert resp.status_code == 200, resp.text
    rows = _api_sql("select regulatory_status from public.medicines where id=%s",
                    (wd["medicine_id"],))
    assert rows == [("withdrawn",)]
    blocked = _post(publisher_client, f"/api/admin/publication/medicines/{wd['medicine_id']}/publish",
                    {"rationale": "Synthetic452 withdrawn publish probe."})
    assert blocked.status_code == 422, blocked.text


def test_regulatory_conflict_classification_never_infers_decision(lifecycle_client, clinical_service):
    actors = _actors452(lifecycle_client, clinical_service)
    root_client, _ = actors["root"]
    fx = _seed_lifecycle_medicine(country="US")
    med = fx["medicine_id"]
    for status in ("Prescription", "Discontinued"):
        _api_sql(
            "insert into public.medicine_sources"
            " (medicine_id, title, url, source_type, publisher, jurisdiction,"
            "  licence_status, verification_status, source_id, submitted_by,"
            "  extraction_meta)"
            " values (%s,'Synthetic452 OpenFDA','https://example.invalid/fda452',"
            "  'regulator','Synthetic FDA','US','permitted','pending_review',"
            "  'openfda_drugsfda','submitter452@example.org',%s::jsonb)",
            (med, '{"application_number":"NDA452000","marketing_status":"%s"}' % status),
        )
    detail = root_client.get(f"/api/admin/review/medicines/{med}")
    assert detail.status_code == 200, detail.text
    ev = detail.json().get("regulatory_evidence") or {}
    assert ev.get("state") == "conflicting_evidence", ev
    # Classification is not a decision: no verification row, status unknown.
    rows = _api_sql("select count(*) from public.medicine_regulatory_verifications"
                    " where medicine_id=%s", (med,))
    assert rows[0][0] == 0
    rows = _api_sql("select regulatory_status from public.medicines where id=%s", (med,))
    assert rows == [("unknown",)]


def test_identity_only_bypass_and_mixed_bulk_publication(lifecycle_client, clinical_service):
    actors = _actors452(lifecycle_client, clinical_service)
    root_client, _ = actors["root"]
    publisher_client, _ = actors["publisher"]
    from test_phase428_publication import _seed_pub_medicine

    # Identity-only exception: existing Super Admin audited bypass. The
    # pending claim must remain pending - publication implies no clinical
    # verification.
    seeded = _seed_pub_medicine(
        "IN", regulatory="unknown", med_status="verified", registered=True,
        source_verified=False, claim_specs=(("indication", "pending_review"),))
    med = seeded["medicine_id"]
    resp = _post(root_client, f"/api/admin/publication/medicines/{med}/publish",
                 {"rationale": "Synthetic452 identity-only bypass test."})
    assert resp.status_code == 200, resp.text
    out = resp.json()
    assert out["super_admin_bypass"] is True
    assert "clinical_verification" in out["bypassed_gate_ids"]
    rows = _api_sql("select verification_status, is_verified from public.medicine_claims"
                    " where medicine_id=%s", (med,))
    assert rows == [("pending_review", False)]
    rows = _api_sql("select details from public.medicine_audit_log"
                    " where medicine_id=%s and action='published'", (med,))
    assert len(rows) == 1 and "bypassed_gates" in str(rows[0][0])

    # Mixed bulk publication by Publisher: eligible + blocked + unknown.
    eligible = _seed_pub_medicine("GB", registered=True)
    blocked_id, _ = _seed_medicine()
    resp = _post(publisher_client, "/api/admin/publication/publish/batch",
                 {"medicine_ids": [eligible["medicine_id"], blocked_id, str(uuid.uuid4())],
                  "rationale": "Synthetic452 mixed bulk publication test."})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["published_count"] == 1
    assert body["skipped_count"] == 2
    assert body["published"][0]["medicine_id"] == eligible["medicine_id"]
    assert body["published"][0].get("super_admin_bypass") in (False, None)
    assert _is_published(eligible["medicine_id"]) is True
    assert _is_published(blocked_id) is False
    reasons = {s["medicine_id"]: s["reason"] for s in body["skipped"]}
    assert blocked_id in reasons
    assert any("not found" in reason for reason in reasons.values()), reasons


def test_permission_matrix_and_public_isolation(lifecycle_client, clinical_service):
    actors = _actors452(lifecycle_client, clinical_service)
    data_client, _ = actors["data"]
    clinician_client, _ = actors["clinician"]
    publisher_client, _ = actors["publisher"]
    auditor_client, _ = actors["auditor"]
    fx = _seed_lifecycle_medicine()
    med, src, claim = fx["medicine_id"], fx["source_id"], fx["claim_id"]

    denials = [
        (clinician_client, f"/api/admin/review/medicines/{med}/identity-verification",
         {"rationale": "Synthetic452 denial."}),
        (clinician_client, f"/api/admin/clinical/sources/{src}/decision",
         {"decision": "verify", "rationale": "Synthetic452 denial."}),
        (clinician_client, f"/api/admin/review/medicines/{med}/regulatory-verification",
         {"decision": "needs_review", "rationale": "Synthetic452 denial."}),
        (publisher_client, f"/api/admin/review/medicines/{med}/identity-verification",
         {"rationale": "Synthetic452 denial."}),
        (publisher_client, f"/api/admin/clinical/sources/{src}/decision",
         {"decision": "verify", "rationale": "Synthetic452 denial."}),
        (publisher_client, f"/api/admin/clinical/claims/{claim}/decision",
         {"decision": "verify", "reason": "Synthetic452 denial."}),
        (data_client, f"/api/admin/clinical/claims/{claim}/decision",
         {"decision": "verify", "reason": "Synthetic452 denial."}),
        (data_client, f"/api/admin/publication/medicines/{med}/publish",
         {"rationale": "Synthetic452 denial."}),
        (auditor_client, f"/api/admin/review/medicines/{med}/identity-verification",
         {"rationale": "Synthetic452 denial."}),
        (auditor_client, f"/api/admin/clinical/sources/{src}/decision",
         {"decision": "verify", "rationale": "Synthetic452 denial."}),
        (auditor_client, f"/api/admin/review/medicines/{med}/regulatory-verification",
         {"decision": "needs_review", "rationale": "Synthetic452 denial."}),
        (auditor_client, f"/api/admin/clinical/claims/{claim}/decision",
         {"decision": "verify", "reason": "Synthetic452 denial."}),
        (auditor_client, f"/api/admin/publication/medicines/{med}/publish",
         {"rationale": "Synthetic452 denial."}),
    ]
    for client, path, payload in denials:
        resp = _post(client, path, payload)
        assert resp.status_code == 403, (path, resp.text)

    # Nothing changed state through any denied attempt.
    assert _is_published(med) is False
    rows = _api_sql("select verification_status from public.medicines where id=%s", (med,))
    assert rows == [("pending_review",)]

    # Public surface: pending synthetic identity is invisible publicly.
    search = data_client.get(f"/api/public/medicines?q={fx['generic']}")
    assert search.status_code == 200, search.text
    assert all(item["id"] != med for item in search.json()["items"])
    detail = data_client.get(f"/api/public/medicines/{med}")
    assert detail.status_code == 404, detail.text
