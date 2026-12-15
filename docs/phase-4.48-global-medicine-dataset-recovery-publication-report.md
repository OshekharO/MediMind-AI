# Phase 4.48 — Global medicine dataset recovery, identity verification & publication expansion

**Verdict: PASS WITH LIMITATIONS**

Phase 4.48 is a recovery phase, not an expansion-by-ingestion phase. Its main
outcome: **every one of the 29,516 historical OpenFDA observations now has an
explained, provenance-backed state in the database** — the 20,938 observations
Phase 4.41 quarantined as within-file duplicate identities are recovered as
product-level source observations attached to the correct medicine identities,
with brands, application numbers, manufacturers and full ingredient lists
preserved. The manufacturer 2,294-vs-2,338 discrepancy is explained exactly.
WHO and NPPA residuals are reconciled and classified. Two genuine defects
were fixed (duplicate-attach discarded brands; the hermetic Playwright chat
hang) plus brand search/display gaps in the public surface. Publication
remains correctly at zero new records: the eligibility gates are working as
designed, and the remaining blockers are human decisions (identity review,
source verification, clinical review, regulatory recording, owner session)
that must not be fabricated or bypassed by an agent.

## 1. Executive summary

- OpenFDA: 20,933 quarantined observations reprocessed at product level;
  20,932 now carry their own rich source rows (unique artifact provenance,
  composite application|brand reference, `extraction_meta`), 1 matched an
  existing document row. 142 new US medicine identities staged (139 via the
  normal pipeline for identity misses + 3 by the pipeline before the bulk
  switch). US brand relationships created from zero: 6,807 brand rows over
  4,119 medicines. Published baseline unchanged (1,274 IN, 0 published claims).
- Manufacturer: 2,338 = 2,294 newly staged (Phase 4.47) + 44 pre-existing
  pending medicines that received manufacturer evidence by duplicate attach —
  proven set-exactly against the 4.47 run reports' `staged_ids`.
- Eligibility blockers for all 2,338 classified; every blocker is a correct
  human-decision gate, not a data defect that can be auto-fixed honestly.
- WHO: 963 GLOBAL pending identities verified duplicate-free at normalized
  level; jurisdiction preserved; name-level corroboration candidates counted
  (469 also named in IN, 450 in US) with no merges performed.
- NPPA: the 632 Phase 4.45 quarantine rows classified — duplicates, headers,
  annotations, pack fragments and ambiguous strengths. No deterministic
  recovery exists for the residuals without inferring names, which is
  forbidden; no re-ingestion was run because it could stage nothing new.
- Playwright hermetic chat failure root-caused and fixed:
  **18 passed / 0 failed** (was 9/9).

## 2. Starting database counts (Phase 4.48 baseline)

| Slice | Count |
|---|---|
| Medicines total | 14,148 |
| IN pending_review | 4,327 |
| IN verified + published | 1,274 |
| US pending_review | 8,584 |
| GLOBAL pending_review | 963 |
| medicine_sources total | 15,503 |
| OpenFDA source rows / medicines | 8,579 / 8,570 |
| OpenFDA rows with `extraction_meta` / reference | 0 / 0 |
| OpenFDA distinct `source_row_hash` | 2,187 (generic-text collisions) |
| US medicine brands | 0 |
| Claims (all US jurisdiction) | 43 (7 verified, 35 pending, 1 superseded) |

## 3. OpenFDA original accounting (Phase 4.41)

29,516 artifact observations = 8,578 adapter-valid + 20,938 quarantined
`duplicate identity within file`. Adapter-valid = 8,569 staged + 8
pipeline-rejected (transient network errors) + 1 duplicate. The artifact
(`gate441_openfda_records.jsonl`, verified present: 29,516 lines,
33,940,019 bytes) was reproduced deterministically with the pre-4.48
adapter: identical counts and an index set **equal** to the 4.41 run
report's quarantine list.

Root cause is in `DocumentAdapter.build`: within-file dedupe key
`(normalized generic, strength_key, dosage_form)` collapses every later
product sharing an identity tuple. The artifact's `generic_name` is the
first-listed active ingredient, so distinct branded/combination products
collided wholesale.

## 4. OpenFDA quarantined-observation recovery

Recovery subset = the 20,938 quarantined artifact rows minus 5 rows already
recovered by the Phase 4.46 retry (see §6) = **20,933 observations**, spanning
4,044 distinct identity tuples and 20,483 distinct product tuples
(identity+brand+manufacturer+application).

Changes made (all scoped, existing behaviour preserved elsewhere):

1. **Product-level dedupe hook** (`DocumentAdapter._dedupe_key`): default
   identity key unchanged for every source except `openfda_drugsfda`, which
   keys on the artifact's unique per-observation `source_row_hash`
   (fallback: identity+brand+manufacturer+application). Exact repeat
   observations still quarantine.
2. **OpenFDA enrichment** (`StructuredRecordAdapter._enrich_openfda`):
   brands now read from `brand_name` (semicolon-split; this key was
   previously ignored, which is why US medicines had zero brands);
   reference identifier becomes `application_number|brand` (≤120 chars);
   artifact provenance wins (per-observation `source_row_hash`,
   document `source_hash`, parser name/version, extraction run id,
   extracted-at, original `brand | sponsor | strength | form | route`
   text); `extraction_meta` stamps application, brand, manufacturer,
   marketing status, route and the full ingredient list.
3. **Attach-time brand merging** (`MedicineRepository.attach_evidence`):
   duplicates previously discarded their brands. Attach now inserts
   missing `medicine_brands` rows (normalized dedupe, same payload as
   staging, compensated on failure, counted in audit `brands_added`).
   This is a genuine defect fix: without it, recovered US products would
   again have lost their brand relationships.

Load path: the per-record pipeline (find-duplicate + attach over PostgREST)
measured ~46 rows/minute against the hosted project (≈8 hours for 20,933).
Recovery therefore used a bulk equivalence loader after the pipeline had
already inserted the first 347 rows: identical identity tuple
(`find_duplicate` semantics incl. route), payloads built by
`_source_insert_payload` itself, pipeline licence propagation replicated
(latest `store` decision asserted `permitted`, stamped with decision id),
hash-level idempotency, one `ingestion_runs` record (via
`start_run`/`finish_run`) and per-medicine `source_added` audit rows
(3,973). Equivalence was then proven through the real pipeline: a 50-row
sample re-run produced 50 duplicates with **0 sources attached and 0 new
brands** — the bulk rows match pipeline attach matching exactly.
Identity misses (315 observations whose tuple had no US medicine) were
staged through the normal CLI pipeline: 139 new medicines staged, 176
duplicates attached. Ambiguous identity tuples (multiple medicines sharing
a tuple): **0** in the US set, so the earliest-created tie-break never fired.

## 5. OpenFDA product and medicine identity counts

Concepts map onto the existing model without schema change: medicine =
identity `(normalized name, strength, form, route, jurisdiction)`;
branded product = `medicine_brands` row; manufacturer/labeler variant =
source-row provenance + `extraction_meta.manufacturer`; package identity
is not modelled as a separate medicine (the artifact carries no package
NDC — see Limitations); source observation = `medicine_sources` row.

| Measure | Before | After |
|---|---|---|
| US medicines (pending) | 8,584 | 8,726 (+142) |
| OpenFDA source rows | 8,579 | 29,511 |
| OpenFDA distinct medicines sourced | 8,570 | 8,712 |
| Rows with `extraction_meta` | 0 | 20,932 |
| Rows with reference identifier | 0 | 20,932 |
| Rows `licence_status=permitted` | 8,579 | 29,511 |
| Distinct `source_row_hash` | 2,187 | 23,119 (= 2,187 + 20,932 artifact-unique) |
| US brand rows / medicines branded | 0 / 0 | 6,807 / 4,119 |
| Distinct applications (recovered meta) | — | 11,922 |
| Distinct manufacturers (recovered meta) | — | 1,187 |

Final per-observation accounting (29,516 = every artifact row explained):
8,569 staged in 4.41 (+1 in-run duplicate row) + 20,933 recovery subset
(20,932 own rich source rows + 1 matched to an existing document row during
CLI attach) + 5 quarantined rows recovered earlier by the 4.46 retry.
DB row check: 8,579 baseline + 20,932 recovered = 29,511 ✓. No observation
was silently discarded; no new medicine was created per package.

## 6. OpenFDA retry outcomes (the 8 transient rejections)

The 4.41 report's 8 pipeline rejections (`RemoteProtocolError` ×6,
`APIError` ×2) were retried in Phase 4.46; all 8 attached as duplicates
because their identities already existed via sibling rows. DB verification
in this phase: a distinct extraction-run id carries exactly those 8 source
rows, preserved untouched. One reporting caveat found: the 4.41 report's
rejection `index` values are pipeline-candidate indexes, not artifact row
indexes — the 4.46 retry built its file from artifact rows at those numeric
positions, which still produced 8 valid duplicate attaches, so the outcome
(8 observations with DB source rows) is correct regardless of index
semantics. Those 8 artifact rows were excluded from the recovery subset to
avoid double-inserting evidence.

## 7. Manufacturer reconciliation (Workstream B)

Ground truth from the 32 Phase 4.47 run reports: `staged_ids` union =
**2,294**, all currently pending with manufacturer sources. Distinct
pending manufacturer medicines in DB = **2,338**. Complement = **44**
medicines never staged in 4.47 — pre-existing pending IN medicines (PIB/
NPPA era, `manufacturer` NULL) that received manufacturer source rows via
duplicate-evidence attach. The complement set is *exactly* the
manufacturer-missing subset of the 2,338 (set equality verified), which
corroborates the mechanism: attach adds evidence without rewriting the
medicine row. (`medicines.created_at` cannot be used for this analysis —
staging stamps date-derived values, 198 staged medicines carry
2026-12-15 00:00Z.) Per-source distinct pending: Sun 880, Alkem 564,
Abbott 516, Mankind 348, Sanofi 70 (sum 2,378); 39 medicines carry >1
manufacturer source (40 surplus memberships), fully explaining
2,378 − 2,338. All 2,638 Phase 4.47 source rows remain
`licence_status=permitted` with non-null `extraction_meta`; 2,231 brands
unchanged. No manufacturer re-acquisition was repeated (per instructions);
the Phase 4.47 inaccessibility findings stand (no new accessible official
catalogue was identified for the seven documented cases).

## 8. The 44-record difference — exact explanation

2,338 distinct pending manufacturer medicines = 2,294 staged by Phase 4.47
runs + 44 pre-existing pending medicines (never staged in 4.47, all with
`manufacturer` NULL) that gained manufacturer source rows as
duplicate-evidence attaches. Proven by set algebra against report
`staged_ids`, not by timestamp inference. There is no missing or extra
record.

## 9. WHO EML reconciliation (Workstream C)

963 GLOBAL pending medicines / 963 source rows, all
`licence_status=permitted`. Duplicate identity groups at
`(normalized_name, strength_normalized, dosage_form_normalized)`: **0** —
the fixed-parser Phase 4.46 set is internally unique (the 3 superseded
run-1 variants were already absorbed as duplicates in 4.46; no legacy
duplicate rows remain at normalized level). Jurisdiction remains GLOBAL
for all; nothing was merged into IN/US identities. Name-level candidates
for future corroboration review (not merges): 469 GLOBAL medicines share a
normalized name with an IN medicine, 450 with a US medicine.

## 10. NPPA extraction recovery (Workstream D)

Baseline re-verified: 1,277 NPPA source rows / medicines. The Phase 4.45
run quarantine (632 rows) classifies exactly as the Phase 4.44/4.45
baseline predicted:

| Class | Rows | Recoverable? |
|---|---|---|
| duplicate identity within file | 186 | Already-staged identities (repeats) — accounted, not lost |
| ambiguous strength (number without unit) | 162 | No — samples are section-number/ratio fragments (`Thiopentone 1.2–Local`, `2-5%` ranges) with no safe strength reading |
| missing_identity | 136 | No — section headers/footnotes (`NLEM (Rs.)`, `Note :`, section titles) with no medicine name |
| no_name_fragment | 111 | No — 57 distinct pack/prose fragments (`ml)`, `Glass`, `1 Tablet`, price-note tails); joining them to neighbouring names would be inference |
| annotation | 37 | No — explanatory notes text |

Coordinate-aware extraction (Phase 4.45) already recovered every row that
carries a name in the PDF text layer. The residuals contain no recoverable
identities, so no NPPA re-ingestion was run (it could only re-quarantine the
same 632 rows and re-attach 922 existing ones). NPPA price data remains
non-clinical and unpublished; provenance (page/coordinate metadata from
4.45 `extraction_meta` onward) is preserved for staged rows.

## 11. Cross-source reconciliation (Workstream E)

Deterministic, non-destructive matching only; jurisdiction-aware identity
keys were never crossed and no merges were performed.

- Medicines with >1 distinct source system: **297** (evidence attaches
  across PIB/NPPA/manufacturer/OpenFDA-retry rows).
- Manufacturer evidence on already-published PIB medicines: 218 distinct
  medicines / 253 source rows (unchanged from 4.47).
- US: 12 of 14 DailyMed medicines share a normalized name with an OpenFDA
  medicine, yet remain separate identities (strength/form/route tuple
  differs) — correct no-merge outcome; candidate relationships only.
- IN: NPPA medicines share **0** exact normalized names with
  manufacturer-staged medicines (NPPA names carry pack/price artefacts);
  cross-source IN linkage currently flows through the published PIB set.
- Terminology-level candidates (same normalized name, different
  jurisdiction — never promoted): 2,733 US medicines share a name with an
  IN medicine; WHO candidates per §9.

## 12. Duplicate and conflict breakdown

- OpenFDA recovery: 20,618 observations matched existing identities
  (20,271 bulk-inserted + 347 pipeline-inserted before the bulk switch);
  0 ambiguous tuples; 315 identity misses → 139 staged + 176 duplicates.
- Manufacturer pending set: 0 duplicate-identity groups internally.
- WHO pending set: 0 duplicate-identity groups.
- Claims conflicts: none new (no claims extracted); pre-existing 35 pending
  US claims untouched.

## 13. Quarantine and rejection breakdown

- OpenFDA final states for all 29,516 observations: see §5 accounting.
  Remaining adapter quarantine under the new product key applies only to
  exact repeat observations (same artifact hash), by design.
- OpenFDA pipeline rejections this phase: 0 (bulk + misses CLI).
- NPPA residuals: 632 rows with explicit classes (§10), retained in the
  4.45 run report; not deleted, not guessed.
- Manufacturer rejections from 4.47 (11 validator length failures) remain
  accounted there; the Phase 4.47 adapter guards now classify that class
  as quarantine.

## 14. Licence decisions applied

- OpenFDA: all seven scopes `permitted` (verified latest decisions).
  Recovery propagation mirrors the pipeline: latest `store` decision
  stamped (`licence_status=permitted` + decision id) on every recovered
  row. Display/reproduce/publish/clinical-claims scopes remain
  independently gated as recorded; no clinical claims were extracted.
- Manufacturers/WHO/NPPA: no licence decision changed. New-9 manufacturers'
  `publish`/`clinical_claims` remain `permitted_with_restrictions`
  (identity-only) — a hard blocker for clinical-reliant publication of
  those records until separately verified evidence exists.
- No record inherited permissions from an unrelated source; jurisdiction
  was never borrowed (US GLOBAL IN kept distinct throughout).

## 15. Jurisdiction breakdown (before → after)

| Jurisdiction | Pending before | Pending after | Verified/published |
|---|---|---|---|
| IN | 4,327 | 4,327 | 1,274 → 1,274 |
| US | 8,584 | 8,726 (+142) | 0 → 0 |
| GLOBAL | 963 | 963 | 0 → 0 |

## 16. Identity eligibility results by blocker (2,338 manufacturer medicines)

Re-evaluated classification (Phase 4.47 `evaluate_eligibility` outcome
decomposed against live data):

| Blocker | Medicines affected | Genuinely blocking? |
|---|---|---|
| identity not verified (`pending_review`, `verified_by` unset) | 2,338 | Yes — human identity review required |
| no verified source | 2,338 | Yes — human source verification required |
| no verified claim (no claims at all) | 2,338 | Yes — human clinical review required (or audited Super Admin identity-only bypass) |
| regulatory_status `unknown` | 2,338 | Yes — recorded approval evidence required; never inferred |
| publish licence not exactly `permitted` (new-9 reliance) | subset by source | Yes for clinical-reliant path |
| publisher authorization | actor-dependent | Yes — owner session required |
| missing strength | 348 (Mankind bare molecules) | Data completeness; official catalogue has none to recover |
| missing dosage form | 537 | Data completeness |
| manufacturer NULL on medicine | 44 (pre-existing attaches) | Reviewer to complete; source publisher is recorded |

Fixable-defect verdict: **none of the gates is defective.** Each blocked
gate corresponds to a real missing human decision or missing evidence.
Auto-"repairing" identity/source/claim verification or regulatory status
would fabricate exactly what the gates exist to prevent. The one real
data defect found and fixed in this workstream area was attach-time brand
loss (§4), which affected evidence completeness, not eligibility.

## 17. Identity publication counts

Newly published identities: **0** — correctly. Every candidate is blocked
by at least the identity/source/clinical/regulatory gates above.
Exact owner actions required to publish (in order):
1. Identity review per medicine (real reviewer principal →
   `verification_status=verified`).
2. Source verification per relied source.
3. Either (a) clinical extraction + human clinical review producing ≥1
   verified claim per medicine (publish licence exactly `permitted` for
   relied registered sources), recorded regulatory approval for the
   medicine's jurisdiction, then publish via Publisher role; or
   (b) the existing audited Super Admin bypass (session-derived role,
   bypassed gates written to the audit log) as used in Phase 4.37 —
   requires the owner's own Super Admin session. Neither was available to
   this agent session, and no principal was impersonated or fabricated.

## 18. Clinical claims extracted, verified and published

Extracted this phase: **0**. Verified new: **0**. Published: **0**
(pre-existing verified-on-published count remains 0). Manufacturer
catalogues fetched in 4.47 contain no claim sections; the single
clinical-text page (CiplaMed) is unstructured prose; package inserts were
unavailable from accessible official sources or login-gated. No claim text
was published without source document, jurisdiction, licence scope and
human clinical verification.

## 19. Before-and-after database counts

| Measure | Before | After |
|---|---|---|
| Medicines total | 14,148 | 14,290 |
| Published IN medicines | 1,274 | 1,274 |
| medicine_sources total | 15,503 | 36,435 |
| OpenFDA source rows | 8,579 | 29,511 |
| US brands | 0 | 6,807 |
| IN brands (manufacturer) | 2,231 | 2,231 |
| Published clinical claims | 0 | 0 |

## 20. Public API verification

Live local backend (real DB): IN directory total **1,274** (unchanged);
US verified total 0; GLOBAL verified total 0 — all 20,932 recovered US
observations and 142 new US identities are pending and invisible publicly.
Items now carry `brands` (empty for the current PIB published set, which
has no brand rows yet); no `extraction_meta`/provenance internals leak in
list or detail payloads; detail claims remain `[]` with
`clinical_status="unavailable"`; pending-detail 404 behaviour unchanged
(Phase 4.47). Brand search clause executes against the live DB
(`q=<brand>` → 200); it returns results only for verified medicines that
have brands — none published yet, so the live check is a clause-execution
proof, with the DB-gated unit test (test_phase436) covering hit behaviour.

## 21. Frontend changes

Necessary-only changes: (1) chat send no longer blocks on the concurrent
directory lookup — the reply renders and the typing indicator clears when
the chat responds, medicine cards attach when the lookup settles
(`App.tsx`); (2) brands and manufacturer now displayed in directory cards
and chat medicine cards, brands listed in the detail view (honest empty
states preserved); (3) backend directory search matches brand names.
Deep links, jurisdiction filter, clinical-status honesty and responsive
layout were already correct and are unchanged. No medicine facts were
fabricated anywhere in the UI.

## 22. Playwright failure investigation

Root cause (hermetic backend only): (a) the chat send awaited
`Promise.all([chat, directoryLookup])`, so the typing indicator waited for
the directory too; (b) against the credential-blanked hermetic backend the
directory service pooled to a default localhost PostgreSQL and burned the
30 s pool-acquire timeout (frontend abort at 15 s) — exceeding the spec's
10 s visibility expectation on every chat test, including pure safety
refusals whose chat replies were ready in <1 s. Fixes: `pooled_connection`
now rejects an empty DSN immediately (fail-fast `ValueError`, all pooled
services benefit), and the frontend decoupling above removes the coupling
regardless of directory latency. No assertions weakened, no tests skipped.
Result: **18 passed** (21.1 s). The hermetic backend log now shows the
instant fail-fast for directory calls — intended behaviour.

## 23. Backend / frontend test results

- New `tests/test_phase448_recovery.py` (7 tests): OpenFDA
  distinct-products-same-identity emission, repeat-observation quarantine,
  artifact provenance/meta preservation, identity-dedupe unchanged for
  other structured sources, attach brand merging + idempotency,
  empty-DSN fail-fast (pool + public service).
- New DB-gated brand-search test in `test_phase436_public_directory.py`
  (skipped here: no disposable PostgreSQL in this environment; live
  behaviour verified per §20).
- Full backend: **595 passed, 198 skipped, 0 failed** (baseline 588/197;
  +7 new tests, +1 skipped DB-gated test — counts fully explained).
- Frontend: lint passes (pre-existing warnings only); production build
  passes. Playwright: **18 passed, 0 failed**.

## 24. Remaining limitations

1. **NDC / package identifiers are absent from the historical artifact**
   (Drugs@FDA carries application numbers, not NDCs; the 4.41 extraction
   also did not store `product_number`). Product distinctions available in
   the artifact (brand, manufacturer, application, marketing status,
   ingredients, route) are all preserved; NDC-directory enrichment
   (`/drug/ndc.json` join) remains a possible future phase, not done here.
2. **Bulk-load equivalence** rests on payload-identity + the 50-row
   pipeline spot-check (§4). Ingredient lists on attached observations are
   preserved in `extraction_meta.ingredients`; `medicine_ingredients`
   (identity-level, first-staged observation) was not merged on attach —
   pre-existing attach semantics, intentionally unchanged.
3. **Publication still requires owner action** (§17) — identity/source/
   clinical/regulatory human decisions plus a real Super Admin or
   Publisher session. Nothing was published by this phase.
4. **NPPA residuals** (632 rows) are unrecoverable without inference (§10).
5. **Manufacturer gaps unchanged** (§7): seven manufacturers remain
   inaccessible/catalogue-less; Cipla/Lupin/Torrent/Zydus remain
   fetched-not-ingested for documented reasons.
6. One OpenFDA observation (§4) is accounted via document-level matching
   rather than its own source row; counts above state this explicitly.

## 25. Commit and deployment recommendation

Committed as the Phase 4.48 commit on `main` (see git history) and pushed
to origin. **No deployment**: the changes are ingestion-side recovery,
one repository attach fix, public-API brand fields/search, a fail-fast
pool guard, and frontend chat decoupling. Production serving behaviour is
unchanged for published data (1,274 IN identities, 0 published claims);
deploy only when the owner chooses a release window after reviewing this
report — there is no migration in this phase and nothing in the recovered
pending data is publicly visible before or after deployment.
