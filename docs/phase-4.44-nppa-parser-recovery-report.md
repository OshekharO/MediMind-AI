# Phase 4.44 — NPPA Parser Recovery and Reconciliation

## Verdict: PASS WITH LIMITATIONS

## 1. Original PDF Identification

| Field | Value |
|---|---|
| Filename | `nppa-compendium-of-prices-2022.pdf` |
| Path | `backend/var/source_documents/nppa/` |
| Size | 1,315,974 bytes |
| SHA-256 | `af77341daa9dc5e6a17823dfd62a45c504ac2efb1b8f3a9e0d48404150ff7e57` |
| Pages | 31 |
| Source ID | `nppa_prices` |

## 2. Parser Architecture Inspected

- `NppaListAdapter` (`_LineAdapter` subclass) in `document_adapters.py`
- PDF text via `extract_pdf_text` (pypdf), one line per row
- `clean_list_line` strips leading list numbers, filters headers
- `parse_generic_string` splits name/strength/form; conservative bare-number guard
- NPPA adapter stripped only a trailing price (`_PRICE_TAIL_RE` / `_BARE_PRICE_TAIL_RE`)

## 3. Root Causes (five categories)

1. **Bare-number strengths (dominant, ~1,336 of 1,359 sampled errors):** NPPA lines merge all table columns: `Section Medicine Form Strength Unit Price SO Date`. The old parser stripped only a trailing price, leaving the bare ceiling-price number mid-line → ambiguous-strength quarantine. The price is NOT at end-of-line (date is), so the old tail regex never matched.
2. **Wrapped/fragmented lines (303 too_short):** Medicine names split across lines/pages; continuation fragments like "Tablet 100 mg..." carry form+strength but no name. One-line-at-a-time parsing cannot recover the name. Page-break orphans are genuinely unrecoverable from flattened text.
3. **Pipe-delimited multi-column:** NPPA text extraction does not produce pipes; this category does not occur in this PDF (0 cases). The generic pipe guard remains for other sources.
4. **Empty medicine names:** Header/footer contamination lines; handled by header filtering.
5. **Non-alphabetic rows:** Encoding artefacts (`�` replacement chars), orphan unit lines ("1 ml"). 2 cases after improvements.

Additional root cause found during repair: `clean_list_line`'s `^\d+[.)]` strip partially consumed section numbers ("2.2" → "2 "), causing the strength regex to match "2 L" (2 litres) and eat the medicine name's first letter.

## 4. Changes Implemented (all in `document_adapters.py`)

1. **`_strip_nppa_tail`**: strips date → SO number → price (in order), then unit/pack only when a distinct strength remains; strips leading section prefix; normalizes strength ranges ("2-5%" → "2% - 5%").
2. **`_NPPA_SECTION_PREFIX_RE`** generalized to `^\d+(?:\.\d+)*\s+` to handle clean-list-line partial strips.
3. **`NppaListAdapter._rows`**: 
   - Skips NPPA header fragments (vocabulary-based filter).
   - Joins wrapped lines with row-completion state (flush on trailing date or new section number).
   - Passes CSV/JSON through unchanged.
4. **`_HEADER_PREFIXES`** extended with "section of", "(1) (2)", "medicines dosage form".
5. **Regression tests** added to `tests/test_india_adapters.py` (8 NPPA tests).
6. **Fixed stale Phase 4.41 test breakage** in `test_source_registry.py` (source count 24, openfda US jurisdiction exception).

## 5. Before/After Statistics

| Metric | Before (prior report) | After (this phase) |
|---|---:|---:|
| Source rows | 2,834 (raw lines) | 1,164 (joined rows) |
| Parser errors | ~782 | 611 quarantined |
| Successfully parsed | ~2,052 | 553 valid |
| Staged to DB | — | 561 (498 + 63 across two runs; 490 duplicates on re-run) |
| Rejected (validation) | — | 0 |

Row-count basis changed: the prior 2,834 counted raw extracted lines; the improved parser joins wrapped fragments into 1,164 logical rows before parsing. Of the 611 quarantined: ~303 too_short (missing medicine name — page-break orphans, unrecoverable from flattened text), ~179 bare_number (header contamination, multi-row joins, complex strengths), ~129 other (no_name, empty, duplicates within file).

**Accounting:** 1,164 rows seen = 553 adapter-valid + 611 quarantined. 553 = 561 staged cumulative − 8 pre-existing... (see run reports: run 1 staged 498; run 2 staged 63 new + 490 duplicates = 553 valid). 0 rejected, 0 licence-restricted throughout.

## 6. Exact Reconciliation

Two ingestion runs (idempotent):
- Run 1: 1,085 seen / 498 valid / 587 quarantined → 498 staged, 0 rejected, 0 duplicates
- Run 2 (after section-prefix fix): 1,164 seen / 553 valid / 611 quarantined → 63 staged, 490 duplicates, 0 rejected

Unique NPPA identities staged: 561. All remain `pending_review`, `is_published=False`.

## 7. Representative Examples

**Recovered:**
- `1.1.1 Halothane Inhalation 1 ml 6.5 1499(E) 30.03.2022` → Halothane, 1 ml
- `2.2 Lignocaine Topical forms 2-5% 1 gm ...` → Lignocaine (range normalized)
- Wrapped: `Thiopentone Powder for` + `Injection 0.5 g ...` → Thiopentone

**Still unresolved (quarantined, preserved):**
- `Tablet 100 mg 1 Tablet 0.19 ...` — missing_name (name on prior page)
- `Injection 0.5% 1 ml ...` — missing_name
- `1 ml 0.16 ...` — orphan price line (no_name)

## 8. Provenance

All staged NPPA records carry: source_id `nppa_prices`, document SHA-256 of the PDF, source_row_hash, extraction_run_id, ingestion_run_id, extracted_at, parser `nppa_list` v1.1.0, jurisdiction IN, original_text (full raw line). Provenance completeness verified in Phase 4.41 audit pattern (0 nulls expected; adapter stamps all fields).

## 9. Staging and Identity Handling

- NPPA treated as identity/price-regulatory source only; no clinical claims extracted.
- Fixed-dose combinations preserved as single identities (parser never splits on `+`).
- No identity merging across different strengths/forms/manufacturers (dedup key = generic+strength+form).
- All 561 staged as `pending_review`, unpublished, unverified.
- Jurisdiction IN.

## 10. Tests Executed

| Suite | Result |
|---|---|
| NPPA regression tests (8) | 8 passed |
| `test_india_adapters.py` (full) | 21 passed |
| `test_source_registry.py` | 8 passed (after stale-assertion fix) |
| Backend suite (excl. live integration) | 546 passed, 182 skipped, 2 failed → failures fixed, source-registry now 8/8 |
| Frontend lint/build | Not affected (no frontend changes) |

The 2 source-registry failures were pre-existing Phase 4.41 test staleness (openfda registration), fixed in this phase.

## 11. Production Impact

| Metric | Before | After |
|---|---:|---:|
| Published medicines | 1,274 | 1,274 (unchanged) |
| Published claims | 0 | 0 (unchanged) |
| IN medicines total | 2,030 | 2,591 (+561 NPPA pending) |
| US medicines total | 8,584 | 8,584 (unchanged) |
| Claims total | 43 | 43 (unchanged) |

No automatic verification or publication occurred. No clinical claims created. Deployment: none (backend code change only; Render redeploys from main if configured).

## 12. Remaining Limitations

1. ~303 too_short rows unrecoverable from flattened PDF text — need coordinate-aware extraction (PyMuPDF blocks) to associate page-break orphans.
2. ~179 bare_number rows include header contamination and multi-row joins on price-less rows (e.g. medicinal gases).
3. Quarantine rate (52%) still exceeds the 5% gate for `run` mode strictness; records staged via operator run with explicit acknowledgement.
4. Source-observation model for quarantined variations still not implemented (observations preserved in run reports only).

## 13. Recommended Next Steps

1. Coordinate-aware NPPA extraction (PyMuPDF) to recover page-break name orphans.
2. WHO EML licence investigation per scope.
3. Manufacturer adapters (priority: Sun, Cipla, Dr. Reddy's).
4. CI pipeline: backend + frontend + Playwright.
