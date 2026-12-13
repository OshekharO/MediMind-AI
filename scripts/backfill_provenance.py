"""Phase 4.21: reproducible provenance backfill for legacy staged rows.

Replays the PIB adapter against the SHA-256-pinned annexure PDF and fills
the Phase 4.21 provenance columns on `medicine_sources` where they are
still NULL (status `legacy_unavailable`). Nothing is fabricated:

- parser identity comes from provenance.parser_identity (unchanged since
  Phase 4.12, i.e. in effect for the Phase 4.19 staging run);
- original_text / source_row_hash are recomputed deterministically from
  the pinned document and verified against provenance.source_row_hash;
- extraction_run_id and extracted_at of the ORIGINAL run were never
  persisted and stay NULL (status `replayed_backfill` says so honestly);
- ingestion_run_id and the licence decision relied on at staging time are
  read from the database (the single Phase 4.19 run; latest identity_only
  decision in effect at that run's start).

Dry-run by default. `--execute --confirm-backfill-provenance` writes in
one transaction, guarded on status/original_text still being unset.
Identity fields (names/strengths/forms) are never touched.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import psycopg  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.ingestion.document_adapters import build_adapter  # noqa: E402
from app.ingestion.provenance import (  # noqa: E402
    PROVENANCE_SCHEMA_VERSION,
    canonicalize_text,
    parser_identity,
    source_row_hash,
)

PIB_PDF = ROOT / "backend/var/source_documents/pib/pib-pmbjp-annexure-2110-medicines-2025-12-31.pdf"
PIB_SHA = "f54a140d9dc82880dcbb7672c18942417e8c9fe904376c742b6319665cdf9a08"
PIB_SOURCE_ID = "pib_pmbjp"
PIB_ARTIFACT_ID = "eeedff29-05ea-4d09-bcac-9dfbe8237091"
LICENCE_EVIDENCE = ("Written permission granted 2026-12-07 for all sources (project-owner assertion "
    "recorded 2026-12-13); PIB Copyright Policy (reproduce free with accuracy + acknowledgement).")
ARTIFACT_URL = "https://static.pib.gov.in/WriteReadData/specificdocs/documents/2026/feb/doc202626781701.pdf"


def serial_of(reference_identifier: str | None) -> int | None:
    m = re.search(r"S\.No\.(\d+)", reference_identifier or "")
    return int(m.group(1)) if m else None


def build_replay_map() -> dict[int, dict]:
    adapter = build_adapter(PIB_SOURCE_ID)
    result = adapter.build(
        str(PIB_PDF), operator="phase421-backfill-replay",
        licence_evidence=LICENCE_EVIDENCE, source_url=ARTIFACT_URL,
        effective_at="2026-02-06", accessed_at="2026-12-13",
    )
    if result.license_restricted or len(result.records) != 2040:
        raise SystemExit(f"replay mismatch: records={len(result.records)} errors={len(result.errors)} "
                         f"restricted={len(result.license_restricted)} (expected 2040/71/0)")
    out: dict[int, dict] = {}
    for record in result.records:
        source = record["sources"][0]
        serial = serial_of(source.get("reference_identifier"))
        extraction = source.get("extraction") or {}
        expected_hash = source_row_hash(
            source_id=PIB_SOURCE_ID, locator=source.get("reference_identifier"),
            original_text=extraction.get("original_text") or "",
            jurisdiction=extraction.get("jurisdiction") or "IN",
        )
        if expected_hash != extraction.get("source_row_hash"):
            raise SystemExit(f"replay hash self-check failed at serial {serial}")
        out[serial] = extraction
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--confirm-backfill-provenance", action="store_true")
    args = parser.parse_args()
    if args.execute and not args.confirm_backfill_provenance:
        parser.error("--execute requires --confirm-backfill-provenance")

    payload = PIB_PDF.read_bytes()
    actual_sha = hashlib.sha256(payload).hexdigest()
    if actual_sha != PIB_SHA:
        raise SystemExit(f"pinned PDF SHA mismatch: {actual_sha} != {PIB_SHA}")
    replay = build_replay_map()
    parser_name, parser_version = parser_identity(PIB_SOURCE_ID)

    settings = get_settings()
    if not settings.database_url:
        raise SystemExit("DATABASE_URL is not configured")
    summary: dict = {"executed": bool(args.execute)}
    with psycopg.connect(settings.database_url) as conn:
        with conn.cursor() as cur:
            cur.execute("select sha256, status, lifecycle_status, source_id from public.evidence_artifacts where id=%s",
                        (PIB_ARTIFACT_ID,))
            art = cur.fetchone()
            if not art or art[0] != PIB_SHA:
                raise SystemExit(f"artifact row mismatch: {art}")
            cur.execute(
                "select id, started_at from public.ingestion_runs where operator='phase419-population' order by started_at")
            runs = cur.fetchall()
            if len(runs) != 1:
                raise SystemExit(f"expected exactly one phase419 ingestion run, got {len(runs)}")
            run_id, run_started = runs[0]
            cur.execute(
                "select id, decision, created_at from public.source_licence_decisions "
                "where source_id=%s and scope='identity_only' and created_at<=%s "
                "order by created_at desc limit 1", (PIB_SOURCE_ID, run_started))
            licence = cur.fetchone()
            if not licence or licence[1] != "permitted":
                raise SystemExit(f"no permitted identity_only decision in effect at staging: {licence}")
            licence_decision_id = str(licence[0])
            cur.execute(
                "select ms.id, ms.reference_identifier from public.medicine_sources ms "
                "where ms.source_hash=%s order by ms.reference_identifier", (PIB_SHA,))
            rows = cur.fetchall()
            summary.update({
                "medicine_sources_with_pib_hash": len(rows),
                "ingestion_run_id": str(run_id),
                "licence_decision_id": licence_decision_id,
                "parser_name": parser_name, "parser_version": parser_version,
            })
            plan = []
            missing = []
            for source_row_id, ref in rows:
                serial = serial_of(ref)
                extraction = replay.get(serial) if serial is not None else None
                if extraction is None:
                    missing.append(serial)
                    continue
                plan.append((str(source_row_id), extraction))
            summary["matched"] = len(plan)
            summary["unmatched_serials"] = missing
            print(json.dumps(summary, indent=2))
            if missing:
                raise SystemExit("unmatched serials present; refusing to write")
            if not args.execute:
                print("DRY-RUN only; pass --execute --confirm-backfill-provenance to write")
                return 0
            conn.execute("BEGIN")
            updated = 0
            for source_row_id, extraction in plan:
                original = extraction.get("original_text") or ""
                cur.execute(
                    "update public.medicine_sources set "
                    "source_id=%s, artifact_id=%s, parser_name=%s, parser_version=%s, "
                    "source_row_hash=%s, original_text=%s, "
                    "normalized_text=%s, ingestion_run_id=%s, licence_decision_id=%s, "
                    "provenance_schema_version=%s, provenance_status='replayed_backfill' "
                    "where id=%s and source_hash=%s and provenance_status='legacy_unavailable' "
                    "and original_text is null",
                    (PIB_SOURCE_ID, PIB_ARTIFACT_ID, parser_name, parser_version,
                     extraction["source_row_hash"], original,
                     canonicalize_text(original), str(run_id), licence_decision_id,
                     PROVENANCE_SCHEMA_VERSION, source_row_id, PIB_SHA))
                updated += cur.rowcount
            if updated != len(plan):
                conn.rollback()
                raise SystemExit(f"guard update count {updated} != plan {len(plan)}; rolled back")
            conn.commit()
            summary["updated"] = updated
            cur.execute("select provenance_status, count(*) from public.medicine_sources group by 1 order by 1")
            summary["status_after"] = {r[0]: r[1] for r in cur.fetchall()}
        conn.rollback()
    out_path = ROOT / "backend/var/phase421_backfill_report.json"
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("summary ->", out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
