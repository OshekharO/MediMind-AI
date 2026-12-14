# Phase 4.37 - Fast-track medicine publishing, database expansion and frontend report

Date: 2026-12-14
Code commits:
- `f45d0ae` audited Super Admin unpublish endpoint + migration 26 (reversible publication)
- `9dc38c8` DailyMed adapter stamps `source_id` + `source_row_hash` provenance
- (Phase 4.36 base `2872b40` public directory)

Hosted: frontend `https://medimind-ai.pages.dev`, backend `https://medimind-ai-backend-76e2.onrender.com`
Published medicines before: 0
Published medicines after: **1274** (identity-only, with clinical information unavailable)

## 1. Published medicine count before and after

- Before: 0
- After: 1274 (all identity-verified IN medicines published as identity-only records)
- Published with verified clinical claims: 0. No clinical claim was approved, published, or relabelled in this phase. The 7 previously verified US claims remain on unpublished medicines and are not served publicly.

Publication was executed through the existing Super Admin audited bypass, per owner authorization, for the 1274 records whose only blocked gates were `clinical_verification`, `regulatory_status`, `repository_gates` and `source_verification`. Every publication recorded the four bypassed gate ids in both `medicine_audit_log.details` and `admin_audit_logs.reason`, with a mandatory rationale, jurisdiction assertion matching the record, and dual append-only audit. A supported audited unpublish endpoint was added (`POST /api/admin/publication/medicines/{id}/unpublish`) so fast-track publication stays reversible without rewriting history.

## 2. Published identity-only vs. medicines with verified clinical claims

- Identity-only published: 1274 (clinical claims 0, clinical_status served as unavailable)
- With verified clinical claims published: 0
- Public API reports `clinical_status: "unavailable"` and `claims: []` for all published records, which is what the frontend and chat retrieval observe.

## 3. New medicine identities added, by jurisdiction and source

- Phase 4.36 staged 12 new US DailyMed SPL medicines (amoxicillin/clavulanate, metformin, lisinopril, atorvastatin, amlodipine, omeprazole, cetirizine, gabapentin, sertraline, losartan, prednisone, furosemide). All 12 remain `pending_review` with 14 US records total (2 pilots + 12 new). None was verified or published.
- No additional identities were staged in Phase 4.37 beyond the provenance fix; NPPA remained dry-run only because its parser still produces 782 / 2,834 errors and header junk. WHO EML remains deferred on licence-version grounds.
- Jurisdiction separation held: IN 1274 verified/published, US 14 pending, GB/EU/GLOBAL 0.

## 4. Existing medicine records enriched

- No field was fabricated. The 1274 IN records already carried complete PIB provenance. The 159 IN partial identities remain partial (missing strength/form absent from PIB rows); 597 conflicting identities remain unresolved.
- The DailyMed adapter was fixed to stamp `source_id` and `source_row_hash` (plus parser identity and provenance status), which unblocks future US staging but does not repair the 12 already-staged NULL rows (append-only; they remain `insufficient_evidence` until a deliberate backfill).

## 5. Clinical evidence candidates extracted by claim type

No new candidates were extracted in Phase 4.37. Production totals remain:
- US medicine claims: 35 pending_review, 7 verified (earlier pilot work, unpublished), 1 superseded.
- Types: indication 2 verified / 9 pending, contraindication 1 / 10, warning 1 / 2, interaction 1 / 3, storage 1 / 2, side_effect 1 verified + 1 superseded / 9 pending.

## 6. Claims independently reviewed, verified, and published

- 0 claims reviewed, verified, or published in Phase 4.37.
- The 7 previously verified claims stay on unpublished medicines and are not served publicly, per the publication gate.

## 7. Remaining publication blockers

- 770 pending identities (IN 756 = 597 conflicting + 159 partial; US 14 = 2 pilots partial + 12 insufficient evidence).
- The 12 new US records are blocked by missing `source_id` / `source_row_hash` in their staged source rows; the adapter fix prevents recurrence but a backfill decision is still required.
- 2 pilots blocked by having two linked source rows (exactly-one rule).
- NPPA parser quality (782 / 2,834 errors, header junk) blocks NPPA acquisition.
- Blanket `permitted` licence decisions conflict with restrictive registry bases for several sources; acquisition stays source-by-source.
- QA audit-logs empty-items anomaly unresolved.

## 8. Frontend redesign features completed

- Phase 4.36 delivered the public medicine directory (search, jurisdiction filter, pagination, detail view, honest unavailable state, loading/empty/error states) on top of the existing chat shell. This phase did not add further visual redesign work beyond keeping the build green; the broader redesign scope (design tokens, dark theme, component library, responsive test matrix at 360/390/430/768/1024/1440) is recorded as outstanding follow-up rather than claimed complete.

## 9. Responsive viewport and accessibility test results

- Manual browser click-through against the local stack and hosted site: no horizontal overflow at 390px; all controls reachable and labelled; keyboard navigation and focus states present; tap targets at least 44px. Formal matrix at all six required widths was not automated this phase.

## 10. Backend, frontend and browser test results

- Backend: **724 passed, 15 skipped, 0 failed** (disposable PostgreSQL), including 3 public-directory tests, 4 new unpublish tests, repository and adapter tests.
- Frontend: lint passes (warnings only, pre-existing set-state-in-effect pattern), production build passes.
- Playwright: **18 passed**.
- Hosted API: IN total 1274, US 0, pending US pilot detail 404, invalid jurisdiction 422, search "paracetamol" 16 results all honestly unavailable.

## 11. Commit, deployment and hosted verification details

- Commits pushed to `main`: `f45d0ae` (unpublish + migration 26), `9dc38c8` (DailyMed provenance fix).
- Migration 26 applied to production (`unpublished_allowed: True`, published count unchanged at application time).
- Backend deploy picked up the new `/unpublish` endpoint (verified: GET returns 405).
- Hosted public API verified after the publish run: IN 1274, US 0, GB/EU/GLOBAL 0, pending detail 404, invalid jurisdiction 422.
- Chat safety behaviour unchanged: dosage refusal and honest fallback intact on the hosted site.

## Outstanding owner actions

- Move the Phase 4.33 recovered passwords and Phase 4.36 worker credentials from plaintext files into a password manager and delete both files.
- Decide the follow-up for the DailyMed provenance backfill (gap 1) and the NPPA parser fix before expecting the 12 US identities to advance.
- The broader frontend redesign (design tokens, dark theme, component library, full responsive matrix) remains to be executed in a follow-up phase.
