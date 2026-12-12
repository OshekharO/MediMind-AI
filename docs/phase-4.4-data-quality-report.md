# Phase 4.4 — Data Quality Report

Real PIB annexure data, final parser. All staging disposable; nothing
published; 0 clinical claims; no prices stored anywhere.

## Headline metrics

| Metric | Value |
|---|---|
| Source rows (stated in document) | 2,110 |
| Source rows assembled | 2,111 (includes source serial typo `2111 Insulin Pen`, p.36) |
| Extraction coverage (stated serials found) | **2,110 / 2,110 = 100%**; 1 extra out-of-sequence row retained+flagged |
| Parsed rows | 2,111 |
| Valid rows (parse) | 2,054 |
| Quarantined — ambiguous strength | 57 (2.7%) |
| Quarantined — duplicate identity in file | 14 rows / 11 groups |
| Staged to disposable store (`pending_review`, IN, unpublished) | **2,040** |
| Pipeline validation rejections | 0 |
| Quarantine rate (adapter) | 71/2111 = **3.36%** — 5% gate **PASS** (initial preview 7.53% FAIL before deterministic strength-form parser rules; every improvement is a tested regex class, no rows hand-picked) |
| Cross-run duplicates (idempotency re-run) | 2,040 duplicates, 0 staged |
| Source conflicts (within PIB) | 0 cross-source conflicts possible (single source); 11 intra-source duplicate-identity groups (below) |
| Claims ingested | 0 (identity-only source) |
| Prices stored | 0 (pack/unit size captured during assembly only; NPPA prices discarded by design) |

## Identity composition (of 2,054 parse-valid rows)

| Class | Count | Note |
|---|---|---|
| Combination-like (≥2 strengths or `+`/`and` ingredients) | 746 (36%) | Kept opaque as single identities; never split |
| Single-ingredient with strength | ~1,232 | Standard name/strength/form split |
| No strength identified | 76 | Mostly vial injectables whose strength sits in the unit-size column; staged with null strength, reviewer must resolve — repeats among them are the duplicate groups |
| No dosage form identified | 152 | Source cell carries no recognisable form phrase; form left null (allowed), flagged for reviewer |

## Duplicate identity groups (11 groups, 14 quarantined rows)

`Cefoperazone` (name-only ×3), `Ceftriaxone` (name-only ×2),
`Cefotaxime Sodium Injection` (no-strength ×2), `Ceftriaxone Injection
IP` (×2), `Povidone-Iodine Solution 10%` (spacing variant ×2),
`Lactulose Solution` (×2), `Water for Injection amp polypack` (×2),
`Sodium Chloride 0.9% Plastic Container` (×2), `Janaushadhi Urja
Glucose Powder` (×2), `Hand Sanitizer and Chlorhexidine Gluconate
0.5%` (×3), `Madhu (Makshik)` (×3). First occurrence staged;
subsequent rows quarantined with `duplicate identity within file`.
These need reviewer decisions (distinct vial strengths vs true
repeats) — the pilot does not guess.

## Missing / malformed field handling

- Missing strength or form → staged null **only** when the name itself
  is unambiguous; repeated name-only identities → quarantined (above).
- Numbers without units, ratios without units, digit-grouped or
  range strengths → quarantined with explicit reason (57 rows);
  never guessed into a strength.
- Wrapped-line fragments (name < 3 chars or unit-only) → quarantined.
- Names > 200 chars → quarantined (none observed in final run).

## Known residual artifacts (reviewer-visible, by design)

1. Unit-column fragments occasionally merge into wrapped names
   (sampled example: `Hydroxyprogesterone Mono blister`). Estimated
   small minority of wrapped rows; the 11-record manual sample found
   this class once. Automated page-match cannot detect it; human
   review of wrapped multi-line rows is required before publishing.
2. Non-medicine PMBJP items are present in the source (malt-based
   foods, protein bars, glucose powder, `Insulin Pen` device row):
   staged as-is `pending_review`; a reviewer must exclude or
   reclassify them — extraction does not editorialize the source.
3. Serial `2111` (Insulin Pen, Drug Code 1460) is a source-document
   numbering typo; the record is staged with the as-printed serial in
   its provenance reference.
4. Combination strength strings preserve source spacing/case variants
   (`100Mg` vs `100 mg`); identity keys normalize case/spacing, but
   display text remains source-faithful for reviewer cleanup.

## Verification coverage

| Check | Coverage |
|---|---|
| Automated: drug code + first ingredient token on referenced page | 2,040 / 2,040 (100%) |
| Automated: serial sequence completeness vs stated 2,110 | 100% |
| Human: full pages read (1–3, 96–97) + p.36 spot + 11-record deterministic sample | ~109 / 2,040 ≈ **5%** |
| 100% manual field verification | **Not done** — requires reviewer pass over all 2,040 staged identities (or a defined sampling protocol) before any production staging |

## Safety posture of the pilot data

All 2,040 staged records: `verification_status=pending_review`,
`is_published=false`, `country_code=IN`, zero claims, zero dosage
content, zero prices. Nothing in this pilot can reach a user answer:
publication still requires verified source + verified claims +
jurisdiction match through the existing review gates, none of which
were weakened or exercised for publication.
