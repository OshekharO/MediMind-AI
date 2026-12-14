"""Phase 4.26 tests: conflict adjudication, review queue, source verification.

Pure/fake-client tests pin adjudication preservation (existing verified
claims are never auto-replaced or auto-rejected), source-verification
independence from licence permission, audit completeness, and fail-closed
behaviour. Env-gated API tests (disposable PostgreSQL via
MEDIMIND_ADMIN_TEST_DATABASE_URL, fixtures imported from the Phase 4.23
module) cover the hosted queue filter, RBAC on source verification,
self-approval blocking, and audit rows end to end. Nothing here verifies
a real production claim or publishes anything.
"""

import uuid

import pytest

from app.admin.clinical_service import _queue_bucket, _source_verification_blockers

from test_phase423_clinical_review import (
    API_DSN,
    API_ORIGIN,
    SHA_A,
    SHA_B,
    _api_actors,
    _api_sql,
    _claim,
    _pipeline,
    _us_record,
    clinical_client,
    clinical_service,
)


# -- pure helpers ------------------------------------------------------------


def test_queue_bucket_and_source_blockers_pure():
    assert _queue_bucket(True) == "conflicting_with_verified"
    assert _queue_bucket(False) == "new_claim_type"

    base = {
        "source_id": "dailymed_spl",
        "licence_status": "permitted",
        "source_hash": SHA_A,
        "reference_identifier": "synthetic-setid",
        "data_version": 3,
        "submitted_by": "submitter@example.org",
    }
    # A permitted licence + complete metadata passes the *blocker* checks;
    # suitability itself remains the reviewer's assessed rationale.
    assert _source_verification_blockers(base, "reviewer@example.org") == []
    assert any("restricted" in b for b in _source_verification_blockers(
        {**base, "licence_status": "restricted"}, "reviewer@example.org"))
    assert any("incomplete" in b for b in _source_verification_blockers(
        {**base, "data_version": None}, "reviewer@example.org"))
    assert any("incomplete" in b for b in _source_verification_blockers(
        {**base, "source_hash": None}, "reviewer@example.org"))
    assert any("self-approval" in b for b in _source_verification_blockers(
        base, "submitter@example.org"))
    # Legacy unregistered rows are exempt from version-metadata completeness.
    legacy = {**base, "source_id": None, "data_version": None, "source_hash": None}
    assert _source_verification_blockers(legacy, "reviewer@example.org") == []


# -- fake-client adjudication preservation -------------------------------------


def _conflict_setup():
    """Medicine with a verified first-doc indication + pending conflicting
    second-doc indication and a new-type warning candidate."""
    client, pipeline = _pipeline()
    repo = pipeline._repository
    pipeline.ingest_records([_us_record(setid="setid-a", sha=SHA_A)], source_name="Synthetic A", operator="T")
    repo.verify_source(client.tables["medicine_sources"][0]["id"], "DataReviewer", "synthetic assessment")
    first_claim = client.tables["medicine_claims"][0]
    repo.verify_claim(first_claim["id"], "ClinicalReviewer", "verified first document")

    second = _us_record(setid="setid-b", sha=SHA_B, claims=[
        _claim("indication", "Synthetic conflicting second-document indication.", "setid-b", SHA_B),
        _claim("warning", "Synthetic new warning candidate text.", "setid-b", SHA_B),
    ])
    report = pipeline.ingest_records([second], source_name="Synthetic B", operator="T")
    assert report.claims_attached == 2
    by_type = {}
    for c in client.tables["medicine_claims"]:
        by_type.setdefault(c["claim_type"], []).append(c)
    return client, repo, by_type


def test_verify_new_candidate_preserves_existing_verified_claim():
    client, repo, by_type = _conflict_setup()
    first = by_type["indication"][0]
    candidate = by_type["indication"][1]
    assert first["verification_status"] == "verified"
    assert candidate["verification_status"] == "pending_review"

    repo.verify_claim(candidate["id"], "ClinicalReviewer", "second document preferred on assessed merits")

    rows = {c["id"]: c for c in client.tables["medicine_claims"]}
    # Existing verified claim untouched in text, status, and reviewer.
    assert rows[first["id"]]["verification_status"] == "verified"
    assert rows[first["id"]]["claim_text"] == first["claim_text"]
    assert rows[first["id"]]["reviewer"] == "ClinicalReviewer"
    # Candidate independently verified; both passages retained.
    assert rows[candidate["id"]]["verification_status"] == "verified"
    assert rows[candidate["id"]]["claim_text"] != rows[first["id"]]["claim_text"]
    # Nothing published: medicine verification/publication gates still apply.
    assert client.tables["medicines"][0]["is_published"] is False
    with pytest.raises(ValueError):
        repo.publish_medicine(client.tables["medicines"][0]["id"], "Publisher")


def test_reject_and_correct_candidate_leave_verified_claim_untouched():
    client, repo, by_type = _conflict_setup()
    first = by_type["indication"][0]
    candidate = by_type["indication"][1]

    repo.reject_claim(candidate["id"], "ClinicalReviewer", "existing verified claim confirmed; candidate rejected")

    rows = {c["id"]: c for c in client.tables["medicine_claims"]}
    assert rows[candidate["id"]]["verification_status"] == "rejected"
    assert rows[first["id"]]["verification_status"] == "verified"
    assert rows[first["id"]]["claim_text"] == first["claim_text"]

    warning = by_type["warning"][0]
    corrected = repo.correct_claim(
        warning["id"], "ClinicalReviewer", "Synthetic corrected warning text.",
        "bounded correction with rationale",
    )
    rows = {c["id"]: c for c in client.tables["medicine_claims"]}
    assert corrected["supersedes_claim_id"] == warning["id"]
    assert rows[warning["id"]]["verification_status"] == "superseded"
    assert rows[corrected["id"]]["verification_status"] == "pending_review"
    assert rows[first["id"]]["verification_status"] == "verified"


def test_source_verification_is_independent_of_licence_and_claims():
    client, pipeline = _pipeline()
    repo = pipeline._repository
    pipeline.ingest_records([_us_record()], source_name="Synthetic", operator="T")
    source_row = client.tables["medicine_sources"][0]
    claim_row = client.tables["medicine_claims"][0]

    verified = repo.verify_source(source_row["id"], "DataReviewer", "identity/provenance assessed")
    assert verified["verification_status"] == "verified"
    # Licence permission (seeded permitted in the fake) plus source
    # verification verifies no claim and no medicine, publishes nothing.
    claim_now = next(c for c in client.tables["medicine_claims"] if c["id"] == claim_row["id"])
    assert claim_now["verification_status"] == "pending_review"
    assert client.tables["medicines"][0]["verification_status"] == "pending_review"
    assert client.tables["medicines"][0]["is_published"] is False

    # Audit completeness: source_verified recorded with actor and notes.
    audits = client.tables.get("medicine_audit_log", [])
    assert any(
        a["action"] == "source_verified" and a["actor"] == "DataReviewer"
        and "identity/provenance assessed" in str(a.get("details"))
        for a in audits
    )

    # Restricted licence fails closed at source verification.
    client2, pipeline2 = _pipeline()
    repo2 = pipeline2._repository
    pipeline2.ingest_records([_us_record()], source_name="Synthetic", operator="T")
    src2 = client2.tables["medicine_sources"][0]
    src2["licence_status"] = "restricted"
    with pytest.raises(ValueError, match="restricted"):
        repo2.verify_source(src2["id"], "DataReviewer", "attempt")


# -- env-gated hosted API tests (disposable PostgreSQL only) --------------------

_SEED_SQL_MEDICINE = (
    "insert into public.medicines"
    " (generic_name, normalized_name, country_code, regulatory_status,"
    "  verification_status, is_published)"
    " values (%s, %s, 'US', 'unknown', 'pending_review', false) returning id"
)


def _seed_source(medicine_id, *, sha, setid, version, submitted_by=None, licence="permitted"):
    rows = _api_sql(
        "insert into public.medicine_sources"
        " (medicine_id, title, url, source_type, publisher, jurisdiction,"
        "  source_hash, licence_status, verification_status, source_id,"
        "  reference_identifier, data_version, parser_name, parser_version,"
        "  extraction_run_id, submitted_by)"
        " values (%s,'Synthetic SPL 426','https://example.invalid/spl.xml',"
        "  'official_label','US National Library of Medicine (DailyMed)','US',"
        "  %s,%s,'pending_review','dailymed_spl',%s,%s,"
        "  'dailymed_spl','1.2.0','synthetic-run-426',%s) returning id",
        (medicine_id, sha, licence, setid, version, submitted_by),
    )
    return str(rows[0][0])


def _seed_claim(medicine_id, source_id, *, claim_type, text, status, is_verified, sha, reviewer=None):
    from datetime import datetime, timezone

    # DB check `medicine_claims_verified_requires_review`: verified rows
    # must carry reviewed_at (and the reviewer identity) at insert time.
    reviewed_at = datetime.now(timezone.utc) if status == "verified" else None
    review_notes = "Seeded verified counterpart (fixture)." if status == "verified" else None
    rows = _api_sql(
        "insert into public.medicine_claims"
        " (medicine_id, source_id, claim_type, claim_text, jurisdiction,"
        "  verification_status, is_verified, reviewer, reviewed_at, review_notes,"
        "  evidence_locator,"
        "  document_sha256, parser_name, parser_version, extraction_run_id,"
        "  evidence_classification)"
        " values (%s,%s,%s,%s,'US',%s,%s,%s,%s,%s,'Synthetic SPL section',%s,"
        "  'dailymed_spl','1.2.0','synthetic-run-426','direct_extraction') returning id",
        (medicine_id, source_id, claim_type, text, status, is_verified, reviewer,
         reviewed_at, review_notes, sha),
    )
    return str(rows[0][0])


def _seed_conflict_scenario(data_email=None):
    suffix = uuid.uuid4().hex[:8]
    generic = f"Synthetic426{suffix}"
    medicine_id = str(_api_sql(_SEED_SQL_MEDICINE, (generic, generic.lower()))[0][0])
    source1 = _seed_source(medicine_id, sha=SHA_A, setid="synthetic-setid-a", version=3)
    source2 = _seed_source(
        medicine_id, sha=SHA_B, setid="synthetic-setid-b", version=2,
        submitted_by=data_email,
    )
    verified_claim = _seed_claim(
        medicine_id, source1, claim_type="indication",
        text="Synthetic existing verified indication text.", status="verified",
        is_verified=True, sha=SHA_A, reviewer="clinician@example.org",
    )
    candidate = _seed_claim(
        medicine_id, source2, claim_type="indication",
        text="Synthetic conflicting candidate indication text.", status="pending_review",
        is_verified=False, sha=SHA_B,
    )
    warning = _seed_claim(
        medicine_id, source2, claim_type="warning",
        text="Synthetic new-type warning candidate text.", status="pending_review",
        is_verified=False, sha=SHA_B,
    )
    return {
        "medicine_id": medicine_id, "source1": source1, "source2": source2,
        "verified_claim": verified_claim, "candidate": candidate, "warning": warning,
    }


def _csrf(me):
    return {**API_ORIGIN, "X-CSRF-Token": me["csrf_token"]}


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_clinical_queue_filter_separates_conflicting_and_new(clinical_client, clinical_service):
    actors = _api_actors(clinical_client, clinical_service)
    seeded = _seed_conflict_scenario()
    clinician_client, _me = actors["clinician"]

    resp = clinician_client.get(
        "/api/admin/clinical/claims",
        params={"status": "pending_review", "queue": "conflicting_with_verified"},
    )
    assert resp.status_code == 200, resp.text
    ids = {item["id"] for item in resp.json()["items"]}
    assert ids == {seeded["candidate"]}
    assert resp.json()["items"][0]["queue_bucket"] == "conflicting_with_verified"

    resp = clinician_client.get(
        "/api/admin/clinical/claims",
        params={"status": "pending_review", "queue": "new_claim_type"},
    )
    assert resp.status_code == 200, resp.text
    ids = {item["id"] for item in resp.json()["items"]}
    assert ids == {seeded["warning"]}

    resp = clinician_client.get("/api/admin/clinical/claims", params={"queue": "bogus"})
    assert resp.status_code == 422


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_source_verification_rbac_selfapproval_and_audit(clinical_client, clinical_service):
    actors = _api_actors(clinical_client, clinical_service)
    data_client, data_me = actors["data"]
    clinician_client, clinician_me = actors["clinician"]
    root_client, root_me = actors["root"]
    seeded = _seed_conflict_scenario(data_email=data_me["user"]["email"])

    # Clinical Reviewer lacks sources.licence.review -> 403.
    resp = clinician_client.post(
        f"/api/admin/clinical/sources/{seeded['source1']}/verify",
        json={"rationale": "assessed"}, headers=_csrf(clinician_me),
    )
    assert resp.status_code == 403, resp.text

    # Missing rationale -> 422 (fail closed, nothing recorded).
    resp = data_client.post(
        f"/api/admin/clinical/sources/{seeded['source1']}/verify",
        json={"rationale": "  "}, headers=_csrf(data_me),
    )
    assert resp.status_code == 422, resp.text

    # Data Reviewer verifies source1 (submitted_by NULL) with rationale.
    resp = data_client.post(
        f"/api/admin/clinical/sources/{seeded['source1']}/verify",
        json={"rationale": "identity, provenance, version and licence assessed"},
        headers=_csrf(data_me),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "verified" and body["previous_status"] == "pending_review"
    assert body["reviewer"] == data_me["user"]["email"]

    # Re-verification conflicts (409), never silently re-recorded.
    resp = data_client.post(
        f"/api/admin/clinical/sources/{seeded['source1']}/verify",
        json={"rationale": "again"}, headers=_csrf(data_me),
    )
    assert resp.status_code == 409, resp.text

    # Self-submission blocked for the Data Reviewer on source2 -> 422.
    resp = data_client.post(
        f"/api/admin/clinical/sources/{seeded['source2']}/verify",
        json={"rationale": "own submission"}, headers=_csrf(data_me),
    )
    assert resp.status_code == 422 and "self-approval" in resp.json()["detail"], resp.text

    # Super Admin (all permissions, different identity) may verify source2.
    # Re-fetch /me first: the root client's CSRF token rotates on /me calls
    # made internally by the invite helper.
    root_me = root_client.get("/api/admin/auth/me").json()
    resp = root_client.post(
        f"/api/admin/clinical/sources/{seeded['source2']}/verify",
        json={"rationale": "independent assessment by Super Admin"},
        headers=_csrf(root_me),
    )
    assert resp.status_code == 200, resp.text

    # Audit completeness: dual logs carry reviewer, previous/new state, reason.
    med_audit = _api_sql(
        "select action, actor, details from public.medicine_audit_log"
        " where medicine_id = %s and action = 'source_verified'",
        (seeded["medicine_id"],),
    )
    assert len(med_audit) == 2
    admin_audit = _api_sql(
        "select event_type, target_id from public.admin_audit_logs"
        " where event_type = 'clinical_source_verification'"
    )
    assert len(admin_audit) == 2
    # Source verification verified no claim and published nothing.
    claims = _api_sql(
        "select verification_status from public.medicine_claims where medicine_id = %s"
        " and id = %s",
        (seeded["medicine_id"], seeded["candidate"]),
    )
    assert claims[0][0] == "pending_review"
    published = _api_sql(
        "select is_published from public.medicines where id = %s", (seeded["medicine_id"],)
    )
    assert published[0][0] is False


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_adjudication_verify_candidate_preserves_verified_counterpart(
    clinical_client, clinical_service
):
    actors = _api_actors(clinical_client, clinical_service)
    clinician_client, clinician_me = actors["clinician"]
    seeded = _seed_conflict_scenario()

    resp = clinician_client.post(
        f"/api/admin/clinical/claims/{seeded['candidate']}/decision",
        json={
            "decision": "verify",
            "reason": "second document passage independently assessed as clinically correct",
        },
        headers=_csrf(clinician_me),
    )
    assert resp.status_code == 200, resp.text

    rows = _api_sql(
        "select id::text, claim_text, verification_status, reviewer, is_verified"
        " from public.medicine_claims where medicine_id = %s order by created_at",
        (seeded["medicine_id"],),
    )
    by_id = {r[0]: r for r in rows}
    # Existing verified claim preserved verbatim (never auto-replaced).
    assert by_id[seeded["verified_claim"]][1] == "Synthetic existing verified indication text."
    assert by_id[seeded["verified_claim"]][2] == "verified"
    assert by_id[seeded["verified_claim"]][3] == "clinician@example.org"
    # Candidate verified on its own merits; warning untouched.
    assert by_id[seeded["candidate"]][2] == "verified"
    assert by_id[seeded["warning"]][2] == "pending_review"


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_claim_verify_blocked_for_source_submitter(clinical_client, clinical_service):
    # Phase 4.27 separation of duties: the clinician who submitted the
    # candidate's source cannot verify its claims.
    actors = _api_actors(clinical_client, clinical_service)
    clinician_client, clinician_me = actors["clinician"]
    seeded = _seed_conflict_scenario(data_email=clinician_me["user"]["email"])

    resp = clinician_client.post(
        f"/api/admin/clinical/claims/{seeded['candidate']}/decision",
        json={"decision": "verify", "reason": "self-verification attempt"},
        headers=_csrf(clinician_me),
    )
    assert resp.status_code == 422 and "self-approval" in resp.json()["detail"], resp.text
    rows = _api_sql(
        "select verification_status from public.medicine_claims where id = %s",
        (seeded["candidate"],),
    )
    assert rows[0][0] == "pending_review"
