"""Phase 4.28 tests: multi-jurisdiction publication governance.

Pure evaluator tests pin all ten eligibility gates independently, the
jurisdiction separation matrix (IN/US/GB/EU/GLOBAL), and dosage
non-representability. Env-gated API tests (disposable PostgreSQL via
MEDIMIND_ADMIN_TEST_DATABASE_URL, fixtures imported from the Phase 4.23
module) cover Super Admin / Publisher authorization, denial for Clinical
Reviewer / Data Reviewer / Auditor, mandatory rationale, CSRF/Origin
enforcement, session-derived actor identity, forged-field rejection, fresh
server-side re-evaluation, transactional rollback, duplicate/concurrent
protection, dual audit completeness, jurisdiction isolation, DailyMed
licence preservation, and fail-closed unknown/incomplete evidence.

Synthetic fixtures and disposable PostgreSQL only. Nothing here touches
production, calls a production publication endpoint, or publishes any
real medicine.
"""

import copy
import hashlib
import threading
import uuid
from datetime import datetime, timezone

import pytest

from app.admin.publication_service import GATE_IDS, evaluate_eligibility
from app.models import CLAIM_TYPES
from app.ingestion.validator import validate_record

from test_phase423_clinical_review import (
    API_DSN,
    API_ORIGIN,
    SHA_A,
    SHA_B,
    _api_actors,
    _api_invite,
    _api_sql,
    _claim,
    _us_record,
    clinical_client,
    clinical_service,
)

PUB = "review.publish"


# -- pure evaluator fixtures ----------------------------------------------------


def _pure_medicine(**overrides):
    base = {
        "id": "med-pure-1",
        "generic_name": "Syntheticcillin",
        "country_code": "GB",
        "regulatory_status": "approved",
        "verification_status": "verified",
        "is_published": False,
    }
    base.update(overrides)
    return base


def _pure_source(**overrides):
    base = {
        "id": "src-pure-1",
        "medicine_id": "med-pure-1",
        "is_verified": True,
        "verification_status": "verified",
        "source_id": "synthetic_registered",
        "source_hash": SHA_A,
        "reference_identifier": "synthetic-ref-428",
        "data_version": 2,
        "jurisdiction": "GB",
        "licence_status": "permitted",
    }
    base.update(overrides)
    return base


def _pure_claim(**overrides):
    base = {
        "id": "claim-pure-1",
        "medicine_id": "med-pure-1",
        "source_id": "src-pure-1",
        "claim_type": "indication",
        "jurisdiction": "GB",
        "verification_status": "verified",
        "is_verified": True,
    }
    base.update(overrides)
    return base


def _eval(medicine, sources, claims, licence=None, perms=(PUB,)):
    if licence is None:
        licence = {"synthetic_registered": "permitted"}
    return evaluate_eligibility(medicine, sources, claims, licence, perms)


def _gate(ev, gate_id):
    return next(g for g in ev["gates"] if g["id"] == gate_id)


def _baseline():
    return _pure_medicine(), [_pure_source()], [_pure_claim()]


# -- pure: eligible baselines + legacy exemptions --------------------------------


def test_pure_eligible_baselines_gb_and_eu():
    assert [g for g in GATE_IDS] == [
        "medicine_identity", "source_verification", "clinical_verification",
        "conflict_resolution", "provenance_metadata", "jurisdiction_consistency",
        "licence_scopes", "regulatory_status", "publisher_authorization",
        "repository_gates",
    ]
    medicine, sources, claims = _baseline()
    ev = _eval(medicine, sources, claims)
    assert ev["eligible"] is True and ev["blocked_gate_ids"] == []
    assert ev["jurisdiction"] == "GB"
    assert all(g["status"] == "passed" for g in ev["gates"])

    eu_medicine, eu_sources, eu_claims = _baseline()
    eu_medicine["country_code"] = "EU"
    eu_sources[0]["jurisdiction"] = "EU"
    eu_claims[0]["jurisdiction"] = "EU"
    ev_eu = _eval(eu_medicine, eu_sources, eu_claims)
    assert ev_eu["eligible"] is True and ev_eu["jurisdiction"] == "EU"


def test_pure_legacy_source_exemptions_not_applicable():
    medicine, _, claims = _baseline()
    legacy_source = _pure_source(source_id=None, source_hash=None,
                                 reference_identifier=None, data_version=None)
    ev = _eval(medicine, [legacy_source], claims, licence={})
    assert _gate(ev, "licence_scopes")["status"] == "not_applicable"
    assert _gate(ev, "provenance_metadata")["status"] == "not_applicable"
    assert ev["eligible"] is True


def test_pure_already_published_not_eligible():
    medicine, sources, claims = _baseline()
    medicine["is_published"] = True
    ev = _eval(medicine, sources, claims)
    assert ev["already_published"] is True and ev["eligible"] is False


# -- pure: each gate blocks independently ------------------------------------------


def test_pure_gate_medicine_identity():
    _, sources, claims = _baseline()
    ev = _eval(_pure_medicine(verification_status="pending_review"), sources, claims)
    assert _gate(ev, "medicine_identity")["status"] == "blocked"
    assert ev["eligible"] is False
    ev_rejected = _eval(_pure_medicine(verification_status="rejected"), sources, claims)
    assert _gate(ev_rejected, "medicine_identity")["status"] == "blocked"
    assert ev_rejected["eligible"] is False


def test_pure_gate_source_verification():
    medicine, _, claims = _baseline()
    # No verified source at all.
    ev = _eval(medicine, [_pure_source(is_verified=False, verification_status="pending_review")], claims)
    assert _gate(ev, "source_verification")["status"] == "blocked"
    assert ev["eligible"] is False
    # Verified source exists, but the relied-on source is unverified.
    relied = _pure_source(id="src-relied", is_verified=False, verification_status="pending_review")
    other = _pure_source(id="src-other")
    claim = _pure_claim(source_id="src-relied")
    ev2 = _eval(medicine, [other, relied], [claim], licence={
        "synthetic_registered": "permitted",
    })
    assert _gate(ev2, "source_verification")["status"] == "blocked"
    assert any("src-relied" in item for item in _gate(ev2, "source_verification")["outstanding"])
    # No sources at all.
    ev3 = _eval(medicine, [], claims)
    assert _gate(ev3, "source_verification")["status"] == "blocked"


def test_pure_gate_clinical_verification():
    medicine, sources, _ = _baseline()
    ev = _eval(medicine, sources, [_pure_claim(verification_status="rejected", is_verified=False)])
    assert _gate(ev, "clinical_verification")["status"] == "blocked"
    assert ev["eligible"] is False
    # Status says verified but flag does not: repository predicate requires both.
    ev2 = _eval(medicine, sources, [_pure_claim(is_verified=False)])
    assert _gate(ev2, "clinical_verification")["status"] == "blocked"


def test_pure_gate_conflict_resolution():
    medicine, sources, claims = _baseline()
    pending = _pure_claim(id="claim-pure-2", claim_type="warning",
                          verification_status="pending_review", is_verified=False)
    ev = _eval(medicine, sources, claims + [pending])
    assert _gate(ev, "conflict_resolution")["status"] == "blocked"
    assert ev["eligible"] is False
    needs = _pure_claim(id="claim-pure-3", claim_type="storage",
                        verification_status="needs_correction", is_verified=False)
    ev2 = _eval(medicine, sources, claims + [needs])
    assert _gate(ev2, "conflict_resolution")["status"] == "blocked"


def test_pure_gate_provenance_metadata():
    medicine, _, claims = _baseline()
    for missing in ("source_hash", "reference_identifier", "data_version"):
        broken = _pure_source(**{missing: None})
        ev = _eval(medicine, [broken], claims)
        assert _gate(ev, "provenance_metadata")["status"] == "blocked", missing
        assert ev["eligible"] is False, missing


def test_pure_gate_jurisdiction_consistency():
    medicine, sources, _ = _baseline()
    ev = _eval(medicine, sources, [_pure_claim(jurisdiction="US")])
    assert _gate(ev, "jurisdiction_consistency")["status"] == "blocked"
    assert ev["eligible"] is False
    # Unknown/unsupported medicine jurisdiction fails closed.
    ev2 = _eval(_pure_medicine(country_code="XX"), sources, [_pure_claim(jurisdiction="XX")])
    assert _gate(ev2, "jurisdiction_consistency")["status"] == "blocked"
    ev3 = _eval(_pure_medicine(country_code=""), sources, [_pure_claim(jurisdiction=None)])
    assert _gate(ev3, "jurisdiction_consistency")["status"] == "blocked"


def test_pure_gate_licence_scopes():
    medicine, sources, claims = _baseline()
    for latest in ("deferred", "not_permitted", "permitted_with_restrictions", None):
        licence = {} if latest is None else {"synthetic_registered": latest}
        ev = _eval(medicine, sources, claims, licence=licence)
        assert _gate(ev, "licence_scopes")["status"] == "blocked", latest
        assert ev["eligible"] is False, latest


def test_pure_gate_regulatory_status():
    _, sources, claims = _baseline()
    for regulatory in ("unknown", "withdrawn", "restricted"):
        ev = _eval(_pure_medicine(regulatory_status=regulatory), sources, claims)
        assert _gate(ev, "regulatory_status")["status"] == "blocked", regulatory
        assert ev["eligible"] is False, regulatory
        # Unknown approval is explained distinctly from pending verification.
        assert "unknown" in _gate(ev, "regulatory_status")["explanation"] or regulatory != "unknown"


def test_pure_gate_publisher_authorization():
    medicine, sources, claims = _baseline()
    ev = _eval(medicine, sources, claims, perms=("records.view", "review.claims.verify"))
    assert _gate(ev, "publisher_authorization")["status"] == "blocked"
    assert ev["eligible"] is False
    ev_none = _eval(medicine, sources, claims, perms=())
    assert _gate(ev_none, "publisher_authorization")["status"] == "blocked"


def test_pure_gate_repository_gates_strict_source_flag():
    # Status says verified but the is_verified flag does not (inconsistent
    # row): the lenient source gate passes, the strict repository mirror
    # blocks -- the hosted path is never looser than the repository.
    medicine, _, claims = _baseline()
    inconsistent = _pure_source(is_verified=False, verification_status="verified")
    ev = _eval(medicine, [inconsistent], claims)
    assert _gate(ev, "repository_gates")["status"] == "blocked"
    assert ev["eligible"] is False


# -- pure: jurisdiction separation matrix ------------------------------------------


def test_pure_jurisdiction_separation_matrix():
    # US evidence never satisfies an IN medicine; IN never satisfies US;
    # EU never satisfies GB; GLOBAL guidance never satisfies GB.
    for med_country, claim_country in (
        ("IN", "US"), ("US", "IN"), ("GB", "EU"), ("EU", "GB"), ("GB", "GLOBAL"),
        ("IN", "GLOBAL"), ("US", "GLOBAL"),
    ):
        medicine = _pure_medicine(country_code=med_country)
        source = _pure_source(jurisdiction=claim_country)
        claim = _pure_claim(jurisdiction=claim_country)
        ev = _eval(medicine, [source], [claim])
        assert _gate(ev, "jurisdiction_consistency")["status"] == "blocked", (med_country, claim_country)
        assert ev["eligible"] is False, (med_country, claim_country)
    # Same-jurisdiction pairs pass the jurisdiction gate.
    for country in ("IN", "US", "GB", "EU"):
        medicine = _pure_medicine(country_code=country)
        source = _pure_source(jurisdiction=country)
        claim = _pure_claim(jurisdiction=country)
        ev = _eval(medicine, [source], [claim])
        assert _gate(ev, "jurisdiction_consistency")["status"] == "passed", country
        assert ev["eligible"] is True, country
    # GLOBAL is extensible at evaluator level: a GLOBAL record with GLOBAL
    # claims passes jurisdiction consistency. Migration 23 widens the DB
    # columns to text so GLOBAL medicine rows are representable too.
    medicine = _pure_medicine(country_code="GLOBAL")
    source = _pure_source(jurisdiction="GLOBAL")
    claim = _pure_claim(jurisdiction="GLOBAL")
    ev = _eval(medicine, [source], [claim])
    assert _gate(ev, "jurisdiction_consistency")["status"] == "passed"
    assert ev["eligible"] is True


def test_pure_evaluator_does_not_mutate_inputs():
    medicine, sources, claims = _baseline()
    snapshot = copy.deepcopy((medicine, sources, claims))
    _eval(medicine, sources, claims)
    assert (medicine, sources, claims) == snapshot


# -- pure: dosage restrictions preserved -------------------------------------------


def test_pure_dosage_not_representable():
    assert "dosage" not in CLAIM_TYPES
    assert set(CLAIM_TYPES) == {
        "indication", "contraindication", "warning",
        "interaction", "storage", "side_effect",
    }
    record = _us_record()
    record["claims"] = [_claim("dosage", "Take two tablets twice daily.", "setid-a", SHA_A)]
    _staged, errors = validate_record(record)
    assert errors and any("dosage" in e for e in errors), errors


def test_pure_validator_country_code_global_and_unknown():
    # Migration 23 + models.JURISDICTIONS: GLOBAL is a known medicine
    # jurisdiction; unknown codes fail closed at validation.
    record = _us_record()
    record["country_code"] = "GLOBAL"
    staged, errors = validate_record(record)
    assert errors == [], errors
    assert staged.medicine.country_code == "GLOBAL"

    record = _us_record()
    record["country_code"] = "XX"
    _staged, errors = validate_record(record)
    assert errors and any("country_code" in e for e in errors), errors


# -- env-gated hosted API helpers ----------------------------------------------------


@pytest.fixture()
def publication_client(clinical_client):
    if not API_DSN:
        pytest.skip("MEDIMIND_ADMIN_TEST_DATABASE_URL not set (disposable PostgreSQL required)")
    from app.admin.publication_router import get_publication_service
    from app.admin.publication_service import PublicationService
    from app.main import app

    app.dependency_overrides[get_publication_service] = lambda: PublicationService(API_DSN)
    try:
        yield clinical_client
    finally:
        app.dependency_overrides.pop(get_publication_service, None)


def _pub_actors(clinical_client, clinical_service):
    actors = _api_actors(clinical_client, clinical_service)
    publisher_client, publisher_me = _api_invite(
        clinical_client, "publisher428@example.org", "Publisher"
    )
    auditor_client, auditor_me = _api_invite(
        clinical_client, "auditor428@example.org", "Auditor"
    )
    actors["publisher"] = (publisher_client, publisher_me)
    actors["auditor"] = (auditor_client, auditor_me)
    return actors


def _headers(client):
    me = client.get("/api/admin/auth/me")
    assert me.status_code == 200, me.text
    return {**API_ORIGIN, "X-CSRF-Token": me.json()["csrf_token"]}


def _seed_pub_medicine(country="GB", *, regulatory="approved", med_status="verified",
                       strength="10 mg", registered=False, source_verified=True,
                       licence_publish="permitted",
                       claim_specs=(("indication", "verified"),),
                       claim_jurisdiction=None, source_jurisdiction=None):
    """Seed one synthetic medicine + source + claims in the disposable DB."""
    suffix = uuid.uuid4().hex[:8]
    generic = f"Syntheticpub{suffix}"
    med_verified = med_status == "verified"
    now = datetime.now(timezone.utc)
    rows = _api_sql(
        "insert into public.medicines"
        " (generic_name, normalized_name, manufacturer, strength_text,"
        "  dosage_form, route_of_admin, country_code, regulatory_status,"
        "  verification_status, is_published, verified_by, verified_at)"
        " values (%s,%s,'Synthetic Laboratories 428',%s,'Tablet','oral',%s,%s,%s,false,%s,%s)"
        " returning id",
        (generic, generic.lower(), strength, country, regulatory, med_status,
         "clinician428@example.org" if med_verified else None,
         now if med_verified else None),
    )
    medicine_id = str(rows[0][0])

    if registered:
        reg_source_id, ref_id, data_version, sha = "dailymed_spl", "synthetic-setid-428", 1, SHA_A
    else:
        reg_source_id, ref_id, data_version, sha = None, None, None, SHA_B
    rows = _api_sql(
        "insert into public.medicine_sources"
        " (medicine_id, title, url, source_type, publisher, jurisdiction,"
        "  source_hash, licence_status, verification_status, is_verified,"
        "  source_id, reference_identifier, data_version, parser_name,"
        "  parser_version, extraction_run_id, reviewer, verified_at)"
        " values (%s,'Synthetic source 428','https://example.invalid/spl428.xml',"
        "  'official_label','Synthetic publisher 428',%s,%s,'permitted',%s,%s,"
        "  %s,%s,%s,'dailymed_spl','1.2.0','synthetic-run-428',%s,%s) returning id",
        (medicine_id, source_jurisdiction or country, sha,
         "verified" if source_verified else "pending_review", source_verified,
         reg_source_id, ref_id, data_version,
         "data428@example.org" if source_verified else None,
         now if source_verified else None),
    )
    source_id = str(rows[0][0])

    if registered and licence_publish is not None:
        _api_sql(
            "insert into public.source_licence_decisions"
            " (source_id, scope, decision, evidence_reference, reason, reviewer_id)"
            " values ('dailymed_spl','publish',%s,'synthetic-428-seed','Synthetic fixture.',null)",
            (licence_publish,),
        )

    claim_ids = []
    for claim_type, claim_status in claim_specs:
        verified = claim_status == "verified"
        rows = _api_sql(
            "insert into public.medicine_claims"
            " (medicine_id, source_id, claim_type, claim_text, jurisdiction,"
            "  verification_status, is_verified, reviewer, reviewed_at, review_notes,"
            "  evidence_locator, document_sha256, parser_name, parser_version,"
            "  extraction_run_id, evidence_classification)"
            " values (%s,%s,%s,'Synthetic 428 claim text.',%s,%s,%s,%s,%s,%s,"
            "  'Synthetic SPL section 428',%s,'dailymed_spl','1.2.0',"
            "  'synthetic-run-428','direct_extraction') returning id",
            (medicine_id, source_id, claim_type,
             claim_jurisdiction or country, claim_status, verified,
             "clinician428@example.org" if verified else None,
             now if verified else None,
             "Seeded verified claim (fixture)." if verified else None,
             sha),
        )
        claim_ids.append(str(rows[0][0]))
    return {"medicine_id": medicine_id, "source_id": source_id,
            "claim_ids": claim_ids, "generic_name": generic}


def _publish_url(medicine_id):
    return f"/api/admin/publication/medicines/{medicine_id}/publish"


def _eligibility_url(medicine_id):
    return f"/api/admin/publication/medicines/{medicine_id}/eligibility"


def _is_published(medicine_id):
    rows = _api_sql("select is_published from public.medicines where id = %s", (medicine_id,))
    return rows[0][0]


def _published_audit_counts(medicine_id):
    med_audits = _api_sql(
        "select count(*) from public.medicine_audit_log"
        " where medicine_id = %s and action = 'published'",
        (medicine_id,),
    )[0][0]
    admin_audits = _api_sql(
        "select count(*) from public.admin_audit_logs"
        " where event_type = 'medicine_publication' and target_id = %s",
        (medicine_id,),
    )[0][0]
    return int(med_audits), int(admin_audits)


# -- env-gated hosted API tests -------------------------------------------------------


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_permission_matrix_review_publish_only_super_admin_and_publisher(
        publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    expected = {"root": True, "publisher": True, "clinician": False, "data": False, "auditor": False}
    for name, should_hold in expected.items():
        client, _me = actors[name]
        me = client.get("/api/admin/auth/me")
        assert me.status_code == 200, (name, me.text)
        perms = me.json()["permissions"]
        assert (PUB in perms) is should_hold, (name, perms)
        assert "records.view" in perms, (name, perms)


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_super_admin_publishes_eligible_gb_with_dual_audit(
        publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    root_client, _root_me = actors["root"]
    seeded = _seed_pub_medicine("GB")

    eligibility = root_client.get(_eligibility_url(seeded["medicine_id"]))
    assert eligibility.status_code == 200, eligibility.text
    body = eligibility.json()
    assert body["eligible"] is True and body["jurisdiction"] == "GB"
    assert body["blocked_gate_ids"] == []
    # Super Admin flag is present, but with no blocked gates there is
    # nothing to bypass and the publish response reports no bypass.
    assert body["super_admin_bypass"] is True

    resp = root_client.post(
        _publish_url(seeded["medicine_id"]),
        json={"rationale": "synthetic GB publication approved by test"},
        headers=_headers(root_client),
    )
    assert resp.status_code == 200, resp.text
    out = resp.json()
    assert out["status"] == "published" and out["is_published"] is True
    assert out["super_admin_bypass"] is False and out["bypassed_gate_ids"] == []
    assert out["jurisdiction"] == "GB"
    assert out["publisher"] == "root@example.org"
    assert _is_published(seeded["medicine_id"]) is True

    # Dual audit completeness: medicine audit + admin audit, session actor.
    audits = _api_sql(
        "select actor, details from public.medicine_audit_log"
        " where medicine_id = %s and action = 'published'",
        (seeded["medicine_id"],),
    )
    assert len(audits) == 1 and audits[0][0] == "root@example.org"
    assert "synthetic GB publication" in str(audits[0][1])
    admin_audits = _api_sql(
        "select actor_id from public.admin_audit_logs"
        " where event_type = 'medicine_publication' and target_id = %s",
        (seeded["medicine_id"],),
    )
    root_id = _api_sql("select id from public.admin_users where email = 'root@example.org'")[0][0]
    assert admin_audits == [(root_id,)]
    assert _published_audit_counts(seeded["medicine_id"]) == (1, 1)


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_publisher_publishes_eligible_eu(publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    publisher_client, _me = actors["publisher"]
    seeded = _seed_pub_medicine("EU", strength="20 mg")

    resp = publisher_client.post(
        _publish_url(seeded["medicine_id"]),
        json={"rationale": "synthetic EU publication approved by test", "jurisdiction": "EU"},
        headers=_headers(publisher_client),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["jurisdiction"] == "EU"
    assert resp.json()["publisher"] == "publisher428@example.org"
    assert _is_published(seeded["medicine_id"]) is True
    assert _published_audit_counts(seeded["medicine_id"]) == (1, 1)


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_clinician_data_auditor_denied_publication(
        publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    seeded = _seed_pub_medicine("GB")
    for name in ("clinician", "data", "auditor"):
        client, _me = actors[name]
        # Reads are allowed (records.view); publication is not.
        eligibility = client.get(_eligibility_url(seeded["medicine_id"]))
        assert eligibility.status_code == 200, (name, eligibility.text)
        resp = client.post(
            _publish_url(seeded["medicine_id"]),
            json={"rationale": "synthetic denial probe"},
            headers=_headers(client),
        )
        assert resp.status_code == 403, (name, resp.text)
        assert _is_published(seeded["medicine_id"]) is False, name
    assert _published_audit_counts(seeded["medicine_id"]) == (0, 0)


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_super_admin_bypass_publishes_blocked_medicine_with_audited_gates(
        publication_client, clinical_service):
    # Phase 4.34 owner-directed relaxation: a session-derived Super Admin
    # may publish despite blocked gates. The bypass is explicit: the
    # eligibility payload flags it, and both audit trails record every
    # bypassed gate. Already-published idempotency still applies (409).
    actors = _pub_actors(publication_client, clinical_service)
    root_client, _me = actors["root"]
    seeded = _seed_pub_medicine(
        "GB", claim_specs=(("indication", "verified"), ("warning", "pending_review"))
    )

    eligibility = root_client.get(_eligibility_url(seeded["medicine_id"]))
    assert eligibility.status_code == 200, eligibility.text
    body = eligibility.json()
    assert body["eligible"] is False
    assert body["super_admin_bypass"] is True
    # The undecided claim blocks conflict_resolution and its strict
    # repository_gates mirror; both are bypassed and recorded.
    assert body["blocked_gate_ids"] == ["conflict_resolution", "repository_gates"]

    resp = root_client.post(
        _publish_url(seeded["medicine_id"]),
        json={"rationale": "synthetic super admin bypass publication"},
        headers=_headers(root_client),
    )
    assert resp.status_code == 200, resp.text
    out = resp.json()
    assert out["status"] == "published" and out["is_published"] is True
    assert out["super_admin_bypass"] is True
    assert out["bypassed_gate_ids"] == ["conflict_resolution", "repository_gates"]
    assert _is_published(seeded["medicine_id"]) is True

    audits = _api_sql(
        "select actor, details from public.medicine_audit_log"
        " where medicine_id = %s and action = 'published'",
        (seeded["medicine_id"],),
    )
    assert len(audits) == 1 and audits[0][0] == "root@example.org"
    details_text = str(audits[0][1])
    assert "bypassed_gates" in details_text
    assert "conflict_resolution" in details_text
    admin_audits = _api_sql(
        "select reason from public.admin_audit_logs"
        " where event_type = 'medicine_publication' and target_id = %s",
        (seeded["medicine_id"],),
    )
    assert len(admin_audits) == 1
    assert "super_admin_bypass=bypassed_gates:conflict_resolution,repository_gates" in admin_audits[0][0]
    assert _published_audit_counts(seeded["medicine_id"]) == (1, 1)

    # Idempotency is not a gate: a second bypass publish still conflicts.
    duplicate = root_client.post(
        _publish_url(seeded["medicine_id"]),
        json={"rationale": "synthetic duplicate bypass attempt"},
        headers=_headers(root_client),
    )
    assert duplicate.status_code == 409, duplicate.text
    assert _published_audit_counts(seeded["medicine_id"]) == (1, 1)


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_publisher_cannot_bypass_blocked_gates(
        publication_client, clinical_service):
    # The Phase 4.34 relaxation is Super-Admin-only: a Publisher with
    # review.publish is still blocked by any failed gate (422, no writes).
    actors = _pub_actors(publication_client, clinical_service)
    publisher_client, _me = actors["publisher"]
    seeded = _seed_pub_medicine(
        "GB", claim_specs=(("indication", "verified"), ("warning", "pending_review"))
    )

    eligibility = publisher_client.get(_eligibility_url(seeded["medicine_id"]))
    assert eligibility.status_code == 200, eligibility.text
    body = eligibility.json()
    assert body["eligible"] is False
    assert body["super_admin_bypass"] is False

    resp = publisher_client.post(
        _publish_url(seeded["medicine_id"]),
        json={"rationale": "synthetic publisher bypass attempt"},
        headers=_headers(publisher_client),
    )
    assert resp.status_code == 422, resp.text
    assert "conflict_resolution" in resp.json()["detail"]
    assert _is_published(seeded["medicine_id"]) is False
    assert _published_audit_counts(seeded["medicine_id"]) == (0, 0)


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_super_admin_bypass_covers_unverified_identity_but_not_rationale(
        publication_client, clinical_service):
    # Bypass covers every gate, including medicine_identity and
    # regulatory_status; the mandatory rationale is a request invariant,
    # not a gate, and still blocks a Super Admin publish (422).
    actors = _pub_actors(publication_client, clinical_service)
    root_client, _me = actors["root"]
    seeded = _seed_pub_medicine(
        "GB",
        regulatory="unknown",
        med_status="pending_review",
        claim_specs=(("indication", "pending_review"),),
    )
    headers = _headers(root_client)

    blank = root_client.post(
        _publish_url(seeded["medicine_id"]),
        json={"rationale": "   "},
        headers=headers,
    )
    assert blank.status_code == 422, blank.text
    assert "rationale" in blank.json()["detail"]
    assert _is_published(seeded["medicine_id"]) is False

    resp = root_client.post(
        _publish_url(seeded["medicine_id"]),
        json={"rationale": "synthetic bypass of unverified identity"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    out = resp.json()
    assert out["super_admin_bypass"] is True
    bypassed = set(out["bypassed_gate_ids"])
    assert {"medicine_identity", "clinical_verification",
            "conflict_resolution", "regulatory_status"} <= bypassed
    assert _is_published(seeded["medicine_id"]) is True
    # Identity itself was not rewritten by publication: still pending.
    status = _api_sql(
        "select verification_status from public.medicines where id = %s",
        (seeded["medicine_id"],),
    )[0][0]
    assert status == "pending_review"
    assert _published_audit_counts(seeded["medicine_id"]) == (1, 1)


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_mandatory_rationale(publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    publisher_client, _me = actors["publisher"]
    seeded = _seed_pub_medicine("GB")
    headers = _headers(publisher_client)

    missing = publisher_client.post(_publish_url(seeded["medicine_id"]), json={}, headers=headers)
    assert missing.status_code == 422, missing.text
    blank = publisher_client.post(
        _publish_url(seeded["medicine_id"]), json={"rationale": "   "}, headers=headers
    )
    assert blank.status_code == 422, blank.text
    assert "rationale" in blank.json()["detail"]
    assert _is_published(seeded["medicine_id"]) is False
    assert _published_audit_counts(seeded["medicine_id"]) == (0, 0)


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_csrf_and_origin_enforcement(publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    publisher_client, _me = actors["publisher"]
    seeded = _seed_pub_medicine("GB")
    good_headers = _headers(publisher_client)

    no_csrf = publisher_client.post(
        _publish_url(seeded["medicine_id"]),
        json={"rationale": "synthetic csrf probe"},
        headers={**API_ORIGIN},
    )
    assert no_csrf.status_code == 403, no_csrf.text

    bad_origin = publisher_client.post(
        _publish_url(seeded["medicine_id"]),
        json={"rationale": "synthetic origin probe"},
        headers={"Origin": "https://evil.example.invalid",
                 "X-CSRF-Token": good_headers["X-CSRF-Token"]},
    )
    assert bad_origin.status_code == 403, bad_origin.text
    assert _is_published(seeded["medicine_id"]) is False
    assert _published_audit_counts(seeded["medicine_id"]) == (0, 0)


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_session_derived_actor_and_forged_fields_ignored(
        publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    publisher_client, _me = actors["publisher"]
    seeded = _seed_pub_medicine("GB")
    headers = _headers(publisher_client)

    forged = {
        "rationale": "synthetic forged-field probe",
        "publisher": "root@example.org",
        "actor_email": "root@example.org",
        "eligible": True,
        "gates": {},
        "is_published": False,
    }
    resp = publisher_client.post(_publish_url(seeded["medicine_id"]), json=forged, headers=headers)
    assert resp.status_code == 200, resp.text
    # Identity is the session actor, never the forged body fields.
    assert resp.json()["publisher"] == "publisher428@example.org"
    audits = _api_sql(
        "select actor from public.medicine_audit_log"
        " where medicine_id = %s and action = 'published'",
        (seeded["medicine_id"],),
    )
    assert audits == [("publisher428@example.org",)]


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_client_forged_eligibility_cannot_publish_blocked_medicine(
        publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    publisher_client, _me = actors["publisher"]
    blocked = _seed_pub_medicine("GB", regulatory="unknown")
    headers = _headers(publisher_client)

    forged = {
        "rationale": "synthetic forged eligibility probe",
        "eligible": True,
        "blocked_gate_ids": [],
        "gates": {"regulatory_status": "passed"},
        "regulatory_status": "approved",
        "is_published": True,
    }
    resp = publisher_client.post(_publish_url(blocked["medicine_id"]), json=forged, headers=headers)
    assert resp.status_code == 422, resp.text
    assert "regulatory_status" in resp.json()["detail"]
    assert _is_published(blocked["medicine_id"]) is False
    assert _published_audit_counts(blocked["medicine_id"]) == (0, 0)


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_fresh_server_side_evaluation_immediately_before_publish(
        publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    publisher_client, _me = actors["publisher"]
    seeded = _seed_pub_medicine("GB")
    headers = _headers(publisher_client)

    before = publisher_client.get(_eligibility_url(seeded["medicine_id"]))
    assert before.status_code == 200 and before.json()["eligible"] is True, before.text

    # A new undecided claim appears after the eligibility read: the publish
    # decision must re-evaluate and block.
    _api_sql(
        "insert into public.medicine_claims"
        " (medicine_id, source_id, claim_type, claim_text, jurisdiction,"
        "  verification_status, is_verified, evidence_locator, document_sha256,"
        "  parser_name, parser_version, extraction_run_id, evidence_classification)"
        " values (%s,%s,'warning','Late synthetic pending claim.','GB',"
        "  'pending_review',false,'Synthetic late locator',%s,"
        "  'dailymed_spl','1.2.0','synthetic-run-428','direct_extraction')",
        (seeded["medicine_id"], seeded["source_id"], SHA_A),
    )
    resp = publisher_client.post(
        _publish_url(seeded["medicine_id"]),
        json={"rationale": "synthetic fresh-evaluation probe"},
        headers=headers,
    )
    assert resp.status_code == 422, resp.text
    assert "conflict_resolution" in resp.json()["detail"]
    assert _is_published(seeded["medicine_id"]) is False

    # Second scenario: relied-on source loses verification after the read.
    seeded2 = _seed_pub_medicine("EU", strength="40 mg")
    before2 = publisher_client.get(_eligibility_url(seeded2["medicine_id"]))
    assert before2.status_code == 200 and before2.json()["eligible"] is True, before2.text
    _api_sql(
        "update public.medicine_sources"
        " set is_verified = false, verification_status = 'pending_review', verified_at = null"
        " where id = %s",
        (seeded2["source_id"],),
    )
    resp2 = publisher_client.post(
        _publish_url(seeded2["medicine_id"]),
        json={"rationale": "synthetic fresh-evaluation probe 2"},
        headers=headers,
    )
    assert resp2.status_code == 422, resp2.text
    assert _is_published(seeded2["medicine_id"]) is False
    assert _published_audit_counts(seeded2["medicine_id"]) == (0, 0)


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_transactional_rollback_on_blocked_publish(
        publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    publisher_client, _me = actors["publisher"]
    # Jurisdiction-mismatched verified claim: blocked at publish time.
    seeded = _seed_pub_medicine("GB", claim_jurisdiction="US")
    resp = publisher_client.post(
        _publish_url(seeded["medicine_id"]),
        json={"rationale": "synthetic rollback probe"},
        headers=_headers(publisher_client),
    )
    assert resp.status_code == 422, resp.text
    assert "jurisdiction_consistency" in resp.json()["detail"]
    # Nothing partial: flag untouched, no publication audit in either log.
    assert _is_published(seeded["medicine_id"]) is False
    assert _published_audit_counts(seeded["medicine_id"]) == (0, 0)


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_duplicate_publication_conflict_single_audit(
        publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    publisher_client, _me = actors["publisher"]
    seeded = _seed_pub_medicine("GB")
    headers = _headers(publisher_client)

    first = publisher_client.post(
        _publish_url(seeded["medicine_id"]),
        json={"rationale": "synthetic first publication"},
        headers=headers,
    )
    assert first.status_code == 200, first.text
    second = publisher_client.post(
        _publish_url(seeded["medicine_id"]),
        json={"rationale": "synthetic duplicate publication"},
        headers=headers,
    )
    assert second.status_code == 409, second.text
    assert _is_published(seeded["medicine_id"]) is True
    assert _published_audit_counts(seeded["medicine_id"]) == (1, 1)


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_concurrent_publication_single_winner(
        publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    publisher_client, _me = actors["publisher"]
    second_client, _me2 = _api_invite(
        publication_client, "publisher428b@example.org", "Publisher"
    )
    seeded = _seed_pub_medicine("GB")
    results: dict = {}
    errors: dict = {}
    barrier = threading.Barrier(2)

    def attempt(name, client):
        try:
            headers = _headers(client)
            barrier.wait(timeout=10)
            resp = client.post(
                _publish_url(seeded["medicine_id"]),
                json={"rationale": f"synthetic concurrent publication {name}"},
                headers=headers,
            )
            results[name] = resp.status_code
        except Exception as exc:  # surfaced by assertions below, not swallowed
            errors[name] = repr(exc)

    threads = [
        threading.Thread(target=attempt, args=("one", publisher_client)),
        threading.Thread(target=attempt, args=("two", second_client)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not errors, errors
    assert sorted(results.values()) == [200, 409], results
    assert _is_published(seeded["medicine_id"]) is True
    assert _published_audit_counts(seeded["medicine_id"]) == (1, 1)


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_jurisdiction_assertion_must_match_record(
        publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    publisher_client, _me = actors["publisher"]
    seeded = _seed_pub_medicine("GB")
    resp = publisher_client.post(
        _publish_url(seeded["medicine_id"]),
        json={"rationale": "synthetic jurisdiction assertion probe", "jurisdiction": "IN"},
        headers=_headers(publisher_client),
    )
    assert resp.status_code == 422, resp.text
    assert "jurisdiction" in resp.json()["detail"]
    assert _is_published(seeded["medicine_id"]) is False


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_jurisdiction_isolation_between_records(
        publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    publisher_client, _me = actors["publisher"]
    gb = _seed_pub_medicine("GB", strength="10 mg")
    in_twin = _seed_pub_medicine("IN", strength="10 mg")
    eu_twin = _seed_pub_medicine("EU", strength="10 mg")

    resp = publisher_client.post(
        _publish_url(gb["medicine_id"]),
        json={"rationale": "synthetic GB-only publication"},
        headers=_headers(publisher_client),
    )
    assert resp.status_code == 200, resp.text
    assert _is_published(gb["medicine_id"]) is True
    # Publishing one jurisdiction record never publishes sibling records:
    # there is no global publish.
    assert _is_published(in_twin["medicine_id"]) is False
    assert _is_published(eu_twin["medicine_id"]) is False
    assert _published_audit_counts(in_twin["medicine_id"]) == (0, 0)
    assert _published_audit_counts(eu_twin["medicine_id"]) == (0, 0)
    # Siblings remain independently eligible on their own merits.
    for twin in (in_twin, eu_twin):
        eligibility = publisher_client.get(_eligibility_url(twin["medicine_id"]))
        assert eligibility.status_code == 200, eligibility.text
        assert eligibility.json()["eligible"] is True
        assert eligibility.json()["already_published"] is False


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_unknown_jurisdiction_and_incomplete_evidence_block(
        publication_client, clinical_service):
    import psycopg

    actors = _pub_actors(publication_client, clinical_service)
    publisher_client, _me = actors["publisher"]
    headers = _headers(publisher_client)

    # Migration 23: the database itself rejects unknown medicine
    # jurisdictions (known-set check). Evaluator-level unknown handling is
    # covered by the pure tests above.
    with pytest.raises(psycopg.errors.CheckViolation):
        _seed_pub_medicine("XX", claim_jurisdiction="GB", source_jurisdiction="GB")

    # Incomplete evidence: verified identity/approval but no verified claim.
    incomplete = _seed_pub_medicine(
        "GB", claim_specs=(("indication", "pending_review"),)
    )
    resp2 = publisher_client.post(
        _publish_url(incomplete["medicine_id"]),
        json={"rationale": "synthetic incomplete-evidence probe"},
        headers=headers,
    )
    assert resp2.status_code == 422, resp2.text
    assert _is_published(incomplete["medicine_id"]) is False
    assert _published_audit_counts(incomplete["medicine_id"]) == (0, 0)


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_licence_gate_blocks_and_dailymed_decisions_preserved(
        publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    publisher_client, _me = actors["publisher"]
    headers = _headers(publisher_client)

    # Deferred publish licence on the relied-on registered source blocks.
    deferred = _seed_pub_medicine("US", registered=True, licence_publish="deferred")
    resp = publisher_client.post(
        _publish_url(deferred["medicine_id"]),
        json={"rationale": "synthetic deferred-licence probe"},
        headers=headers,
    )
    assert resp.status_code == 422, resp.text
    assert "licence_scopes" in resp.json()["detail"]
    assert _is_published(deferred["medicine_id"]) is False

    # Permitted publish licence allows publication, and publication itself
    # neither creates, supersedes, nor rewrites licence decisions. Seed all
    # seven synthetic scopes to mirror the DailyMed licence shape, then
    # verify the rows are byte-identical afterwards.
    allowed = _seed_pub_medicine("US", registered=True, licence_publish="permitted")
    for scope in ("store", "extract", "display", "reproduce", "identity_only", "clinical_claims"):
        _api_sql(
            "insert into public.source_licence_decisions"
            " (source_id, scope, decision, evidence_reference, reason, reviewer_id)"
            " values ('dailymed_spl',%s,'permitted','synthetic-428-seed','Synthetic fixture.',null)",
            (scope,),
        )
    before = _api_sql(
        "select scope, decision from public.source_licence_decisions"
        " where source_id = 'dailymed_spl' order by scope, created_at, id"
    )
    assert len(before) >= 7
    resp2 = publisher_client.post(
        _publish_url(allowed["medicine_id"]),
        json={"rationale": "synthetic licensed publication"},
        headers=headers,
    )
    assert resp2.status_code == 200, resp2.text
    after = _api_sql(
        "select scope, decision from public.source_licence_decisions"
        " where source_id = 'dailymed_spl' order by scope, created_at, id"
    )
    assert after == before
    latest_publish = _api_sql(
        "select decision from public.source_licence_decisions"
        " where source_id = 'dailymed_spl' and scope = 'publish'"
        " order by created_at desc, id desc limit 1"
    )
    assert latest_publish == [("permitted",)]


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_anonymous_denied_and_unknown_medicine_404(
        publication_client, clinical_service):
    from fastapi.testclient import TestClient

    from app.main import app

    anon = TestClient(app)
    assert anon.get("/api/admin/publication/medicines").status_code == 401
    assert anon.get(_eligibility_url(str(uuid.uuid4()))).status_code == 401

    actors = _pub_actors(publication_client, clinical_service)
    root_client, _me = actors["root"]
    missing = root_client.get(_eligibility_url(str(uuid.uuid4())))
    assert missing.status_code == 404, missing.text
    publish_missing = root_client.post(
        _publish_url(str(uuid.uuid4())),
        json={"rationale": "synthetic missing-medicine probe"},
        headers=_headers(root_client),
    )
    assert publish_missing.status_code == 404, publish_missing.text


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_list_medicines_jurisdiction_and_published_filters(
        publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    publisher_client, _me = actors["publisher"]
    gb = _seed_pub_medicine("GB")
    _seed_pub_medicine("IN", strength="30 mg")

    listed = publisher_client.get("/api/admin/publication/medicines?jurisdiction=GB")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == gb["medicine_id"]
    assert body["items"][0]["jurisdiction"] == "GB"
    assert body["items"][0]["eligible"] is True

    unpublished = publisher_client.get("/api/admin/publication/medicines?published=false")
    assert unpublished.status_code == 200, unpublished.text
    assert unpublished.json()["total"] == 2

    bad_status = publisher_client.get(
        "/api/admin/publication/medicines?verification_status=bogus"
    )
    assert bad_status.status_code == 422, bad_status.text


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_eligibility_detail_exposes_gates_and_evidence_summaries(
        publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    publisher_client, _me = actors["publisher"]
    seeded = _seed_pub_medicine(
        "GB", claim_specs=(("indication", "verified"), ("warning", "pending_review"))
    )
    resp = publisher_client.get(_eligibility_url(seeded["medicine_id"]))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["eligible"] is False
    assert body["super_admin_bypass"] is False
    assert [g["id"] for g in body["gates"]] == list(GATE_IDS)
    blocked = {g["id"]: g for g in body["gates"] if g["status"] == "blocked"}
    assert "conflict_resolution" in blocked
    assert blocked["conflict_resolution"]["outstanding"]
    assert blocked["conflict_resolution"]["explanation"]
    assert len(body["sources"]) == 1
    assert body["sources"][0]["id"] == seeded["source_id"]
    assert body["claims_summary"]["indication"]["verified"] == 1
    assert body["claims_summary"]["warning"]["pending_review"] == 1
    # Distinct blockers stay distinct: warning is merely unreviewed, the
    # regulatory gate passes because approval is recorded.
    gates_by_id = {g["id"]: g for g in body["gates"]}
    assert gates_by_id["regulatory_status"]["status"] == "passed"
    assert gates_by_id["medicine_identity"]["status"] == "passed"
    # No full claim text leaks into the list-style detail claims payload.
    assert all("claim_text_preview" in c for c in body["claims"])


@pytest.mark.skipif(not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set")
def test_publisher_publishes_global_record_without_touching_country_records(
        publication_client, clinical_service):
    # Migration 23 end-to-end: GLOBAL medicine/source/claim rows are
    # representable and publishable as global guidance, and publishing
    # GLOBAL does not publish any country record (and vice versa).
    actors = _pub_actors(publication_client, clinical_service)
    publisher_client, _me = actors["publisher"]
    headers = _headers(publisher_client)
    global_med = _seed_pub_medicine(
        "GLOBAL", claim_jurisdiction="GLOBAL", source_jurisdiction="GLOBAL",
        strength="50 mg",
    )
    in_twin = _seed_pub_medicine("IN", strength="50 mg")

    eligibility = publisher_client.get(_eligibility_url(global_med["medicine_id"]))
    assert eligibility.status_code == 200, eligibility.text
    assert eligibility.json()["jurisdiction"] == "GLOBAL"
    assert eligibility.json()["eligible"] is True, eligibility.json()["blocked_gate_ids"]

    resp = publisher_client.post(
        _publish_url(global_med["medicine_id"]),
        json={"rationale": "synthetic GLOBAL publication", "jurisdiction": "GLOBAL"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["jurisdiction"] == "GLOBAL"
    assert _is_published(global_med["medicine_id"]) is True
    assert _is_published(in_twin["medicine_id"]) is False
    assert _published_audit_counts(in_twin["medicine_id"]) == (0, 0)
    audits = _api_sql(
        "select details from public.medicine_audit_log"
        " where medicine_id = %s and action = 'published'",
        (global_med["medicine_id"],),
    )
    assert "GLOBAL" in str(audits[0][0])
