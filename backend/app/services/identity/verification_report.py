"""Reconciliation report builder (Phase 4.54).

Pure aggregation over persisted outcome rows (or in-memory dry-run
results): every processed record accounted exactly once, with
jurisdiction/source breakdowns and an arithmetic check.
"""

from app.services.identity.batch_verifier import summarize

OUTCOME_VOCABULARY = (
    "auto_verified", "pending_manual", "rejected_quarantined",
    "deferred", "already_verified", "published_preserved",
)


def build_report(run: dict, outcomes: list[dict]) -> dict:
    summary = summarize(outcomes)
    by_outcome = {key: summary["by_outcome"].get(key, 0) for key in OUTCOME_VOCABULARY}
    accounted = sum(by_outcome.values())
    total = int(run.get("total_records") or 0)
    processed = int(run.get("processed_records") or summary["total"])
    return {
        "run_id": str(run.get("id")),
        "mode": run.get("mode"),
        "status": run.get("status"),
        "jurisdiction_scope": run.get("jurisdiction"),
        "rule_set_version": run.get("rule_set_version"),
        "algorithm_version": run.get("algorithm_version"),
        "initiated_by": run.get("initiated_by_email"),
        "total_records": total,
        "processed_records": processed,
        "accounted_records": accounted,
        "reconciliation_ok": bool(processed == accounted and (total == 0 or processed <= total)),
        "complete": bool(total and processed == total),
        "by_outcome": by_outcome,
        "by_classification": summary["by_classification"],
        "by_jurisdiction": summary["by_jurisdiction"],
        "by_primary_source": summary["by_primary_source"],
        "created_at": run.get("created_at"),
        "finished_at": run.get("finished_at"),
    }
