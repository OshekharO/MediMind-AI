"""Pure batch planning + reconciliation aggregation (Phase 4.54).

No DB access here: the admin service loads chunks, calls
``plan_chunk``, persists outcomes, and (in execute mode) applies
verified decisions through the existing identity-verification path.
"""

from collections import Counter

from app.services.identity.verification_rules import classify_identity


def plan_chunk(records: list[dict]) -> list[dict]:
    """Classify loaded records: {medicine, sources, duplicate_group_size,
    review_state}. Returns one outcome dict per record, input order."""
    planned = []
    for record in records:
        planned.append(classify_identity(
            record["medicine"],
            record.get("sources") or [],
            duplicate_group_size=int(record.get("duplicate_group_size") or 1),
            review_state=record.get("review_state"),
        ))
    return planned


def bucket_outcome(result: dict, medicine: dict) -> str:
    """Final reconciliation bucket for one classified record.

    Already-verified published records are their own bucket and are
    never mutated by the pipeline; other already-verified records are
    likewise only accounted, never re-decided.
    """
    outcome = result["outcome"]
    if outcome == "already_verified" and medicine.get("is_published"):
        return "published_preserved"
    return outcome


def summarize(outcomes: list[dict]) -> dict:
    """Aggregate outcome dicts (with final_bucket + jurisdiction fields)."""
    by_outcome: Counter = Counter()
    by_classification: Counter = Counter()
    by_jurisdiction: Counter = Counter()
    by_source: Counter = Counter()
    for o in outcomes:
        by_outcome[o.get("final_bucket") or o.get("outcome")] += 1
        by_classification[o.get("classification")] += 1
        by_jurisdiction[(o.get("jurisdiction") or "unknown",
                         o.get("final_bucket") or o.get("outcome"))] += 1
        if o.get("primary_source_id"):
            by_source[o["primary_source_id"]] += 1
    return {
        "total": len(outcomes),
        "by_outcome": dict(sorted(by_outcome.items())),
        "by_classification": dict(sorted(by_classification.items())),
        "by_jurisdiction": {
            jur: {outcome: n for (j, outcome), n in sorted(by_jurisdiction.items())
                  if j == jur}
            for jur in sorted({j for j, _ in by_jurisdiction})
        },
        "by_primary_source": dict(sorted(by_source.items())),
    }
