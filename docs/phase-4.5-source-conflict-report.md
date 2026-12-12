# Phase 4.5 — Source Conflict Report

Conflicts are preserved, never auto-resolved by majority or
frequency. All values below remain visible per-record in
`backend/var/enrichment/review_queue.json` (`conflicts[]` with
candidate values and locators).

## Conflict classes (536 records, 650 evidence entries)

| Class | Entries | Meaning | Examples |
|---|---|---|---|
| `partial_official_combination_overlap_only` | 324 | An official formulation shares *some* ingredients with the PIB combination but the ingredient sets differ | PIB triple combinations vs official two-ingredient entries; salt-form ingredient names (`Potassium Clavulanate` vs `Clavulanic acid`) breaking set equality |
| `official_sources_list_name_but_no_matching_strength` | 210 | Exact ingredient exists officially, but none of its official strengths equals the PIB strength | PIB strength formats from PMBJP vial listings vs scheduled-formulation strengths in NPPA/NLEM; different vial strengths legitimately marketed in India |
| `pib_form_not_present_among_official_candidates_for_name` | 2 | PIB dosage form not among official forms for that exact name | Reviewer to inspect the two records individually in the queue |

Salt/spelling-variant records (84 unresolved entries of class
`conflicting_sources`-adjacent `salt_or_spelling_variant_only`) are
tracked in the unresolved report: the official name differs only by
salt suffix or spelling (`…Hydrochloride`, `Amoxycillin` vs
`Amoxicillin`), which is **not** treated as identity equality.

## Resolution rules applied (and deliberately not applied)

- Publication dates checked via corpus metadata (NLEM 2022, NPPA
  compendium updated 10.08.2022, Gujarat EDL 2025-26) — newer sources
  were not automatically preferred; conflicting candidates from all
  three corpora are retained.
- Strength/form/combination differences were treated as potential
  *different products*, never as source errors to be voted away.
- No medicine was merged with another based on similar names;
  variant matches never produced proposals.

## Duplicate-identity groups (11 groups investigated)

Recomputed from the PIB source rows; each group classified with
official-candidate strengths/forms from the indexed corpora
(full detail in `review_queue.json: duplicate_groups[]`).

| Classification | Groups | Groups |
|---|---|---|
| `exact_repeat_after_normalization` | 7 | Cefoperazone (×3, serials 51/888/889), Cefotaxime Sodium Injection (54/57), Hand Sanitizer…0.5% (826/827/828), Janaushadhi Urja Glucose Powder (799/800), Madhu (Makshik) (1590/1591/1592), Sodium Chloride 0.9% Plastic Container (526/815), Water for Injection polypack (521/522) |
| `distinct_official_strengths_unassigned` | 4 | Ceftriaxone name-only (65/66) and Ceftriaxone Injection (70/892) — official candidates span 250 mg–2 g; Lactulose Solution (158/499) — officials list distinct concentrations; Povidone-Iodine Solution 10% (113/1706) — spacing variant pair, officials list multiple strengths |

Disposition: **no group was merged or deleted.** For the 7 exact
repeats, the staged record set already contains one identity and the
extra source rows sit in the Phase 4.4 quarantine list for reviewer
confirmation as true duplicates. For the 4 distinct-strength groups,
the PIB rows lack the strength that would distinguish them; assigning
strengths per row from official lists would be guessing — each group
is a review item requiring the original PMBJP product context
(unit-size column in the source is the next evidence to consult,
manually, per row).

## Non-medicine classification proposals (10 candidates, none deleted)

| Label | Count | Items |
|---|---|---|
| `source_describes_food_product` | 8 | Janaushadhi Poshan malt-based foods (×5 serials incl. cocoa variants), Janaushadhi Ragi Malt foods (×2), Janaushadhi Protein Bar — the PIB source cells themselves describe foods |
| `device_not_medicine` | 1 | Insulin Pen (serial 2111, the Phase 4.4 numbering anomaly) |
| `borderline_antiseptic_review` | 1 | Hand Sanitizer and Chlorhexidine Gluconate 0.5% (also a duplicate group) |

Each carries its PIB page/serial reference and reason in the review
queue. Recommended disposition (human decision): exclude foods/pen
from the medicine identity dataset (retain in provenance/quarantine
history); decide the sanitizer explicitly.
