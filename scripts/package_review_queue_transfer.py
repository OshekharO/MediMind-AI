"""Phase 4.15: package the historical Phase 4.6 review queue for hosted sync.

Reads the legacy, gitignored `backend/var/review/review_items.json`
(596 items; absent from deploy checkouts) and writes a tracked,
versioned transfer package at `backend/data/review_queue_transfer_v1.json`:

    {
      "schema": "medimind.review_queue_transfer",
      "schema_version": 1,
      "generated_from": "backend/var/review/review_items.json",
      "source_sha256": "<sha256 of the source file bytes>",
      "expected_counts": {"total": N, "by_item_type": {...}},
      "summary": <original summary, unchanged>,
      "items": <original items, unchanged>
    }

The hosted backend (`ReviewService._load_items_file`) validates the
schema/version and the declared total before any sync write, and the
existing explicit permissioned sync (`POST /api/admin/review/sync`)
remains the only path into `admin_review_items`. This script never
touches a database, never invents decisions, and refuses to overwrite
an existing destination whose bytes differ (use --force consciously).

Usage (from repo root):
    python scripts/package_review_queue_transfer.py [--force]
"""

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ROOT / "backend" / "var" / "review" / "review_items.json"
DEFAULT_DEST = ROOT / "backend" / "data" / "review_queue_transfer_v1.json"


def fail(message: str) -> int:
    print(f"REFUSING to package: {message}", file=sys.stderr)
    return 2


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default=str(DEFAULT_SOURCE))
    parser.add_argument("--dest", default=str(DEFAULT_DEST))
    parser.add_argument("--force", action="store_true",
                        help="overwrite destination even if its bytes differ")
    args = parser.parse_args()

    source = Path(args.source)
    dest = Path(args.dest)
    if not source.exists():
        return fail(f"source not found: {source}")
    source_bytes = source.read_bytes()
    source_sha256 = hashlib.sha256(source_bytes).hexdigest()
    try:
        data = json.loads(source_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        return fail(f"source is not valid UTF-8 JSON ({type(exc).__name__})")
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return fail("source has no items list")
    items = data["items"]
    summary = data.get("summary")
    if not isinstance(summary, dict):
        return fail("source has no summary object")

    ids = [item.get("item_id") for item in items if isinstance(item, dict)]
    if len(ids) != len(items) or any(not isinstance(i, str) or not i.strip() for i in ids):
        return fail("every item must be an object with a non-empty string item_id")
    if len(set(ids)) != len(ids):
        return fail("duplicate item_id values in source")

    by_type = dict(sorted(Counter(item["item_type"] for item in items).items()))
    declared_total = summary.get("total_items")
    if declared_total != len(items):
        return fail(f"summary.total_items={declared_total!r} != items length {len(items)}")
    declared_by_type = summary.get("by_type")
    if isinstance(declared_by_type, dict) and declared_by_type != by_type:
        return fail(f"summary.by_type={declared_by_type!r} != computed {by_type!r}")

    wrapper = {
        "schema": "medimind.review_queue_transfer",
        "schema_version": 1,
        "generated_from": "backend/var/review/review_items.json",
        "source_sha256": source_sha256,
        "expected_counts": {"total": len(items), "by_item_type": by_type},
        "summary": summary,
        "items": items,
    }
    payload = (json.dumps(wrapper, ensure_ascii=False, indent=1) + "\n").encode("utf-8")

    if dest.exists() and dest.read_bytes() != payload and not args.force:
        return fail(f"destination exists with different bytes: {dest} (use --force to regenerate)")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(payload)
    dest_sha256 = hashlib.sha256(payload).hexdigest()
    print(f"source: {source}")
    print(f"source_sha256: {source_sha256}")
    print(f"destination: {dest}")
    print(f"destination_sha256: {dest_sha256}")
    print(f"items: {len(items)} by_type: {by_type}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
