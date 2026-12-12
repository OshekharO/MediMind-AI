# Phase 4.5 — Unresolved Records Report

Unresolved ≠ wrong. These records retain their original PIB values
(nulls stay null, artifacts stay flagged) and await human review or
further evidence. Full list: `backend/var/enrichment/review_queue.json`.

## Totals

| Measure | Count |
|---|---|
| Records researched | 2,040 |
| Records with ≥1 unresolved item | 1,143 |
| Unresolved evidence entries — `not_found_in_official_indian_sources` | 698 |
| — `combination_not_found_in_official_indian_sources` | 328 |
| — `salt_or_spelling_variant_only` | 84 |
| — `parser_artifact_without_exact_official_match` (suspect tail `per` ×24, `bottle` ×1) | 25 |
| — `multiple_official_strength_candidates` | 5 |
| — `official_candidates_carry_no_strength` | 3 |

## By investigation area

### Missing-strength records (76 investigated)
- Filled by proposal: **3** (single official candidate for name+form).
- Remainder: multiple official strengths exist (the common case for
  scheduled generics), or the ingredient is absent from NLEM/Gujarat/
  NPPA corpora. Lengthening the corpus (CDSCO approvals list) is the
  route forward — not inference from usage.

### Missing-form records (152 investigated)
- Filled by proposal: **0**. Exact name+strength matches either did
  not occur, or official sources list several forms for the same
  name+strength. Forms remain null; the matcher never guessed
  tablet/capsule/syrup/injection from context.

### Combination medicines (671 staged combinations investigated)
- Ingredient-set confirmed officially: **19** proposals.
- Partial overlap only (conflict): **324**.
- No official combination found: **328**.
- Component strengths: confirmed/interleaved in only **1** proposal;
  elsewhere official strengths are unaligned lists (NLEM/NPPA format)
  and per-ingredient mapping is marked unresolved rather than
  positionally guessed.

### Parser artifacts without exact official match (25)
Wrapped-name fragments (trailing `per`, `bottle`, etc.) whose cleaned
name+strength still found no exact official candidate. These need
manual reading against the PIB page (locator in evidence) before any
cleanup proposal can be made safely.

### Salt/spelling variants (84)
PIB salt-form names (e.g. `…Hydrochloride`, `Diclofenac Sodium`) vs
official base names, and Indian/US spelling variants
(`Amoxycillin`/`Amoxicillin`, `Lignocaine`/`Lidocaine` internationally).
Recorded as variant evidence with candidate names; identity equality
was **not** assumed. A reviewer may approve a curated synonym table —
the system will not build one silently.

### Not found in official Indian sources (698 entries)
Ingredients absent from NLEM 2022, Gujarat EDL 2025-26 and the NPPA
scheduled compendium. Expected for much of the PMBJP basket (the
corpora cover scheduled/essential subsets, ~2,858 formulations vs
2,040 PIB identities with 1,378 distinct ingredients). International
supplementary presence (WHO 407 records; EMA 145 ingredients without
Indian confirmation; US/UK probes) is recorded separately and does
not resolve these for Indian purposes.

## What would resolve these (in order)

1. Human review of the 32 proposals + 11 duplicate groups + 10
   non-medicine candidates (see human-review guide).
2. Licence-cleared CDSCO approved-drugs dataset (portal currently
   JS-only; needs an official downloadable export or permissioned
   access) — the single highest-value missing corpus.
3. Manual page-level reading for the 25 artifact records and for
   duplicate-group unit-size disambiguation in the PIB PDF.
4. Reviewer-curated salt/synonym table for the 84 variant records.
5. IPC monograph access if a bulk contents list becomes available
   (homepage returned HTTP 500 this phase).
