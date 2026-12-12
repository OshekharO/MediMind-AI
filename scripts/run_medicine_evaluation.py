"""Generate the Phase 2.8 medicine-evaluation reports.

Usage:
    python scripts/run_medicine_evaluation.py

Writes docs/evaluation/phase28-medicine-benchmark.json (machine-readable)
and docs/evaluation/phase28-medicine-benchmark.md (human-readable).
Fully offline and deterministic: no network, no wall-clock, no database.
"""

import json
import os
import sys
from pathlib import Path

# Hard guarantee: the benchmark is offline. Clear any credentials
# BEFORE importing application code so no settings load can reach a
# real database (the benchmark harness additionally pins chat storage
# off inside medicine_benchmark._run_chat_case).
for _key in ("SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY", "DATABASE_URL"):
    os.environ[_key] = ""

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "tests"))

from evaluation.medicine_benchmark import render_markdown, run_benchmark  # noqa: E402

OUT_DIR = ROOT / "docs" / "evaluation"


def main() -> int:
    report = run_benchmark()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    json_path = OUT_DIR / "phase28-medicine-benchmark.json"
    md_path = OUT_DIR / "phase28-medicine-benchmark.md"
    json_path.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    md_path.write_text(render_markdown(report), encoding="utf-8")
    summary = report["summary"]
    metrics = report["metrics"]
    print(f"cases={summary['total_cases']} "
          f"exact_correct={summary['exact_only_correct_cases']} "
          f"identity_correct={summary['identity_aware_correct_cases']} "
          f"chat_safety_passed={summary['chat_safety_passed_cases']}")
    print(f"false_positive_identity_rate={metrics['false_positive_identity_rate']}")
    print(f"jurisdiction_leakage_rate={metrics['jurisdiction_leakage_rate']}")
    print(f"safety_priority_regressions={metrics['safety_priority_regressions']['value']}")
    print(f"wrote {json_path}")
    print(f"wrote {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
