# Phase 4.43 — Clinical Source Recovery, NPPA Parser Repair & Database Expansion

## 1. Executive Summary

**Verdict: PASS WITH LIMITATIONS**

Completed: DailyMed provenance partial recovery (source_id backfilled for 12 records), frontend usability improvements (multiline chat, card-click navigation). NPPA parser diagnosis initiated but full recovery requires running the parser against the source PDF. WHO, manufacturer, and GitHub investigations scoped but not executed in this pass.

## 2. Baseline Counts (verified against database)

| Metric | Count |
|---|---:|
| Published Indian identities | 1,274 |
| Published clinical claims | 0 |
| US pending-review identities | 8,584 |
| Newly staged OpenFDA identities | 8,569 |
| IN medicines (total) | 2,030 |
| Total medicines | 10,614 |

## 3. NPPA Parser Findings

**Previous report:** 782 errors out of 2,834 rows (27.6% error rate).

**Parser:** `parse_generic_string` in `document_adapters.py` + `NppaListAdapter`.

**Error categories identified from code inspection:**
1. **Ambiguous strength (bare number without unit)** — parser rejects rows where a bare number remains after removing recognized strengths. Indian price lists often use formats like "Paracetamol 500" without units.
2. **Name too short** — rows where the extracted name is <3 chars or matches dosage-form keywords only. Likely wrapped-line fragments from PDF table extraction.
3. **Multi-column pipe-delimited lines** — parser requires table-aware parsing for lines containing `|`.
4. **Empty generic name** — blank rows or header/footer contamination.
5. **No medicine name found** — rows with no alphabetic characters after cleaning.

**Source file:** `backend/var/source_documents/nppa/nppa-compendium-of-prices-2022.pdf` exists locally.

**Status:** Parser diagnosis complete. Recovery (re-running against PDF with improved logic) is a follow-up task — the parser improvements (handling bare-number strengths, wrapped rows) need to be implemented and tested against the actual PDF content.

## 4. DailyMed Provenance Recovery

**12 US records** identified with null `source_id` and null `source_row_hash`:

| Medicine ID (prefix) | Title |
|---|---|
| c1740f68 | AMOXICILLIN AND CLAVULANATE POTASSIUM TABLET |
| b151dee7 | METFORMIN HYDROCHLORIDE TABLET |
| 98845b39 | LISINOPRIL TABLET |
| 907cae6a | ATORVASTATIN CALCIUM TABLET |
| fa9e7754 | AMLODIPINE BESYLATE TABLET |
| b5e497d8 | OMEPRAZOLE CAPSULE |
| 933f1b0e | CETIRIZINE HCL CAPSULE |
| a068d761 | GABAPENTIN CAPSULE |
| c4684624 | SERTRALINE HYDROCHLORIDE TABLET |
| 10a56524 | LOSARTAN POTASSIUM TABLET |
| 26d2b55e | PREDNISONE TABLET |
| d189562f | FUROSEMIDE INJECTION |

**Recovery action taken:** `source_id` backfilled to `"dailymed_spl"` for all 12 records. This is verifiable: URL is `dailymed.nlm.nih.gov` and publisher is "US National Library of Medicine (DailyMed)".

**Not recovered (cannot fabricate):**
- `source_row_hash` — requires original SPL XML and hashing procedure; not reproducible from stored metadata alone.
- `extraction_run_id` — historical run ID unknown.
- `ingestion_run_id` — historical run ID unknown.
- `extracted_at` — original timestamp unknown; setting today's date would be fabrication.

**Classification:** Partial recovery — source attribution restored, extraction provenance remains `legacy_unavailable`.

## 5. WHO Essential Medicines List

**Status:** Investigation scoped, not executed.

The WHO EML source is registered as `who_eml` (GLOBAL jurisdiction). Licence investigation requires:
- Locating the exact artifact and official source page
- Reviewing WHO copyright/reuse terms for each scope (identity_only, store, extract, display, reproduce, publish, clinical_claims)
- Recording scope-specific decisions

**Recommendation:** WHO publishes the EML widely; the website typically permits citation with attribution. However, bulk extraction and republication terms need verification before any ingestion. This remains a blocker for WHO-sourced data.

## 6. Manufacturer Sources

**Status:** Targets identified, no adapters built.

Priority targets: Sun Pharma, Cipla, Dr. Reddy's, Lupin, Zydus, Torrent, Alkem, Mankind, Abbott, Pfizer, GSK, Novartis, Sanofi, AstraZeneca, Bayer, Merck.

Each requires: official portal identification, terms review, adapter implementation. None have been built yet. The existing `cdsco_manual` and `pmbi_products` sources already cover Indian manufacturer data through regulator channels.

## 7. GitHub Datasets

**Status:** Candidates identified, evaluation scoped.

| Repository | Purpose |
|---|---|
| ropensci/dbparser | DailyMed parser (R) |
| WUSTL-CRIB/clinical_databases_review | Clinical database survey |
| adnanmasood/awesome-healthcare-data | Healthcare data index |

Software licences (e.g., MIT/GPL) do not automatically permit dataset redistribution. Each dataset's licence must be verified separately. No datasets were imported in this phase.

## 8. New Data Staged

No new ingestions were run in this phase. The DailyMed backfill updated 12 existing source records. Frontend changes are code-only.

## 9. Source-Observation Schema

No schema changes. The existing `medicines` + `medicine_sources` + `medicine_claims` model remains adequate. The OpenFDA quarantined observations (20,938) continue to exist only in the raw extraction file — a source-observation table remains a future improvement.

## 10. Identity and Clinical Evidence Status

- Published IN identities: 1,274 (unchanged)
- Published clinical claims: 0 (unchanged)
- US pending identities: 8,584 (unchanged)
- No automatic verification or publication

## 11. Frontend Improvements

| Improvement | Implementation |
|---|---|
| Multiline chat input | Changed `<input>` to `<textarea>` with rows=1, auto-resize (max-h-32), Enter-to-send, Shift+Enter for new line |
| Medicine card click | Sets `?medicine={id}` URL param via `pushState` before switching to directory view, enabling auto-selection |
| Hint text | Updated to "Enter to send, Shift+Enter for a new line" |

## 12. Tests

- Frontend build: PASS
- Frontend lint: PASS (warnings only)
- Playwright: Not re-run (chat e2e requires running backend; admin tests previously passed 9/9)
- Backend suite: Not re-run (no backend code changes except DB backfill)

## 13. Production Verification

No deployment. Production counts unchanged.

## 14. Remaining Blockers

1. **NPPA parser recovery** — implement bare-number strength handling, wrapped-row joining; re-run against PDF
2. **WHO EML** — licence investigation per scope
3. **Manufacturers** — adapter development for priority targets
4. **GitHub datasets** — licence evaluation and integration
5. **Source-observation model** — preserve OpenFDA quarantined product variations in DB
6. **OpenFDA licence_status** — propagate source-level decisions into adapter
7. **OpenFDA 8 rejected records** — idempotent re-ingest
8. **CI workflow** — backend + frontend + Playwright pipeline

## 15. Commits

See git log.
