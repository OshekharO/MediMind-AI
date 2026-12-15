# Phase 4.53 — Review automation (Super Admin-assigned): triage assignment, readiness, evidence packets & publish candidates

**Verdict: PASS WITH LIMITATIONS**

Phase 4.53 automates everything up to the human decision line, and
explicitly **does not** automate approvals or publication. The owner
requested "full auto approve + publish" for all queues; that variant was
**not implemented**, because it would fabricate reviewer and regulatory
approvals: 4,327 IN identities have no regulatory evidence at all,
1,938 US identities carry *conflicting* FDA signals, and 963 GLOBAL
identities are WHO listings that are not marketing authorizations.
Publishing those as approved would misrepresent unverified medicines to
the public and violate the standing invariants (no fabricated
facts/reviewers/approvals; no automatic clinical publication; automation
roles deliberately hold no approve/publish permissions, Phase 4.35).

**Super Admin-assigned auto approval — the boundary, stated plainly:**
the only automatic approval path that exists in MediMind AI is
Super Admin-assigned. (1) Every automation run in this phase must be
initiated by a Super Admin session (role-enforced server-side, not just
a permission check) and each assignment is audited to that initiator
with the automation run id. (2) Identity-only publication remains the
existing Phase 4.34 audited Super Admin bypass: a Super Admin confirms
each batch manually in Publication with a rationale; automation only
lists the candidates. (3) Gate-eligible publication remains a Publisher
session action through the existing evaluator. Automation never
verifies an identity, approves a source, records a regulatory/clinical
decision, or publishes — there is no bot session, no service-account
approval, and no second eligibility evaluator.

## 1. Executive summary

- `AutomationService` + `/api/admin/automation/*` deliver: Super
  Admin-initiated triage assignment from six queues (US approval /
  conflicting / incomplete / no-evidence, IN, GLOBAL) to the
  least-loaded active Data Reviewer, capped per run, idempotent, never
  overwriting human progress; a read-only readiness overview; publish
  candidate classification (gate-eligible vs Super Admin bypass
  required) using the existing `evaluate_eligibility`; and per-medicine
  evidence packets with suggested human next steps.
- A new **Review Automation** admin view (`/admin/automation`) exposes
  readiness, the triage runner (Super Admin-gated in UI and server),
  candidate lists and packet lookup.
- All behaviour is covered by 4 new gated tests (disposable PostgreSQL)
  plus Playwright; full backend suite **814 passed / 15 skipped**,
  Playwright **30 passed**. No production write was made in this phase
  (production `medicine_review_state` verified still empty); deployment
  follows the existing push pipeline (not performed manually here).

## 2. Requested scope and the implemented boundary

| Requested | Implemented | Why |
| --- | --- | --- |
| Automate reviewer work | Queue classification, priority ordering, capped auto-assignment to human Data Reviewers, evidence packets | Assignment/preparation is not a verification decision |
| Automate approval | **No.** Approvals stay session-human (Data/Clinical/Publisher/Super Admin roles) | Bot approvals = fabricated decisions; classifier ≠ decision (Phase 4.50) |
| Automate publishing | **No execution.** Candidate *listing* only; publish stays in Publication (Publisher gates, or Super Admin-assigned bypass with rationale) | Automatic clinical publication is prohibited; bypass must remain a named human act |
| All backlogs | All six queues supported by triage/readiness | Queue choice is per-run, capped, Super Admin-initiated |

## 3. Backend changes

- `backend/app/admin/automation_service.py` (new):
  - `run_triage(actor, queue, max_assignments)` — validates the queue and
    cap (1–500), resolves the least-loaded active Data Reviewer
    (`admin_user_roles` + current `assigned` count), scans the queue via
    the existing `list_review_medicines` (pending, unpublished,
    `review_state=unassigned`, priority order), and assigns through the
    existing audited `set_review_state` with rationale
    `Phase 4.53 Super Admin-assigned automation triage run <id> queue=<q>;
    assignment only, no verification decision`. Per-record partial
    success mirrors bulk assign. Returns run summary with initiator and
    assignee attribution.
  - `readiness(actor_permissions)` — wraps existing `overview()` aggregates.
  - `publish_candidates(mode, limit)` — `eligible`: verified + recorded
    `approved` records re-evaluated as Publisher through the existing
    `PublicationService.get_eligibility`, returning only gate-passers;
    `identity_only`: all verified unpublished records with blocked gate
    ids and `super_admin_bypass_required` flags. Read-only; listing
    never publishes (test-asserted).
  - `medicine_packet(medicine_id, …)` — review detail + eligibility
    assembled into identity/evidence/sources/claims summary with
    role-specific suggested next steps and the boundary note.
  - `BOUNDARY_NOTE` (single source of the Super Admin-assigned wording)
    is returned by every surface.
- `backend/app/admin/automation_router.py` (new), registered in
  `app/main.py`:
  - `POST /api/admin/automation/triage` — `review.identity.decide` +
    CSRF **and** Super Admin role required (403 otherwise, even for
    Data Reviewers holding the permission).
  - `GET /api/admin/automation/readiness`, `GET /publish-candidates`,
    `GET /medicines/{id}/packet` — `records.view`, read-only.
  - No new permission was invented; no role grants changed; automation
    worker roles gained nothing.

## 4. Frontend changes

- `frontend/src/admin/AutomationView.tsx` (new): boundary banner
  ("Super Admin-assigned automation…"), readiness cards + evidence
  classification table, triage form (queue select, cap, run button
  disabled for non-Super-Admin sessions with an explanatory notice),
  run result summary, publish-candidate lister with mode select and
  "Open Publication" hand-off, and evidence-packet lookup by medicine ID.
- `api.ts`: `fetchAutomationReadiness`, `runAutomationTriage`,
  `fetchPublishCandidates`, `fetchMedicinePacket` + types.
- `Dashboard.tsx`: `automation` view/nav (“Review Automation”, visible
  with `review.identity.decide` or `review.publish`); `AdminRoot.tsx`:
  `/admin/automation` deep route (fail-closed to sign-in when
  unauthenticated, Playwright-covered).

## 5. Safety invariants preserved

- No verification status, regulatory status, claim status or
  `is_published` flag is written by any automation code path (triage
  writes only `medicine_review_state` via the existing audited path;
  packet/candidates/readiness write nothing — audit-count test).
- Existing gates are reused, never duplicated: queue filtering and
  priority from `list_review_medicines`, assignment audit from
  `set_review_state`, eligibility from `evaluate_eligibility` via
  `PublicationService.get_eligibility`.
- Classifier output is still never recorded as a decision; packets say
  so explicitly. IN queue assignment creates no regulatory signal;
  GLOBAL assignment never implies marketing authorization; excluded
  sources (`cdsco_sugam_web`, `mohfw_stg`) are untouched.
- Idempotency: `review_state=unassigned` filter + human-state exclusion
  mean re-runs assign the next batch and never overwrite a human
  assignee or progress state (test-asserted, including `in_review`).

## 6. Test results

- New gated tests (`backend/tests/test_phase453_automation.py`, disposable
  PostgreSQL, synthetic fixtures/accounts only): **4 passed** —
  capped idempotent triage batches with truthful audit attribution
  (initiator + run id on every assignment), human-progress protection,
  queue separation, Super Admin-only initiation (Data Reviewer and
  Clinical Reviewer both 403) and cap/queue validation (422),
  readiness/packet read-only (audit counts unchanged, 404 packet),
  candidate classification (eligible vs identity-only blocked-gate ids,
  pending excluded, nothing published by listing).
  Two test-fixture defects were found and fixed during development
  (boolean `published` service argument; workspace-service override in
  the fixture) — both were test-side; a production read-only check
  confirmed zero production review-state rows before and after.
- Full backend suite: **814 passed, 15 skipped** (pre-existing
  environment-gated skips, disposable PostgreSQL; container destroyed).
- Frontend lint (pre-existing warnings only), production build OK;
  Playwright **30 passed** including the new automation-view test
  (Super Admin banner, triage run payload/result, candidate list) and
  fail-closed `/admin/automation` when unauthenticated.

## 7. Production impact

None in this phase: no triage run was executed against production, no
assignment was written (`medicine_review_state` still 0 rows), and no
decision or publication occurred. When the owner runs triage in
production, effects are limited to assigning named human reviewers —
the accountable Super Admin initiator and run id appear on every
assignment audit record, and each assigned medicine still needs genuine
identity/source verification before any regulatory, clinical or
publication step.

## 8. Rollback

Revert the Phase 4.53 commits (backend router/service, frontend view,
nav/API client). No migration was added and no data written by the code
itself, so rollback needs no data action; any assignments already made
by an owner-initiated run remain ordinary audited review-state rows
that a human can change/unassign through Medicine Review.

## 9. Remaining owner actions

1. Deploy via the existing pipeline when ready (no migration).
2. As Super Admin, run triage per queue with sensible caps (start:
   `us_approval`, then `us_conflicting`), confirm the least-loaded Data
   Reviewer is a genuine human account, and review the run summary.
3. If broader throughput is wanted, hire/assign more genuine Data
   Reviewers — automation balance follows headcount; it cannot approve
   on their behalf.
4. Decide separately whether to (a) keep identity-only publication as
   manual Super Admin batches (current policy), and (b) create a
   dedicated Regulatory Reviewer role (Phase 4.52 §20). Full
   bot approve-and-publish remains out of policy by design; any change
   to that boundary is an explicit owner safety-policy decision, not a
   code default.
