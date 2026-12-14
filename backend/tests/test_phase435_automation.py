"""Phase 4.35 tests: automation worker roles, machine attribution, and
deterministic missing-field completion.

Pure tests cover ``complete_fields_from_source`` / ``distinct_dosage_forms``
and actor-type derivation. Env-gated API tests (disposable PostgreSQL via
the Phase 4.23 fixtures) cover the completion endpoint, automation audit
attribution on batch identity verification, and worker permission
boundaries (no publication, no clinical verification, QA read-only).
Synthetic fixtures only.
"""

import uuid
from types import SimpleNamespace

import pytest

from app.admin.identity_matching import (
    complete_fields_from_source,
    distinct_dosage_forms,
)
from app.admin.review_service import ReviewService
from test_phase423_clinical_review import (
    API_DSN,
    API_ORIGIN,
    _api_invite,
    _api_sql,
    clinical_client,
    clinical_service,
)
from test_phase430_identity_verification import _csrf, identity_client

pytestmark = pytest.mark.skipif(
    not API_DSN, reason="MEDIMIND_ADMIN_TEST_DATABASE_URL not set (disposable PostgreSQL required)"
)

SHA = "d" * 64


def _pure_med(**overrides):
    med = {
        "verification_status": "pending_review",
        "country_code": "IN",
        "generic_name": "Syntheticgen",
        "strength_text": None,
        "dosage_form": None,
    }
    med.update(overrides)
    return med


def _pure_source(**overrides):
    source = {
        "source_id": "pib_pmbjp",
        "reference_identifier": "PIB-435-PURE",
        "source_hash": SHA,
        "source_row_hash": "e" * 64,
        "artifact_id": None,
        "parser_name": "pib_annexure",
        "parser_version": "1.1.0",
        "original_text": "Syntheticgen 10 mg Tablet IP",
        "licence_status": "permitted",
        "jurisdiction": "IN",
    }
    source.update(overrides)
    return source


# -- pure tests ------------------------------------------------------------------


def test_pure_completion_fills_missing_strength_and_form():
    plan = complete_fields_from_source(_pure_med(), [_pure_source()])
    assert plan["completable"] is True
    assert plan["updates"] == {"strength_text": "10 mg", "dosage_form": "Tablet"}
    assert plan["evidence"]["source_row_hash"] == "e" * 64


def test_pure_completion_never_overwrites_present_fields():
    plan = complete_fields_from_source(
        _pure_med(strength_text="5 mg"), [_pure_source()])
    assert plan["updates"] == {"dosage_form": "Tablet"}


def test_pure_completion_ambiguous_form_refused():
    plan = complete_fields_from_source(
        _pure_med(strength_text="10 mg"),
        [_pure_source(original_text="Syntheticgen 10 mg Tablet Capsule IP")])
    assert plan["updates"] == {}
    assert any("ambiguous dosage forms" in r for r in plan["reasons"])


def test_pure_completion_missing_evidence_stays_missing():
    plan = complete_fields_from_source(
        _pure_med(),
        [_pure_source(original_text="Syntheticgen IP")])
    assert plan["completable"] is False
    assert plan["updates"] == {}


def test_pure_completion_provenance_and_licence_gates():
    plan = complete_fields_from_source(
        _pure_med(), [_pure_source(licence_status="pending_review")])
    assert plan["completable"] is False
    assert any("licence_status" in r for r in plan["reasons"])

    plan = complete_fields_from_source(
        _pure_med(), [_pure_source(source_row_hash=None)])
    assert plan["completable"] is False

    plan = complete_fields_from_source(_pure_med(), [])
    assert plan["completable"] is False


def test_pure_distinct_dosage_forms():
    assert distinct_dosage_forms("Syntheticgen 10 mg Tablet IP") == ["Tablet"]
    assert distinct_dosage_forms("Syntheticgen IP") == []


def test_pure_actor_type_derivation():
    worker = SimpleNamespace(roles={"Automation Matching"})
    human = SimpleNamespace(roles={"Data Reviewer"})
    assert ReviewService._identity_actor_type(worker) == "automation"
    assert ReviewService._identity_actor_type(human) == "human"


# -- gated API tests --------------------------------------------------------------


def _seed435(*, strength=None, form=None, spec="10 mg Tablet IP"):
    # Letters-only suffix: digits in the generic name would trip the
    # ingestion parser's ambiguous-number guard during completion.
    suffix = "".join(c for c in uuid.uuid4().hex if c.isalpha())[:8] or "synth"
    generic = f"Syntheticgen{suffix}"
    rows = _api_sql(
        "insert into public.medicines"
        " (generic_name, normalized_name, strength_text, dosage_form,"
        "  country_code, regulatory_status, verification_status, is_published)"
        " values (%s,%s,%s,%s,'IN','unknown','pending_review',false) returning id",
        (generic, generic.lower(), strength, form),
    )
    medicine_id = str(rows[0][0])
    _api_sql(
        "insert into public.medicine_sources"
        " (medicine_id, title, url, source_type, publisher, jurisdiction,"
        "  source_hash, licence_status, verification_status, source_id,"
        "  reference_identifier, source_row_hash, original_text,"
        "  parser_name, parser_version)"
        " values (%s,'Synthetic PIB 435','https://example.invalid/pib435.pdf',"
        "  'regulator','PIB','IN',%s,'permitted','pending_review','pib_pmbjp',"
        "  %s,%s,%s,'pib_annexure','1.1.0')",
        (medicine_id, SHA, f"PIB-435-{suffix}", "e" * 64,
         f"{generic} {spec}"),
    )
    return medicine_id


def _complete_url(medicine_id):
    return f"/api/admin/review/medicines/{medicine_id}/complete-fields"


def _batch_url():
    return "/api/admin/review/identity-verifications/batch"


def test_completion_fills_missing_fields_with_dual_audit(
        identity_client, clinical_service):
    from test_phase423_clinical_review import _api_actors

    actors = _api_actors(identity_client, clinical_service)
    root_client, _ = actors["root"]
    medicine_id = _seed435()

    resp = root_client.post(
        _complete_url(medicine_id),
        json={"rationale": "Synthetic deterministic completion probe."},
        headers=_csrf(root_client),
    )
    assert resp.status_code == 200, resp.text
    out = resp.json()
    assert out["completed_fields"] == ["dosage_form", "strength_text"]
    assert out["fields_after"] == {"strength_text": "10 mg", "dosage_form": "Tablet"}
    assert out["actor_type"] == "human"
    assert out["verification_status"] == "pending_review"

    rows = _api_sql(
        "select strength_text, strength_normalized, dosage_form,"
        " dosage_form_normalized, verification_status, is_published"
        " from public.medicines where id = %s",
        (medicine_id,),
    )
    assert rows == [("10 mg", "10 mg", "Tablet", "tablet", "pending_review", False)]

    audits = _api_sql(
        "select details from public.medicine_audit_log"
        " where medicine_id = %s and action = 'fields_completed'",
        (medicine_id,),
    )
    assert len(audits) == 1
    details = audits[0][0]
    assert details["actor_type"] == "human"
    assert details["fields_before"] == {"strength_text": None, "dosage_form": None}
    assert details["evidence"]["source_row_hash"] == "e" * 64
    admin_audits = _api_sql(
        "select reason from public.admin_audit_logs"
        " where event_type = 'medicine_fields_completed' and target_id = %s",
        (medicine_id,),
    )
    assert len(admin_audits) == 1
    assert "fields_completed=dosage_form,strength_text" in admin_audits[0][0]


def test_completion_never_overwrites_present_strength(
        identity_client, clinical_service):
    from test_phase423_clinical_review import _api_actors

    actors = _api_actors(identity_client, clinical_service)
    root_client, _ = actors["root"]
    medicine_id = _seed435(strength="5 mg")

    resp = root_client.post(
        _complete_url(medicine_id),
        json={"rationale": "Synthetic partial completion probe."},
        headers=_csrf(root_client),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["completed_fields"] == ["dosage_form"]
    rows = _api_sql(
        "select strength_text, dosage_form from public.medicines where id = %s",
        (medicine_id,),
    )
    assert rows == [("5 mg", "Tablet")]


def test_completion_refuses_without_deterministic_evidence(
        identity_client, clinical_service):
    from test_phase423_clinical_review import _api_actors

    actors = _api_actors(identity_client, clinical_service)
    root_client, _ = actors["root"]
    medicine_id = _seed435(spec="IP")

    resp = root_client.post(
        _complete_url(medicine_id),
        json={"rationale": "Synthetic no-evidence completion probe."},
        headers=_csrf(root_client),
    )
    assert resp.status_code == 422, resp.text
    assert "no deterministic field completion" in resp.json()["detail"]
    rows = _api_sql(
        "select strength_text, dosage_form from public.medicines where id = %s",
        (medicine_id,),
    )
    assert rows == [(None, None)]
    audits = _api_sql(
        "select count(*) from public.medicine_audit_log"
        " where medicine_id = %s and action = 'fields_completed'",
        (medicine_id,),
    )
    assert audits[0][0] == 0


def test_completion_csrf_and_rationale_enforced(identity_client, clinical_service):
    from test_phase423_clinical_review import _api_actors

    actors = _api_actors(identity_client, clinical_service)
    root_client, _ = actors["root"]
    medicine_id = _seed435()

    no_csrf = root_client.post(
        _complete_url(medicine_id),
        json={"rationale": "Synthetic CSRF probe rationale."},
        headers=dict(API_ORIGIN),
    )
    assert no_csrf.status_code == 403, no_csrf.text

    short = root_client.post(
        _complete_url(medicine_id),
        json={"rationale": "ab"},
        headers=_csrf(root_client),
    )
    assert short.status_code == 422, short.text


def test_automation_worker_batch_verify_records_automation_attribution(
        identity_client, clinical_service):
    from test_phase423_clinical_review import _api_actors

    root_client, _root = _api_actors(identity_client, clinical_service)["root"]
    worker_client, _me = _api_invite(
        root_client, "worker.matching435@example.org", "Automation Matching")
    medicine_id = _seed435(strength="10 mg", form="Tablet")

    resp = worker_client.post(
        _batch_url(),
        json={
            "medicine_ids": [medicine_id],
            "rationale": "Synthetic automation attribution probe: "
                         "deterministic source-row correspondence.",
        },
        headers=_csrf(worker_client),
    )
    assert resp.status_code == 200, resp.text
    out = resp.json()
    assert out["verified_count"] == 1 and out["skipped_count"] == 0, out
    assert out["verified"][0]["actor_type"] == "automation"

    rows = _api_sql(
        "select verification_status, verified_by, is_published"
        " from public.medicines where id = %s",
        (medicine_id,),
    )
    assert rows == [("verified", "worker.matching435@example.org", False)]

    audits = _api_sql(
        "select details from public.medicine_audit_log"
        " where medicine_id = %s and action = 'verified'",
        (medicine_id,),
    )
    assert len(audits) == 1
    details = audits[0][0]
    assert details["actor_type"] == "automation"
    block = details["automation"]
    assert block["worker_id"] == "worker.matching435@example.org"
    assert block["algorithm"] == "identity_match 1.0.0"
    assert block["classification"] == "exact_corroboration"
    assert block["evidence"]["source_row_hash"] == "e" * 64
    assert block["evidence"]["source_hash"] == SHA
    assert block["original_values"]["strength_text"] == "10 mg"
    assert block["jurisdiction"] == "IN"

    admin_audits = _api_sql(
        "select reason from public.admin_audit_logs"
        " where event_type = 'medicine_identity_verified' and target_id = %s",
        (medicine_id,),
    )
    assert len(admin_audits) == 1
    assert "actor_type=automation;worker=worker.matching435@example.org" in admin_audits[0][0]


def test_human_batch_verify_records_human_actor_type(
        identity_client, clinical_service):
    from test_phase423_clinical_review import _api_actors

    actors = _api_actors(identity_client, clinical_service)
    root_client, _ = actors["root"]
    medicine_id = _seed435(strength="10 mg", form="Tablet")

    resp = root_client.post(
        _batch_url(),
        json={
            "medicine_ids": [medicine_id],
            "rationale": "Synthetic human attribution probe: exact match.",
        },
        headers=_csrf(root_client),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["verified"][0]["actor_type"] == "human"
    audits = _api_sql(
        "select details from public.medicine_audit_log"
        " where medicine_id = %s and action = 'verified'",
        (medicine_id,),
    )
    details = audits[0][0]
    assert details["actor_type"] == "human"
    assert "automation" not in details


def test_worker_permission_boundaries(identity_client, clinical_service):
    from test_phase423_clinical_review import _api_actors

    root_client, _root = _api_actors(identity_client, clinical_service)["root"]
    qa_client, _qa = _api_invite(
        root_client, "worker.qa435@example.org", "Automation QA")
    matching_client, _mw = _api_invite(
        root_client, "worker.matching435b@example.org", "Automation Matching")
    medicine_id = _seed435(strength="10 mg", form="Tablet")

    # QA is read-only: candidate reads work, completion decisions do not.
    listed = qa_client.get("/api/admin/review/identity-candidates?jurisdiction=IN&limit=1")
    assert listed.status_code == 200, listed.text
    denied = qa_client.post(
        _complete_url(medicine_id),
        json={"rationale": "Synthetic QA decision probe."},
        headers=_csrf(qa_client),
    )
    assert denied.status_code == 403, denied.text

    # Matching workers hold no publication permission: publish is denied
    # before any gate evaluation, and nothing is published.
    denied_publish = matching_client.post(
        f"/api/admin/publication/medicines/{medicine_id}/publish",
        json={"rationale": "Synthetic worker publication probe."},
        headers=_csrf(matching_client),
    )
    assert denied_publish.status_code == 403, denied_publish.text
    rows = _api_sql(
        "select is_published from public.medicines where id = %s", (medicine_id,))
    assert rows == [(False,)]
