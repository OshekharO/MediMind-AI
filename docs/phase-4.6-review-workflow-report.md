# Phase 4.6 — Human Review Workflow Report

Date: 2026-12-12. Scope: local files only. No production access, no database
writes, no verification, no publication, no commits.

## What was built

Phase 4.5 produced machine findings (proposals, conflicts, duplicates,
non-medicine candidates, unresolved reasons). Phase 4.6 turns those findings
into auditable review items that a **real human reviewer** decides one by one.

- `backend/app/ingestion/review_queue.py` — pure workflow module:
  `build_review_items`, `validate_decision`, `record_decision`,
  `load_decisions` (latest line per item wins), `summarize_decisions`,
  `apply_approved`, `automated_evidence_qa`.
- `scripts/phase46_review.py` — operator CLI: `build`, `list`, `decide`,
  `status`, `qa`, `apply-preview`. Local JSON/JSONL state under
  `backend/var/review/` (gitignored operator state). No HTTP endpoints.
- `backend/tests/test_review_queue.py` — 10 tests, all invented fixtures.

## Review item model (596 items built from the real Phase 4.5 queue)

| Item type | ID scheme | Count | Allowed decisions |
| --- | --- | --- | --- |
| proposal | `PROP-001…` | 32 | `approve`, `reject`, `request_more_evidence`, `defer` |
| conflict | `CONF-0001…` | 536 | `acknowledge`, `request_more_evidence`, `defer` |
| duplicate_group | `DUP-01…` | 11 | `exact_duplicate`, `same_ingredient_different_strength`, `different_formulation`, `combination_mismatch`, `spelling_or_salt_variant`, `insufficient_evidence`, `defer` |
| non_medicine | `NONMED-01…` | 10 | `exclude`, `include`, `defer` |
| unresolved_group | `UNRES-01…` | 7 | `defer`, `request_more_evidence` (informational only) |

Priority: proposals and strength-mismatch conflicts first (priority 1),
partial-combination conflicts tier 2, form-mismatch tier 3, other conflicts
tier 4, unresolved groups informational.

## Non-negotiable rules enforced in code

1. **No fabricated approvals.** A decision requires a reviewer name
   (≥3 characters), a non-empty reason, and a timestamp. `decide` takes all
   three from the operator's terminal invocation; the module never invents
   them. Automated QA is explicitly flagged `automated_qa_not_human_approval`
   and records no decisions.
2. **Only Indian official evidence can be applied.** `apply_approved` applies
   only `approve` decisions on `official_indian_confirmed` proposals. Any
   other evidence class under an `approve` decision fails the whole batch.
   International evidence (WHO/EMA/DailyMed/emc) can never be applied, and
   jurisdiction is never rewritten to force a match.
3. **Atomic.** All approved changes are validated on a deep copy; any failure
   returns the original record list untouched with `status: failed`.
4. **Idempotent.** A proposal whose provenance (URL + SHA-256 + locator) is
   already present in a record's sources is skipped as `skipped_already`.
5. **Append-only provenance.** Original PIB sources are preserved verbatim;
   evidence sources are appended with `licence_status: unknown`. Nothing is
   replaced or deleted.
6. **No verification or publication upgrade.** Applied records still enter
   the existing pipeline as `pending_review`. This workflow cannot verify a
   source/claim/medicine or publish anything. The existing review service
   gates (`_assert_publishable`) are untouched.

## Operator usage

```
python scripts/phase46_review.py build
python scripts/phase46_review.py list --type proposal --limit 5
python scripts/phase46_review.py decide PROP-001 --decision approve \
    --reviewer "<real reviewer name>" --reason "<why, with locator>"
python scripts/phase46_review.py status
python scripts/phase46_review.py qa
python scripts/phase46_review.py apply-preview [--out <local snapshot path>]
```

Exit codes: 0 success, 2 usage/validation (e.g. unknown item, short reviewer,
empty reason, unlawful decision), 1 QA failures or failed apply.

## Current state

Queue built at `backend/var/review/review_items.json`; decisions file
`backend/var/review/decisions.jsonl` initialized **empty**. All 596 items are
`pending`. Zero human decisions have been recorded in Phase 4.6 — by design,
this phase built and tested the workflow without impersonating a reviewer.
See `docs/phase-4.6-production-readiness-report.md` for blockers.
