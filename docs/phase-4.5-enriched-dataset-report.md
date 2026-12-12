# Phase 4.5 — Enriched Dataset Report

Dataset: the 2,040 PIB-staged identity records from Phase 4.4
(disposable store). Enrichment produced **proposals**, not verified
corrections: no record was marked verified, published, or
human-approved by this research. Full per-record evidence is in
`backend/var/enrichment/review_queue.json`.

## Counts

| Measure | Count |
|---|---|
| Records researched | 2,040 |
| Official formulations indexed (NLEM 997 + Gujarat 1,018 + NPPA 843) | 2,858 |
| Records corroborated by ≥1 exact official-Indian match | 388 |
| Records with ≥1 proposed correction | **31** |
| Total proposals | **32** |
| — `generic_name` (parser-artifact cleanup) | 9 |
| — `strength` (missing-strength fill, single candidate) | 3 |
| — `combination_components` (official ingredient-set confirmation) | 19 |
| — `ingredient_strength:<ingredient>` (interleaved official strengths) | 1 |
| — `dosage_form` (missing-form fill) | **0** (no case met the exact name+strength single-form rule) |
| Evidence entries — `official_indian_confirmed` | 398 |
| Evidence entries — `official_international_confirmed` (WHO supplementary) | 542 |
| Evidence entries — `conflicting_sources` | 650 |
| Evidence entries — `not_found` | 1,029 |

## Proposal examples (all require human approval before any use)

| Field | Original (PIB) | Proposed | Evidence |
|---|---|---|---|
| generic_name | `Amikacin per` (S.No.29) | `Amikacin` | NLEM 2022 p.25 §6.4.1, exact name+strength match — `parser_artifact_cleanup:suspect_tail_word:per` |
| strength | null (S.No.62, Ceftazidime Injection IP family) | `2.5gm` | Gujarat EDL p.21 ItemCode.2789 — single official candidate for name+form |
| combination_components | `Calcium 500mg and Vitamin D3 250IU` (S.No.177) | `[Calcium, Vitamin D3]` | Gujarat EDL p.5 ItemCode.1287 — official ingredient-set match |
| ingredient_strength | null for one component (S.No.1302) | `200 mg` | Gujarat EDL p.6 ItemCode.1338 — interleaved component strength |

`apply_proposals` (tested) applies only
`official_indian_confirmed` proposals, appends the evidence source
rows (hash, locator, licence `unknown`), preserves the original PIB
source, and leaves the record `pending_review` with zero claims.

## Field-by-field investigation summary

- **Generic name**: exact-match corroboration for 388 records.
  9 artifact cleanups proposed (e.g. trailing `per` from wrapped
  strength denominators). 84 records carry salt/spelling-variant-only
  evidence (e.g. PIB `…Hydrochloride` vs official base name) —
  recorded, **not** auto-corrected; original spelling preserved.
- **Strength (76 missing-strength records investigated)**: only 3
  met the single-candidate rule. The rest have multiple official
  strengths (unresolved) or no official candidate. No strength was
  inferred from common usage.
- **Dosage form (152 missing-form records investigated)**: **0**
  proposals — whenever name+strength matched official formulations,
  forms were multiple or strength strings did not align exactly.
  All remain null pending review.
- **Combination medicines (671 staged combination records)**: 19
  ingredient-set confirmations proposed from official corpora
  (Gujarat interleaved format); component strengths proposed only
  where the source interleaves them (1 case). 324 records have only
  partial official overlap (conflict), 328 have no official
  combination at all (unresolved). Combinations remain single opaque
  identities; components are recorded as proposal metadata, never as
  separate medicines.
- **Unit size**: pack sizes are preserved in the Phase 4.4 source
  provenance (`reference_identifier`) but are not identity fields and
  were not enriched into records.
- **Spelling variants**: normalised keys are stored alongside
  originals in evidence; original PIB spelling is never overwritten
  by a variant match.

## International-only confirmations (supplementary, jurisdiction-labelled)

| Source | Coverage |
|---|---|
| WHO EML 2025 full text | 407 records with supplementary presence evidence |
| EMA (EU) INN/active-substance index (2,806 names) | 172 of 1,378 PIB ingredients present; 145 without Indian confirmation |
| US DailyMed API (20 sampled no-Indian-match ingredients) | 9 with ≥1 label-index row (substring-search caveat; includes 1 artifact partial match) |
| UK emc (8 sampled) | 2 with products (benzoyl peroxide 21; 1 partial artifact match) |
| Canada DPD | Portal assessed; not queried at scale — 0 evidence entries |

International evidence changed **no** Indian field. Records whose
only support is international remain `not_found` for Indian purposes.

## Verified vs proposed (kept strictly separate)

- **Verified**: nothing in this phase. No record gained verified
  status, a verified source, or a verified claim.
- **Officially corroborated (evidence recorded)**: 388 records.
- **Proposed corrections awaiting human approval**: 32 proposals
  across 31 records.
- **Conflicting**: 536 records. **Unresolved**: 1,143 records.
