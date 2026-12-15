"""Phase 4.51 tests: administrative dataset visibility (read-only).

Env-gated API tests (disposable PostgreSQL via
MEDIMIND_ADMIN_TEST_DATABASE_URL, Phase 4.23/4.49 fixtures) cover:
inventory strength filtering + pagination stability, source-observation
explorer filters/pagination/shape, validation + injection safety, and
the no-write guarantee (read endpoints record no audit rows).
Synthetic fixtures only; nothing touches production data.
"""

import uuid

import pytest

from test_phase423_clinical_review import (
    API_DSN,
    _api_actors,
    _api_sql,
    clinical_client,
    clinical_service,
)
from test_phase449_review_workspace import _seed_medicine, workspace_client  # noqa: F401


def _audit_counts():
    admin_rows = _api_sql("select count(*) from public.admin_audit_logs")
    med_rows = _api_sql("select count(*) from public.medicine_audit_log")
    return int(admin_rows[0][0]), int(med_rows[0][0])


def _ensure_source(source_id="synthetic451"):
    _api_sql(
        "insert into public.sources"
        " (source_id, display_name, publisher, jurisdiction, source_type,"
        "  usage, licence_basis, formats, homepage, canonical_url, notes)"
        " values (%s,'Synthetic451 source','Synthetic Publisher','IN','regulator',"
        "  'supported','synthetic fixture',ARRAY['json'],'https://example.invalid',"
        "  'https://example.invalid','phase451 fixture')"
        " on conflict (source_id) do nothing", (source_id,),
    )


def _seed_observation(medicine_id, *, source_id="synthetic451",
                      licence_status="restricted", with_meta=True):
    _ensure_source(source_id)
    suffix = uuid.uuid4().hex[:8]
    meta = '{"parser_note": "synthetic451"}' if with_meta else None
    rows = _api_sql(
        "insert into public.medicine_sources"
        " (medicine_id, title, url, source_type, publisher, jurisdiction,"
        "  licence_status, verification_status, source_id, submitted_by,"
        "  source_hash, source_row_hash, reference_identifier,"
        "  extraction_run_id, extraction_meta)"
        " values (%s,'Synthetic451 source','https://example.invalid/451',"
        "  'regulator','Synthetic Publisher','IN',%s,'pending_review',%s,"
        "  'submitter@example.org',%s,%s,%s,%s,%s::jsonb) returning id",
        (medicine_id, licence_status, source_id, "d" * 64,
         "e" * 64, f"REF451-{suffix}", f"run451-{suffix}", meta),
    )
    return str(rows[0][0])


# -- inventory: strength filter + pagination ---------------------------------------


def test_inventory_strength_filter_and_pagination(workspace_client, clinical_service):
    actors = _api_actors(workspace_client, clinical_service)
    root_client, _ = actors["root"]
    seeded = []
    for _ in range(3):
        med_id, _ = _seed_medicine(strength="451 mg")
        seeded.append(med_id)
    other_id, _ = _seed_medicine(strength="999 mg")

    page1 = root_client.get(
        "/api/admin/review/medicines?strength=451%20mg&limit=2&offset=0&sort=generic")
    assert page1.status_code == 200, page1.text
    body1 = page1.json()
    assert body1["total"] >= 3
    assert len(body1["items"]) == 2
    assert all("451 mg" in (i["strength_text"] or "") for i in body1["items"])

    page2 = root_client.get(
        "/api/admin/review/medicines?strength=451%20mg&limit=2&offset=2&sort=generic")
    assert page2.status_code == 200, page2.text
    page2_ids = {i["id"] for i in page2.json()["items"]}
    page1_ids = {i["id"] for i in body1["items"]}
    assert page1_ids.isdisjoint(page2_ids)
    assert set(seeded) <= (page1_ids | page2_ids)
    assert other_id not in (page1_ids | page2_ids)

    # Injection-shaped strength is a literal parameterized term, not SQL.
    evil = root_client.get(
        "/api/admin/review/medicines?strength=%27%29%3B%20DROP%20TABLE%20public.medicines%3B%20--")
    assert evil.status_code == 200, evil.text
    assert evil.json()["total"] == 0


# -- source observations explorer ----------------------------------------------------


def test_source_observations_filters_pagination_shape(workspace_client, clinical_service):
    actors = _api_actors(workspace_client, clinical_service)
    root_client, _ = actors["root"]
    med_id, fixture_source = _seed_medicine(with_source=True, source_complete=True)
    obs_id = _seed_observation(med_id)
    _seed_observation(med_id, licence_status="permitted", with_meta=False)

    everything = root_client.get("/api/admin/sources/observations?limit=100")
    assert everything.status_code == 200, everything.text
    assert everything.json()["total"] >= 3

    filtered = root_client.get(
        "/api/admin/sources/observations?source_id=synthetic451&limit=100")
    assert filtered.status_code == 200, filtered.text
    rows = filtered.json()["items"]
    assert {r["id"] for r in rows} >= {obs_id}
    assert all(r["source_id"] == "synthetic451" for r in rows)
    assert all(r["medicine_id"] == med_id for r in rows)
    row = next(r for r in rows if r["id"] == obs_id)
    assert row["generic_name"]
    assert row["licence_status"] == "restricted"
    assert row["verification_status"] == "pending_review"
    assert row["source_hash"] == "d" * 64
    assert row["extraction_meta"] == {"parser_note": "synthetic451"}
    assert fixture_source not in {r["id"] for r in rows}

    meta_only = root_client.get(
        "/api/admin/sources/observations?source_id=synthetic451&evidence=with_extraction_meta")
    assert meta_only.status_code == 200, meta_only.text
    assert all(r["extraction_meta"] for r in meta_only.json()["items"])
    assert obs_id in {r["id"] for r in meta_only.json()["items"]}

    no_meta = root_client.get(
        "/api/admin/sources/observations?source_id=synthetic451&evidence=with_extraction_meta"
        "&licence_status=permitted")
    assert no_meta.json()["total"] == 0

    by_run = root_client.get(
        "/api/admin/sources/observations?extraction_run_id=run451")
    assert by_run.status_code == 200, by_run.text
    assert obs_id in {r["id"] for r in by_run.json()["items"]}

    page1 = root_client.get("/api/admin/sources/observations?source_id=synthetic451&limit=1&offset=0")
    page2 = root_client.get("/api/admin/sources/observations?source_id=synthetic451&limit=1&offset=1")
    assert page1.json()["items"][0]["id"] != page2.json()["items"][0]["id"]
    assert page1.json()["total"] == page2.json()["total"] >= 2


def test_source_observations_validation_and_auth(workspace_client, clinical_service):
    actors = _api_actors(workspace_client, clinical_service)
    root_client, _ = actors["root"]

    for query in ("sort=bogus", "evidence=bogus", "licence_status=bogus",
                  "verification_status=bogus", "limit=201", "limit=0", "offset=-1"):
        resp = root_client.get(f"/api/admin/sources/observations?{query}")
        assert resp.status_code == 422, (query, resp.text)

    # Search is parameterized: a DROP TABLE string matches nothing and the
    # medicines table is intact afterwards.
    before = int(_api_sql("select count(*) from public.medicines")[0][0])
    evil = root_client.get(
        "/api/admin/sources/observations?search=%27%3B%20DROP%20TABLE%20public.medicines%3B%20--")
    assert evil.status_code == 200, evil.text
    assert evil.json()["total"] == 0
    after = int(_api_sql("select count(*) from public.medicines")[0][0])
    assert after == before

    # Unauthenticated requests are refused before any data is returned.
    from fastapi.testclient import TestClient

    from app.main import app

    anon = TestClient(app).get("/api/admin/sources/observations")
    assert anon.status_code in (401, 403), anon.text


def test_read_endpoints_write_no_audit_rows(workspace_client, clinical_service):
    actors = _api_actors(workspace_client, clinical_service)
    root_client, _ = actors["root"]
    med_id, _ = _seed_medicine(with_source=True, source_complete=True)
    _seed_observation(med_id)

    before = _audit_counts()
    for path in (
        "/api/admin/review/overview",
        "/api/admin/review/medicines?limit=5",
        f"/api/admin/review/medicines/{med_id}",
        "/api/admin/sources/observations?limit=5",
        "/api/admin/sources/observations?source_id=synthetic451",
    ):
        resp = root_client.get(path)
        assert resp.status_code == 200, (path, resp.text)
    after = _audit_counts()
    assert after == before
    assert API_DSN
