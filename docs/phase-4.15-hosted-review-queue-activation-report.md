# Phase 4.15 — Hosted Review Queue Activation Report

**Date:** 2026-12-13
**Verdict:** **PASS** — the historical Phase 4.6 queue (596 items) is now live
in the hosted admin dashboard with full provenance, exact-count integrity,
and zero human decisions invented. Identity staging and publication remain
blocked by design (see Blockers); nothing was ingested or published.

## 1. Problem

Production `admin_review_items` was empty (0 items, 0 decisions) because the
Phase 4.6 queue file `backend/var/review/review_items.json` is gitignored
(`.gitignore:35:backend/var/`) and therefore absent from the Render deploy
checkout; the Phase 4.12 sync correctly reported `file_available: false`
and wrote nothing.

## 2. Transfer method (implemented)

A tracked, validated, versioned transfer package now carries the queue:

- **Generator:** `scripts/package_review_queue_transfer.py` — reads the
  legacy file, verifies unique IDs and that `summary.total_items` /
  `summary.by_type` match the items, and refuses to overwrite a differing
  destination without `--force`. It never touches a database.
- **Package:** `backend/data/review_queue_transfer_v1.json`
  (420,823 bytes, SHA-256
  `e80ff39c55ebc1b652f70bcf2b1bc755a8cfaf6cae2b93f341582d4695203438`):
  `schema="medimind.review_queue_transfer"`, `schema_version=1`,
  `generated_from`, `source_sha256`
  (`bc40cfaf1e0bdca965c6fe846d1b8be6ddfb650ca8dbd4e304a4ed487d368b2a` of the
  original file), `expected_counts={total:596, by_item_type:{...}}`, and
  the original `summary` + `items` **unchanged** (deep-equal verified).
  The original gitignored file was not modified.
- **Loader:** `ReviewService` (`backend/app/admin/review_service.py`)
  resolves the sync file as `MEDIMIND_REVIEW_ITEMS_PATH` → tracked transfer
  package → legacy var path. When a wrapper declares `schema_version`, the
  loader requires the exact schema/version; when `expected_counts.total`
  is declared it must equal the items length. Both fail closed with zero
  writes. Legacy unwrapped files remain accepted for local development.
- **Sync path (unchanged):** only the existing explicit endpoint
  `POST /api/admin/review/sync` (Super Admin `review.queue.sync` + CSRF +
  Origin), insert-if-missing in one transaction, divergent payloads and
  count mismatches refuse with zero writes, decisions never overwritten.
  No public upload endpoint and no credentials were exposed.

## 3. Counts: original vs synchronized

| Category | Expected | Synced |
|---|---:|---:|
| conflict | 536 | 536 |
| proposal | 32 | 32 |
| duplicate_group | 11 | 11 |
| non_medicine | 10 | 10 |
| unresolved_group | 7 | 7 |
| **Total** | **596** | **596** |

Conflict tiers preserved: `strength_mismatch` 210,
`partial_combination_overlap` 324, `form_mismatch` 2. Unresolved groups
cover 1,143 underlying entries. Original item IDs, proposal/conflict
details, source references, evidence locators/SHA-256s, jurisdictions,
duplicate-group and unresolved-group relationships are preserved verbatim
in each item payload. All 596 items arrived with **no decision** (the
historical file records none); automated QA remains labelled automated —
it is not human approval and none was recorded.

## 4. Local verification (before any production write)

- Transfer integrity: `items` and `summary` deep-equal to source; counts
  and `source_sha256` exact; generator idempotent on re-run.
- Disposable PostgreSQL (`medimind-admin-test`, migrations applied fresh):
  `test_admin_review_sync.py` **8 passed** — including new Phase 4.15 tests:
  schema/version and count tampering rejected fail-closed; default-path
  resolution (env > transfer > legacy); real 596-item preview
  (`file_total=596, new_items=596, conflicts=[]`), sync `inserted=596` with
  `expected_count=596`, per-category summary exact, one human decision
  inserted then re-sync `inserted=0` with the decision preserved and
  `by_type_decisions={proposal:{approve:1}}`.
- Existing suites unaffected: `test_admin_review_api.py` **19 passed**
  (review workflow, RBAC, optimistic concurrency, idempotency);
  full backend without DB env **396 passed, 118 skipped**.
- Frontend: lint exit 0 (pre-existing warnings only), production build PASS,
  Playwright **18/18 passed**. Disposable container stopped afterwards.

## 5. Production sequence (gated)

Authorization: operator selected "Deploy + gated sync" at the production
gate after reviewing the local evidence above.

1. Read-only baseline (`2026-12-13T08:46:01Z`): frontend asset
   `assets/index-qA2eDbTK.js` without the new marker; backend `/health`
   200; DB `admin_review_items=0`, `admin_review_decisions=0`; users:
   1 active Super Admin, 1 active Data Reviewer.
2. Commit `3ac9611` ("feat: track Phase 4.15 review queue transfer package
   for hosted sync", exactly 6 files) pushed to `main` → Render + Cloudflare
   auto-deploy.
3. Deploy poll (`08:49:31Z`, first attempt): new frontend asset
   `assets/index-Bq-75MCv.js` containing `by_type_decisions`; authenticated
   summary showed the new backend field and the **exact preview**
   `{file_available:true, file_total:596, db_total:0, new_items:596,
   existing_unchanged:0, conflicts:[]}` with `total_items:0`.
   (Render deploy ID/timestamp is not directly observable — no Render API
   access; deployment is triangulated by the pushed commit, the frontend
   marker, the new summary field, and the preview counts.)
4. Immediate pre-sync re-check: DB still 0 items / 0 decisions.
5. **Single sync attempt** (`08:52:00Z`–`08:52:51Z`): login verified
   Super Admin + `review.queue.sync`; one
   `POST /api/admin/review/sync {dry_run:false, expected_count:596}` →
   `200 {inserted:596, file_total:596, db_total:596, existing_unchanged:0}`;
   clean logout. No retries were needed or performed.
6. Post-sync read-only verification (direct DB + API):
   - `review_items=596` with the exact by-type and tier counts above;
     `review_decisions=0`; `unresolved_entry_count=1143`.
   - Summary API: `total_items=596`, `pending_total=596`, per-type
     pending/decided exact, `by_type_decisions={}` (no decisions yet),
     `queue_sync={file_total:596, db_total:596, new_items:0,
     existing_unchanged:596, conflicts:[]}` — a repeat sync would insert 0.
   - Proposal list (pending): total 32, first item `PROP-001`.
   - Untouched: `medicines=0`, `medicine_claims=0`, `medicine_sources=0`,
     `source_licence_decisions=0`.

Three ordinary login/logout cycles were used for poll-preview, sync, and
post-summary checks (normal session/audit rows; no credential values were
printed or stored in this report).

## 6. Dashboard readiness (per-category)

The summary API now also returns `by_type_decisions` (latest-decision
counts per item type) and the Overview shows, **for every category** —
identity proposals, conflicts (plus tiers), duplicate groups,
non-medicine candidates, unresolved records (plus underlying entries) —
total, pending, decided, and the approve/reject/defer (or type-specific)
breakdown. Staging-eligibility checks were not weakened: queue visibility
does not make any item eligible for identity staging.

Note: the long-standing "Approved/Rejected/Deferred proposals" cards show
global latest-decision counts across all item types; the new per-category
detail lines are the precise per-queue figures.

## 7. Reviewer permissions and workflow preserved

- Decision recording is unchanged: session-derived reviewer identity
  (never request bodies), mandatory reason, allowed-decision vocabulary
  per item type, optimistic concurrency (`expected_version`), idempotency
  keys, append-only history with reviewer + timestamp, self-approval
  restrictions in the licence workflow. Reject/defer decisions are
  preserved as first-class outcomes; conflicts remain visible and are
  never auto-resolved.
- Today production has one active Super Admin (only holder of
  `review.queue.sync`, `artifacts.replace`, `artifacts.lifecycle.remove`,
  `sources.manage`) and one active Data Reviewer
  (`records.view`, `evidence.view`, `review.identity.decide`).

## 8. Onboarding and licensing workflow (documented, not executed)

**Second-admin onboarding** (existing flow; no user was created in this
phase): the Super Admin opens **Users & Admins**, creates an invitation
for the person's email with the appropriate role — recommended separate
accounts per person, e.g. a dedicated **Data Reviewer** for identity
decisions (one already exists), **Clinical Reviewer** for claims,
**Publisher** for publication, **Auditor** for read-only audit — shares
the one-time token manually (shown once; no email is sent), and the
invitee accepts at `/admin/accept-invitation` using the invitation email
and token, sets a ≥12-character password, then signs in at `/admin`.
Tokens are stored only as hashes and are never disclosed by this report.

**Licences:** 22 sources are registered; **0 licence decisions** have been
recorded, so every source licence remains pending until a reviewer
inspects, per source: confirmed identity, official URL, associated
artifact, jurisdiction, licence/reproduction evidence, proposed usage
( store / extract / reproduce / display / publish / identity-only /
clinical-claims), and restrictions — recording evidence and a reason.
Self-approval is blocked server-side (registrar and uploader cannot
approve their own source), so licence recording for the current corpus
needs a second `sources.manage` holder distinct from the
registrar/uploader. Government publication alone was **not** treated as
permission; PIB/NPPA remain identity-only pilot posture pending those
human decisions (Phase 4.11), and NLEM/Gujarat/Delhi/NHSRC/WHO/EMA
licences remain unresolved.

## 9. Blockers to medicine identity staging

1. All 596 items are pending human decisions (target first: 32 proposals,
   then 11 duplicate groups, 10 non-medicines, 536 conflicts, 7 unresolved
   groups).
2. Licence decisions: 0 recorded — identity-use permission is unresolved
   for most corpus sources (notably Gujarat 26/32 proposals, NLEM 6/32).
3. No staging/ingestion run has been performed (`medicine_sources=0`,
   artifact links 0); the Phase 4.12 staging gate still fails closed.
4. QA/apply-preview need preserved local documents on the server (e.g. PIB
   PDF), which Render does not have — those endpoints honestly report
   unavailable there; they are read-only regardless.
5. There is still no identity-field correction-application service;
   applying approved proposals to medicine rows needs a separate approved
   design. Clinical-claim readiness remains blocked pending a separately
   licensed regulatory-information source — unchanged by this phase.

## 10. Explicit non-actions and limitations

- No licence decisions recorded; nothing auto-approved; no medicines
  ingested or published; no production users created or roles changed; no
  artifacts deleted or replaced; no clinical claims touched; no JWT /
  Supabase Auth introduced; no unrelated deploys (one commit, six files,
  plus this report).
- Sync is insert-if-missing into review tables only. Rolling back the code
  (revert of `3ac9611`) would leave the synced rows inert
  (`file_available:false` again); deleting the rows would be a separate
  approved DB operation and was not performed.
- The previously noted combined disposable-suite anomaly (sources count
  under cross-file truncation) was not reproduced in this phase's runs.

**Next step for reviewers:** sign in at `/admin` as Data Reviewer and
begin with Identity proposals; record a decision + reason per item.
Licence decisions should proceed in parallel under §8 so staging can be
re-evaluated once both gates clear.
