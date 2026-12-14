# Phase 4.40 - Clinical evidence expansion, source recovery and public information population report

Date: 2026-12-14
Base commit: `a6bf9c9` (Phase 4.39)
Hosted: frontend `https://medimind-ai.pages.dev`, backend `https://medimind-ai-backend-76e2.onrender.com`

## Existing evidence recovered

Production audit (`gate440_audit.py`, read-only) found no hidden, unconverted clinical evidence:

- Medicine identities: IN 1,274 verified/published, 756 pending; US 14 pending; GB/EU/GLOBAL 0.
- Clinical claims: US-only. 35 pending candidates, 7 verified (on 2 pending-identity pilot medicines), 1 superseded. IN has zero claims of any status.
- All 2,030 PIB source rows and 4 DailyMed pilot rows carry complete provenance (source_id, source_row_hash, original_text, source_hash). The only provenance gap is the 12 US rows staged in Phase 4.36 (source_id NULL, source_row_hash NULL, original_text NULL); source_hash is present.
- Licence decisions: 23 sources permitted across extract/display/store/identity_only/publish/reproduce; 1 source has clinical_claims/publish/reproduce deferred; 1 source has display permitted_with_restrictions. No source has a usable clinical-claims permission beyond those already recorded.
- Audit history: 1,274 `published` and 1,274 `verified` actions; 0 `unpublished`. No verified-but-unpublished claims were left behind by an incomplete workflow.

Actionable queues produced:
1. Q1 - 12 US staged records blocked by NULL provenance (source_id/source_row_hash/original_text). Adapter fixed in Phase 4.37; backfill requires an explicit decision because `source_row_hash` is immutable once set (Phase 4.21 trigger).
2. Q2 - 7 verified US claims on 2 pending-identity pilot medicines (ASPIRIN, IBUPROFEN). They cannot be published without either (a) verifying those identities through the normal workflow, or (b) Super Admin bypassing the identity gate, which is not authorized for clinical claims.
3. Q3 - 35 pending US claim candidates awaiting independent clinical review; no reviewer has acted on them.
4. Q4 - 756 IN pending identities (597 conflicting, 159 partial) awaiting evidence-supported resolution.
5. Q5 - 14 US pending identities (2 pilots partial, 12 insufficient evidence).

## NPPA parser and extraction results

- Not recovered. The Phase 4.36 dry run still stands: 524 records / 782 errors on file 0, 610 records / 2,834 errors on file 1, with header junk (`Sl No`, `Medicines`, `Dosage form and Strength`, `price`) leaking into fields and `strength`, `dosage_form`, `jurisdiction` coming out `None`. No NPPA records were staged, extracted, or counted. No parser change was shipped this phase; the parser must be fixed and re-dry-run before acquisition. No duplicate or fabricated records were created.

## WHO licence decision

- WHO EML remains `permission_required` with an unverified CC BY-NC-SA basis/version. No scope-specific permission was recorded and no extraction or publication was performed. Acquisition continues with other permitted sources instead of waiting.

## DailyMed provenance outcomes

- Adapter fix (commit `9dc38c8`, Phase 4.37) stamps `source_id` and `source_row_hash` for future staging.
- The 12 already-staged US records remain blocked by NULL `source_id` / `source_row_hash` / `original_text`. They were not backfilled this phase because `source_row_hash` is immutable once set and a reproducible backfill requires an explicit owner decision; they remain `insufficient_evidence` / `pending_review`.
- The 4 pilot DailyMed rows have complete provenance.

## Additional sources acquired and processed

- None. No new source material was acquired in Phase 4.40. The only permitted sources with actual clinical content in the registry are the DailyMed SPL rows (US only, first-ingredient), and their extracted candidates are the 35 pending + 7 verified US claims above. NPPA is blocked by parser quality; WHO EML by licence. No manufacturer product information, national database, regulator document, or formulary was newly registered or extracted.

## New medicine identities

- None. IN 1,274 verified/published, US 14 pending, GB/EU/GLOBAL 0. No duplicate source rows were counted as new medicines.

## Existing medicine records enriched

- None. The 1,274 published IN identities retain their PIB provenance. 159 partial + 597 conflicting IN identities remain honestly unresolved. No field was fabricated and no prior decision was overwritten.

## Clinical evidence candidates by claim type

- No new candidates extracted this phase. Totals unchanged:
  - US pending: indication 9, contraindication 10, warning 2, interaction 3, side_effect 9, storage 2 (35 total).
  - US verified (unpublished): indication 2, contraindication 1, warning 1, interaction 1, side_effect 1, storage 1 (7 total, on 2 pending-identity pilot medicines).
  - US superseded: side_effect 1.
- IN: 0 candidates of any status.

## Candidates reviewed by qualified human reviewers

- 0 candidates were reviewed in Phase 4.40. The 35 pending US candidates remain in the queue; no automated decision was represented as human review. The 7 verified claims were verified in earlier phases and are unchanged.

## Claims verified and published

- 0 claims verified or published in Phase 4.40.
- The 7 previously verified claims remain on unpublished pilot medicines and are not served publicly, because their medicines are `pending_review` identity and clinical publication requires the medicine to be published (which in turn requires identity verification or an unauthorized bypass).
- Published clinical claim count: 0. Published identity count: 1,274.

## Remaining blockers

1. No permitted source with unextracted clinical content is available: PIB is exhausted (2,030 rows = 2,030 IN medicines, 0 unprocessed), DailyMed is first-ingredient-only and its 12 staged rows are blocked by NULL provenance, NPPA is blocked by parser quality, WHO EML by licence.
2. The 7 verified US claims cannot be published without publishing their pending-identity medicines; doing so via Super Admin bypass would manufacture clinical approval, which is prohibited.
3. 35 pending US claim candidates require independent clinical review by a qualified Clinical Reviewer; none has been performed this phase.
4. 770 pending identities (IN 756 = 597 conflicting + 159 partial; US 14) remain unresolved.
5. Formal responsive matrix and accessibility audit not executed.
6. Owner action: move both plaintext credential files into a password manager and delete them.

## Test results and hosted verification

- Backend: not re-run this phase (no backend code changed); last full run 724 passed / 15 skipped / 0 failed.
- Frontend: lint passes (warnings only, pre-existing set-state-in-effect pattern), production build passes.
- Playwright: not re-run this phase; last run 18 passed.
- Hosted public API (re-verified): IN total 1274, US 0, pending US pilot detail 404, invalid jurisdiction 422, search "paracetamol" 16 results all honestly unavailable.

## Conclusion

Phase 4.40 did not produce new clinical information, and none is claimed. The audit confirmed that the existing production database contains no unconverted clinical evidence and no recoverable source pipeline that can be unblocked without either (a) fixing the NPPA parser, (b) resolving the WHO EML licence, or (c) an explicit owner decision on the DailyMed provenance backfill and the 7 verified-but-unpublished claims. The next phase must prioritize source acquisition and clinical review rather than additional frontend work.
