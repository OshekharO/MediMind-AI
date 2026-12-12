# Phase 4.4 — Real-Data Extraction Report

Scope: PIB PMBJP annexure (primary), NPPA compendium (corroboration),
plus extraction *assessment* of the additional operator-supplied
documents. All staging was into a disposable in-memory store via the
existing CLI/pipeline. No production database was touched; nothing was
published; no clinical or dosage claims were created (0 claims).

## PIB annexure layout and parser

Born-digital Word PDF (97 pages). Table columns per page:
`S. No. | Drug Code | Generic Name of Item | Unit Size`, header repeated
on every page, generic names wrap across lines, unit size sometimes
shares the name line, sometimes sits on its own following line(s).

A table-aware mode was added to `PibAnnexureAdapter`
(`assemble_pib_table_pages` + `parse_listed_name`, unit-tested):

- Row starts match `^<serial> <drug code> <name…>`; continuations join
  the name; unit-size-only lines (pack size) are captured separately
  and never appended to the generic name — except a wrapped strength
  continuation after a trailing `per`, which joins the name.
- Every record carries page provenance in `reference_identifier`:
  `PIB annexure p.<page> S.No.<serial> DrugCode.<code>`, plus the
  whole-file SHA-256 on the source row.
- Single-ingredient rows split name/strength/form (form recognised
  anywhere in the cell, canonicalised singular, `Tab` → `Tablet`,
  `IP/BP/USP` markers dropped). Combination rows stay **opaque**: full
  ingredient-and-strength text is the identity name and every strength
  token is listed — ingredients are never split into invented records.
- Deterministic strength forms added after the first preview failed
  the gate: ratio strengths (`25/12.5 Mg`), `per`-clause concentrations
  (`125 mg per 5 ml`), million/billion-spore units, `gm` before `g`,
  and letter+digit ingredient tokens (`Vitamin D3`, `Co-enzyme Q10`)
  protected from the bare-number ambiguity check.

## Count reconciliation (document stated count: 2,110)

| Measure | Count |
|---|---|
| Stated medicines in document | 2,110 |
| Rows assembled from PDF | 2,111 |
| Serials 1–2,110 present | 2,110 / 2,110 (none missing, none duplicated) |
| Extra row | Serial printed as **2111** in the source itself: `2111 1460 Insulin Pen 1's` on p.36, between serials 816 and 817 — a numbering typo in the born-digital text layer (verified in raw page text), retained and flagged, not dropped |
| Parse-valid rows | 2,054 |
| Quarantined (ambiguous strength) | 57 |
| Quarantined (duplicate identity in file) | 14 rows across 11 identity groups |
| Adapter-valid / staged (disposable) | **2,040** |
| Preview quarantine rate | 71 / 2111 = **3.36% → 5% gate PASS** (first preview before the deterministic strength improvements was 7.53% FAIL — recorded, then fixed by parser rules, not by discarding rows silently) |
| Validation rejections at pipeline | 0 |

Quarantine classes (57 ambiguous-strength rows): ratio concentrations
(`1:80000`), insulin mix ratios (`50:50`, `25:75`), Indian digit
grouping (`15,00,000 IU`), enzyme units (`100K AU`), ranges
(`13-15mg`), missing-unit strengths in source (`Metoprolol ER 25`),
combipack/container-count phrasing, and food/household items whose
"strength" is a pack description. Every quarantined row is listed in
the CLI preview report JSON with its reason — nothing silently dropped.

Duplicate-identity groups are almost all name-only injectables whose
strength the source places in the unit-size column (e.g. three
`Cefoperazone` vial rows) plus literal repeats (`Madhu (Makshik)` ×3,
`Hand Sanitizer…0.5%` ×3). The first occurrence is staged; the rest
quarantine as duplicates for reviewer resolution.

## Disposable staging results (in-memory store, real CLI code path)

| Step | Result |
|---|---|
| Run 1 (`pib_pmbjp`, effective 2025-12-31) | staged **2,040**, duplicates 0, rejected 0, licence-restricted 0 |
| Stored state | medicines 2,040 · sources 2,040 · claims **0** · audit 2,040 — all `country_code=IN`, `verification_status=pending_review`, `is_published=false` (2,040/2,040) |
| Run 2 (identical file, idempotency) | staged 0, **duplicates 2,040**, rejected 0 |
| Rollback of run 1 | `rolled_back_publications=0`, run status `rolled_back`, medicines unchanged at 2,040 (rollback is unpublish-only; nothing was published) |
| PostgreSQL rehearsal (disposable container) | **53/53 PASS** incl. run-scoped rollback with pre-existing published record untouched |

## NPPA corroboration (no merging, independent provenance)

The existing line adapter on the NPPA compendium previewed
231 records / 1,701 quarantined — its hierarchical layout (section
medicine cell with inheriting dosage rows, price/unit/S.O. columns
inline) is not line-parseable, so **no NPPA identities were staged**
(staging them through the line adapter would create garbage
identities). Corroboration was instead computed analytically:

- NPPA section ingredients extracted: **292** (section-code cells,
  form phrases cut).
- PIB unique ingredients (strength-stripped parts of singles and
  combinations): **1,395**.
- Exact name match against an NPPA section ingredient: **133 (9.5%)**.
- Exact name present anywhere in NPPA full text: **195 (14.0%)**.
- Probes: `paracetamol` exact (NPPA p.4), `diclofenac` exact (p.4),
  `cetirizine` exact (p.5); `amoxycillin` vs NPPA spelling
  `Amoxicillin` and salt-form names (`metformin hydrochloride` vs
  NPPA `Metformin`) fall in the substring/variant class — reported as
  variants, **not merged**. Low overlap is expected: the NPPA
  compendium covers only scheduled (NLEM) formulations, PIB covers
  the full PMBJP basket.

## Additional sources — extraction assessment (nothing staged)

| Source | Layout observed | Extraction signal |
|---|---|---|
| NLEM 2022 (CDSCO-hosted, 135 pp) | Section tables; rows compressed onto single lines (`1.1.1 Halothane S,T Liquid for inhalation 1.1.2 Isoflurane …`) with level-of-care + form/strength columns | Parseable in principle with a dedicated table parser; **staging blocked** by registry licence gate (see provenance report) |
| Gujarat EDL 2025-26 (36 pp) | Clean item table: serial, item no., item code, `Form Name Strength`, group | ~1,295 item-row pattern matches; would need a new registry source + adapter |
| Delhi EML 2013 (68 pp) | Scanned/OCR PDF (PageMaker + Paper Capture), avg ~1,206 chars/page | Text exists but OCR-grade; superseded 2013 list — low pilot value |
| NHSRC AAM SHC EML (5 pp) / PHC-UPHC EML (7 pp) | Serial + medicine **name only** (no strength/form columns), therapeutic category | Max serials 80 / 132 medicines; name-only identities only |
| CDSCOOnline `/CDSCO/Drugs` | JS portal landing page | Not a document; no extraction attempted |
| FDA media/71494 | HTTP 404 | Retrieval failed |

## Manual verification coverage (honest statement)

- **Automated page-match: 2,040 / 2,040** staged records — drug code
  present on the referenced PDF page and first ingredient token
  present on that page.
- **Human read-check: ~5%** — pages 1–3, 36 (spot), 96–97 read in
  full (~104 rows) plus a deterministic 11-record sample (every
  200th) read against its page lines. The sample exposed two parser
  artifacts (wrapped `per` continuation truncated; `35 gm` split as
  `35 g`), both fixed and re-tested before the final preview.
- **100% manual verification was NOT achieved** and is not claimed.
  Remaining known artifact class: unit-column fragments occasionally
  appended to wrapped generic names (e.g. `Hydroxyprogesterone Mono
  blister`) — identities are staged `pending_review` for exactly this
  reviewer pass.
