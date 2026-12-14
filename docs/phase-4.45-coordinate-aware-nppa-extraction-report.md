# Phase 4.45 — Coordinate-Aware NPPA PDF Extraction and Orphan Recovery

## Verdict: PASS WITH LIMITATIONS

## 1. PDF Checksum Verification

| Field | Value |
|---|---|
| File | `nppa-compendium-of-prices-2022.pdf` |
| Size | 1,315,974 bytes |
| SHA-256 (computed) | `af77341daa9dc5e6a17823dfd62a45c504ac2efb1b8f3a9e0d48404150ff7e57` |
| SHA-256 (recorded Phase 4.44) | `af77341daa9dc5e6a17823dfd62a45c504ac2efb1b8f3a9e0d48404150ff7e57` |
| Match | ✅ Verified identical |

## 2. Coordinate Extraction Approach

New module `backend/app/ingestion/nppa_layout.py` (PyMuPDF `get_text("words")`):

1. **Column detection per page** from header-row words ("Medicines", "Dosage", "Unit/Pack", "Ceiling", "S.O.", "Date"), shifted left (data starts left of header text: names at x≈94 under "Medicines" x≈122; form data at x≈191 under "Dosage" x≈198), validated against defaults (name 90, form 188, unit 300, price 362, SO 428, date 478) with ±45pt acceptance. Ordering enforced.
2. **Visual lines** grouped by y-band (4pt), words sorted by x.
3. **Column split** → section | name | form | unit | price | SO | date.
4. **Name carry-forward**: NPPA prints section+name only on a medicine group's first row; later form/strength variants leave those columns blank. Rows with form text but no name inherit the current group name (`recovered`). A section-numbered row without a name resets the group to None — never inherited (`missing_identity`). Carry-forward crosses page boundaries only within a continuing group (no intervening section).
5. **Preamble skip**: lines above the header band (y < header_top) ignored (cover/disclaimer pages).
6. **Heading skip**: name-only rows (no form/unit/price) are section titles — confirmed non-data, not emitted.
7. **Annotation quarantine**: long prose form text (≥5 words, no digit, no price) → `annotation` outcome, preserved but never staged (e.g. "All licenced oral liquid dosage forms and strengths").
8. **Paren-join**: rows with unbalanced "(" (split fixed-dose combinations) merge the next row's text.

Columns: section x<90, name 90–188, form 188–300, unit 300–362, price 362–428, SO 428–478, date 478+. Defaults validated on pages 3–4; per-page header detection adapts where the layout shifts. `pymupdf>=1.24` added to `requirements.txt`; graceful `None` fallback to flattened v1.1.0 when unavailable.

## 3. Page-Break Orphan Investigation

Phase 4.44 flattened orphans (~303 too_short) arose because variant rows (Capsule/Injection/Tablet of the same medicine) carry no name in flattened text. Coordinate analysis confirmed the name IS present in the PDF — on the group's first row, often the previous page. Carry-forward recovers these associations unambiguously (no intervening section number).

**Recovered examples (page 4, previously orphaned):**
- `Diclofenac Capsule 50 mg`, `Diclofenac Injection 25 mg/ml` (group: 2.1.2)
- `Ibuprofen Capsule 200 mg`, `Tablet 400 mg`, `Oral liquid 100 mg/5 ml` (group: 2.1.3)
- `Mefenamic acid …`, `Paracetamol …` variant rows across strengths/forms

**Still unresolved:** 136 `missing_identity` (new section with no name on row, or group with no prior name — genuinely absent in source; retained quarantined) + 111 `no_name_fragment` (price/unit-only lines, footnote continuations such as the Oxygen gas note).

## 4. Bare-Number Re-evaluation

Column position resolves most Phase 4.44 bare_number cases: the ceiling-price number now lands in the price column and is discarded by design. Remaining 162 `bare_number` quarantines are mostly ratio strengths (`1:200000` adrenaline dilutions) and complex combination strings where the shared strength regex cannot tokenize safely — kept quarantined with reason rather than guessed. Medicinal gases (Oxygen, Nitrous oxide) parse as legitimate price-less identities.

## 5. Before/After Statistics

Denominators differ and are stated explicitly:

| Metric | Phase 4.44 (flattened) | Phase 4.45 (coordinate) |
|---|---:|---:|
| Denominator | 1,164 joined text rows | 1,554 visual-line rows |
| Adapter valid | 553 | 922 |
| Quarantined | 611 | 632 (186 dup-identity, 162 bare_number, 136 missing_identity, 111 no_name_fragment, 37 annotation) |
| Staged (run) | 561 cumulative | +716 new |
| Rejected | 0 | 0 |

## 6. Exact Reconciliation (Phase 4.45 run)

1,554 seen = 922 valid + 632 quarantined.
922 valid = 716 newly staged + 206 idempotent duplicates + 0 rejected.
Unique NPPA identities in DB: 561 (flattened baseline, preserved) + 716 (coordinate recovery) = **1,277**, all `pending_review`, unpublished.

Orphan recovery: ~303 flattened too_short orphans → coordinate path recovered the named majority (793 `recovered` rows in standalone extraction; 716 net-new staged identities). Remaining layout-quarantined: 136 missing_identity + 111 no_name_fragment. Bare-number: 179 → 162 (column-aware classification; remainder are ratio/complex strengths kept quarantined).

## 7. Provenance

Every staged record retains source_id `nppa_prices`, PDF SHA-256, source_row_hash, extraction/ingestion run IDs, timestamps, parser `nppa_list` (coordinate rows stamp via existing `_identity_record` with `_raw` original text), jurisdiction IN. Schema has no page/coordinate columns — page numbers and outcome hints are preserved in the ingestion run reports; documenting this gap (smallest compatible addition would be a JSONB `extraction_meta` on medicine_sources) without an unrelated migration.

## 8. Database and Staging Impact

No migrations. Idempotent: re-run resolved 206 duplicates, created none twice. Previous 561 flattened identities untouched (206 re-derived identically; 355 not re-derived this run but remain staged — no deletion). Fixed-dose combinations preserved as single identities; no splitting. No clinical claims created. Published counts unchanged (below).

## 9. Tests

| Suite | Result |
|---|---|
| New Phase 4.45 tests (5) | 5 passed |
| `test_india_adapters.py` (full) | 26 passed |
| Backend suite (excl. live integration) | 553 passed, 182 skipped, 0 failed |
| Frontend lint/build | Not applicable (no frontend changes) |

Skipped tests are live DB/network integration tests, explicitly excluded — not counted as passed.

## 10. Production Impact

| Metric | Before | After |
|---|---:|---:|
| Published medicines | 1,274 | 1,274 (unchanged) |
| Published claims | 0 | 0 (unchanged) |
| IN medicines total | 2,591 | 3,307 (+716) |
| IN pending review | 1,317 | 2,033 |
| US medicines total | 8,584 | 8,584 (unchanged) |

No deployment performed. No automatic verification/publication. No clinical claims created.

## 11. Remaining Limitations

1. 136 missing_identity + 111 no_name_fragment rows remain quarantined — names genuinely absent from source layout (or footnote continuations); correctly unresolved.
2. 162 bare_number rows (ratio strengths like 1:200000, complex combinations) need shared-regex extension — deferred to avoid affecting other adapters.
3. Page/coordinate metadata not stored in DB schema (run reports only).
4. 37 annotation rows quarantined by heuristic (≥5-word digit-free prose) — conservative by design.
5. Flattened-path identities (355) not re-derived by coordinate segmentation remain as authoritative staged records; a future unification pass could reconcile identity strings.

## 12. Recommended Next Phase

WHO EML licence investigation and manufacturer source expansion, or shared strength-regex ratio support to clear the remaining 162 bare_number quarantines.
