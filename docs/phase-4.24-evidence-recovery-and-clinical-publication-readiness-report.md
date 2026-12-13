# Phase 4.24 — Evidence Recovery and Clinical Publication Readiness

Phase 4.24 recovers the second DailyMed SPL evidence that record-level
deduplication discarded in Phase 4.22, replaces the silent 2,000-character
text truncation with a bounded 8,000-character re-extraction, completes the
DailyMed licence assessment, hardens the dosage/version/publication gates,
and improves the clinical dashboard. **Nothing was published in this
phase** — published medicines remain 0; both US medicines remain
`pending_review`/unpublished, and every newly recovered claim is a pending,
unverified candidate.

Governing prior report: `docs/phase-4.23-clinical-review-and-evidence-integrity-report.md`.
Code commit for this phase: `ff77e88` (plus this report's commit).

## 1. Baseline verification (before changes, read-only)

Re-verified against production before any write; every expectation matched
exactly:

| Check | Result |
|---|---|
| IN medicines pending/unpublished | 2,030 |
| US pilot medicines | ASPIRIN + IBUPROFEN, `pending_review`, unpublished |
| US claims | 5 verified by `omeepd001@gmail.com` (parser `1.0.0`); IBUPROFEN side_effect exactly 2,000 chars (old cap) |
| DailyMed artifacts | 6 verified, all `source_id='dailymed_spl'`; B7 tombstone still `source_id` NULL |
| Licence rows / latest plain-permitted scopes | 161 / 156; DailyMed: only `store`+`extract` permitted |
| Published medicines | 0 |
| IN ingredient strengths / identity queue open | 38 / 1,021 |
| Sources / migrations | 23 / 22 |
| Medicine audit rows | 2,077 |

Dry analysis (read-only, stored private artifacts re-parsed): both second
documents match the existing US identities; all six of their passages are
distinct from the staged claims. IBUPROFEN second document: setid
`266c8441-f1ac-61f8-e063-6394a90a89c3`, v2, SHA-256
`085e33f5de24…098f` — indication (647), contraindication (502),
interaction (475, new claim type), side_effect (full text 4,207 chars;
previously capped at 2,000). ASPIRIN second document: setid
`0c6ae05f-760f-34d1-e054-00144ff88e88`, v7, SHA-256
`eb12f2f522f2…5d6f9` — indication (155), warning (917, legacy LOINC
`34071-1`). The first ibuprofen adverse-reactions section measures 4,208
chars in full; the stored verified claim is its exact 2,000-char prefix
(verified programmatically before correction).

## 2. Second-SPL evidence recovery (§2)

Both documents were attached to the existing medicines
(IBUPROFEN `394fbd97-…e7e4`, ASPIRIN `61a30879-5e1e…165e1`) with
`MedicineRepository.attach_evidence` using fresh parser-`1.2.0`
re-extractions from the stored artifacts (runs
`phase424-recovery-<label>`): IBUPROFEN +1 source/+4 claims, ASPIRIN
+1 source/+2 claims, all created `pending_review`/unverified. A second
identical attach in the same run added 0 sources / 0 claims
(evidence-level idempotency proven in production, not only in tests).

A regression found by the new Phase 4.24 tests and fixed in this phase:
`source_row_hash` is computed from (source, locator, original text,
jurisdiction) only, so the same setid/title at a new SPL version shares a
row hash with the old version and could be wrongly matched as the same
document. `attach_evidence` now refuses a match whenever any recorded
document identity (source hash, reference identifier, data version,
artifact) differs — distinct documents/versions are evidence, never
duplicates. The pipeline's conflict report also gained a `kind`
discriminator: `new_claim_type` (nothing existed to disagree with) vs
`conflicting_text` (different text for an existing claim type).

Post-recovery classification of same-type pairs (normalized text): every
second-document passage differs in text from the first-document claim of
the same type (ASPIRIN indication; IBUPROFEN indication, contraindication,
side_effect), so all six recovered passages are **conflicting or new
evidence retained pending human review** — none is supporting-identical,
and none was auto-verified, merged, or suppressed.

## 3. Bounded re-extraction and truncation correction (§3)

The DailyMed adapter cap and the validator bound rose 2,000 → 8,000
characters (parser `dailymed_spl` 1.2.0; historical 1.0.0/1.1.0 stamps are
never rewritten). The verified IBUPROFEN side_effect claim was corrected
by supersession — never edited in place — with the full 4,208-char section
re-extracted from the same stored document (same locator/document hash/
classification carried forward; parser/run overridden to the genuine
re-extraction). The old claim (`48cfd129-…`) is `superseded`; the new
claim (`12f2de0f-…`) was then re-verified by Clinical Reviewer
`omeepd001@gmail.com` through `ClinicalReviewService` (the same
DB-built-actor mechanism used in Phase 4.23; no credential handled in
scripts). Audit delta for the US medicines: `source_added` ×2,
`claim_corrected` ×1, `claim_verified` +1 (6 total); medicine audit rows
2,077 → 2,081.

## 4. DailyMed licence completion (§4)

Recorded by Data Reviewer `omeepd007@gmail.com`
(`sources.licence.review`, not the uploader), with the Phase 4.23 NLM
policy basis carried forward (U.S. government works acknowledgement;
manufacturer-submitted SPL caveat; no NLM review/endorsement; US only):

| Scope | Decision | ID |
|---|---|---|
| display | `permitted_with_restrictions` — internal authenticated reviewer display only | `60907de3-…2478` |
| reproduce | `deferred` | `bd5a6015-…7e8e` |
| publish | `deferred` | `e6d65f24-95f2-ada17ee719da` |
| clinical_claims | `deferred` | `87622cc3-…acbe7b7` |

`identity_only` remains pending (not assessed) — no decision was invented
for it. Licence rows 161 → 165; latest plain-`permitted` scopes stay 156,
plus the one `permitted_with_restrictions` (display). Owner assertion
(07/12/2026) is referenced as part of the evidence basis but is not treated
as rights-holder permission for publication.

## 5. Dosage/version gates (§5) and publication gate (§6)

- **Dosage unrepresentable:** `_validate_staging_references` now rejects
  any claim type outside `CLAIM_TYPES` before any write, so a caller
  bypassing the validator with a raw `dosage` claim fails staging.
  SPL section `34068-7` remains deliberately unmapped; production check:
  0 unsupported claim types.
- **Version completeness:** a verified claim resting on a *registered*
  source with missing document hash, reference identifier, or data
  version now blocks medicine verification/publication. Legacy
  `source_id=NULL` rows remain exempt (honest legacy handling, no
  fabricated metadata).
- **Publish licence gate:** `publish_medicine` additionally requires the
  latest `publish` decision for every registered source relied on by a
  verified claim to be exactly `permitted`. `clinical_claims` was
  deliberately **not** made a verification gate: the corrected ibuprofen
  claim could legitimately re-verify while publication stays blocked.
  Verification ≠ publication remains the invariant.

Publication rehearsal: the complete gate chain passes only in the
isolated synthetic (in-memory) test environment. Against production,
`_assert_publish_licence` was exercised read-only for both medicines and
blocked each with `missing required licence scope publish for source
dailymed_spl (latest: deferred)`. `publish_medicine` was never called in
production; published medicines remain 0.

## 6. Clinical dashboard improvements (§7)

The hosted clinical review view now shows, per claim: text length with a
"possibly truncated (cap length)" warning at exactly 2,000/8,000 chars;
exact medicine verification and publication status; supersedes/superseded-by
links; **all** source documents on the medicine (reference, version, doc
hash prefix, licence/verification status, highlighted claim source) with
an incomplete-version-metadata warning; the **full** licence scope list
with unassessed scopes shown as `pending (not assessed)` and an explicit
"Publication blocked" notice while `publish` is not permitted; and related
claims classified as `supporting` / `conflicting` / `other_claim_type`
with per-claim document hash, length, and truncation flags. Backend
helpers (`_truncation_flags`, `_relation_to_selected`,
`_version_metadata_complete`) are unit-tested pure functions. No duplicate
or ambiguous decision controls were added; reviewer identity still derives
only from the session.

## 7. Tests

- New `backend/tests/test_phase424_recovery.py` (10 tests): 8,000-cap
  adapter stamps, full-section validation, dosage-bypass staging block,
  correction carry-forward + bounded re-extraction overrides, publish
  gate blocked on deferred scope, isolated complete-chain publish,
  version-metadata block, second-version supporting/conflicting recovery
  with idempotent re-ingest, conflict-kind discrimination, dashboard
  classification helpers.
- Full backend suite: **489 passed, 129 skipped**. One pre-existing flaky
  test was hardened (`test_nppa_csv_discards_price` asserted the bare
  substring `"123"` absent from a record containing a random extraction
  UUID — it collided by chance; now asserts the full price token
  `"123.45"` absent). Not a Phase 4.24 regression.
- Frontend: `oxlint` clean of errors (pre-existing
  `set-state-in-effect` warnings only), `tsc -b && vite build` pass,
  Playwright **18/18**.
- Migration manifest: PASS (22). Disposable Postgres rehearsal
  (fresh local Postgres 16 container per runbook, stopped afterwards):
  **118/118**.

## 8. Production state after this phase

| Check | Result |
|---|---|
| IN medicines / pending-unpublished / strengths / queue | 2,030 / 2,030 / 38 / 1,021 (unchanged) |
| US medicines | ASPIRIN, IBUPROFEN — `pending_review`, unpublished (unchanged) |
| US claims (active) | 11: 5 verified (incl. corrected 4,208-char side_effect), 6 new pending from second documents |
| US sources per medicine | 2 documents each (first + recovered second) |
| Licence rows / latest DailyMed scopes | 165 / store+extract `permitted`, display `permitted_with_restrictions`, reproduce/publish/clinical_claims `deferred`, identity_only pending |
| Published medicines / unsupported claim types | 0 / 0 |
| B7 tombstone `source_id` | still NULL |

## 9. Remaining limitations and recommended next phase

- The six recovered passages are pending candidates — including four
  same-type **conflicting** texts — awaiting qualified human clinical
  review; none was auto-verified or resolved. Reviewers should work them
  in the dashboard, where supporting/conflicting/truncation state is now
  explicit.
- Publication remains blocked for all DailyMed-reliant medicines until a
  `publish=permitted` decision exists; `clinical_claims`, `reproduce`,
  and `identity_only` assessments are still outstanding and must not be
  inferred from store/extract/display permission.
- Still deferred from earlier phases: identity-quality items (queue
  1,021 open), no IN claim-bearing corpus yet, EMA SmPC corpus/adapter
  not built, DailyMed adapter remains first-ingredient only.
- Operations debt unchanged: backup/PITR not yet verified; Super Admin
  password-file rotation still pending (copy to password manager, delete
  the plaintext file).
- Recommended next phase (4.25): qualified clinical review of the six
  recovered candidates (verify/reject/defer with reasons, resolving the
  four conflicting pairs explicitly), then reassess whether any medicine
  can approach the publication gate — which additionally requires the
  deferred licence scopes to be decided on a real rights basis.
