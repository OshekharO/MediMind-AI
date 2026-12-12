# Phase 4.6 — Proposal Decisions Report

Date: 2026-12-12. **Human decisions recorded: none.** Every count below is
`pending` unless stated otherwise. Automated findings are not approvals.

## Proposals awaiting a reviewer (32)

Built from the Phase 4.5 queue (`backend/var/enrichment/review_queue.json`,
2040 PIB records researched, 31 records carrying proposals).

| Field | Count | Examples |
| --- | --- | --- |
| `generic_name` | 9 | `Amikacin per` → `Amikacin` (NLEM 2022 p.25 §6.4.1) |
| `strength` | 3 | `2.5gm` PIB S.No.62 confirmed at Gujarat p.21 ItemCode.2789 |
| `combination_components` | 19 | `Calcium 500mg and Vitamin D3 250IU` → `[Calcium, Vitamin D3]` (Gujarat p.5 ItemCode.1287) |
| `ingredient_strength:<ingredient>` | 1 | component `200 mg` (Gujarat p.6 ItemCode.1338) |
| `dosage_form` | 0 | no proposal met the single-official-form rule |

All 32 proposals are `official_indian_confirmed` (evidence class), jurisdiction
`IN`. Each carries source URL, SHA-256 of the preserved document, locator,
publication/retrieval dates, and the conflicting-evidence summary for the same
record (if any) so the reviewer sees disagreements alongside the proposal.

## Decision vocabulary

`approve` · `reject` · `request_more_evidence` · `defer`. Recording requires
reviewer name (≥3 chars), reason, timestamp — enforced by
`validate_decision`/`record_decision` and proven by tests (short reviewer and
empty reason are refused with exit 2 and nothing written; see
`test_cli_build_status_and_decide_refusals`).

## Automated QA (not human approval)

`automated_evidence_qa` ran over the real queue against the 2040 adapter
records and the SHA-256 hashes recomputed from the preserved source PDFs:

- 224 checks (7 per proposal): evidence class Indian, jurisdiction `IN`,
  HTTPS URL, locator present, SHA-256 format, SHA-256 matches preserved file,
  original value matches the current record.
- **Result: 224 passed, 0 failed**, `automated_qa_not_human_approval: true`.

This proves evidence *integrity* (the proposal points at the real preserved
document and describes the real current record). It does **not** prove the
proposed value is clinically or regulatorily correct — that judgement is the
human reviewer's.

## Apply preview with zero decisions

`apply-preview` with the empty decisions file returned
`status: no_changes`, `applied: []`, `not_approved: 32`. No record was
modified. When a reviewer approves, application (in tests) is atomic,
idempotent, appends provenance, preserves original sources, and leaves the
record `pending_review` — never verified, never published.

## What a reviewer should do next

For each `PROP-###`: open the cited preserved document at the locator,
confirm the proposed value, then `decide` with name + reason. Reject or defer
anything not directly seen in the document. Take conflicts on the same record
into account — they remain visible in each proposal item's display.
