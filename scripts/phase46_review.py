"""Phase 4.6 controlled human-review operator CLI (local files only).

    python scripts/phase46_review.py build
    python scripts/phase46_review.py list --type proposal --limit 5
    python scripts/phase46_review.py decide PROP-001 --decision approve \
        --reviewer "Real Reviewer Name" --reason "checked NLEM 2022 p.25"
    python scripts/phase46_review.py status
    python scripts/phase46_review.py qa
    python scripts/phase46_review.py apply-preview [--out applied_records.json]
    python scripts/phase46_review.py sync-db   # Phase 4.8: import items into PostgreSQL

Safety rules:
- `decide` requires an explicit reviewer name and reason typed by the
  operator in this terminal. The timestamp is the real time of recording.
  This script never invents a reviewer, a reason, or an approval.
- `qa` is automated evidence-integrity checking only; it is NOT human
  approval and records no decisions.
- `apply-preview` applies only human-`approve`d `official_indian_confirmed`
  proposals to in-memory PIB adapter records. It never writes to any
  database, never verifies, and never publishes. `--out` writes a local
  JSON snapshot (disposable store) under backend/var/ only.
- There are deliberately no HTTP endpoints and no production access here.

Exit codes: 0 success, 2 usage/configuration/validation, 1 QA/apply failure.
"""

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app.ingestion.document_adapters import build_adapter  # noqa: E402
from app.ingestion.review_queue import (  # noqa: E402
    apply_approved,
    automated_evidence_qa,
    build_review_items,
    load_decisions,
    record_decision,
    summarize_decisions,
)

VAR = ROOT / "backend" / "var"
DEFAULT_QUEUE = VAR / "enrichment" / "review_queue.json"
DEFAULT_REVIEW_DIR = VAR / "review"
PIB_PDF = VAR / "source_documents" / "pib" / "pib-pmbjp-annexure-2110-medicines-2025-12-31.pdf"
PIB_URL = "https://static.pib.gov.in/WriteReadData/specificdocs/documents/2026/feb/doc202626781701.pdf"

# source_id -> preserved local document whose SHA-256 witnesses the proposal hash
EXPECTED_SHA_FILES = {
    "nlem2022": VAR / "source_documents" / "nlem" / "cdsco-nlem-2022.pdf",
    "gujarat_edl": VAR / "source_documents" / "gmscl-gujarat" / "gujarat-edl-2025-2026.pdf",
    "nppa_compendium": VAR / "source_documents" / "nppa" / "nppa-compendium-of-prices-2022.pdf",
}


def _emit(payload: dict) -> None:
    print(json.dumps(payload, indent=1, ensure_ascii=False))


def _items_path(args) -> Path:
    return Path(args.items) if args.items else DEFAULT_REVIEW_DIR / "review_items.json"


def _decisions_path(args) -> Path:
    return Path(args.decisions) if args.decisions else DEFAULT_REVIEW_DIR / "decisions.jsonl"


def _load_items(args) -> dict:
    path = _items_path(args)
    if not path.exists():
        raise ValueError(f"review items not found at {path}; run `build` first")
    return json.loads(path.read_text(encoding="utf-8"))


def _load_pib_records() -> list[dict]:
    if not PIB_PDF.exists():
        raise ValueError(f"preserved PIB annexure not found at {PIB_PDF}")
    result = build_adapter("pib_pmbjp").build(
        str(PIB_PDF), operator="Phase46 Review", source_url=PIB_URL, effective_at="2025-12-31",
    )
    return result.records


def _records_by_ref(records: list[dict]) -> dict:
    by_ref = {}
    for record in records:
        ref = ((record.get("sources") or [{}])[0] or {}).get("reference_identifier")
        if ref:
            by_ref[ref] = record
    return by_ref


def _expected_sha() -> dict:
    expected = {}
    for source_id, path in EXPECTED_SHA_FILES.items():
        if path.exists():
            expected[source_id] = hashlib.sha256(path.read_bytes()).hexdigest()
    return expected


def cmd_build(args) -> int:
    queue_path = Path(args.queue) if args.queue else DEFAULT_QUEUE
    if not queue_path.exists():
        raise ValueError(f"Phase 4.5 queue not found at {queue_path}")
    queue = json.loads(queue_path.read_text(encoding="utf-8"))
    built = build_review_items(queue)
    items_path = _items_path(args)
    items_path.parent.mkdir(parents=True, exist_ok=True)
    items_path.write_text(json.dumps(built, indent=1, ensure_ascii=False), encoding="utf-8")
    decisions_path = _decisions_path(args)
    decisions_path.parent.mkdir(parents=True, exist_ok=True)
    if not decisions_path.exists():
        decisions_path.touch()
    _emit({"built": str(items_path), "summary": built["summary"],
           "decisions_file": str(decisions_path), "decisions_initialized_empty": decisions_path.stat().st_size == 0})
    return 0


def cmd_list(args) -> int:
    built = _load_items(args)
    decisions = load_decisions(_decisions_path(args))
    items = built["items"]
    if args.type:
        items = [i for i in items if i["item_type"] == args.type]
    if args.limit:
        items = items[: args.limit]
    rows = []
    for item in items:
        decision = decisions.get(item["item_id"])
        rows.append({
            "item_id": item["item_id"],
            "item_type": item["item_type"],
            "priority": item.get("priority"),
            "reference_identifier": item.get("reference_identifier"),
            "allowed_decisions": item["allowed_decisions"],
            "decision": decision["decision"] if decision else "pending",
            "display": item.get("display"),
        })
    _emit({"count": len(rows), "items": rows})
    return 0


def cmd_decide(args) -> int:
    built = _load_items(args)
    items_by_id = {i["item_id"]: i for i in built["items"]}
    decided_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    entry = record_decision(
        _decisions_path(args), items_by_id, args.item_id, args.decision,
        args.reviewer, args.reason, decided_at,
    )
    _emit({"recorded": entry})
    return 0


def cmd_status(args) -> int:
    built = _load_items(args)
    decisions = load_decisions(_decisions_path(args))
    _emit({"queue_summary": built["summary"], "decisions": summarize_decisions(built["items"], decisions)})
    return 0


def cmd_qa(args) -> int:
    queue_path = Path(args.queue) if args.queue else DEFAULT_QUEUE
    queue = json.loads(queue_path.read_text(encoding="utf-8"))
    records = _load_pib_records()
    report = automated_evidence_qa(queue, _records_by_ref(records), _expected_sha())
    _emit({"records_loaded": len(records), "automated_qa": report,
           "note": "Automated evidence-integrity checks only. NOT human approval; no decisions recorded."})
    return 0 if report["failed"] == 0 else 1


def cmd_sync_db(args) -> int:
    """Phase 4.8: sync review items into PostgreSQL for the hosted dashboard.

    Uses the same ReviewService/engine as the HTTP API. Insert-if-missing
    only: existing items and all recorded decisions are never overwritten.
    Requires DATABASE_URL (disposable/local for testing; never production
    without explicit approval).
    """
    import os as _os

    from app.admin.review_service import ReviewService, ReviewSyncConflict, ReviewSyncValidationFailed

    # Require an explicit DATABASE_URL in the process environment. Never
    # fall back to settings/.env files: silently syncing against whichever
    # database a local .env happens to point at (e.g. production) would be
    # a serious operator accident. Callers pass the intended DSN explicitly.
    database_url = _os.environ.get("DATABASE_URL")
    if not database_url:
        raise ValueError("DATABASE_URL must be set explicitly in the environment for sync-db")
    service = ReviewService(database_url)
    try:
        if getattr(args, "dry_run", False):
            # Phase 4.12 R5: dry-run reconciles and writes nothing.
            _emit({"dry_run": True, **service.preview_sync()})
            return 0
        result = service.sync_items_explicit(
            expected_count=getattr(args, "expected_count", None))
    except (ReviewSyncValidationFailed, ReviewSyncConflict) as exc:
        raise ValueError(str(exc)) from exc
    except Exception as exc:  # never leak connection details in CLI output
        raise ValueError(f"sync failed ({type(exc).__name__}); check DATABASE_URL and migration status") from exc
    _emit({"synced_new_items": result["inserted"], "file_total": result["file_total"],
           "db_total": result["db_total"],
           "note": "Existing items/decisions untouched (insert-if-missing)."})
    return 0


def cmd_apply_preview(args) -> int:
    built = _load_items(args)
    decisions = load_decisions(_decisions_path(args))
    records = _load_pib_records()
    updated, report = apply_approved(records, built["items"], decisions)
    payload = {"records_loaded": len(records), "apply_report": report}
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(updated, indent=1, ensure_ascii=False), encoding="utf-8")
        payload["wrote_local_snapshot"] = str(out_path)
        payload["snapshot_records"] = len(updated)
    payload["note"] = ("Local preview only: no database written, nothing verified or published. "
                       "Applied records remain pending_review inputs for the existing pipeline.")
    _emit(payload)
    return 0 if report["status"] in ("applied", "no_changes") else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Phase 4.6 human-review operator CLI (local files only)")
    parser.add_argument("--queue", default=None, help="Phase 4.5 review_queue.json path")
    parser.add_argument("--items", default=None, help="review_items.json path")
    parser.add_argument("--decisions", default=None, help="decisions.jsonl path")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("build", help="build review items from the Phase 4.5 queue")
    list_p = sub.add_parser("list", help="list review items with decision state")
    list_p.add_argument("--type", default=None, help="filter by item_type")
    list_p.add_argument("--limit", type=int, default=None, help="max items to show")

    decide_p = sub.add_parser("decide", help="record one human decision (append-only JSONL)")
    decide_p.add_argument("item_id")
    decide_p.add_argument("--decision", required=True)
    decide_p.add_argument("--reviewer", required=True, help="real reviewer name, typed by the operator")
    decide_p.add_argument("--reason", required=True, help="audit reason for the decision")

    sub.add_parser("status", help="decision counts by type/status")
    sub.add_parser("qa", help="automated evidence QA (NOT human approval)")

    apply_p = sub.add_parser("apply-preview", help="apply approved proposals locally (no DB writes)")
    apply_p.add_argument("--out", default=None, help="optional local JSON snapshot path for resulting records")

    sync_p = sub.add_parser("sync-db", help="Phase 4.8/4.12: import review items into PostgreSQL (insert-if-missing; reads never sync)")
    sync_p.add_argument("--dry-run", action="store_true", help="reconcile only; writes nothing")
    sync_p.add_argument("--expected-count", type=int, default=None,
                        help="fail closed unless the sync file has exactly this many items")

    args = parser.parse_args(argv)
    handlers = {
        "build": cmd_build,
        "list": cmd_list,
        "decide": cmd_decide,
        "status": cmd_status,
        "qa": cmd_qa,
        "apply-preview": cmd_apply_preview,
        "sync-db": cmd_sync_db,
    }
    try:
        return handlers[args.command](args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
