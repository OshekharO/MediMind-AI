# Phase 4.54: Automated identity verification

**Verdict: PASS WITH LIMITATIONS** (production execution pending owner)

## Request and boundary decision

Requested: automated identity verification over the live dataset, with
`reference_identifier` and claims handling grounded in authoritative
publisher documentation rather than invented identifiers.

Shipped as one deterministic, Super Admin-assigned batch pipeline:

- **Dry-run writes only accounting rows** (run + outcome tables).
  Medicine statuses, claims, regulatory state and publication are
  untouched.
- **Execute verifies identity only**, for records the deterministic
  rules mark auto-verified (exact corroboration, normalization
  equivalent, unit equivalent), through the existing governed
  `verify_medicine_identity` path under the initiating Super Admin
  session. Deterministic missing-field completion from a single
  permitted source row is applied first where the rules allow it.
- **Clinical claims are never used as identity evidence** and never
  verified, altered, or published by this pipeline. Each outcome
  records a read-only claims inventory (`used_for_identity: false`,
  `action: untouched_identity_only`).
- **No regulatory approval is recorded and nothing is published.**
  Identity-only verification is not clinical verification.
- **Published records are preserved**: assessed and bucketed
  `published_preserved`, never mutated.
- Conflicting, incomplete (non-completable), duplicate-group,
  human-held, salt-variant, jurisdiction-conflict and
  conflicting-source records stay pending for manual review with
  recorded reasons. Missing fields never count as matching evidence.
- Runs are resumable and idempotent: one outcome row per record per
  run (unique `(run_id, medicine_id)`), resume always continues the
  original mode and jurisdiction scope, so a dry-run can never be
  upgraded into execution via resume. Every run and completion is
  written to the append-only admin audit log under the initiating
  Super Admin. The pipeline never fabricates a reviewer.

## Authoritative reference identifiers (researched 2026-12-15)

- **Drugs@FDA / openFDA**: `application_number` matches
  `^[BLA|ANDA|NDA]{3,4}[0-9]{6}$` (OTC monograph products carry a CFR
  citation and unapproved products null), each product carries
  `product_number`, and `products[].active_ingredients[]` carries
  name + strength pairs; the applicant is `sponsor_name`.
  Sources: https://open.fda.gov/apis/drug/drugsfda/ and
  https://open.fda.gov/fields/drugsfda.yaml
- **DailyMed SPL**: the SETID uniquely identifies a group of versions
  of an SPL file (`spl_version` is the version, `spl_id` the
  document). Source:
  https://dailymed.nlm.nih.gov/dailymed/app-support-mapping-files.cfm
- **NDC**: the National Drug Code identifies the labeler/product/
  package; assignment of an NDC code does not denote FDA approval.
  Source:
  https://www.fda.gov/drugs/drug-approvals-and-databases/national-drug-code-directory
- **CDSCO (India)**: import registration is the Form 41 Registration
  Certificate under Rule 27A. This system records it only when an
  operator stores it manually for `cdsco_manual`; SUGAM scraping sites
  (`cdsco_sugam_web`, `mohfw_stg`) remain excluded for excluded
  purposes. Source:
  https://cdsco.gov.in/opencms/opencms/en/Import-Registration
- **WHO**: the Model Lists of Essential Medicines (24th list, 2025)
  inclusion is not a national marketing authorization. Source:
  https://www.who.int/publications/i/item/B09474

Reference derivation is stored-only and recorded per outcome as
`reference_derivation`, in priority order:

1. Stored `reference_identifier` (`stored_reference_identifier`).
2. Structured `extraction_meta` identifiers per family, e.g.
   Drugs@FDA `application_number` + `product_number` rendered as
   `NDA000001|001`, DailyMed `setid`, manually stored CDSCO
   certificate numbers.
3. Document locator from the stored title filename
   (`document_locator:title_filename`, with NPPA serial appended,
   e.g. `compendium-2022.pdf S.No. 4.1`). A document locator names
   the source file a row came from; it is never presented as a
   publisher registration number.

No identifier is ever derived from a medicine name. Bare name-only
rows with no stored filename or meta receive no reference.

## Claims boundaries

- DailyMed SPL sections map to claims by LOINC: `34067-9`
  indication, `34070-3` contraindication, `43685-7`/`34071-1`
  warning, `34073-7` interaction, `34084-4` side_effect, `44425-7`
  storage. Dosage section `34068-7` is deliberately **not** mapped
  to any claim type.
- Drugs@FDA, WHO EML, NPPA, PIB and manufacturer identity rows carry
  `claims=[]` explicitly.
- The DailyMed adapter now collects **all** active ingredient pairs
  (excluding `inactiveIngredient`) into `extraction_meta.ingredients`
  and the record, instead of only the first ingredient; combination
  strengths were previously lost in the flattened row text.

## Root cause fixes found during live diagnosis

Live read-only diagnosis over 36,435 source rows (15,290 medicines)
found US verification at zero because bare name-only Drugs@FDA rows
(8,579 rows with no meta) ranked first by `created_at`, and the pipe
`original_text` format hid the generic ingredient name and
combination strengths stored in `extraction_meta.ingredients`.

Fixes:

- `normalizer.py`: `reference_identifier_for_source()` derivation
  (above), `ingredient_pairs()`, and `synthesize_source_text()` which
  appends structured ingredient pairs missing from the flattened
  text without duplicating contiguous pairs already present.
- `evidence_ranker.py`: ranking now prefers jurisdiction match,
  eligible licence, reference presence, strength/generic/form
  presence, structured ingredient pairs, and manufacturer match
  before recency. Complete rows outrank bare rows regardless of age.
- `verification_rules.py`: rule set `identity-rules 1.1.0`; evidence
  records `reference_derivation` and `claims_used_for_identity:
  false`; plural-tolerant generic containment (e.g. "POTASSIUM
  PHOSPHATES" brand text matching "POTASSIUM PHOSPHATE") counts as
  normalization, while a genuinely absent generic token remains a
  conflict. Denominators are preserved (`10 mg` is not `10 mg/mL`).
- Adapters: standalone and document Drugs@FDA adapters capture
  `product_number` (reference `application|product_number`, falling
  back to the legacy `application|brand_name` only when no product
  number exists) and full structured meta with explicit `claims=[]`.

Live read-only dry-run classification after the fixes (in-memory
classification over production rows, nothing written):

- Total 15,290, accounted 15,290, reconciliation match true.
- `auto_verified` 5,368; `pending_manual` 8,648;
  `published_preserved` 1,274.
- By classification: exact 2,461, normalization 2,907, conflicting
  6,344, partial 2,028, duplicate candidates 276, already verified
  1,274.
- By jurisdiction (auto/pending): GLOBAL 812/151, IN 672/3,655
  (+1,274 preserved), US 3,884/4,842.
- Reference derivation over 36,435 source rows: stored 22,978,
  document locator by title filename 12,935, locator + serial 522.
  Primary evaluated records missing any reference: 276 (the
  source-less duplicate group).

## Implementation

- `backend/app/services/identity/` (pure, DB-free): `normalizer.py`,
  `evidence_ranker.py`, `conflict_detector.py`,
  `verification_rules.py`, `batch_verifier.py`,
  `verification_report.py`. Classification vocabulary:
  `exact_corroboration`, `normalization_equivalent`,
  `unit_equivalent`, `salt_variant`, `partial_match`,
  `conflicting_evidence`, `conflicting_sources`,
  `jurisdiction_conflict`, `insufficient_evidence`,
  `duplicate_candidates`, `human_review_in_progress`,
  `already_verified`.
- `backend/app/admin/identity_verification_service.py`: DB
  orchestration, chunked resumable processing, claims inventory,
  reference coverage summary, audit writes.
- `backend/app/admin/identity_verification_router.py`:
  `GET /summary`, `GET /runs`, `POST /dry-run`, `POST /execute`,
  `POST /runs/{run_id}/resume`, `GET /runs/{run_id}`,
  `GET /runs/{run_id}/report` under
  `/api/admin/identity-verification`. Reads need `records.view`;
  execution needs `review.identity.decide` + CSRF + the Super Admin
  role (403 otherwise, checked server-side).
- `supabase/migrations/20261212400000_phase454_identity_verification.sql`:
  `medicine_identity_verification_runs` and
  `medicine_identity_verification_outcomes` (unique
  `(run_id, medicine_id)`), append-only outcome rows carrying
  classification, previous/new status, primary source,
  jurisdiction, evidence references with derivation, reasons,
  comparison/evidence/claims details, rule and algorithm versions.
  **Not yet applied to production.**
- `frontend/src/admin/IdentityVerificationView.tsx` (nav: "Automated
  Identity Verification"; deep route `/admin/identity-verification`):
  live summary (totals, jurisdiction/status table, pending missing
  fields, reference coverage by source with the document-locator
  explanation), Super Admin run controls (jurisdiction scope, batch
  size, max records, rationale, explicit execute confirmation),
  recent runs with progress, resumable run selection, reconciliation
  report (by outcome/classification/jurisdiction/source) with JSON
  download, and filterable paginated outcomes showing reference
  identifier + derivation, status transition and reasons. Loading,
  empty and error states are explicit, including a migration-not-
  applied state.
- `frontend/src/admin/api.ts`: identity-verification types and
  client functions; `Dashboard.tsx`/`AdminRoot.tsx` wiring.

## Verification

- Backend (disposable PostgreSQL, synthetic data only):
  **877 passed, 15 skipped** full suite with
  `MEDIMIND_ADMIN_TEST_DATABASE_URL` set; the Phase 4.54 identity
  file itself: **37 passed** (32 pure/adapter + 5 gated API).
  Gated tests prove: summary shape (`identity-rules 1.1.0`,
  reference coverage); dry-run writes no medicine or claim changes
  and records the derived reference `NDA000001|001` with derivation
  `extraction_meta:application_number+product_number` (complete row
  correctly outranking an older bare row); execute verifies identity
  only (status `verified`, regulatory still `unknown`, unpublished,
  claim still pending/unverified); resume of a completed dry-run is
  idempotent and never upgrades mode; Clinical Reviewer and Data
  Reviewer execution are denied (403, Data Reviewer with the
  Super Admin message) and create no run; adapter tests pin
  Drugs@FDA `application|product_number` references with
  `claims=[]` and DailyMed combination ingredients with SETID meta
  and no dosage claim.
- Frontend: production build OK; lint has only the pre-existing
  `set-state-in-effect` warnings pattern (none in the new view).
- Playwright: **34 passed** (32 prior + 2 new hermetic identity
  verification specs covering summary/coverage rendering, run
  outcome reference display, reconciliation text, dry-run result,
  and the unauthenticated sign-in state).
- Python compile OK. Secrets scan over all changed files:
  `SECRET_HITS 0`.
- Defects caught by the gated run and fixed in this phase: router
  imported `Actor`/`csrf_protect`/`require_permission` from
  `app.admin.security` instead of `app.admin.router` (app import
  failed); read-only chunk connections poisoned the shared
  connection pool for subsequent writes (removed `conn.read_only`);
  summary test seeded no data; permission test counted runs created
  by earlier tests in the shared disposable database.

## Limitations

- **Production execution has not happened.** The migration must be
  applied to production first; afterwards only a genuine owner
  Super Admin session may run dry-run/execute from the dashboard.
  The live counts above are from read-only classification, not from
  an executed production run.
- Reference derivation is read-time: no persistent backfill of
  `medicine_sources.reference_identifier` was performed. Stored
  rows are unchanged; derivation is recorded on each outcome and
  summarized by source. A deterministic stored-only backfill can be
  applied later if desired.
- Processing is synchronous within each request, bounded to 5,000
  records per request in chunks of 25-1,000. Very large scopes are
  completed by repeated resume calls; there is no background queue.
- IN manufacturer rows and WHO rows carry title-filename document
  locators only (no publisher registration numbers in the stored
  data); NPPA rows carry filename + serial where present.
- Conflicting-evidence records (6,344 in the live dry classification,
  including genuine strength/denominator differences) correctly
  remain pending for human adjudication; this pipeline does not
  resolve them.
- Normal clinical publication is unchanged and still blocked without
  verified identity, sources, claims and regulatory evidence through
  the existing governed paths.
