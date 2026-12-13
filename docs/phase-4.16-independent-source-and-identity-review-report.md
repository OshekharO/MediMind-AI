# Phase 4.16 — Independent Source Review & Medicine Identity Review

**Date:** 2026-12-13
**Verdict:** **DEPLOYED — Gates 1–4 PASS WITH LIMITATIONS (§8).**
Migration 20 applied to production (20/20), commit `b970f51` deployed to
backend + frontend, and focused verification passed without recording any
real licence decision: production licence decisions remain **0**, and the
independent Data Reviewer can now record them (permission-admission proven
by validation `422`s; the positive recording path is proven by the local
env-gated suite, §6). The original local-only verdict below is superseded
by §8; no user was created, no artifact modified, the queue was not
re-synced, and nothing was staged or published.

**Final permission-scope audit (2026-12-13):** `sources.manage` proved
**broader than licence review** (see §1 audit table), so before any
production approval the design was narrowed: migration 20 now creates a
dedicated **`sources.licence.review`** permission instead of granting
`sources.manage` to the Data Reviewer. **Final recommendation: approve
migration 20 as revised (`ee608d06…`, §2) and deploy this commit after it.**

## 1. Why the Data Reviewer could not decide licences (investigation)

- Recording a licence decision (`POST /api/admin/sources/{id}/licence-decisions`)
  required `sources.manage`. In production only the Super Admin role holds
  it (seed matrix, migration 47: Super Admin receives all permissions;
  Data Reviewer holds only `records.view`, `evidence.view`,
  `review.identity.decide`), so the Data Reviewer received **403**.
- The Super Admin cannot substitute: they uploaded all nine corpus
  artifacts, and the service blocks the uploader (and the registrar) from
  deciding their own source with **409** (`SourceService.record_licence_decision`).
  Seeded sources have `registered_by = NULL`, so in production it is the
  uploader block that binds. Result: every corpus source licence was
  undecidable by anyone — by design until an independent holder existed.

### Permission-scope audit (conclusive)

Every backend guard on the existing source-management permission was
enumerated (`require_permission` sites, permission seeds, frontend gates,
service layer). It is **not** licence-only:

| Guarded operation | Route | Frontend exposure |
|---|---|---|
| Record licence decision | `POST /api/admin/sources/{id}/licence-decisions` | Sources licence form |
| Upload evidence artifact | `POST /api/admin/artifacts/upload` | ArtifactsView upload form (`canUpload`) |
| Assign/reassign artifact → source | `POST /api/admin/artifacts/{id}/source` | ArtifactsView assign form (`canUpload`) |
| Link artifact → review item | `POST /api/admin/artifacts/{id}/links` | (backend-gated; same permission) |

Additional audit facts: there are **no** source create/edit/delete routes
(sources are seeded by migrations/code registry; the sources router is
GET list, GET licence history, POST licence decision, GET staging
readiness); queue sync is gated by the separate Super-Admin-only
`review.queue.sync`; artifact replace/remove by their own Super-Admin-only
permissions; service-layer methods perform no permission checks (the
router dependency is the sole HTTP gate; local operator CLIs are outside
HTTP RBAC). Production holders of the broad permission: **Super Admin
only**. Granting it to the Data Reviewer would therefore have authorized
unrelated upload/assign/link operations — hence the dedicated permission
in §2, with source-registry management left exactly as restricted as today.

## 2. Recommended permission change — EXACT production change for approval

**Do not apply without explicit operator authorization.** The change is one
new migration, prepared and rehearsed locally:

- File: `supabase/migrations/20261212290000_phase416_independent_source_licence_review.sql`
- Size: 4,650 bytes · SHA-256:
  `ee608d06559a060d64c637c163b461a3ff2898fb1de7234eba73c2db48654e80`
  (revised after the permission-scope audit; replaces the superseded
  `49c91df5…` draft, which was never applied anywhere)

Exact effects (and nothing else):

1. **Create the dedicated `sources.licence.review` permission and grant
   it to Data Reviewer + Super Admin** (idempotent inserts). Data
   Reviewer goes 3 → 4 permissions, gaining *only* licence recording.
   Super Admin retains **every existing permission unchanged** and gains
   this one (13 → 14) so licence recording keeps working for them. The
   broad source-management permission is **not** granted to anyone new
   and remains Super-Admin-only, as in production today.
2. **Extend licence decision vocabulary** on
   `source_licence_decisions`: `permitted`,
   `permitted_with_restrictions` (new), `not_permitted`, `deferred` (new).
3. **Add `restrictions text`** with a CHECK: mandatory (non-blank) iff
   `permitted_with_restrictions`, and required to be NULL otherwise.
   Append-only trigger, RLS, and all other tables are untouched.

The licence-decision endpoint and the Sources licence form now gate on
`sources.licence.review`; artifact upload/assignment/linking remain
gated by the existing Super-Admin-only permission, so a Data Reviewer
cannot perform unrelated source-management operations (proven by focused
tests, §6). The migration is additive and idempotent (permission/grant
inserts use `on conflict do nothing`; the CHECK replacement is a single
transactional DDL block), safe to apply as migration **20** in the
documented order.

**Deploy order when approved:** (1) apply migration 20 to production
(dry-run shows exactly this one file; expected history 19 → 20);
(2) deploy this backend + frontend commit; (3) verify Data Reviewer
`/me` shows `sources.licence.review` **without** the broad
source-management permission, Super Admin shows both, and Super Admin
self-approval still 409s. The backend tolerates a pre-migration database
for reads and plain decisions (column fallbacks); restricted approvals
fail closed (409) until migration 20 is applied. Rollback of the grant
is deleting the two grant rows (and optionally the permission row); the
vocabulary extension is backward-compatible for reads.

## 3. Source review dashboard (implemented locally)

Each of the 22 sources now has a **"Review source"** panel showing:
official URL (canonical, linked), publication date where known, formats,
source type, jurisdiction; registry notes (known restrictions/limits);
associated active artifacts with original filename, MIME type, size,
status/lifecycle, publication date, and SHA-256; latest licence status
**per scope** (store / extract / reproduce / display / publish /
identity_only / clinical_claims) with reviewer and timestamp; and the
full append-only decision history (fetch on expand). Government status
is never presented as permission.

Explicit decisions in the form (gated by `sources.licence.review`):
**Approved — permitted (defined scope)**,
**Approved with restrictions** (restrictions text mandatory),
**Rejected**, **Deferred pending further evidence** — every one requires
evidence reference + reason, is recorded under the session reviewer
identity with timestamp and audit row, and the registrar/uploader block
is enforced server-side (the UI also shows an amber notice and hides the
form for self-blocked sources via `licence_self_approval_blocked`).

## 4. Human identity review efficiency (implemented locally)

- **Filters:** status, latest-decision vocabulary (real per-type values
  only), and search; **sorting:** review priority (default), item ID, or
  recently decided (whitelist-validated server-side, bogus values 422);
  **pagination** with page size 50 and position text.
- **Previous/Next navigation** within the opened list page. Navigation
  records nothing.
- **Side-by-side evidence:** proposal original vs proposed already
  side-by-side; conflicting candidates now render as a structured list;
  detail header shows type, tier, and `reference_identifier` provenance;
  exact-match vs spelling/salt-variant outcomes remain distinct decision
  values in the existing vocabulary.
- **Group items:** duplicate/unresolved group detail now states plainly
  that a decision records the group outcome only — members are not
  individually approved or merged, and there is intentionally **no bulk
  decision API**. Exceptions keep their own items/decisions.
- **No autosave:** unsubmitted decision/reason text is discarded on
  navigation (stated in the UI) so nothing is recorded accidentally.
  Optimistic concurrency (`expected_version` → 409 with current version)
  and idempotency keys are unchanged and regression-tested.
- Suggested human order (unchanged queue contents): 32 proposals →
  210 strength conflicts → 324 partial-combination conflicts →
  11 duplicate groups → 10 non-medicines → 7 unresolved groups.

## 5. Source eligibility vs staging (unchanged gates, verified)

Licence decisions remain per-scope and independent; identity staging
still requires latest `identity_only == permitted` exactly — so
`permitted_with_restrictions` and `deferred` are recorded, visible
states that **do not** satisfy staging (fail closed). Foreign sources
(WHO GLOBAL, EMA EU) remain supplementary and never imply Indian
approval; jurisdiction is never edited to force a match.

## 6. Local verification (all disposable/local; production untouched)

- `scripts/check_migration_manifest.py`: **PASS (20 migrations)**,
  including Phase 4.16 fragment guards (dedicated licence-review grant to
  Data Reviewer + Super Admin; any grant of the broad source-management
  permission by migration 20 is a hard failure).
- `scripts/rehearse_postgres.py` on a fresh disposable PostgreSQL:
  **115/115 PASS**, including probes: broad source-management holders =
  [Super Admin] only; `sources.licence.review` holders =
  [Data Reviewer, Super Admin]; Data Reviewer = 4 permissions; Super
  Admin = 14 (13 pre-existing retained + the new dedicated permission);
  restricted without restrictions rejected; restricted with restrictions
  accepted; plain permitted with restrictions rejected; deferred accepted.
- Env-gated disposable suites (initial full local run):
  `test_admin_sources_api.py` + `test_admin_review_api.py` **35 passed** —
  new coverage: Data Reviewer independent decision succeeds (201) while
  root uploader 409s; enriched independence flags + artifact provenance
  fields (filename/MIME/SHA-256/size/publication date);
  restricted/deferred/scope-independence semantics; append-only history
  (UPDATE/DELETE refused) + audit rows; group decision records exactly
  one decision on the group item; sort/decision-filter/pagination;
  concurrent stale writer 409 + idempotent replay.
  **Focused re-run after the permission-scope audit:**
  `test_admin_sources_api.py` **14 passed**, including the new scope test
  proving the Data Reviewer can record licence decisions but receives
  **403** on artifact upload, artifact→source assignment, and
  artifact→item linking; the Auditor can read licence history but not
  decide (403); and the Super Admin retains both licence review (for
  sources they did not upload) and source-management operations.
  Per audit instructions the full infrastructure suite was not repeated.
- `test_identity_staging_gate.py`: **26 passed** (restricted/deferred now
  explicitly blocker cases).
- Full backend (no DB env, initial run): **398 passed, 124 skipped**.
- Frontend: lint exit 0 (pre-existing warnings only), build PASS,
  Playwright **18/18 passed** (initial run); build re-verified PASS after
  the audit gate change. Disposable containers stopped.

Note: pre-existing expectations were intentionally updated in
`test_admin_sources_api.py` (Data Reviewer licence now succeeds via
`sources.licence.review`, while assign stays 403 — the Phase 4.16 change
under test in the migration-20 fixture DB; suites pinning older
migration sets are unaffected).

## 7. Remaining blockers (exact)

1. **Operator approval + application of migration 20**, then deploy of
   this commit (backend + frontend). Until then production Data Reviewer
   still gets 403 on licence decisions and the new decision values/
   dashboard panels are not live. No production change was made in this
   phase.
2. **Licence decisions: still 0 in production.** After step 1, the
   independent Data Reviewer must record per-source, per-scope decisions
   with real evidence (e.g. PIB reuse policy is already documented in
   repo research; NLEM/Gujarat/Delhi/NHSRC/WHO/EMA remain unresolved
   until evidence is inspected). The agent must not record these.
3. **Identity staging still blocked:** 0/596 human decisions; licence
   gate above; no staging run, artifact links still 0; provenance for
   new extractions must be complete; explicit operator action required;
   and there is still no identity-field correction-application service
   (separate approved design). QA/apply-preview remain read-only and
   unavailable on Render (no preserved local documents there).
4. **Clinical claims remain blocked by design** pending a separately
   licensed regulatory-information source; no dosage claim type exists.

**Stopped for operator review** of §2 (exact production change, as revised
by the permission-scope audit) and this report. Final recommendation:
**approve migration 20 (`ee608d06…`) for application, then deploy this
commit** — the Data Reviewer gains licence review only, source-registry
management remains Super-Admin-only, self-approval remains enforced, and
no production change has been made yet. Uncommitted local files:
migration 20, backend (`source_service`, `review_router`,
`review_service`), frontend (`api.ts`, `Dashboard.tsx`), tests,
manifest/rehearsal scripts.

## 8. Production Gates 1–4 execution evidence (2026-12-13)

Operator approved Gates 1–4 (Gate 4: no real licence decisions; only safe
validation requests or explicitly isolated synthetic test data).

**Gate 1 — baseline (PASS).** Migration 20 SHA-256 re-verified
(`ee608d06…`), Supabase CLI target `MediMind-AI (ycugnrkttvrhztidjtwv) ·
production`, remote history exactly 19/19 (latest `20261212280000`),
migration 20 absent. Baselines: sources 22, licence decisions 0, artifacts
10 (9 active + B7 tombstone), review items 596, review decisions **1**
(a pre-existing human decision recorded by the operator's reviewer after
Phase 4.15; unchanged by every gate), medicines/claims 0, users 2,
permissions SA 13 / Data Reviewer 3, `sources.manage` holders = [Super
Admin], `sources.licence.review` absent, storage 9 objects.

**Gate 2 — migration 20 (PASS).** Dry-run: exactly
`20261212290000_phase416_independent_source_licence_review.sql`,
`seeds: []`, `roles: []`, RC 0. Applied once (`db push --yes`, RC 0, no
blind retry). Post-verification: history 20/20 with migration 20 present
once; `sources.licence.review` holders exactly {Data Reviewer, Super
Admin}; `sources.manage` holders still exactly {Super Admin}; permission
counts SA 14 / Data Reviewer 4 / Auditor 2 / Clinical Reviewer 3 /
Publisher 3; `restrictions` column and the four-decision CHECK with the
restrictions rule present; all counts and the 9 storage objects unchanged.

**Gate 3 — commit/deploy (PASS).** Committed exactly the 12 approved files
as `b970f51` (`feat: add Phase 4.16 independent source licence review`),
pushed `8d4af26..b970f51`. Deploy poll (single reused Super Admin session):
by attempt 2 the backend served the new enriched sources payload
(`licence_self_approval_blocked` present) and the frontend asset
`/assets/index-6lLjN_wo.js` contained `sources.licence.review`.

**Gate 4 — focused verification, no real decisions (PASS WITH
LIMITATIONS).**

- Super Admin `/me`: 14 permissions including both `sources.licence.review`
  and `sources.manage`; enriched `/sources`: 22 rows with the new fields;
  `pib_pmbjp` `licence_self_approval_blocked = true`; self-approval POST
  returned **409** and wrote nothing (licence decisions stayed 0).
- Data Reviewer access was verified through a short-lived **synthetic
  session for the existing Data Reviewer account** (no reviewer password
  is available to the agent and creating users was prohibited): `/me`
  showed exactly 4 permissions including `sources.licence.review` and
  excluding `sources.manage`; `/sources` 200 × 22 rows, all unblocked for
  that reviewer; artifact upload, source assignment, and item linking
  each **403**; three invalid licence payloads (restricted-without-text,
  permitted-with-text, deferred-with-text) each **422** — proving the
  licence gate admits the Data Reviewer and the new validation is live,
  with zero writes.
- SQL probes inside always-rolled-back transactions: DELETE on
  `source_licence_decisions` blocked by the append-only trigger;
  restricted-without-text and deferred-with-text inserts blocked by the
  decision CHECK. No successful licence write was attempted in production
  because append-only rows cannot be removed; the positive 201 recording
  path remains proven by the local env-gated suite (§6).
- Cleanup incident (contained): the probe script's synthetic-session
  logout omitted the CSRF header, so the server correctly returned 403
  and the synthetic session remained active briefly (replay check 200).
  It was revoked immediately via a targeted DB update
  (`revoked_reason='phase416_gate4_synthetic_cleanup'`, active 1 → 0
  verified); the raw token was never printed or persisted outside process
  memory and is now dead.
- Final counts unchanged: licence decisions 0, sources 22, artifacts 10,
  review items 596, review decisions 1, medicines/claims 0. Deltas are
  limited to sessions 25 → 27 (one normal Super Admin login/logout + the
  synthetic session, now revoked) and audit rows from those authenticated
  events.

Limitations: no live Auditor check was possible (no production Auditor
account exists; covered locally, §6); Render deploy identity is
triangulated via payload discriminators (no Render API/CLI access).

**Production state after Phase 4.16:** the Data Reviewer can record
independent source licence decisions; the Super Admin remains blocked
from deciding sources whose artifacts they uploaded; all 22 source
licences are still undecided (0 rows) until the human reviewer records
them with real evidence. Identity staging remains blocked (licence gate +
0/596 human decisions + no staging run) and clinical claims remain blocked
by design. CI-equivalent redeploy of this documentation-only commit does
not change code.
