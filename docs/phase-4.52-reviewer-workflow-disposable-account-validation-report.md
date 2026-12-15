# Phase 4.52 — End-to-end reviewer workflow, disposable staging validation & production review readiness

**Verdict: PASS WITH LIMITATIONS**

Phase 4.52 rehearsed the complete review-to-publication lifecycle in
genuinely isolated staging (disposable PostgreSQL, synthetic fixtures,
synthetic administrator accounts created through the existing
bootstrap/invitation flows) and produced a read-only production
readiness assessment. The full lifecycle — denied wrong-role attempts →
Data Reviewer identity and source verification → Clinical Reviewer claim
verification → Data Reviewer regulatory approval recording → Publisher
publication → Super Admin audited unpublication — passes end to end with
truthful per-step actor attribution in both audit trails, and every
negative path (incomplete identity, restricted/incomplete sources,
insufficient regulatory evidence, withdrawal, incomplete clinical
provenance, blocked publication, mixed bulk publication) fails closed
with the correct reason. Production was not written to: zero production
records changed, zero production decisions recorded, zero assignments
made. Phase 4.51 (and the subsequent role-dropdown commit) were found
already deployed through the existing push-to-deploy pipeline; no
deployment action was taken or needed.

## 1. Executive summary

- **Staging lifecycle: PASS.** Five new gated tests
  (`backend/tests/test_phase452_lifecycle.py`) exercise all fourteen
  required fixture archetypes through the real HTTP API with distinct
  least-privilege staging accounts. Server-side gates, separation of
  duties, session-derived attribution, forged-field rejection and the
  permission denial matrix all behaved as designed; three genuine
  fixture bugs found during development (licence-decision conflict
  target, duplicate-candidate identity tuple, an accidentally complete
  "incomplete" claim) were test-side only — no product defect was found.
- **Production readiness: measured, unchanged.** Live totals reconcile
  exactly with Phase 4.50/4.51: 15,290 identities (IN 5,601 / US 8,726 /
  GLOBAL 963), 1,274 published identity-only, 14,016 pending, 36,435
  source observations, 596 review-work items preserved, **0 recorded
  regulatory decisions**, 0 review-state assignments, 0 gate-eligible
  publication candidates. US evidence classification: 1,161
  official-approval-evidence, 1,938 conflicting, 1,034 incomplete, 4,593
  without authoritative evidence — classification only, never a decision.
- **Assignment plan prepared, not activated** (§16). No production work
  was assigned to disposable accounts, and `medicine_review_state`
  remains empty.

## 2. Starting Git and deployment state

- Branch `main`, clean tree at preflight; HEAD `eabeb1d` (role-dropdown
  commit) identical to `origin/main`; Phase 4.51 at `bf2d5e0` + report
  `c9b1ae7`.
- Deployment probes against production: `GET /api/admin/sources/observations`
  without a session returns **401** (route exists ⇒ Phase 4.51 backend
  deployed); backend `/health` reports `status: ok`, database ok,
  auth configured; the production frontend bundle contains
  `Medicine Inventory`, `Source Data Explorer` and the role-dropdown
  strings (`Invite role`, `Select a role`) ⇒ both the Phase 4.51 commit
  and `eabeb1d` are live. Conclusion: the existing pipeline deploys on
  push; Phase 4.51 did not need a manual deployment in this phase (§17).

## 3. Account setup and assigned staging roles

Staging accounts were created inside the disposable database through the
existing secure flows (first-super-admin bootstrap, then invitation
acceptance), mirroring production account management exactly. No
credential file was opened, printed or copied (standing security
invariant), no password appears in this report, tests or logs beyond the
fixtures' own synthetic test passwords already used since Phase 4.23,
and no staging identity impersonates a real human reviewer — every
synthetic decision is attributable to its synthetic staging account.

| Staging account (disposable DB only) | Role | Relevant permissions (existing matrix) |
| --- | --- | --- |
| root bootstrap user | Super Admin | all, incl. `review.publish`, unpublish |
| data reviewer invitee | Data Reviewer | identity/source decisions, `review.regulatory.verify` |
| clinical reviewer invitee | Clinical Reviewer | `review.claims.verify` |
| publisher invitee | Publisher | `review.publish` only |
| auditor invitee | Auditor | read/audit only |

**Limitation (documented, not worked around):** the role model has no
dedicated *Regulatory Reviewer* role. `review.regulatory.verify` is
granted only to Super Admin and Data Reviewer (Phase 4.49 migration), so
regulatory recording in staging was performed by the Data Reviewer
account — the narrowest existing permission holder. No permission was
invented and no role check was bypassed. Creating a dedicated regulatory
role is recommended as a future owner-approved phase (§20).
Automation worker roles received no staging accounts and no decisions.

## 4. Staging environment isolation evidence

- All staging writes targeted a disposable PostgreSQL 16 container
  (`gate452-pg`, localhost-only port mapping) selected by
  `MEDIMIND_ADMIN_TEST_DATABASE_URL`; the fixture harness resets that
  schema per test. The container was destroyed after the runs
  (`docker rm -f gate452-pg`); synthetic records existed only inside it.
- Production was touched only through the service layer on a
  read-only connection plus plain SELECTs (readiness script), and GET
  read paths are proven audit-write-free since Phase 4.51. Production
  counts before/after are identical (§14).
- The public-directory dependency was overridden to the disposable DSN
  inside the lifecycle tests, so no public-API test read production.

## 5. Synthetic fixtures created

Fourteen synthetic medicine fixtures (all `Synthetic452*`, example.invalid
provenance, created and destroyed inside the disposable database):
complete lifecycle medicine (US, registered DailyMed-shaped source with
full version metadata, complete-provenance pending claim); incomplete
identity (no strength/form/manufacturer); conflicting duplicate pair
(same normalized name, different normalized strength); missing-provenance
registered source; restricted-licence source; evidence-request source;
incomplete-provenance claim; insufficient-evidence regulatory medicine;
withdrawn regulatory medicine; US OpenFDA conflict fixture
(Prescription + Discontinued application signals); identity-only bypass
medicine (IN, verified identity, pending claim, unverified source);
fully-eligible GB medicine and blocked medicine for mixed bulk
publication. Roughly 17 source observations and 6 claims accompany them.

## 6. Identity review test outcomes

- Clinical Reviewer and Publisher attempts to verify identity: **403**.
- Data Reviewer verification with rationale + evidence reference: 200;
  `verified_by` is the Data Reviewer staging email even when the payload
  forges `reviewer`/`actor` as the Super Admin (session wins).
- Incomplete fixture: review-state `needs_evidence` recorded, then
  identity rejection recorded; verdict stays `rejected`, unpublished.
- Duplicate-candidate fixture: review detail exposes the conflicting
  same-normalized-name candidate; nothing is auto-merged.
- Audit: `verified` action attributed to the Data Reviewer in
  `medicine_audit_log`; identity verification alone changed neither
  publication nor regulatory state.

## 7. Source review test outcomes

- Complete permitted source verified by Data Reviewer (reviewer recorded
  on the row, `source_verified` audit attributed to that account).
- Missing-provenance registered source: verify **422** ("incomplete
  document version metadata").
- Restricted source: verify **422** ("licence is restricted") — restricted
  sources fail closed outside their permissions.
- `request_evidence`: row stays `pending_review`, review notes record the
  request; rejected rows are terminal (re-verify conflicts).
- Provenance remained readable through the Source Data Explorer surfaces
  (§4.51 tests still pass alongside).

## 8. Regulatory review test outcomes

- Approval without authority/reference/evidence: **422**; with all three:
  200, append-only history row stores jurisdiction derived from the
  medicine (US), previous/new status, rationale, authority, reference and
  reviewer email. Published-medicine downgrade protection and
  evidence-required decisions (`approved`/`not_approved`/`withdrawn`/
  `suspended`) verified in service behaviour.
- `needs_review` (insufficient evidence): recorded, maps honestly to
  `unknown`; no approval inferred.
- `withdrawn` with evidence: status `withdrawn`; Publisher publication
  then blocked (422).
- Conflict fixture: classifier reports `conflicting_evidence` from
  Prescription + Discontinued OpenFDA signals while
  `medicine_regulatory_verifications` stays at zero rows and
  `regulatory_status` stays `unknown` — classification never becomes a
  decision.
- Publisher and Clinical Reviewer regulatory attempts: **403**.

## 9. Clinical review test outcomes

- Complete-provenance claim verified by Clinical Reviewer; reviewer is
  the session account despite a forged `reviewer` payload field.
- Incomplete-provenance claim (no locator/hash/parser): verify **422**
  ("lacks persistent evidence traceability"); `request_correction`
  records `needs_correction` without verifying anything.
- Data Reviewer claim decision: **403**; identity verification on the
  same medicine does not verify its claim (states remain distinct);
  verified claims are immutable to re-decision (409 paths unchanged).

## 10. Publication and unpublication test outcomes

- Eligibility endpoint for the fully-decided lifecycle medicine:
  `eligible: true`, no bypass flag. Publisher publishes normally
  (no Super Admin bypass), duplicate publish conflicts (409).
- Blocked records (rejected identity, withdrawn regulatory, pending
  synthetic): Publisher publish **422**, `is_published` untouched, no
  publication audit rows.
- Unpublish by Publisher: **422** (Super Admin only in service);
  unpublish by Super Admin with rationale: 200, audited; second
  unpublish conflicts (409). History is append-only; re-publication
  remains attributable.
- Identity-only exception exercised only through the existing audited
  Super Admin bypass: response flags `super_admin_bypass` and every
  bypassed gate id; both audit trails record them; the pending claim
  stayed `pending_review`/`is_verified=false` — identity-only
  publication implies no clinical verification.

## 11. Bulk publication outcomes

Mixed batch by Publisher (eligible GB + blocked pending + unknown UUID):
`published_count=1`, `skipped_count=2`; the eligible record published
without bypass, the blocked record stayed unpublished with a per-record
skip reason, the unknown id skipped as not found. Batch failure never
aborts partially valid work, and each record keeps its own audit trail.

## 12. Audit attribution results

Lifecycle audit trail (`medicine_audit_log` for the lifecycle medicine):
`verified` → Data Reviewer; `source_verified` → Data Reviewer;
`claim_verified` → Clinical Reviewer; regulatory verification row →
Data Reviewer email; `published` → Publisher;
`unpublished` → Super Admin. All timestamps non-null; rationales stored
on rows/notes; regulatory history stores previous and recorded status.
Denial-matrix attempts produced no state changes and no publication
audit rows. Phase 4.51's no-write-on-read audit test still passes.

## 13. Permission enforcement results

403 verified for: Clinical Reviewer → identity verify, source decision,
regulatory recording; Publisher → identity verify, source decision,
regulatory recording, claim decision, unpublish (422 service-level);
Data Reviewer → claim decision, publish; Auditor → identity, source,
regulatory, claim, publish. Unauthenticated observation reads refuse
(401, Phase 4.51 tests). Public directory: pending synthetic identity
absent from search and 404 on direct detail; unverified claims are never
served (existing router rule, re-verified with the disposable DSN).
Forged actor/reviewer fields in identity and claim payloads are ignored;
session identity always wins. All unauthorized operations fail closed;
no new authentication mechanism was introduced (no JWT/Supabase Auth).

## 14. Production read-only inventory counts

Measured live in this phase (read-only; identical to Phase 4.51):

| Measure | Count |
| --- | --- |
| Medicine identities | 15,290 (IN 5,601 / US 8,726 / GLOBAL 963) |
| Published identities (identity-only) | 1,274 |
| Pending identities | 14,016 (IN 4,327 / US 8,726 / GLOBAL 963) |
| Source observations | 36,435 (OpenFDA 29,511; PIB/PMBJP 2,030; NPPA 1,277; Sun 1,071; WHO 963; Alkem 610; Abbott 539; Mankind 348; remainder across 10 further manufacturer sources) |
| Observations licence-stamped `permitted` | 36,435 |
| Observations with artifact / artifacts | 2,034 / 26 |
| Brand rows / medicines with brands | 9,038 / 6,350 |
| Registered sources | 33 (supported 3, manual_only 1, permission_required 27, excluded 2) |
| Clinical claims | pending_review 35, verified 7, superseded 1 |
| Recorded regulatory decisions | **0** |
| Review-state assignments | **0 rows** (14,016 implicitly unassigned) |
| Gate-prefilter publication candidates | 0 |

Excluded sources `cdsco_sugam_web` and `mohfw_stg` remain excluded;
`cdsco_manual` (manual_only) has no production rows — Indian regulatory
recording awaits genuine operator-entered evidence, none fabricated.

## 15. Production review-readiness findings

US regulatory-evidence classification (Phase 4.50 classifier; evidence
only, not decisions): official approval evidence **1,161**; conflicting
evidence **1,938**; incomplete **1,034** (incl. DailyMed-only label
presence); no authoritative evidence **4,593**. Sample conflicting
records show the expected shape — e.g. ABACAVIR SULFATE (CIPLA) with
Prescription-status NDA/ANDA applications alongside discontinued ones;
identity `pending_review`, regulatory `unknown`, 6 source observations —
requiring human adjudication of which application evidence governs,
never auto-resolution. IN identities carry no authoritative regulatory
evidence signal (5601 `no_authoritative_evidence`): manufacturer/PIB/NPPA
rows support identity/source review only. GLOBAL identities are WHO EML
listings only — explicitly not national marketing authorization.
Gate-eligible candidates are currently zero because identity, source,
regulatory-recording and (for normal publication) verified-claim gates
have no genuine human decisions yet; most pending identities have no
claims at all (only 43 claims exist dataset-wide), so the normal
Publisher path is presently reachable only where claim ingestion and
Clinical Reviewer verification also happen.

## 16. Proposed human reviewer assignment plan

No assignments were written. Owner-ready plan, in priority order:

1. **US conflicting evidence (1,938)** — adjudication queue. Step 1 Data
   Reviewer: identity + source verification. Step 2 regulatory recording
   (Data Reviewer holding `review.regulatory.verify`, or a future
   dedicated Regulatory Reviewer role if created) per application-level
   evidence. Highest value, per-record conflicts preserved.
2. **US approval evidence (1,161)** — fastest legitimate wins: identity +
   source verification, then regulatory recording with exact FDA
   application references.
3. **Clinical claims (35 pending)** — Clinical Reviewer queue,
   independent of the above; needed before any normal (non-bypass)
   publication.
4. **IN pending (4,327)** — grouped by source system (PIB/PMBJP,
   NPPA, Sun, Alkem, Abbott, Mankind…) for identity/source review;
   regulatory step stays `unknown` until genuine `cdsco_manual` evidence
   is operator-entered. Excluded sources remain excluded.
5. **GLOBAL (963)** — identity review only; any publication only via the
   existing Super Admin identity-only audited bypass with rationale,
   never represented as marketing authorization.
6. **US incomplete (1,034) / no-evidence (4,593)** — evidence acquisition
   and identity review backlog, lowest priority.

Activation for the owner: confirm the one assigned user per human role
seen in production role counts are genuine people (no emails were
inspected here); have each reviewer sign in with their own account; use
Medicine Review bulk assignment (rationale required, audited) or
per-record assignment; keep identity/source, regulatory, clinical and
publication steps with their separate roles. Disposable/staging accounts
must never take production assignments.

## 17. Deployment status

Phase 4.51 **was already deployed** before this phase began (§2 probes:
backend observations route live, frontend bundle contains Phase 4.51 and
role-dropdown markers, `/health` OK). The hosted pipeline evidently
deploys on push, so the Phase 4.51 migration (already applied earlier)
and code needed no action. No deployment was performed in Phase 4.52,
no migration was re-run, and no staging configuration was deployed.
Rollback for the deployed 4.51 surface remains: revert `bf2d5e0`/
`eabeb1d` and optionally drop `medicine_sources_created_idx`.

## 18. Backend/frontend/Playwright results

- New Phase 4.52 gated tests: **5 passed** on disposable PostgreSQL.
- Full backend suite (same disposable database): **810 passed,
  15 skipped** (805 prior + 5 new). Skips are pre-existing
  environment-gated tests; none is reported as passing.
- Frontend: lint clean apart from pre-existing
  `set-state-in-effect` warnings; production build succeeds.
- Playwright: **29 passed** hermetically (unchanged suite; includes
  Phase 4.51 visibility/responsive coverage).

## 19. Security and secrets scan

- Secrets-pattern scan over all changed/new files: **0 hits**; no
  credentials, tokens or private artifacts in Git; credential files were
  not opened. `git diff --check` clean.
- Staging container and all synthetic records destroyed with the
  disposable database; production writes: **zero**.
- Permission denials, forged-actor rejection, public isolation and
  audit-attribution results are in §12–§13.

## 20. Remaining owner actions

1. Confirm genuine human holders for the production Data Reviewer,
   Clinical Reviewer, Publisher and Super Admin accounts (one assigned
   user per role was counted; identities not inspected in this phase).
2. Decide whether to create a dedicated Regulatory Reviewer role
   (new permission grant) or keep regulatory recording with Data
   Reviewers — staging used the latter because it is the narrowest
   existing grant.
3. Activate the §16 assignment plan with real reviewer sessions,
   starting with US approval-evidence (1,161) and conflicting (1,938)
   queues; record decisions only from stored evidence references.
4. Arrange claim ingestion/verification coverage if normal
   (non-bypass) publication is desired at scale — only 43 claims exist.
5. Prepare genuine `cdsco_manual` operator evidence for IN regulatory
   recording; keep `cdsco_sugam_web`/`mohfw_stg` excluded.
6. Rotate/dispose of any previously supplied disposable production
   credentials through the owner's own process when convenient (not
   done here, per instructions not to initiate rotation).
