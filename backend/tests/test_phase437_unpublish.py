"""Phase 4.37 tests: audited Super Admin unpublish (publication reversibility).

Env-gated (disposable PostgreSQL via the Phase 4.23/4.28 fixtures). Proves
the supported reversal workflow for fast-track identity-only publication:
Super Admin can unpublish with dual audit and later re-publish, a
non-Super-Admin Publisher cannot unpublish, unpublishing an unpublished
medicine conflicts, and a rationale is mandatory.
"""

from test_phase423_clinical_review import _api_sql, clinical_client, clinical_service
from test_phase428_publication import (
    _headers,
    _is_published,
    _pub_actors,
    _publish_url,
    _seed_pub_medicine,
    publication_client,
)

def _unpublish_url(medicine_id):
    return f"/api/admin/publication/medicines/{medicine_id}/unpublish"


def _audit_count(medicine_id, action):
    rows = _api_sql(
        "select count(*) from public.medicine_audit_log"
        " where medicine_id = %s and action = %s",
        (medicine_id, action),
    )
    return rows[0][0]


def _admin_audit_count(medicine_id, event_type):
    rows = _api_sql(
        "select count(*) from public.admin_audit_logs"
        " where target_id = %s and event_type = %s",
        (medicine_id, event_type),
    )
    return rows[0][0]


def test_super_admin_unpublish_and_republish_roundtrip(publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    root_client, _ = actors["root"]
    seeded = _seed_pub_medicine("GB")
    medicine_id = seeded["medicine_id"]

    resp = root_client.post(
        _publish_url(medicine_id),
        json={"rationale": "Synthetic eligible publication (fixture)."},
        headers=_headers(root_client),
    )
    assert resp.status_code == 200, resp.text
    assert _is_published(medicine_id) is True

    resp = root_client.post(
        _unpublish_url(medicine_id),
        json={"rationale": "Synthetic reversal check (fixture)."},
        headers=_headers(root_client),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["is_published"] is False
    assert _is_published(medicine_id) is False
    assert _audit_count(medicine_id, "published") == 1
    assert _audit_count(medicine_id, "unpublished") == 1
    assert _admin_audit_count(medicine_id, "medicine_publication") >= 1
    assert _admin_audit_count(medicine_id, "medicine_unpublication") == 1

    resp = root_client.post(
        _publish_url(medicine_id),
        json={"rationale": "Synthetic re-publication after reversal (fixture)."},
        headers=_headers(root_client),
    )
    assert resp.status_code == 200, resp.text
    assert _is_published(medicine_id) is True


def test_publisher_cannot_unpublish(publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    root_client, _ = actors["root"]
    publisher_client, _ = actors["publisher"]
    seeded = _seed_pub_medicine("GB")
    medicine_id = seeded["medicine_id"]

    resp = root_client.post(
        _publish_url(medicine_id),
        json={"rationale": "Synthetic eligible publication (fixture)."},
        headers=_headers(root_client),
    )
    assert resp.status_code == 200, resp.text

    resp = publisher_client.post(
        _unpublish_url(medicine_id),
        json={"rationale": "Publisher must not unpublish (fixture)."},
        headers=_headers(publisher_client),
    )
    assert resp.status_code == 422, resp.text
    assert _is_published(medicine_id) is True
    assert _audit_count(medicine_id, "unpublished") == 0


def test_unpublish_unpublished_conflicts_and_rationale_required(
    publication_client, clinical_service
):
    actors = _pub_actors(publication_client, clinical_service)
    root_client, _ = actors["root"]
    seeded = _seed_pub_medicine("GB")
    medicine_id = seeded["medicine_id"]

    resp = root_client.post(
        _unpublish_url(medicine_id),
        json={"rationale": "Not published yet (fixture)."},
        headers=_headers(root_client),
    )
    assert resp.status_code == 409, resp.text

    resp = root_client.post(
        _publish_url(medicine_id),
        json={"rationale": "Synthetic eligible publication (fixture)."},
        headers=_headers(root_client),
    )
    assert resp.status_code == 200, resp.text

    resp = root_client.post(
        _unpublish_url(medicine_id),
        json={"rationale": "   "},
        headers=_headers(root_client),
    )
    assert resp.status_code == 422, resp.text
    assert _is_published(medicine_id) is True


def test_identity_only_bypass_publish_then_unpublish(publication_client, clinical_service):
    actors = _pub_actors(publication_client, clinical_service)
    root_client, _ = actors["root"]
    seeded = _seed_pub_medicine(
        "IN", regulatory="unknown", source_verified=False, claim_specs=()
    )
    medicine_id = seeded["medicine_id"]

    resp = root_client.post(
        _publish_url(medicine_id),
        json={"rationale": "Synthetic identity-only fast-track (fixture)."},
        headers=_headers(root_client),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["super_admin_bypass"] is True
    assert "clinical_verification" in body["bypassed_gate_ids"]
    assert "regulatory_status" in body["bypassed_gate_ids"]
    assert _is_published(medicine_id) is True

    resp = root_client.post(
        _unpublish_url(medicine_id),
        json={"rationale": "Synthetic identity-only reversal (fixture)."},
        headers=_headers(root_client),
    )
    assert resp.status_code == 200, resp.text
    assert _is_published(medicine_id) is False
