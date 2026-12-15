# Phase 4.54 — Super Admin-requested bulk-decide automation

**Verdict: PASS WITH LIMITATIONS**

## Request and boundary decision

Requested: bulk approve/decide, with every record mentioning it was asked
to automate by the admin; follow-up: also automate identity-verified and
evidence verification.

Shipped as one narrow, Super Admin-assigned bulk-decide path:

- **Explicit named queue only, cap 100 records/run** — no unbounded
  "decide all". Rationale required (10–1600 chars).
- **Preview writes nothing** and shows the exact per-record plan;
  execution repeats the same cohort selection and reports per-record
  partial success.
- **Attribution on every executed decision**: rationale prefix
  `Bulk automation requested by admin {initiator.email} run {run_id}
  queue={queue}: ` plus the operator rationale, written through the
  existing services under the initiating Super Admin session. The
  `automation` block in `verify_medicine_identity` is honored only for
  automation-worker actors, so attribution intentionally travels in the
  rationale/audit instead of a machine-actor block.
- **Identity verification** executes only for complete pending
  identities (strength + dosage form + manufacturer + ≥1 source).
- **Source-evidence verification** (`decide_source` → existing
  `verify_source`) executes only for rows passing the existing blockers:
  permitted licence, complete version metadata
  (hash/reference/data version), not self-submitted by the initiator.
- **Regulatory recording executes only for the `us_approval` queue**,
  from the stored OpenFDA application number + active marketing status
  (`Prescription` / `Over-the-counter`), recorded append-only with
  authority `U.S. Food and Drug Administration`, the application number
  as reference, and the stored source row as evidence. Conflicting,
  incomplete and no-evidence US records, and all IN/GLOBAL records,
  never receive a recorded approval here; a recorded approval is also
  never attached to an identity the run could not verify as complete.
- **Clinical claims are never auto-decided.** Pending claims are counted
  in the plan/result and left untouched for a Clinical Reviewer.
- **Optional publish** (`publish_identity_only`) runs only records whose
  identity step succeeded in this run through the existing
  `publish_batch` (Super Admin audited-bypass semantics; bypassed gates
  recorded per record). No second eligibility evaluator was added.
- Records in a human progress state (`in_review` and beyond) are
  skipped and counted in the preview; already-decided records are
  excluded by the pending/unpublished cohort filters.

A full unbounded "auto approve + publish everything" remains refused:
it would fabricate regulatory decisions for conflicting-evidence US
records, IN identities without regulatory evidence, and GLOBAL/WHO
listings that are not national marketing authorizations.

## Implementation

- `backend/app/admin/automation_service.py` —
  `AutomationService.bulk_decide_preview` / `execute_bulk_decide`,
  `_bulk_cohort`, `_record_plan`, `_bulk_prefix`; services wired with
  `ReviewService`/`ClinicalReviewService` defaults; `BOUNDARY_NOTE` and
  module docstring updated to the Phase 4.54 exception.
- `backend/app/admin/automation_router.py` —
  `POST /api/admin/automation/bulk-decide/preview`
  (`records.view` + CSRF, read-only plan) and
  `POST /api/admin/automation/bulk-decide/execute`
  (`review.identity.decide` + CSRF + Super Admin role; 403 otherwise).
  Queue/cap/rationale validation returns 422.
- `frontend/src/admin/api.ts` — `BulkDecidePreview`/`BulkDecideResult`
  types, `previewBulkDecide`, `executeBulkDecide`.
- `frontend/src/admin/AutomationView.tsx` — §2 "Bulk decide" panel:
  queue, max records (1–100), rationale, optional identity-only
  publish, preview summary + per-record plan, execution result with
  per-record steps. Execute is disabled for non–Super Admin sessions
  and until a ≥10-character rationale is entered (server re-enforces).
- `backend/tests/test_phase454_bulk_decide.py` — 5 gated tests.
- `frontend/e2e/admin.spec.ts` — bulk-decide preview/execute UI test
  (mocked API, admin attribution asserted).

## Verification (disposable PostgreSQL, synthetic data only)

Gated tests prove: preview writes nothing (state + audit counts
unchanged, plan shows identity/source/regulatory steps and pending
claims); US-approval execution verifies identity + source, records the
FDA approval with reviewer = initiating admin, publishes identity-only,
leaves the pending claim untouched, and stamps
"Bulk automation requested by admin root@example.org run <id>" in the
audit trail; conflicting US, IN and GLOBAL executions record zero
regulatory approvals; incomplete identity is skipped with no recorded
approval; Data Reviewer and Clinical Reviewer execution → 403; bad
queue / cap 101 / short rationale → 422; cap enforcement processes
exactly the requested maximum with the remainder still pending.

- Backend: **819 passed, 15 skipped** (disposable PostgreSQL via
  `MEDIMIND_ADMIN_TEST_DATABASE_URL`); Phase 4.53+4.54 subset rerun
  after the boundary-note wording fix: 9 passed.
- Frontend: lint warnings only (pre-existing `set-state-in-effect`
  pattern; none in new code); production build OK.
- Playwright: **31 passed** (30 prior + new bulk-decide test).
- Secrets scan: `SECRET_HITS 0`.
- Production read-only check (no writes): published medicines 1,274
  (unchanged), regulatory verifications 0, review-state rows 0,
  Synthetic454 rows 0, bulk-decide audit rows 0. **No bulk-decide run
  was executed against production in this phase**; the feature acts
  only when a Super Admin session initiates a run.

## Limitations

- Execution is synchronous within the request; the 100-record cap and
  per-record transactions bound its duration. No background job queue.
- Regulatory automation covers only stored OpenFDA approval evidence
  (US). IN decisions still require operator-entered CDSCO evidence
  through human review; GLOBAL/WHO and conflicting-evidence records
  still require human adjudication.
- Source-evidence verification relies on the existing blockers only;
  it does not assess authenticity beyond recorded metadata (unchanged
  semantics of `verify_source`).
- Cohort scan is bounded (2× cap, max 200 rows) with human-state skips
  counted; a queue front-loaded with human-progressed records may plan
  fewer than the cap in one run.
- No dedicated Regulatory Reviewer role was created; the initiating
  actor must hold existing permissions (Super Admin in practice).
