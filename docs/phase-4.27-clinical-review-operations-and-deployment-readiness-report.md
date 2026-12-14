# Phase 4.27 — Clinical Review Operations & Deployment Readiness

Phase 4.27 assesses deployability of the Phase 4.26 commit (`00f1663`),
prepares the six DailyMed candidates and surrounding operations for genuine
qualified human review, and fixes two governance defects found during
assessment. **This agent made no clinical decision, verified no source,
published nothing, pushed nothing, deployed nothing, and applied no
production migration.** One candidate decision *was* recorded during this
phase window by a human session (see §3) — it is documented factually, not
claimed or undone by this phase.

## 1. Phase 4.26 deployment compatibility assessment

Commit `00f1663` (parent `4acc62a`) touches exactly six files:
`backend/app/admin/clinical_router.py`, `backend/app/admin/clinical_service.py`,
`backend/tests/test_phase426_adjudication.py` (new),
`frontend/src/admin/ClinicalClaimsView.tsx`, `frontend/src/admin/api.ts`,
and the Phase 4.26 report. Full diff reviewed against parent.

| Dimension | Finding |
|---|---|
| Migrations | **None required.** No migration files changed; no schema objects added/altered. Prod verified at 22/22 migrations. |
| Columns used by new code | `medicine_sources.submitted_by/reviewer/verified_at/updated_at/review_notes` — all present in production (verified read-only via `information_schema`). |
| Environment variables | **No new env vars.** Uses existing `DATABASE_URL` (already configured on Render; `/ready` confirms configured + DB ok). |
| API contract | Additive only: new optional `queue` query param on `GET /claims` (422 for invalid values), new `POST /clinical/sources/{id}/verify` route, additive response fields (`queue_bucket`, `has_verified_same_type`, source `submitted_by/reviewer/verified_at`). Existing decision endpoints/requests/responses unchanged. |
| RBAC | No new permissions. Endpoint uses existing `sources.licence.review`, seeded in prod and held by Data Reviewer + Super Admin (verified read-only); Clinical Reviewer correctly lacks it. |
| Frontend/backend skew | Old FE + new BE: fully compatible (additive). New FE + old BE: queue chips degrade gracefully (unknown query params ignored by FastAPI), source-verify button would 404 with a surfaced error. Neither skew breaks existing flows. Deploy order therefore not critical; backend-first is still preferred. |
| Startup | No `main.py`/settings changes; router was already registered in Phase 4.23. |
| Rollback | No data migration to reverse. Rollback = redeploy previous commit (`4acc62a`) on Render + previous Pages deployment. Code-only endpoint writes occur solely on authorized reviewer action; reverting code does not rewrite recorded audit history. |
| Tests at deploy time | Full suite + disposable-PG gated suite + frontend build/e2e green (below). |

**Actual deployment state (important correction to the phase premise):**
`00f1663` was found already present on `origin/main` at phase start, and both
hosted tiers already serve it — verified read-only: production OpenAPI lists
`/api/admin/clinical/sources/{source_row_id}/verify` and the `queue`
parameter, `/ready` is healthy, anonymous clinical calls return 401, and the
live Pages bundle contains the queue/adjudication/source-verification UI.
The premise "committed locally but not pushed or deployed" no longer held
when this phase began (push/auto-deploy occurred outside this agent's
actions). Compatibility risk is therefore largely retired empirically: the
4.26 code is live and serving.

## 2. Deployment recommendation and blockers

**Recommendation: GO WITH CONDITIONS.**

There are no code/migration blockers for `00f1663` (already live, compatible,
tested). The conditions are operational and concern the *new* Phase 4.27
changes (committed locally, not deployed) and human-review readiness:

| # | Blocker / condition | Exact action to resolve | Owner |
|---|---|---|---|
| C1 | Phase 4.27 fixes (mandatory verify rationale, claim self-approval block, `submitted_by` in detail payload, human-readable timestamps) exist only in local commit; production still runs the pre-fix service | Explicitly authorize push/deploy of the 4.27 commit, then re-probe: OpenAPI route/params unchanged; as Clinical Reviewer attempt a verify **without** rationale on a disposable-PG-only claim is not a prod test — instead confirm version via bundle/OpenAPI and dashboard smoke (login, queue chips, formatted audit timestamps). Rollback path is redeploy of `00f1663`. | Project owner |
| C2 | No qualified-reviewer record exists in-system (no credential/qualification fields; the only Clinical Reviewer account is the disposable one, `display_name` NULL) | Before relying on further decisions: owner identifies the qualified clinician(s), verifies credentials through the owner's own process, and records that attestation in the owner's operational register (outside the app; no unnecessary personal data in the DB). Create/confirm the clinician account via the existing invitation flow if needed — not issued by this agent. | Project owner |
| C3 | ASPIRIN warning was verified during this phase under the disposable account with a passage excerpt as rationale (see §3) | Owner reviews that recorded decision on its merits; if it does not meet the qualified-review bar, handle via the correction/defer governance (never by editing history). Record the disposition in the operational register. | Project owner / qualified reviewer |
| C4 | Second-document sources have `submitted_by = NULL` (Phase 4.24 attach did not stamp it), so the self-approval block cannot trigger for them today | Data Reviewer verifies sources knowing the Phase 4.24 recovery actor (`phase424-recovery`) is the submitter of record in audit history; stamp `submitted_by` on all future attaches. Do not backfill history silently. | Data Reviewer / engineering |
| C5 | No assignment persistence (claims have no assignee; reviewer recorded only at decision time) | Operate the documented queue discipline in §4 until/unless a migration-backed assignment feature is separately authorized. | Project owner |

## 3. Six-candidate reviewer readiness

Readiness verified per candidate through the hosted service detail payload
(read-only): full passage present and untruncated-by-cap flags correct,
document SHA-256 (64 hex) + locator + parser `dailymed_spl 1.2.0`, medicine
identity/jurisdiction (US/US), source reference/version, all seven licence
scopes present with latest `publish=permitted`, related supporting/conflicting
claims with relations, and audit history present. No material evidence is
shortened or omitted in the reviewer view (full claim text renders in detail;
list previews remain previews only).

Current state at phase end (verified read-only): **five pending, one verified
during this phase window by a human session, not by this agent**:

| Candidate | Bucket | Status | Notes |
|---|---|---|---|
| ASPIRIN indication (v7, 155) | conflicting | `pending_review` | Verified counterpart present |
| IBUPROFEN indication (v2, 647) | conflicting | `pending_review` | Verified counterpart present |
| IBUPROFEN contraindication (v2, 502) | conflicting | `pending_review` | Verified counterpart present |
| IBUPROFEN side_effect (v2, 4,207) | conflicting | `pending_review` | Verified counterpart (corrected 4,208-char claim) present |
| IBUPROFEN interaction (v2, 475) | new claim type | `pending_review` | No verified counterpart |
| ASPIRIN warning (v7, 917) | was new claim type | **verified** 2026-12-14 00:48:31Z | Recorded via hosted UI under disposable Clinical Reviewer account `omeepd001@gmail.com` (login 00:44:58Z same session window); rationale recorded is the Reye's-syndrome passage text itself. Previous state `pending_review`, previous/new states and actor captured in both audit logs. This agent did not perform, approve, or alter this decision. |

Reviewer prompt clarity: the adjudication panel states per candidate whether
it conflicts with a verified claim or is a new type requiring independent
assessment, what each outcome does, and that extraction correctness is not
clinical correctness. Remaining presentation gap (by design, C5): no assignee
is shown because assignment is not persisted.

## 4. Reviewer qualification and assignment workflow

Current state (inspected read-only): three active accounts exist —
Super Admin (`omeepd009@gmail.com`), Data Reviewer (`omeepd007@gmail.com`),
and the disposable Clinical Reviewer (`omeepd001@gmail.com`, display name
unset). `admin_users` has no credential/qualification columns; roles map to
the seeded permission sets shown in §1. Invitations/role assignment exist in
the admin UI/service (owner-delivered tokens; this agent sent nothing).

Operational workflow (documented here; no accounts/qualifications invented):

1. **Identify**: owner nominates clinician(s) with relevant qualifications
   for medicine-information review.
2. **Qualify**: owner verifies credentials through their own process and
   records the attestation (name, credential type/issuer, date checked) in
   the owner's operational register — deliberately **outside** this
   application's database to avoid collecting unnecessary sensitive data.
   The disposable account is not evidence of qualification.
3. **Provision**: owner issues invites through the existing admin flow with
   the Clinical Reviewer role only after step 2; display name set to the
   reviewer's professional name as they wish it recorded.
4. **Assign**: queue discipline — a named reviewer takes specific candidates
   (recorded in the operational register, claim id + reviewer + date);
   assignment implies no verification and changes no claim state.
5. **Recuse/reassign**: conflicts of interest (e.g. involvement with the
   source/manufacturer) or lack of relevant expertise → reviewer defers
   with that rationale (creating the audit record) and the register notes
   reassignment to another qualified reviewer.
6. **Decide**: only the assigned qualified reviewer decides, with rationale;
   submitter self-approval is now service-blocked for verify (§6).
7. **Review**: Super Admin/Auditor spot-check audit history periodically;
   historical decisions are immutable (corrections supersede only).

## 5. Source verification readiness

The two second-document sources (ASPIRIN `0c6ae05f-…e88` v7; IBUPROFEN
`266c8441-…9c3` v2) remain `pending_review` — unchanged by this phase. The
reviewer view exposes everything needed to assess suitability: title,
reference (setid), version, document SHA-256, effective date, jurisdiction,
publisher, provenance status/run ids, artefact link, licence-by-scope with
latest decisions (all owner-attested `permitted`, Phase 4.25), and the
Phase 4.26 verify control with the assessment checklist. Integrity metadata
is complete (hash/reference/version present), so the fail-closed blockers do
not trigger; the only caveat is C4 (`submitted_by` NULL — actual submitter
of record is the Phase 4.24 recovery run; the Data Reviewer is a distinct
identity and may assess). No source was marked verified in this phase, and
none will be merely for hash/licence reasons.

## 6. RBAC and audit findings (defects fixed)

Found and fixed in this phase (synthetic/disposable tests only; no production
writes):

1. **Verify rationale was optional at API level.** The hosted UI required it,
   but direct API calls could verify with no rationale, leaving audit rows
   without the supporting-evidence text. Fixed: `decide()` now requires a
   rationale for *every* decision. Phase 4.23 gated test updated (no-reason
   verify → 422, then verify-with-reason succeeds).
2. **Claim self-approval was not blocked.** A reviewer who submitted a source
   could verify its claims via the clinical API. Fixed: verify is blocked
   when `actor.email == source.submitted_by` (422, service-enforced; new
   gated test). Reject/defer/correction remain available to the submitter
   (non-approving outcomes).
3. **Claim payload lacked `submitted_by`.** Added `source_submitted_by` to
   the claim detail/list payload so reviewers can see submission provenance.

Verified intact: session+permission checks on every clinical endpoint
(anonymous 401; clinician 403 on source verification — gated test);
verified-claim immutability (409 on re-decision); append-only licence
history (172 rows preserved); conflicting passages retained; assignment
absence does not imply verification (no assignment exists to imply it);
claim/source/medicine/publisher decisions remain independent gates;
previous/new state + actor + rationale captured in both audit logs for every
decision type. Retained observations (not code defects): rationale quality
is enforced for presence, not substance (cf. §3's passage-as-rationale);
`submitted_by` is NULL on the two second-document sources (C4).

Also fixed per owner report during this phase: admin timestamps rendered as
raw ISO-8601 (`2026-12-13T12:50:11.588218+00:00`). A shared
`formatDateTime` helper now renders locale dates/times (e.g. audit history,
reviewed/verified/effective dates, artefact and user timestamps) in all
admin views; date-only values render without a time.

## 7. Test results

- Backend regression (non-gated): **496 passed, 133 skipped**.
- Gated disposable-PostgreSQL suite (fresh local PG16 container, migrations
  applied by fixture, container stopped after): Phase 4.23 + 4.24 + 4.25 +
  4.26 files — **46 passed**, including updated verify-rationale behaviour
  and the new claim-self-approval test.
- Migration manifest: PASS (22; no schema change in 4.26 or 4.27).
- Frontend: `oxlint` no errors (pre-existing warnings only), production
  build (`tsc + vite`) pass, Playwright **18/18**.
- Deployment checks: `/ready` healthy; OpenAPI probe confirms 4.26 route +
  `queue` param live; Pages bundle probe confirms 4.26 UI strings live;
  anonymous clinical access 401.
- Production data was not modified by tests (disposable DB only; production
  access was read-only SELECT/GET).

## 8. Confirmation: no clinical decisions or publications by this agent

This agent verified, rejected, deferred, and corrected **none** of the six
claims; verified no source; called no `publish_medicine`; published no
medicine or claim (**published medicines remain 0**); pushed and deployed
nothing; applied no production migration; sent no invitations; requested,
uploaded, reproduced, or stored no DailyMed consent material. The seven
owner-attested DailyMed licence decisions and their complete append-only
history are preserved untouched. The single in-phase decision (ASPIRIN
warning, §3) was recorded by a human hosted-dashboard session under the
disposable account and is reported here transparently; this agent neither
performed nor ratified it. The disposable account was used for **no**
decision by this agent; disposable environments used synthetic test accounts.

## 9. Exact next operational action

1. Owner dispositions C2/C3: establish the qualified-reviewer record and
   decide how the disposable-account verification of ASPIRIN warning is
   treated for reliance purposes.
2. Owner authorizes (or not) push/deploy of the local Phase 4.27 commit;
   if authorized, deploy backend-then-frontend and re-probe (§2 C1).
3. Qualified reviewer(s) begin adjudication of the remaining five pending
   candidates under the §4 workflow; Data Reviewer independently assesses
   the two second-document sources when publication is pursued.
4. Publication remains a separate, later, explicitly authorized phase
   requiring every independent gate.

## Verdicts

- **Engineering readiness: PASS.** 4.26 is live, compatible, migration-free,
  and green across unit/gated/frontend suites; 4.27 fixes are tested and
  awaiting deploy authorization.
- **Clinical-review operational readiness: NOT READY.** The workflow,
  queue, and evidence packages are ready, but no qualified-reviewer
  identity/qualification record or assignment discipline is established,
  one candidate was decided under a disposable account, and five candidates
  await genuine qualified review. Automated tests passing does not make
  the system clinically validated.
- **Deployment readiness: GO WITH CONDITIONS.** `00f1663` is already
  deployed and verified compatible (rollback available); conditions C1–C5
  above must be resolved — chiefly deploy authorization for the 4.27 fixes
  and the reviewer-qualification record — before the workflow is relied on
  for real clinical decisions.
