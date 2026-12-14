# Phase 4.32 — High-Throughput Medicine Identity Verification Report

**Date:** 2026-12-14
**Scope:** Accelerate legitimate Indian identity verification using existing
authorized source evidence: a deterministic, versioned matcher over the
PIB annexure source rows already pinned in production, a candidate queue
(readiness computed server-side), batch identity verification with
per-item human decisions and dual audit, and a reviewer dashboard for
inspection/selection. **No production mutation was performed in this
phase**: no identity was verified by the agent, no historical decision or
provenance row was changed, no medicine was published, and nothing was
pushed or deployed (local commit only, per instructions).

## 1. Baseline reconciliation (production, read-only)

Headline numbers from Phases 4.30/4.31 re-verified by direct SELECTs:

| Population | Count |
|---|---|
| IN identity records | 2,030 |
| `pending_review` / `verified` | 2,027 / **3** |
| Complete (strength + form present) | 1,851 |
| Partial fields (raw) | 179 = missing both 18, strength only 44, form only 117 |
| Tier A — complete, no conflict | 1,335 |
| Tier B — partial after conflict precedence | 159 |
| Tier C — conflict-linked | 536 items (533 pending + 3 converted, now verified) |
| Published | **0** |

Every IN record has exactly one PIB PMBJP source row: jurisdiction `IN`,
licence `permitted`, document hash
`f54a140d9dc82880dcbb7672c18942417e8c9fe904376c742b6319665cdf9a08`,
artifact `eeedff29-05ea-4d09-bcac-9dfbe8237091`, parser `pib_annexure
1.1.0`, with `reference_identifier`, `source_row_hash`, and the raw
annexure row in `original_text`. Review items link to medicines via
`reference_identifier`. `medicine_identity_mappings` remains empty (0) —
foreign evidence is never converted into Indian identity by inference.

## 2. Deterministic matcher (`identity_match 1.0.0`)

New pure module `backend/app/admin/identity_matching.py`. For each record
it evaluates normalized generic, strength components, dosage form,
combination components, jurisdiction agreement, provenance completeness,
and linked review items/decisions, classifying as one of:
`exact_corroboration`, `normalization_equivalent`, `unit_equivalent`,
`salt_variant`, `partial_match`, `conflicting_evidence`,
`insufficient_evidence` (plus `already_verified` for non-pending records).

Rules enforced and pinned by tests:

- **Missing fields never match.** Empty strength/form ⇒ `partial_match`.
- **Strengths are component-wise multisets** parsed with exact rational
  (`Fraction`) values. Unit equivalence (g↔mg↔mcg, ml↔l) is accepted only
  when the conversion is mathematically exact; `151 mg ≠ 0.15 g`.
- **Denominators are never dropped.** `100mg/5ml ≠ 100 mg`,
  `5mg per ml ≠ 5 mg`; `per ml` without a numeral parses as denominator
  1 ml. Same-denominator exact conversions (e.g. `100mg/5ml ≡ 0.1g/5ml`)
  are legitimate.
- **Combinations are compared whole** — every component must corroborate;
  partial overlap is `conflicting_evidence`, never split.
- **Salt variants** (generic differs only by salt tokens such as
  hydrochloride/sulfate/sodium) are classified `salt_variant` and are
  never batch-ready.
- **Jurisdiction isolation:** source jurisdiction must equal the
  medicine's `country_code`; any mismatch is `insufficient_evidence`.
- **Blocking linked items:** any conflict item, `exclude` non-medicine
  decision, deferred proposal, or approved-but-not-applied proposal ⇒
  `conflicting_evidence` with the precise item/reason; duplicate or
  unresolved groups ⇒ `insufficient_evidence` pending merge adjudication.
- Provenance completeness requires `source_hash`,
  `reference_identifier`, `source_row_hash`, `original_text`, and
  `licence_status='permitted'` on the source row.

### Production dry-run (matcher over all 2,030 IN records, read-only)

| Classification | Count |
|---|---|
| `exact_corroboration` | 593 |
| `normalization_equivalent` | 678 |
| `unit_equivalent` (vs own PIB row) | 0 — parser preserves original units, so own-row conversion needs do not arise; the class is exercised against official candidates and in tests |
| `salt_variant` | 0 in this population (engine + tests cover the class) |
| `partial_match` | 159 |
| `conflicting_evidence` | 597 |
| `insufficient_evidence` | 0 (all PIB provenance is complete) |
| `already_verified` | 3 |
| **Batch-ready total** | **1,271** |

Reconciliation against Tier A (1,335): 1,335 − 1,271 = 64 records that
look complete but fail component corroboration against their own PIB row
or their approved proposals:

| Blocker | Count |
|---|---|
| Linked conflict item (of which pending conflicts) | 533 pending |
| Record strength component absent from PIB row | 30 |
| Dosage-form token absent from PIB row | 4 |
| Approved human proposal not reflected in record | 21 |
| Trailing-denominator suspension (source expresses `per 5ml` once after form words; record attaches it to the last component) — conservatively blocked | 9 |

533 + 30 + 4 + 21 + 9 = 597 `conflicting_evidence`; 597 + 159 + 3 + 1,271 =
2,030. ✓

## 3. Hosted throughput: candidate queue + batch verification

Backend (`backend/app/admin/review_service.py`,
`backend/app/admin/review_router.py`):

- `GET /api/admin/review/identity-candidates` (`records.view`):
  re-classifies the jurisdiction population on every call (idempotent and
  resumable — verified records drop out), returning population/ready
  totals, counts by classification, and a paginated queue filtered by
  readiness (`ready`/`blocked`), classification, and search. Jurisdiction
  is validated against `IN/US/GB/EU/GLOBAL`.
- `GET /api/admin/review/identity-candidates/{medicine_id}`
  (`records.view`): side-by-side record vs authorized source row,
  per-field comparison outcome (including unit-conversion and unmatched
  components), blocker reasons, provenance (hashes, artifact, parser,
  reference), and linked review items with latest decisions.
- `POST /api/admin/review/identity-verifications/batch`
  (`review.identity.decide` + CSRF, ≤100 ids, rationale ≥3 chars):
  every selected medicine is **re-classified server-side immediately
  before verification**; only batch-ready classes proceed. Each item is
  verified individually through the existing Phase 4.30 transaction
  (row-locked `pending_review → verified`, session-derived actor, dual
  audit in `admin_audit_logs` + `medicine_audit_log`) with a generated
  `evidence_reference` (`<reference> | identity_match 1.0.0 |
  <classification>`). Non-ready, malformed, unknown, or already-verified
  items are skipped with an explicit per-item reason; rerunning a batch
  is a no-op for already-verified records. Forged client fields
  (classification/actor/status) are ignored by schema and re-derivation.
  Identity verification never publishes, verifies claims/sources, or
  implies regulatory approval; the 10 publication gates are untouched.

Frontend: new **Identity Verification** dashboard view
(`frontend/src/admin/IdentityCandidatesView.tsx`, visible to
`review.identity.decide`/`records.view` holders — Data Reviewers cannot
see the Publisher-gated Publication view). It provides jurisdiction /
readiness / classification filters, population and ready counts with
clickable classification chips, row selection (ready records only),
an expandable side-by-side comparison with normalization/conversion and
provenance detail, precise blocker reasons, deferral of linked review
items through the existing append-only decision endpoint, and a
confirmation-gated batch verify form whose result lists verified/skipped
per item. RBAC, CSRF, Origin validation, audit trails, and
session-derived actors are preserved end-to-end (unchanged `jpost`
helpers; no actor fields in payloads).

Throughput model: one reviewer session can now inspect a classified
queue page, open comparisons, select up to 100 ready identities, and
verify them in a single confirmed action — while every record still
carries its own human decision, rationale (batch-level, recorded per
item), evidence reference, and dual audit rows. **Human-reviewed and
verified in this phase: 0 by the agent** (no production writes); the
1,271 ready candidates are queued for hosted reviewers. Candidates were
generated without any downloads: classification reuses stored PIB rows,
hashes, and review payloads already in PostgreSQL.

## 4. The 533 remaining conflicts: evidence-availability triage

No conflict was converted, rewritten, or auto-resolved. Historical
decisions (`acknowledge` 208 / `defer` 325 latest) are untouched.
Triage by tier and by matcher against the recorded official candidates:

| Tier | Pending | Evidence state | Next evidence needed |
|---|---|---|---|
| `strength_mismatch` | 207 | Genuine mismatch 152; candidate denominator differs 34; record is per-ml/denominator form 19; percent-format exact equivalents 2 (below) | Official-source corroboration for the record strength (IN authority, same jurisdiction), or a corrected extraction; denominators must be supplied, never dropped |
| `partial_combination_overlap` | 324 | Only partial ingredient overlap in recorded candidates | Full fixed-dose-combination evidence for the exact component set; combinations must not be split |
| `form_mismatch` | 2 | Dosage form differs from official candidates | Form-specific official evidence; missing forms must not be inferred |

Two strength conflicts are percent-format equivalents under exact
rational equality and are prioritized for human review (still
conflict-linked, hence blocked from batch): `CONF-0060` Xylometazoline
Nasal Drops (record `0.1 %`, candidate `0.10%`) and `CONF-0382`
Amorolfine Nail Lacquer (record `5.0 %`, candidate `5%`, form also
missing on the record). A reviewer may verify either through the
existing single-identity endpoint with an explicit rationale; neither
was converted here. Foreign registrations were not treated as Indian
approval at any point, and no strengths were equated without exact
mathematical equivalence.

## 5. Security and operational hygiene (credentials)

Credential rotation was cancelled by the owner in Phase 4.31 and was
**not** performed here; affected credentials have **not** been rotated.
Exposure inventory (file/key locations only; no values printed):

- `.env` is untracked and git-ignored; it holds 8 keys by name
  (`SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`,
  `DATABASE_URL`, `CORS_ORIGINS`, `VITE_API_BASE_URL`, `VITE_SUPABASE_URL`,
  `VITE_SUPABASE_ANON_KEY`). No `MM_DISPOSABLE_PW` is persisted in `.env`
  or the process environment (checked).
- Tracked-file secret-shaped text is limited to env-var *names* in code
  and synthetic disposable-DB test passwords; no production credential
  values were found in tracked files.
- The Super Admin password still exists as a plaintext file in the
  owner's Documents folder (pre-existing; move to a password manager).
- Two legacy temp probe scripts under `%TEMP%\kilo` contain literal
  password-shaped assignments (unverified; likely synthetic test
  passwords) — owner should review/delete the temp folder contents.
- The previously chat-shared disposable password for
  `rizul@gmail.com`, `omeepd001@gmail.com`, `omeepd007@gmail.com`
  remains in effect — **residual risk accepted by the owner**.

Secure rotation checklist (not executed; requires owner-operated
procedure): (1) generate one unique password per account in a password
manager; (2) Super Admin issues password reset per account in the hosted
UI and accepts with the new password; (3) verify old password fails and
new succeeds per account, revoke existing sessions; (4) move the Super
Admin password into the manager and delete the plaintext file and temp
probes; (5) rotate Supabase service-role/DB credentials only if exposure
of those specific values is suspected (none found in git). No production
credentials were changed in this phase.

## 6. Validation

Disposal PostgreSQL 17 (`medimind-432`, port 55435) via
`MEDIMIND_ADMIN_TEST_DATABASE_URL`:

- New pure matcher tests: **19 passed** (exact, normalization, unit
  equivalence incl. approximate-conversion rejection, denominator
  preservation incl. `per ml`, combinations whole, salt variant,
  jurisdiction mismatch, provenance gaps, partial fields, conflict/
  proposal/duplicate blockers, parser units).
- New gated API tests: **7 passed** (queue classification/filters,
  detail comparison, batch dual-audit + unpublished invariant, rerun
  idempotency with no duplicate audit, mixed ready/blocked batch,
  clinician 403 + CSRF 403, forged-field resistance, jurisdiction
  isolation, ≤100/empty/short-rationale 422s, anonymous 401).
- Full backend suite, two consecutive runs on a fresh database:
  **701 passed, 15 skipped, 0 failed** (both runs; 675 pre-existing +
  26 new).
- Frontend: lint exit 0 (pre-existing warnings only), production build
  OK, Playwright e2e **18/18 passed**.
- Migration manifest: PASS (23 migrations; Phase 4.32 adds none).

## 7. Audit/provenance integrity

Production was accessed read-only throughout (SELECT-only probes);
published remain 0, IN verified remain 3, `medicine_identity_mappings`
remain 0, and no audit or provenance row was written by this phase. The
new batch path writes only through the pre-existing Phase 4.30
transaction, so batch verifications will carry the same dual-audit
shape as single verifications, plus the algorithm version and
classification in each item's `evidence_reference`.

## 8. Remaining blockers

- **1,271 ready candidates await human reviewers** — throughput is now
  tooling-bound, not evidence-bound; verification itself is intentionally
  not automated.
- 64 Tier-A-adjacent records need extraction/proposal reconciliation
  (30 strength-absent, 4 form-absent, 21 approved proposals not applied,
  9 trailing-denominator suspensions) before any human can verify them.
- 159 partial-field records need missing strength and/or form evidence
  from an authorized IN source; fields must not be inferred.
- 533 conflicts need new official IN evidence (full-strength and
  full-combination corroboration) plus adjudication through the existing
  conflict workflow.
- Duplicate (11) and unresolved (7) groups still require merge
  adjudication; PROP-032 remains deferred.
- No claim-bearing IN corpus exists; regulatory status remains
  `unknown` for all IN records, so publication gates remain closed by
  design regardless of identity progress.
- This change is committed locally only (not pushed/deployed); hosted
  reviewers will see it after a future approved rollout gate.
