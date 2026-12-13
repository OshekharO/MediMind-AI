"""Phase 4.22: controlled real DailyMed acquisition pilot (max 10 docs).

Downloads a small, pre-selected set of genuine DailyMed SPL documents,
hash-verifies the exact wire bytes, stores them privately via
ArtifactService (Supabase Storage), parses them with the existing
DailyMed adapter, and stages claim candidates for confidently matched
documents ONLY. Unmatched (salt-form) documents are retained as
unresolved candidates: bytes stored, no claims staged, no guessed link.

Safety: nothing is verified or published; staged medicines/claims remain
pending_review/unpublished. Jurisdiction is US throughout; no IN
regulatory implication is created. Dry-run by default (downloads and
parses, writes nothing). `--execute --confirm-dailymed-pilot` writes.

Selection (set IDs verified by dry-run search on 2026-12-13):
  matched-expected:  ibuprofen x2, aspirin x2 (exact ingredient names)
  unresolved-expected: cetirizine HCl, atorvastatin calcium trihydrate
                       (salt forms vs staged IN generic names)
The script re-derives disposition from the parsed SPL ingredient name;
labels above are expectations, not decisions.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.ingestion.acquisition import (  # noqa: E402
    classify_ingredient_match,
    evaluate_acquisition,
    ingredient_identity_match,
)
from app.ingestion.adapters.dailymed import DailyMedAdapter  # noqa: E402
from app.ingestion.artifacts import ArtifactService, SupabaseStorageStore  # noqa: E402
from app.ingestion.pipeline import IngestionPipeline  # noqa: E402
from app.ingestion.provenance import build_extraction_provenance  # noqa: E402
from app.repositories.medicine_repository import MedicineRepository  # noqa: E402

SELECTION = [
    ("ibuprofen", "1b1e1578-3ff5-47a4-a53b-c19512d0f953"),
    ("ibuprofen", "266c8441-f1ac-61f8-e063-6394a90a89c3"),
    ("aspirin", "075b103e-0bb4-4b7a-ac0e-5645bcbd0a07"),
    ("aspirin", "0c6ae05f-760f-34d1-e054-00144ff88e88"),
    ("cetirizine", "3363bd32-cac6-e10c-e063-6294a90a2638"),
    ("atorvastatin", "261b6b9c-b85e-2fc1-e063-6294a90a258a"),
]
ACTOR = "phase422-dailymed-pilot"
DAILYMED_BASE = "https://dailymed.nlm.nih.gov/dailymed/services/v2"


def _load_env() -> None:
    env_path = ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def _fetch_bytes(url: str) -> bytes:
    request = urllib.request.Request(
        url, headers={"User-Agent": "MediMind-AI/0.1 (educational; DailyMed client)"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def _iso_published(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.strptime(value.strip(), "%b %d, %Y").date().isoformat()
    except ValueError:
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--confirm-dailymed-pilot", action="store_true")
    args = parser.parse_args()
    if args.execute and not args.confirm_dailymed_pilot:
        parser.error("--execute requires --confirm-dailymed-pilot")
    _load_env()

    import psycopg
    database_url = os.environ["DATABASE_URL"]
    latest_licence: dict[str, str | None] = {}
    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            # Phase 4.23: DailyMed is a registered permission-required
            # source; store/extract require the latest recorded licence
            # decisions to be exactly 'permitted' (no bypass anymore).
            for scope in ("store", "extract"):
                cur.execute(
                    "select decision from public.source_licence_decisions"
                    " where source_id='dailymed_spl' and scope=%s"
                    " order by created_at desc, id desc limit 1",
                    (scope,),
                )
                row = cur.fetchone()
                latest_licence[scope] = row[0] if row else None
            cur.execute(
                "select distinct normalized_name from public.medicines where country_code='IN'")
            in_names = {r[0] for r in cur.fetchall()}
            # Artifact actor FKs require a real admin user; uploads run
            # under the Super Admin (operator) account for this
            # operator-directed pilot. Script ingestion runs keep the
            # distinct phase422 label in operator/audit text fields.
            cur.execute("select id from public.admin_users where email='omeepd009@gmail.com'")
            row = cur.fetchone()
            if not row:
                raise SystemExit("Super Admin actor not found for artifact upload attribution")
            artifact_actor = str(row[0])

    for scope in ("store", "extract"):
        decision = evaluate_acquisition(
            "dailymed_spl", scope=scope,
            latest_licence_decision=latest_licence.get(scope),
        )
        if not decision.allowed:
            raise SystemExit(f"acquisition blocked for scope {scope}: {decision.blockers}")

    adapter = DailyMedAdapter()
    acquired_at = datetime.now(timezone.utc).isoformat()
    plan = []
    for term, setid in SELECTION:
        hits = {str(h.get("setid")): h for h in adapter.search(term)}
        hit = hits.get(setid)
        if hit is None:
            plan.append({"term": term, "setid": setid, "status": "candidate_not_in_search"})
            continue
        raw = _fetch_bytes(f"{DAILYMED_BASE}/spls/{setid}.xml")
        wire_sha = hashlib.sha256(raw).hexdigest()
        text = raw.decode("utf-8", errors="replace")
        record, missing = adapter.parse_spl(
            text, setid=setid, title=hit.get("title"),
            spl_version=hit.get("spl_version"), published_date=hit.get("published_date"),
            accessed_at=acquired_at[:10])
        ingredient = record["ingredients"][0]["name"] if record["ingredients"] else None
        # Phase 4.23: strict exact match still decides staging; the salt
        # classifier records *why* a candidate stayed unresolved.
        salt_match = classify_ingredient_match(ingredient, in_names)
        matched = ingredient_identity_match(ingredient, in_names)
        adapter_sha = record["sources"][0]["source_hash"]
        plan.append({
            "term": term, "setid": setid, "status": "matched" if matched else "unresolved_candidate",
            "salt_classification": salt_match.classification,
            "salt_tokens": list(salt_match.salt_tokens),
            "title": hit.get("title"), "spl_version": hit.get("spl_version"),
            "published_date": hit.get("published_date"),
            "effective_at": record["sources"][0].get("effective_at"),
            "ingredient": ingredient, "bytes": len(raw), "wire_sha256": wire_sha,
            "adapter_sha256_matches_wire": adapter_sha == wire_sha,
            "claim_types": sorted({c["claim_type"] for c in record["claims"]}),
            "claim_count": len(record["claims"]),
            "missing_fields": missing,
            "_raw": raw, "_record": record, "_hit": hit,
        })
    printable = [{k: v for k, v in p.items() if not k.startswith("_")} for p in plan]
    print(json.dumps(printable, indent=2))
    summary = {"executed": bool(args.execute), "acquired_at": acquired_at, "documents": printable}
    if not args.execute:
        print("DRY-RUN only; pass --execute --confirm-dailymed-pilot to store + stage")
        return 0

    store = SupabaseStorageStore(
        os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"],
        os.environ.get("ARTIFACT_SUPABASE_BUCKET") or "medimind-evidence")
    artifacts = ArtifactService(database_url, store)
    pipeline = IngestionPipeline(MedicineRepository(__import__("app.db", fromlist=["get_supabase_client"]).get_supabase_client()))

    for item in plan:
        if item["status"] == "candidate_not_in_search":
            continue
        raw = item.pop("_raw")
        record = item.pop("_record")
        hit = item.pop("_hit")
        uploaded = artifacts.upload(
            raw, f"dailymed-{item['setid']}-v{item['spl_version'] or 'unknown'}.xml", artifact_actor,
            expected_sha256=item["wire_sha256"],
            source_url=f"https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid={item['setid']}",
            source_organisation="US National Library of Medicine (DailyMed)",
            document_title=item["title"] or "",
            publication_date=_iso_published(item["published_date"]),
            retrieved_at=acquired_at, jurisdiction="US", purpose="evidence",
            source_id="dailymed_spl")
        item["artifact_id"] = uploaded.get("id")
        item["artifact_created"] = uploaded.get("created")
        item["artifact_status"] = uploaded.get("status")
        if item["status"] != "matched":
            continue
        # Wire-bytes hash is authoritative; stamp provenance for staging.
        record["sources"][0]["source_hash"] = item["wire_sha256"]
        record["sources"][0]["artifact_id"] = uploaded.get("id")
        record["sources"][0]["extraction"] = build_extraction_provenance(
            source_id="dailymed_spl", document_sha256=item["wire_sha256"],
            locator=item["setid"], original_text=item["title"] or item["setid"],
            jurisdiction="US", extraction_run_id=f"phase422-{item['setid']}",
            extracted_at=acquired_at)
        # Phase 4.23: 'dailymed_spl' is now a registered source (migration
        # 22), so the persisted source FK is stamped for real. Claims
        # carry the document hash (adapter-stamped) plus this run id.
        for claim in record.get("claims", []):
            claim["document_sha256"] = item["wire_sha256"]
            claim["extraction_run_id"] = f"phase422-{item['setid']}"
        first = pipeline.ingest_records([record], source_name="DailyMed SPL (Phase 4.22 pilot)", operator=ACTOR)
        second = pipeline.ingest_records([record], source_name="DailyMed SPL (Phase 4.22 pilot)", operator=ACTOR)
        item["ingest_first"] = {"staged": first.staged, "duplicates": first.duplicates, "rejected": first.rejected}
        item["ingest_repeat"] = {"staged": second.staged, "duplicates": second.duplicates, "rejected": second.rejected}
    out_path = ROOT / "backend/var/phase422_dailymed_pilot_report.json"
    summary["documents"] = [
        {k: v for k, v in p.items() if not k.startswith("_")} for p in plan
    ]
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("summary ->", out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
