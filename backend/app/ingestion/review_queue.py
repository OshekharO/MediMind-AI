"""Phase 4.6 controlled human-review workflow for enrichment proposals.

Turns the Phase 4.5 research queue into auditable review items with
explicit human decisions. Rules enforced here:

- a decision requires a named reviewer, a reason, and a timestamp —
  the module never invents them;
- only ``approve`` decisions on ``official_indian_confirmed``
  proposals can be applied, and only through ``apply_approved``;
- application is idempotent (already-applied provenance is skipped)
  and atomic at the record-set level (any validation failure aborts
  the whole batch with originals untouched);
- provenance is append-only: original PIB sources are preserved and
  evidence sources are appended, never replaced;
- nothing here verifies a source/claim/medicine or publishes: applied
  records still enter the pipeline as ``pending_review``.

Automated QA helpers verify evidence integrity only. They are
explicitly **not** human approval.
"""

import copy
import json
import re
from pathlib import Path

from app.ingestion.enrichment import apply_proposals
from app.ingestion.validator import validate_record

PROPOSAL_DECISIONS = ("approve", "reject", "request_more_evidence", "defer")
DUPLICATE_DECISIONS = (
    "exact_duplicate", "same_ingredient_different_strength",
    "different_formulation", "combination_mismatch",
    "spelling_or_salt_variant", "insufficient_evidence", "defer",
)
NONMEDICINE_DECISIONS = ("exclude", "include", "defer")
CONFLICT_DECISIONS = ("acknowledge", "request_more_evidence", "defer")
UNRESOLVED_DECISIONS = ("defer", "request_more_evidence")

_ALLOWED = {
    "proposal": PROPOSAL_DECISIONS,
    "duplicate_group": DUPLICATE_DECISIONS,
    "non_medicine": NONMEDICINE_DECISIONS,
    "conflict": CONFLICT_DECISIONS,
    "unresolved_group": UNRESOLVED_DECISIONS,
}

_DUPLICATE_CLASS_MAP = {
    "exact_repeat_after_normalization": "exact_duplicate",
    "distinct_official_strengths_unassigned": "same_ingredient_different_strength",
}

_CONFLICT_TIERS = (
    ("official_sources_list_name_but_no_matching_strength", 1, "strength_mismatch"),
    ("partial_official_combination_overlap_only", 2, "partial_combination_overlap"),
    ("pib_form_not_present_among_official_candidates_for_name", 3, "form_mismatch"),
)


def _conflict_tier(reason: str) -> tuple[int, str]:
    for prefix, tier, label in _CONFLICT_TIERS:
        if reason.startswith(prefix):
            return tier, label
    return 4, "other_conflict"


def build_review_items(queue: dict) -> dict:
    """Build decision items from a Phase 4.5 review queue dict."""
    items: list[dict] = []

    for result in queue.get("results", []):
        reference = result.get("reference_identifier")
        conflict_summary = [
            {"field": c["field"], "reason": c["reason"], "candidates": c.get("candidate_values")}
            for c in result.get("conflicts", [])
        ]
        for proposal in result.get("proposals", []):
            items.append({
                "item_id": f"PROP-{len([i for i in items if i['item_type'] == 'proposal']) + 1:03d}",
                "item_type": "proposal",
                "priority": 1,
                "reference_identifier": reference,
                "allowed_decisions": list(PROPOSAL_DECISIONS),
                "display": {
                    "field": proposal["field"],
                    "original_value": proposal.get("original_value"),
                    "proposed_value": proposal.get("proposed_value"),
                    "evidence_class": proposal.get("evidence_class"),
                    "source_organisation": proposal.get("source_organisation"),
                    "document_title": proposal.get("document_title"),
                    "source_url": proposal.get("source_url"),
                    "sha256": proposal.get("sha256"),
                    "locator": proposal.get("locator"),
                    "jurisdiction": proposal.get("jurisdiction"),
                    "publication_date": proposal.get("publication_date"),
                    "retrieved_at": proposal.get("retrieved_at"),
                    "reason": proposal.get("reason"),
                    "conflicting_evidence": conflict_summary,
                },
                "proposal": proposal,
            })
        if result.get("conflicts"):
            primary = result["conflicts"][0]
            tier, tier_label = _conflict_tier(primary["reason"])
            items.append({
                "item_id": f"CONF-{len([i for i in items if i['item_type'] == 'conflict']) + 1:04d}",
                "item_type": "conflict",
                "priority": tier,
                "tier_label": tier_label,
                "reference_identifier": reference,
                "allowed_decisions": list(CONFLICT_DECISIONS),
                "display": {
                    "generic_name": result.get("generic_name"),
                    "strength": result.get("strength"),
                    "dosage_form": result.get("dosage_form"),
                    "conflicts": conflict_summary,
                },
            })

    for index, group in enumerate(queue.get("duplicate_groups", []), start=1):
        proposed_classification = _DUPLICATE_CLASS_MAP.get(
            group.get("classification"), "insufficient_evidence")
        items.append({
            "item_id": f"DUP-{index:02d}",
            "item_type": "duplicate_group",
            "priority": 2,
            "allowed_decisions": list(DUPLICATE_DECISIONS),
            "display": {
                "identity_key": group.get("identity_key"),
                "serials": group.get("serials"),
                "drug_codes": group.get("drug_codes"),
                "raw_names": group.get("raw_names"),
                "official_strength_candidates": group.get("official_strength_candidates"),
                "official_form_candidates": group.get("official_form_candidates"),
                "proposed_classification": proposed_classification,
                "phase45_classification": group.get("classification"),
            },
        })

    for index, candidate in enumerate(queue.get("non_medicine_candidates", []), start=1):
        proposed = "defer" if candidate.get("label") == "borderline_antiseptic_review" else "exclude"
        items.append({
            "item_id": f"NONMED-{index:02d}",
            "item_type": "non_medicine",
            "priority": 2,
            "reference_identifier": candidate.get("reference"),
            "allowed_decisions": list(NONMEDICINE_DECISIONS),
            "display": {
                "generic_name": candidate.get("generic_name"),
                "strength": candidate.get("strength"),
                "dosage_form": candidate.get("dosage_form"),
                "label": candidate.get("label"),
                "reason": candidate.get("reason"),
                "proposed_decision": proposed,
            },
        })

    unresolved_reasons: dict[str, int] = {}
    for result in queue.get("results", []):
        for entry in result.get("unresolved", []):
            unresolved_reasons[entry["reason"]] = unresolved_reasons.get(entry["reason"], 0) + 1
    for index, (reason, count) in enumerate(sorted(unresolved_reasons.items()), start=1):
        items.append({
            "item_id": f"UNRES-{index:02d}",
            "item_type": "unresolved_group",
            "priority": 4,
            "allowed_decisions": list(UNRESOLVED_DECISIONS),
            "informational_only": True,
            "display": {"reason": reason, "entry_count": count},
        })

    summary = {
        "total_items": len(items),
        "by_type": {},
        "conflict_records": sum(1 for i in items if i["item_type"] == "conflict"),
        "conflict_by_tier": {},
    }
    for item in items:
        summary["by_type"][item["item_type"]] = summary["by_type"].get(item["item_type"], 0) + 1
        if item["item_type"] == "conflict":
            label = item.get("tier_label", "other_conflict")
            summary["conflict_by_tier"][label] = summary["conflict_by_tier"].get(label, 0) + 1
    return {"summary": summary, "items": items}


def allowed_decisions_for(item_type: str) -> tuple[str, ...]:
    """Decision vocabulary for an item type (Phase 4.8 dashboard shares this).

    Single source of truth: `validate_decision` and the HTTP review API
    both consult this mapping, so CLI and dashboard can never drift.
    """
    return _ALLOWED.get(item_type, ())


def validate_decision(item: dict, decision: str, reviewer: str, reason: str) -> None:
    """Raise ValueError unless the decision is complete and lawful for the item."""
    if not reviewer or not str(reviewer).strip() or len(str(reviewer).strip()) < 3:
        raise ValueError("a real reviewer name (at least 3 characters) is required")
    if not reason or not str(reason).strip():
        raise ValueError("a decision reason is required for auditability")
    allowed = allowed_decisions_for(item.get("item_type") or "")
    if decision not in allowed:
        raise ValueError(
            f"decision {decision!r} is not allowed for item_type {item.get('item_type')!r}; allowed: {list(allowed)}"
        )


def record_decision(decisions_path, items_by_id: dict, item_id: str, decision: str,
                    reviewer: str, reason: str, decided_at: str) -> dict:
    """Append one decision line (append-only audit; latest line per item wins)."""
    item = items_by_id.get(item_id)
    if item is None:
        raise ValueError(f"unknown review item {item_id!r}")
    validate_decision(item, decision, reviewer, reason)
    if not decided_at or not str(decided_at).strip():
        raise ValueError("a decision timestamp is required")
    entry = {
        "item_id": item_id,
        "item_type": item["item_type"],
        "decision": decision,
        "reviewer": str(reviewer).strip(),
        "reason": str(reason).strip(),
        "decided_at": str(decided_at).strip(),
    }
    path = Path(decisions_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def load_decisions(decisions_path) -> dict[str, dict]:
    """Load latest decision per item from the append-only JSONL store."""
    path = Path(decisions_path)
    latest: dict[str, dict] = {}
    if not path.exists():
        return latest
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        entry = json.loads(line)
        latest[entry["item_id"]] = entry
    return latest


def summarize_decisions(items: list[dict], decisions: dict[str, dict]) -> dict:
    counts: dict[str, int] = {}
    by_type: dict[str, dict[str, int]] = {}
    pending = 0
    for item in items:
        decision = decisions.get(item["item_id"])
        key = decision["decision"] if decision else "pending"
        counts[key] = counts.get(key, 0) + 1
        bucket = by_type.setdefault(item["item_type"], {})
        bucket[key] = bucket.get(key, 0) + 1
        if decision is None:
            pending += 1
    return {"counts_by_decision": counts, "by_type": by_type, "pending": pending,
            "total_items": len(items)}


def apply_approved(records: list[dict], items: list[dict], decisions: dict[str, dict]) -> tuple[list[dict], dict]:
    """Apply human-approved proposals atomically and idempotently.

    Returns (records, report). On any validation failure the original
    record list is returned unchanged with report status ``failed``.
    """
    proposal_items = {
        item["reference_identifier"]: [] for item in items if item["item_type"] == "proposal"
    }
    approved_by_reference: dict[str, list[dict]] = {}
    not_approved = 0
    for item in items:
        if item["item_type"] != "proposal":
            continue
        decision = decisions.get(item["item_id"])
        if decision and decision["decision"] == "approve":
            approved_by_reference.setdefault(item["reference_identifier"], []).append(item)
        else:
            not_approved += 1

    updated_records = copy.deepcopy(records)
    by_reference = {}
    for record in updated_records:
        ref = ((record.get("sources") or [{}])[0] or {}).get("reference_identifier")
        by_reference.setdefault(ref, []).append(record)

    applied: list[dict] = []
    skipped_already: list[dict] = []
    changed_refs: set[int] = set()
    for reference, approved_items in approved_by_reference.items():
        targets = by_reference.get(reference) or []
        if not targets:
            return records, {"status": "failed", "error": f"no record found for reference {reference!r}",
                             "applied": [], "skipped_already": [], "not_approved": not_approved}
        record = targets[0]
        for item in approved_items:
            proposal = item["proposal"]
            if proposal.get("evidence_class") != "official_indian_confirmed":
                return records, {"status": "failed",
                                 "error": f"proposal {item['item_id']} is not official_indian_confirmed",
                                 "applied": [], "skipped_already": [], "not_approved": not_approved}
            already = any(
                source.get("url") == proposal.get("source_url")
                and source.get("source_hash") == proposal.get("sha256")
                and source.get("reference_identifier") == proposal.get("locator")
                for source in (record.get("sources") or [])
            )
            if already:
                skipped_already.append({"item_id": item["item_id"], "reference": reference,
                                        "field": proposal["field"]})
                continue
            record.update(apply_proposals(record, {"proposals": [proposal]}))
            changed_refs.add(id(record))
            applied.append({"item_id": item["item_id"], "reference": reference,
                            "field": proposal["field"],
                            "original_value": proposal.get("original_value"),
                            "proposed_value": proposal.get("proposed_value")})

    errors = []
    for record in updated_records:
        if id(record) in changed_refs:
            _staged, record_errors = validate_record(record)
            if record_errors:
                ref = ((record.get("sources") or [{}])[0] or {}).get("reference_identifier")
                errors.append({"reference": ref, "errors": record_errors})
    if errors:
        return records, {"status": "failed", "error": "validation failed; no records were modified",
                         "errors": errors, "applied": [], "skipped_already": skipped_already,
                         "not_approved": not_approved}
    return updated_records, {"status": "applied" if applied else "no_changes",
                             "applied": applied, "skipped_already": skipped_already,
                             "not_approved": not_approved}


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _qa_same_value(left, right) -> bool:
    """Phase 4.30: comparison for the proposal/record agreement check.

    Case-insensitive and whitespace-insensitive (all whitespace removed):
    ingestion normalizes spacing/case (e.g. proposed ``2.5gm`` stored as
    ``2.5 gm``), so formatting-only differences must not read as drift.
    Numeric/unit differences (``75 mg`` vs ``150 mg``, ``0.15g`` vs
    ``150mg``) still differ under this comparison and remain failures.
    """

    def norm(value):
        if value is None:
            return ""
        return re.sub(r"\s+", "", str(value)).casefold()

    return norm(left) == norm(right)


def automated_evidence_qa(queue: dict, records_by_ref: dict, expected_sha_by_source: dict) -> dict:
    """Automated evidence-integrity checks. NOT human approval.

    Phase 4.30: the proposal/record agreement check is three-way. A record
    still carrying the proposal's original (raw extraction) value passes
    (basis intact, decision pending). A record already carrying the
    proposal's proposed (cleaned) value also passes but is reported
    separately under ``already_applied`` -- the correction is reflected in
    the record, no defect exists, and QA must not report it as a failure.
    Only a record matching NEITHER value is a genuine failure (drift).
    ``already_applied`` is visibility, not suppression: items are listed
    (capped like failures) and nothing is verified by this check.
    """
    checks = {"total": 0, "passed": 0, "failed": 0, "failures": [],
              "already_applied": 0, "already_applied_items": []}

    def check(condition: bool, label: str, reference, detail: str):
        checks["total"] += 1
        if condition:
            checks["passed"] += 1
        else:
            checks["failed"] += 1
            if len(checks["failures"]) < 20:
                checks["failures"].append({"check": label, "reference": reference, "detail": detail})

    def check_field(record_value, original, proposed, reference, fail_detail):
        if _qa_same_value(record_value, original):
            check(True, "proposal_original_matches_record", reference, fail_detail)
        elif _qa_same_value(record_value, proposed):
            checks["total"] += 1
            checks["passed"] += 1
            checks["already_applied"] += 1
            if len(checks["already_applied_items"]) < 20:
                checks["already_applied_items"].append({
                    "check": "proposal_original_matches_record",
                    "reference": reference,
                    "detail": (f"record={record_value!r} "
                               f"proposal_proposed={proposed!r} "
                               "(correction already reflected in record)"),
                })
        else:
            check(False, "proposal_original_matches_record", reference, fail_detail)

    for result in queue.get("results", []):
        reference = result.get("reference_identifier")
        record = records_by_ref.get(reference)
        for proposal in result.get("proposals", []):
            field = proposal["field"]
            check(proposal.get("evidence_class") == "official_indian_confirmed",
                  "proposal_evidence_class_indian", reference, f"class={proposal.get('evidence_class')}")
            check(proposal.get("jurisdiction") == "IN", "proposal_jurisdiction_in", reference,
                  f"jurisdiction={proposal.get('jurisdiction')}")
            check(bool(proposal.get("source_url", "").startswith("https://")),
                  "proposal_url_https", reference, str(proposal.get("source_url"))[:80])
            check(bool(proposal.get("locator")), "proposal_locator_present", reference, field)
            check(bool(_SHA256_RE.match(proposal.get("sha256") or "")), "proposal_sha_format", reference, field)
            expected_sha = expected_sha_by_source.get(proposal.get("source_id"))
            check(expected_sha is None or proposal.get("sha256") == expected_sha,
                  "proposal_sha_matches_preserved_file", reference, f"field={field}")
            if record is None:
                check(False, "proposal_record_found", reference, "reference not in current records")
                continue
            if field in ("generic_name", "strength", "dosage_form"):
                check_field(record.get(field), proposal.get("original_value"),
                            proposal.get("proposed_value"), reference,
                            f"record={record.get(field)!r} proposal_original={proposal.get('original_value')!r}")
            elif field == "combination_components":
                check_field(record.get("generic_name"), proposal.get("original_value"),
                            proposal.get("proposed_value"), reference,
                            "combination original mismatch")
            elif field.startswith("ingredient_strength:"):
                check(proposal.get("original_value") is None, "ingredient_strength_original_null",
                      reference, field)
    checks["automated_qa_not_human_approval"] = True
    return checks
