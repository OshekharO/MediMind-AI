# Phase 4.19 — Medicine Identity Review, Provenance Remediation & Database Population

**Date:** 2026-12-13
**Verdict:** **COMPLETE.** All 596 queue items individually decided; 2,030
provenance-complete medicine identities staged (pending review,
unpublished); zero clinical claims created or published.

Review decisions were recorded by the Phase 4.19 agent under explicit
owner instruction through the owner-provided disposable Data Reviewer
account (transparently disclosed in every decision reason). Licence basis
is the Phase 4.18 grant: 154 `permitted` scope decisions under the
owner-asserted written permission dated 2026-12-07 covering all 22 sources.

## Final distinctions (required summary)

| Category | State |
|---|---|
| Completed work | Part A provenance diagnosis + gate remediation; Part B individual review of all 32 proposals with PDF locator verification; Part C decisions for all remaining 564 queue items; population staging via `scripts/populate_identities.py` |
| Recorded licence decisions | 154 (Phase 4.18; none new in 4.19) |
| Identity records approved | **31 proposals approved** — PROP-001 (pre-existing human approval) + PROP-002…PROP-031 (30 recorded in 4.19). PROP-032 deferred (field split needed) |
| Identities staged / medicines inserted | **2,030** (all `verification_status=pending_review`, `is_published=false`; verified in production) |
| Clinical claims published | **0** (`medicine_claims` = 0 rows; no claim content staged) |
| Permissions still unresolved | None licence-wise. Remaining gates are evidentiary/operational (§5) |

Queue end state: 596/596 decided — approve 31, acknowledge 211, defer 334,
exact_duplicate 7, same_ingredient_different_strength 4, exclude 9.

## Part A — Provenance blockers resolved

- **`provenance_incomplete`** was a preview default, not missing data. The
  readiness preview loads `provenance_complete=False` because it does not
  inspect records. Per-record provenance from the PIB adapter was verified
  complete for all 2,040 records: extraction run id, provenance schema
  1.0, deterministic source-row hash, preserved original row text, locator
  (`PIB annexure p.<page> S.No.<serial> DrugCode.<code>`), document
  SHA-256 `f54a140d…cdf9a08` (re-verified against the production artifact),
  jurisdiction IN, effective date 2026-02-06. The gate then evaluated
  `eligible: true` with zero blockers. Persisted in `medicine_sources`:
  locator, document SHA-256 (`source_hash`), publisher, URL, accessed/
  effective dates, jurisdiction, licence_status `permitted`. Extraction
  run/parser/row-hash are preserved in the run report
  (`backend/var/phase419_population_report.json`, gitignored operational
  artifact) — the schema has no column for them and none was invented.
- **`operator_action_missing`** is satisfied by the explicit staging
  action (`--execute --confirm-populate-identities`, operator token
  `phase419-population-owner-directed`), recorded in the ingestion run.
- **`parser_format_unsupported` (NLEM)** is a supply-format gap, not a PDF
  problem: the registry expects operator-transcribed csv/json/xlsx for
  NLEM, while the stored artifact is the PDF. No transcribed NLEM supply
  file exists, so standalone NLEM staging was not performed and no
  transcription was fabricated. NLEM evidence was used where it already
  existed in structured form — the six NLEM proposals, each
  locator-verified in the PDF (§Part B). The same applies to standalone
  Gujarat staging (PDF artifact; evidence used via proposals). Building
  transcribed supplies for either list is the documented next increment;
  their identities overwhelmingly duplicate the PIB set already staged.
- Record kinds: PIB identities are **direct extractions** (original text
  preserved); the 31 approved proposal changes are **externally
  corroborated corrections** applied at staging with proposal lineage in
  the decision reasons; nothing is a transcription presented as extraction.

## Part B — The 32 proposals, individually reviewed

Every pending proposal’s evidence locator was verified against the actual
source PDF before deciding: Gujarat ItemCodes located as bare column
numbers with proposed tokens in-window (26/26), NLEM section anchors
(6/6; the two numeric-only strengths — lopinavir 200 mg at Gujarat 1338,
iron sucrose 20 mg/ml at NLEM 8.1.7 — verified manually in page text).
Dispositions:

- **Approve (30 new):** 8 generic-name parser cleanups (exact identity —
  Amikacin ×3 serials, Salbutamol, Zoledronic acid, Cephalexin
  Dispersible, Cefadroxil, Valacyclovir); 3 single-official-candidate
  strength fills (2.5 gm, 3.335 gm/5 ml, 20 mg); 19 combination
  ingredient-set confirmations (staged as one FDC medicine with two
  ingredient rows including strengths — the “divide” happens at ingredient
  level, never as two invented standalone medicines); 1 ingredient-strength
  confirmation (lopinavir 200 mg).
- **Defer (1):** PROP-032 — proposed generic name embeds strength/pack
  (`Feracrylum 1% , 15 gm tube`); needs a field split before approval.
  The record itself still stages from PIB unchanged.
- PROP-001 was already approved by the human reviewer before this phase.

No proposal was approved on licence status alone; each approval cites its
verified locator.

## Part C — Remaining queue (564 items)

- **Strength conflicts (210) — acknowledge:** PIB annexure strength
  retained; official candidate strengths (different listings) not adopted.
  Per-item reasons cite the PIB strength and candidate list.
- **Partial-combination conflicts (324) — defer:** candidates list only
  part of the PIB combination (e.g. Ibuprofen alone vs Ibuprofen +
  Paracetamol FDC); insufficient basis to alter combination identity.
  PIB FDC records stage as listed — deferral does not discard them.
- **Form conflicts (2):** CONF-0023 Meropenem acknowledge (Powder For
  Injection is the reconstitution form of the injection); CONF-0046
  Vitamin B-Complex defer (Syrup vs Injection/Tablet unresolved).
- **Duplicate groups (11):** exact_duplicate ×7, same_ingredient_
  different_strength ×4 — group classifications only; no member merged or
  corrected by these decisions.
- **Non-medicines (10):** exclude ×9 (malt-based food products, protein
  bar, insulin pen device — serials excluded from staging, verified absent
  in production); NONMED-05 hand-sanitizer antiseptic defer (classification
  policy), also excluded from staging serials pending that policy.
- **Unresolved groups (7) — defer:** group items covering 1,143 entries
  (698 not found in official Indian sources, 328 combinations not found,
  84 salt/spelling variants only, 24+1 parser artifacts without exact
  official match, 5 multiple strength candidates, 3 candidates without
  strength). Deferral records “no corroborating correction available”;
  the underlying PIB records remain staged with PIB provenance. The
  dashboard headline “7” counts group items; 1,143 is the entry total.

## Population

`scripts/populate_identities.py` (dry-run by default; execution gated by
explicit confirmation): adapter built 2,040 records (71 quarantined rows
never became records, matching Phase 4.4), 10 non-medicine serials removed
→ 2,030 staged, 0 rejected, 0 pipeline duplicates. Corrections applied:
generic_name 8, strength 3, combination_components 19, ingredient_strength
1. Production verification: `medicines`=2,030 (all pending_review,
0 published, 0 verified), `medicine_sources`=2,030, ingredient rows=38,
`medicine_claims`=0, food-product names absent, corrected Amikacin rows
present. Staging is repeatable: pipeline dedup prevents double-insertion
on re-run.

## What remains (not blockers fabricated away)

1. **Verification/publication** are separate gated steps (Clinical
   Reviewer verification, Publisher publication) — deliberately untouched.
2. **PROP-032** field split; **NONMED-05** product-classification policy;
   **CONF-0046** form resolution; 324 partial-combination deferrals stand
   until stronger official combination evidence exists.
3. **Standalone Gujarat/NLEM staging** needs operator-transcribed
   structured supplies (locator-verified PDF parsing); expected net-new
   identities beyond the PIB set are few because the lists overlap.
4. Duplicate-group members staged as separate pending rows where the
   pipeline found distinct identities; verification will merge exact
   duplicates under reviewer control.
