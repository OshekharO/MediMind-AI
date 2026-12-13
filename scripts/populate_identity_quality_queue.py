"""Phase 4.21: populate the identity-quality remediation queue.

Derives issues deterministically from the staged identities using exactly
the Phase 4.20 audit rules, and inserts one `identity_quality_issues` row
per medicine per category plus a `created` audit event. No medicine data
is corrected or altered; the queue is a reviewer worklist only.

Categories (Phase 4.20 counts): unbalanced_parenthesis (156),
formless_twin (strengthless rows sharing a name with a formed strengthless
sibling: Cefoperazone + Ceftriaxone), missing_strength (62),
missing_form (135), missing_ingredient_decomposition (664 multi-token
strength identities with no ingredient rows).

Dry-run by default. `--execute --confirm-populate-queue` writes in one
transaction. Idempotent: issue_key is unique; re-runs insert only new keys.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import psycopg  # noqa: E402

from app.config import get_settings  # noqa: E402

ACTOR = "phase421-queue-population"
UNIT_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:%|mg|mcg|gm|g|ml|iu)", re.I)
SEVERITY = {
    "unbalanced_parenthesis": "medium",
    "formless_twin": "high",
    "missing_strength": "high",
    "missing_form": "medium",
    "missing_ingredient_decomposition": "low",
}
PROPOSED_ACTION = {
    "unbalanced_parenthesis": "Reviewer re-extraction from the pinned PDF locator; do not edit the name without source evidence.",
    "formless_twin": "Reviewer duplicate check against the sibling serial(s); merge only under reviewer control, never automatically.",
    "missing_strength": "Fill only from label-grade evidence during verification; otherwise leave NULL.",
    "missing_form": "Fill only from label-grade evidence during verification; otherwise leave NULL.",
    "missing_ingredient_decomposition": "Decompose only from approved label/evidence; keep the opaque source string until then.",
}


def serial_of(reference_identifier: str | None) -> int | None:
    m = re.search(r"S\.No\.(\d+)", reference_identifier or "")
    return int(m.group(1)) if m else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--confirm-populate-queue", action="store_true")
    args = parser.parse_args()
    if args.execute and not args.confirm_populate_queue:
        parser.error("--execute requires --confirm-populate-queue")

    settings = get_settings()
    if not settings.database_url:
        raise SystemExit("DATABASE_URL is not configured")
    with psycopg.connect(settings.database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select m.id, m.generic_name, m.normalized_name, m.strength_text, "
                "m.dosage_form, ms.id, ms.reference_identifier, "
                "exists(select 1 from public.medicine_ingredients mi where mi.medicine_id=m.id) "
                "from public.medicines m left join public.medicine_sources ms on ms.medicine_id=m.id "
                "order by m.generic_name")
            meds = cur.fetchall()
            # formless twins: 2+ strengthless rows sharing one normalized name
            by_name = defaultdict(list)
            for row in meds:
                by_name[row[2]].append(row)
            twin_ids = set()
            for rows in by_name.values():
                strengthless = [r for r in rows if not (r[3] or "").strip()]
                if len(strengthless) >= 2:
                    twin_ids.update(str(r[0]) for r in strengthless)

            issues = []
            for mid, generic, _norm, strength, form, source_row, ref, has_ing in meds:
                serial = serial_of(ref)
                def add(category):
                    issues.append({
                        "issue_key": f"phase421-{serial}-{category}" if serial else f"phase421-{mid}-{category}",
                        "medicine_id": str(mid),
                        "medicine_source_id": str(source_row) if source_row else None,
                        "category": category,
                        "severity": SEVERITY[category],
                        "evidence_text": generic,
                        "source_locator": ref,
                        "proposed_action": PROPOSED_ACTION[category],
                    })
                if (generic or "").count("(") != (generic or "").count(")"):
                    add("unbalanced_parenthesis")
                if str(mid) in twin_ids:
                    add("formless_twin")
                if not (strength or "").strip():
                    add("missing_strength")
                if not (form or "").strip():
                    add("missing_form")
                tokens = [t for t in (strength or "").split(",") if t.strip()]
                if len(tokens) >= 2 and not has_ing:
                    add("missing_ingredient_decomposition")

            counts = Counter(i["category"] for i in issues)
            print("medicines scanned:", len(meds))
            print("issues planned:", len(issues), dict(counts))
            if not args.execute:
                print("DRY-RUN only; pass --execute --confirm-populate-queue to write")
                return 0
            conn.execute("BEGIN")
            inserted = 0
            for issue in issues:
                cur.execute(
                    "insert into public.identity_quality_issues "
                    "(issue_key, medicine_id, medicine_source_id, category, severity, "
                    "evidence_text, source_locator, proposed_action) "
                    "values (%s,%s,%s,%s,%s,%s,%s,%s) "
                    "on conflict (issue_key) do nothing returning id",
                    (issue["issue_key"], issue["medicine_id"], issue["medicine_source_id"],
                     issue["category"], issue["severity"], issue["evidence_text"],
                     issue["source_locator"], issue["proposed_action"]))
                row = cur.fetchone()
                if row:
                    inserted += 1
                    cur.execute(
                        "insert into public.identity_quality_issue_events "
                        "(issue_id, action, actor, to_status, note) values (%s,'created',%s,'open',%s)",
                        (str(row[0]), ACTOR,
                         "Queued by Phase 4.21 from Phase 4.20 audit rules; no medicine data changed."))
            conn.commit()
            cur.execute("select category, count(*) from public.identity_quality_issues group by 1 order by 1")
            print("inserted new:", inserted)
            print("queue totals after write:", cur.fetchall())
        conn.rollback()
    return 0


if __name__ == "__main__":
    sys.exit(main())
