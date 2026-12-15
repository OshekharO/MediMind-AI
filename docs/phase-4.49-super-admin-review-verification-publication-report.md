# Phase 4.49 — Super Admin review operations, bulk identity verification & audited publication

**Verdict: PASS WITH LIMITATIONS**

Phase 4.49 delivers the medicine-centric Super Admin review workspace on
top of the existing Phase 4.7–4.48 admin systems (no parallel auth,
verification, publication or evidence systems were created): a paginated,
filterable review queue over all 15,290 medicine identities with a
comprehensive evidence detail (identity, brands/ingredients, full source
provenance, claims summary, regulatory history, eligibility gates, audit),
independent identity/source/regulatory/clinical decision areas with
session-derived attribution and dual audit logging, safe bulk operations
(assignment and publication) with per-record results, a new append-only
regulatory-verification record, review assignment/progress state with a
transparent priority score, and a live-count dashboard overview. No
publication gate was weakened, no review decision was fabricated, and
nothing was published in this phase; publishing remains the owner's
session-gated, audited action.

## 1. Executive summary

- New workspace API (`/api/admin/review/*` additions): overview aggregates,
  paginated medicine queue with 12 server-side filters, full medicine
  review detail composing the authoritative `evaluate_eligibility` gates.
- New decision paths, each permission-gated and CSRF-protected, actor
  always session-derived: identity rejection (`pending_review -> rejected`,
  dual audit), per-source-row decisions (verify/reject/request-evidence,
  terminal states), regulatory verification (append-only history +
  gate-vocabulary mapping, published-record downgrade guard), review
  state/assignment (per-record audits), bulk publication (per-record gate
  re-derivation with partial success).
- One additive migration (`20261212370000_phase449_review_workspace.sql`),
  applied to the hosted database and verified: two tables
  (`medicine_review_state`, `medicine_regulatory_verifications`), two
  queue-supporting indexes, one permission (`review.regulatory.verify`,
  granted only to Super Admin and Data Reviewer).
- Responsive frontend workspace (`MedicineReviewView`, nav "Medicine
  Review", deep route `/admin/review`): desktop table + mobile cards,
  44px targets, accessible confirmation dialogs (focus to Cancel, Escape
  closes), loading/empty/error states, separate decision panels.
- Tests: backend 600 passed / 206 skipped / 0 failed (Phase 4.48 baseline
  595/198; +5 new pure tests passed, +8 new DB-gated tests skipped locally
  for lack of disposable PostgreSQL — same environmental skip class as
  existing gated suites); frontend lint/build pass; Playwright 22 passed
  (18 baseline + 4 new workspace specs).
- Live verification against the hosted database: overview counts reconcile
  (15,290 identities = 963 GLOBAL + 5,601 IN + 8,726 US; 1,274 published;
  0 gate-eligible; 36,435 source rows), queue and detail return real
  evidence with correct blocking gates.

## 2. Architecture inspected

Existing systems reused without replacement: session auth + RBAC
(`admin/service.py`, `router.py`: 10 roles, 14 permissions + CSRF/Origin),
review-items queue and decisions (`review_service.py`), identity
verification single/batch + deterministic candidates
(`identity_matching.py`, Phase 4.30/4.32), clinical claim review and
source-row verification (`clinical_service.py`, Phase 4.23/4.26), licence
decisions (`source_service.py`), publication governance
(`publication_service.py`: 10-gate `evaluate_eligibility`, Publisher flow,
audited Super Admin identity-only bypass, Phase 4.37 unpublish), evidence
artifacts with versioning/removal lifecycle (`artifact_router.py`,
Phase 4.9–4.13), admin users/invitations/roles, dual audit tables
(`admin_audit_logs`, `medicine_audit_log`), and the frontend admin shell
(Dashboard + 8 views). Live schema constraints were checked before design:
`medicines.verification_status ∈ {pending_review, verified, rejected}`,
`regulatory_status ∈ {approved, unknown, withdrawn, restricted}`,
`medicine_sources.verification_status` same three values with
`verified ⇔ is_verified` coupling.

## 3. Existing capabilities reused

Everything in §2, plus: `_publication.get_eligibility` is composed into
the workspace detail (single authoritative evaluator); `verify_source`
remains the verify path behind the new source-decision endpoint;
`publish()` is the only publication path behind bulk publish; existing
audit insert patterns (admin + medicine logs, correlation ids) are
mirrored exactly. No JWT or Supabase Auth was introduced; no frontend-only
authorization exists (hiding controls is display-only, every endpoint
re-checks permissions server-side).

## 4. New backend services

- `backend/app/admin/review_workspace_service.py` (`MedicineReviewService`):
  overview aggregates, review queue (SQL aggregates + transparent priority
  score mirrored in SQL and Python), full detail composition, identity
  rejection, review-state upsert + bulk assignment, regulatory
  verification recording. Pure helpers `regulatory_column_status` and
  `priority_components` are unit-tested.
- Extensions: `ClinicalReviewService.decide_source` (reject /
  request-evidence; verify delegates to the Phase 4.26 path),
  `PublicationService.publish_batch` (per-record `publish()` calls).

## 5. New API endpoints

| Endpoint | Permission | Purpose |
|---|---|---|
| `GET /api/admin/review/overview` | `records.view` | Live totals by jurisdiction/source/status, workload, recent activity, gate-eligible count (evaluator over prefilter, capped at 500) |
| `GET /api/admin/review/medicines` | `records.view` | Paginated queue; filters: jurisdiction, source, manufacturer, search (generic/brand/ingredient/manufacturer), dosage form, identity/regulatory status, published, review state, assignee (`me`), missing-evidence class, clinical state, verified-source flag; sorts: priority/updated/generic/created |
| `GET /api/admin/review/medicines/{id}` | `records.view` | Full detail (identity original+normalized, brands, ingredients, sources with provenance/`extraction_meta`, claims, regulatory history, review state, eligibility gates, both audit logs, same-name candidates) |
| `POST /api/admin/review/medicines/{id}/identity-rejection` | `review.identity.decide` | pending_review → rejected, dual audit |
| `POST /api/admin/review/medicines/{id}/review-state` | `review.identity.decide` | assignment/progress state upsert |
| `POST /api/admin/review/review-assignments/bulk` | `review.identity.decide` | ≤100 records, per-record transactions + audits, partial success |
| `POST /api/admin/review/medicines/{id}/regulatory-verification` | `review.regulatory.verify` | Append-only jurisdiction decision (jurisdiction derived from the record) |
| `POST /api/admin/clinical/sources/{id}/decision` | `sources.licence.review` | verify / reject / request_evidence per source row |
| `POST /api/admin/publication/publish/batch` | `review.publish` | ≤100 records through `publish()`, per-record results |

All write schemas physically carry no actor/reviewer fields (forged-field
rejection is structural, as in prior phases).

## 6. Database changes and migrations

Migration `20261212370000_phase449_review_workspace.sql` (additive,
idempotent `if not exists`/`on conflict do nothing`), applied to the hosted
database during this phase and re-applied by the disposable-DB test
fixtures through the standard full-chain glob:

- `medicine_review_state` (medicine PK/FK, assignee FK, state ∈
  {unassigned, assigned, in_review, needs_evidence, blocked}, notes,
  updated-by, timestamps) + assignee/state indexes. Rows are created
  lazily by explicit reviewer actions only; absence = unassigned.
- `medicine_regulatory_verifications` (append-only: decision ∈
  {approved, not_approved, withdrawn, suspended, unknown, needs_review},
  jurisdiction, authority, reference, effective/expires dates with range
  check, evidence reference, rationale, previous/recorded gate status,
  reviewer FK + email) + (medicine, created) index.
- Indexes `medicines_review_updated_idx`, `medicine_sources_review_idx`.
- Permission `review.regulatory.verify` granted to Super Admin and Data
  Reviewer only (never automation workers, Auditor, Clinical Reviewer or
  Publisher).

Rollback: drop the two tables, the two indexes and the permission/grant
rows; no existing column or constraint is altered, so rollback cannot
affect prior data or APIs. **No existing vocabulary was widened** —
regulatory decisions are stored verbatim in the new table and mapped onto
the existing `medicines.regulatory_status` gate values by the service
(approved→approved, withdrawn→withdrawn, not_approved/suspended→restricted,
unknown/needs_review→unknown).

## 7. Admin roles and permissions

Unchanged except the one additive permission above. Highlights: identity
decisions `review.identity.decide` (Super Admin, Data Reviewer, Automation
Matching); source decisions `sources.licence.review` (Super Admin, Data
Reviewer); clinical claims `review.claims.verify`; publication
`review.publish` (Super Admin, Publisher); reads `records.view`. The
Super Admin bypass remains session-derived and audited per record inside
`publish()`; owner publication actions require the owner's real session —
none was impersonated or fabricated in this phase, and **zero records
were published**.

## 8. Review workflows

Queue → detail → independent decision panels. Review state
(assignment/progress) is tracked separately from verification: a record
can be assigned/in-review/needs-evidence/blocked without any verification
change, and reviewers can resume by filtering on assignee/state. The
priority score is a transparent completeness/evidence heuristic
(strength +2, form +2, manufacturer +1, brand +1, ingredients +1,
distinct source systems capped +3, verified source +2, undecided claims
−2, identity rejected −5) with per-record reason strings; copied versions
of one source share a `source_id` and count once, and the score never
implies clinical confidence or alters any state.

## 9. Bulk review behavior

Bulk assignment and bulk publication accept up to 100 records, process
each in its own transaction through the same per-record service paths
(single-record invariants hold), and return explicit per-record
updated/published + skipped-with-reason lists — the UI never claims
whole-batch success. Bulk publication re-derives every gate per record
(the Phase 4.32 batch-identity-verification pattern); records blocked by
licence, jurisdiction, conflicts or missing evidence are skipped, not
forced. Bulk regulatory recording is deliberately **not** offered:
approval evidence is record-specific and must be entered per medicine.

## 10. Identity verification

Existing single/batch verification (Phase 4.30/4.32) unchanged and surfaced
in the detail panel. Added: identity rejection for pending records
(verified records conflict — supersession stays in its own audited flows),
needs-evidence/in-review/blocked progress states, and assignment. Every
decision writes both audit logs with previous/new state, rationale,
reviewer (session email + FK id) and correlation id. Self-approval rules
from prior phases are untouched.

## 11. Source verification

New per-row decision endpoint: `verify` (Phase 4.26 semantics incl.
self-approval block and completeness blockers), `reject` (terminal;
`is_verified=false`, `verified_at` stays NULL per schema invariants),
`request_evidence` (row stays pending; request preserved in
`review_notes` + dual audit). Verified/rejected rows are terminal in this
workflow. Source decisions remain independent: verifying one source row
verifies neither the identity nor other source rows, and licence
decisions stay in the Sources area.

## 12. Regulatory verification

Recorded only from explicit reviewer input with authority + reference +
evidence reference (required for approved/not_approved/withdrawn/
suspended), jurisdiction derived from the medicine (never from the
client), optional effective/expiry dates validated against inversion.
US/IN/GLOBAL identities stay separate; WHO EML inclusion, OpenFDA/DailyMed
listings and name matches are never recorded as local approval. Publishing
medicines cannot be downgraded through this path (409 — unpublish first
through the existing audited flow). History is append-only; the gate
column update and history insert commit atomically.

## 13. Clinical review

Unchanged systems (`ClinicalClaimsView`, claim decisions with
verify/reject/defer/request-correction) remain the clinical workspace;
the medicine detail shows claim counts/previews and links conceptually to
that area. No claim was extracted, verified or published in this phase;
verified-claim count remains 7 (unpublished), published claims 0.

## 14. Publication and bypass controls

`evaluate_eligibility` remains sole authority and is now also composed
into the review detail (all ten gates with explanations/outstanding
items). Bulk publish reuses `publish()` exactly — including repository
gate assertions, mandatory rationale, CSRF/Origin, dual audit, and the
audited Super Admin bypass where policy allows (recorded per medicine,
identity-only, never overriding licence/jurisdiction/clinical/repository
gates). The UI warns Super Admins that bypass may apply and shows
per-record outcomes. Unpublication remains the existing audited endpoint.

## 15. Evidence storage management

Existing artifact system (upload with MIME sniffing + size limits + SHA-256
verification, versioned replacement preserving predecessors, source
assignment with mandatory reason, integrity-checked backend-mediated
download with access events, Super Admin removal lifecycle with
inspect/confirm) is unchanged and now reachable contextually: source rows
in the detail expose artifact linkage and provenance identifiers. No
evidence was uploaded, replaced or removed in this phase.

## 16. Admin-user management

Existing invitation/acceptance, role assignment, deactivation/reactivation,
session revocation and least-privilege/separation-of-duties guards are
unchanged; the workspace adds no new user-management surface. Assignees
must be active admin users (validated server-side); deactivated users are
rejected as assignees.

## 17. Audit log

Every new write emits `admin_audit_logs` (actor FK, event, outcome, target,
reason with previous/new state, correlation id) plus a `medicine_audit_log`
row with structured JSON details (reviewer, rationale, before/after,
evidence references). Bulk operations write one audit pair per affected
medicine. The existing Audit Logs view and the detail-panel audit history
surface these; records remain append-only (existing triggers/policies
untouched).

## 18. Responsive frontend

`MedicineReviewView`: live overview stat cards; 10-field filter bar;
desktop table (≥md) and stacked mobile cards (<md) sharing selection;
sticky bulk-action bar; confirmation dialogs with labelled rationale,
focus-on-Cancel, Escape-to-close and `aria-modal`; minimum 44px targets
on controls/buttons (verified by a Playwright bounding-box assertion at
390px); detail sections A–D with separate decision panels; regulatory
form disabled with an explanatory hint when the session lacks
`review.regulatory.verify`; honest loading/empty/error states. Deep route
`/admin/review` added (unauthenticated renders fail-closed sign-in).

## 19. Security findings

No gate was weakened. Verified during implementation: schemas carry no
actor fields (forgery structurally impossible); all endpoints re-check
permissions server-side; CSRF + Origin enforced by the shared dependency;
regulatory jurisdiction cannot be spoofed (derived from the row);
published-record regulatory downgrade blocked; source terminal states
enforced transactionally under row locks; bulk operations cap at 100 and
never partially apply a record (per-record transactions); queue/detail are
read-only aggregations with parameterized SQL (search terms bound, never
interpolated). One pre-existing note retained: the 4.48 report's
"14,290 total identities" figure was an arithmetic slip — live totals
reconcile at 15,290 (963 + 5,601 + 8,726), confirmed by the overview query
this phase; published/pending slices are unaffected.

## 20. Test results

- New `backend/tests/test_phase449_review_workspace.py`: 5 pure tests
  passed (priority scoring incl. corroboration cap and penalties,
  regulatory mapping for all six decisions, vocabulary invariants);
  8 DB-gated API tests skipped locally (no `MEDIMIND_ADMIN_TEST_DATABASE_URL`):
  overview shape, queue filters + detail composition + 404, identity
  rejection flow/dual audit/conflicts/403, review-state + bulk-assign
  partial success + per-record audits, regulatory flow (422 evidence
  requirements, 403, jurisdiction derivation, published guard), source
  decisions (request-evidence/reject/verify/terminal 409/bad decision
  422), bulk-publish partial results + 403.
- Full backend: **600 passed, 206 skipped, 0 failed** (baseline
  595/198 → +5 passed pure, +8 skipped gated: fully explained).
- Frontend: lint passes (pre-existing `set-state-in-effect` warning class
  only, incl. 2 new instances of the same pattern in the new view, matching
  every existing admin view); production build passes.
- Playwright: **22 passed / 0 failed** (18 baseline + 4 new:
  unauthenticated deep route, mocked Super Admin queue/detail rendering,
  bulk-select confirmation dialog + Escape cancel, mobile cards with
  ≥44px target assertion). One initial spec failure was a locator issue
  (substring matched the nav button) fixed with exact matching — no
  product code changed for it.
- Live DB smoke (read-only): overview/queue/detail verified against real
  rows; blocked gates for a sample pending IN medicine returned exactly
  `medicine_identity, source_verification, clinical_verification,
  regulatory_status, repository_gates`.

## 21. Deployment and migration instructions

1. Apply migration `20261212370000_phase449_review_workspace.sql` to the
   target database (already applied + verified on the hosted dev database;
   idempotent on re-run). Order: after `20261212360000_phase446_*`.
2. Deploy backend, then frontend. No environment changes required.
3. Verify: sign in as Super Admin → Medicine Review loads live counts;
   queue filter by `missing=verified_source` returns pending records;
   detail shows the ten gates; a test identity rejection + regulatory
   `needs_review` on a synthetic record write dual audits (then leave or
   revert via normal flows — rejections are not silently reversible).
4. Rollback: redeploy prior artifacts; optionally drop the two new tables,
   indexes and permission — additive only, no prior data affected.
5. Disposable-DB test rehearsal: run the gated suites with
   `MEDIMIND_ADMIN_TEST_DATABASE_URL` against a throwaway PostgreSQL (the
   Phase 4.23 fixture applies the full migration chain, including this
   phase's, automatically).

## 22. Outstanding owner actions

1. **Run the 8 DB-gated Phase 4.49 tests** once against disposable
   PostgreSQL (they skip in environments without it, like prior phases).
2. **Human review operations** (the workspace now enables them): assign
   reviewers to the 14,016 pending identities (starting with high-priority
   IN manufacturer/PIB records), record identity verifications, source
   verifications, and regulatory decisions with real evidence references.
3. **Any publication** still requires the real owner/Super Admin session
   (Publisher flow for gate-eligible records, or the audited Super Admin
   identity-only bypass) — 0 records are currently gate-prefilter eligible
   (all regulatory statuses are `unknown`), so publication follows
   regulatory recording, never precedes it.
4. Optional: assign the new `review.regulatory.verify` permission beyond
   Super Admin/Data Reviewer if dedicated regulatory reviewers are added.

## Operational review guide (Super Admins & reviewers)

1. Open **Medicine Review**. Start from the overview cards, then filter:
   `Identity status = Pending review`, `Missing evidence = No verified
   source` shows records that first need source work.
2. Sort by **Review priority** to work complete, corroborated records
   first; hover the score for its reasons. Priority is a triage heuristic
   only — it never verifies anything.
3. Open a record (**Review**). Check section A (original vs normalized),
   B (each source's provenance, licence and verification state), C
   (brands/relationships), then record decisions in D — identity, sources,
   regulatory, clinical (in Clinical Review) are separate on purpose.
4. Identity: verify only when the sourced identity fields are confirmed;
   reject when contradicted; use Needs evidence/Blocked states instead of
   guessing. Regulatory: record only with authority + reference +
   evidence; foreign listings are not local approvals.
5. Bulk: select records on one page, use Assign to me / Unassign, or Bulk
   publish with a rationale and read the per-record results — skips are
   listed with reasons, never hidden.
6. Publication happens only through the Publication area (or the bulk
   action here) under your own session; the ten gates in section D4 show
   exactly what blocks each record and what evidence is still needed.
