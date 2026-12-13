# Phase 4.20 — Medicine Identity Quality Audit and Clinical Evidence Foundation

**Date:** 2026-12-13
**Scope:** Global product (owner direction, 2026-12-13) — not India-specific.
The corpus staged in Phase 4.19 happens to be India-sourced (PIB annexure,
jurisdiction `IN` on every row); that is a property of this dataset, not of
the platform. Identity/clinical foundations below are jurisdiction-general.
**Verdict:** **COMPLETE (audit).** Population accounting reconciled exactly;
all 2,030 staged identities audited; one staging defect corrected
(per-ingredient strengths, 38 rows, with audit events); nothing verified,
published, merged, or clinically claimed. **Published clinical claims: 0**
(zero claim rows exist at all).

## Required distinctions

| Category | State |
|---|---|
| Identities audited | **2,030 / 2,030** (production `medicines`, full-population queries + recomputation) |
| Identities changed by this audit | **19 medicines / 38 ingredient links** — `medicine_ingredients.strength_text` filled where it was NULL; no identity (name/strength/form) altered |
| Identities published | **0** (all `pending_review`, `is_published=false`) |
| Clinical claims created/published | **0 / 0** (`medicine_claims` = 0 rows) |
| Audit history preserved | Yes — 2,030 `staged` events untouched; 38 new `updated` events appended |

## Part A — Population accounting reconciled

The Phase 4.19 figures are consistent once categories are made mutually
exclusive. The adapter was rebuilt locally against the SHA-256-pinned PDF
(`f54a140d…cdf9a08`, re-verified) and production was queried read-only.

| Category (mutually exclusive) | Count |
|---|---|
| PIB annexure source rows (S.No. 1–2111) | **2,111** |
| Parser-quarantined rows (never became records) | **71** — 57 ambiguous-strength (number without unit), 14 duplicate-identity-within-file |
| Adapter-valid records | **2,040** |
| Decided non-medicines excluded at staging | **10** (serials 816, 820, 824, 826, 1465, 1990, 1991, 1992, 1993, 2111) |
| **Staged identities** | **2,030** |

Checks: quarantined serials are exactly the 71 serials absent from adapter
output (error index = serial − 1 throughout); all 10 excluded serials were
present in the valid set and disjoint from the quarantined set; production
`medicine_sources.reference_identifier` serials are 2,030 unique values
containing **neither** the 71 quarantined **nor** the 10 excluded serials.
So: **yes, the 71 quarantined rows were already excluded from the 2,040
valid records** (2,111 = 71 + 2,040; 2,040 − 10 = 2,030).

The one confusing number, `received=2101` in
`backend/var/phase419_population_report.json` and in the persisted
`ingestion_runs` row, is a pipeline reporting artifact, not a source count:
`ingest_documents` adds adapter errors back onto the submitted-record count
(`pipeline.py`), so 2,101 = 2,030 submitted + 71 quarantined. No identity
was changed to force reconciliation.

## Part B — Identity quality audit (all 2,030)

| Check | Result |
|---|---|
| Missing generic name | **0** |
| Normalized fields recompute correctly (name/strength/form/route) | **2,030/2,030** — 0 mismatches |
| Exact duplicate identities (name+strength+form+route) | **0 groups** (DB unique index + recomputation agree) |
| Same name+strength, different form | 22 pairs (44 rows) — 20 are legitimately distinct forms (e.g. Pregabalin 75 mg Capsule vs Tablet); **2 flagged** (below) |
| Missing strength | **62** (5 still embed a number in the name, e.g. legacy combination strings) |
| Missing dosage form | **135** (117 with strength, 18 without; 18 missing both) |
| Missing route | **2,030** — the PIB annexure has no route column; the adapter never invents one (route key is `''` uniformly) |
| Missing manufacturer / prescription flag / description | 2,030 each — not present in the annexure; honestly NULL |
| Malformed strengths | 0 present strengths lack a unit; 1 extreme case (12-token strength on a vitamin/mineral mixture name) flagged for verification review |
| Brand/generic classification | 0 brand rows stored; every name comes from the PIB generic column — no brand misclassification is possible in this corpus |
| Salt normalization | Salts preserved verbatim and distinct (e.g. `metformin hydrochloride`); 0 coexisting sulphate/sulfate or hydrochloride/HCl spelling pairs |
| Jurisdiction errors | 0 — `country_code='IN'` and source jurisdiction `IN` for all 2,030 |

Name-extraction artifacts (reported, **not** auto-corrected — rewriting
identity names needs a reviewer-controlled re-extraction, and original
spellings must be preserved): 156 names have unbalanced parentheses (155
missing a closing paren, caused when `_extract_table_form` removes a form
word that sat inside parentheses, e.g. `Diclofenac (Diclofenac Diethylamine`,
`Lopinavir and Ritonavir (200mg + 50mg`); 85 names exceed 80 characters
(max 190); 1 name carries non-ASCII Greek letters from the source
(`α-ß Arteether`, preserved). 654 names legitimately contain strength
tokens because PIB combination strings keep them in the listed name.

Flagged possible duplicates for the verification stage (not merged):
`Cefoperazone` ×2 (S.No.51 with neither strength nor form vs S.No.53
Injection) and `Ceftriaxone` formless S.No.65 vs Injection S.No.70 — PIB
appears to list the same product twice, once without qualifiers.

## Part C — Combination validation (the 38 ingredient rows)

**Defect found and corrected.** All 38 `medicine_ingredients.strength_text`
values were NULL. Root cause: the Phase 4.19 populate script emitted
ingredient dicts keyed `strength_text`, while the validator contract reads
`strength`; validation silently dropped the per-ingredient strengths
(validation still passed 2,030/2,030, so nothing flagged it).

Correction (evidence-complete, no invented facts): each ingredient's
strength was restored from the medicine's own staged PIB-derived values —
ingredient order by first appearance of the ingredient name in
`generic_name`, strength tokens in order of appearance — stored through
the same `normalize_strength_text` the staging path uses. Dry-run mapping
was inspected row-by-row before execution (incl. the tricky orderings
`Carbidopa 10mg and Levodopa 100mg` vs `Levodopa 100mg and Carbidopa 25mg`,
and `Lopinavir and Ritonavir (200mg + 50mg` → Lopinavir `200 mg`,
Ritonavir `50 mg`). Execution updated exactly 38 rows (guarded on
`strength_text IS NULL`), appended 38 `medicine_audit_log` `updated`
events (actor `phase420-identity-audit`, before=NULL → after=value, with
evidence text), and the code defect was fixed in
`scripts/populate_identities.py` (keys now match the validator contract,
with a regression test).

Validation results: 19 combination medicines, exactly 2 ingredient rows
each, 23 distinct ingredient entities; one medicine identity per actual
combination product; no FDC record was split into standalone ingredient
medicines; combination strength information survives at both levels
(medicine `strength_text` token list and per-ingredient values).

Coverage gap (not a same-class defect): **683** medicines carry ≥2 strength
tokens, but only the 19 human-approved proposals were decomposed into
ingredient rows; **664** multi-token identities (the 324 deferred
partial-combination conflicts’ records among them) keep the PIB opaque
string with no ingredient links. Decomposition of the remainder is
reviewer work for a later phase — nothing was split or guessed here.

## Part D — Provenance audit (per identity, 2,030/2,030 unless noted)

Present and verified: exactly one `medicine_sources` row per medicine (0
orphans, 0 duplicates, 0 duplicate locators); document SHA-256
`f54a140d…cdf9a08` on every row, matching the verified/active
`evidence_artifacts` row `eeedff29…` (source `pib_pmbjp`); unique original
locator `PIB annexure p.<page> S.No.<serial> DrugCode.<code>` on every row;
effective date `2026-02-06` and accessed date `2026-12-13` on every row;
jurisdiction `IN`; licence `permitted`; `submitted_by='phase419-population'`;
staging timestamps (`medicine_sources.created_at` 2026-12-13T12:58:32Z–
13:07:18Z, `ingestion_runs` run `7e8a0315…` started 12:58:31Z, operator
`phase419-population`, received 2101/staged 2030 per Part A);
`medicine_audit_log` `staged` event per medicine with
`{source_count: 1, claim_count: 0}`; queue decisions in
`admin_review_decisions` (approve 31, acknowledge 211, defer 334,
exact_duplicate 7, same_ingredient_different_strength 4, exclude 9 = 596).

Gaps (honest, carried from 4.19 and sharpened here):

- **Parser version, extraction run ID, source-row hash, and original row
  text are not persisted.** The adapter stamps them per record at build
  time, but the validator/`stage_record` path has no fields for them.
  Correction to the 4.19 report: `phase419_population_report.json` holds
  only the pipeline summary — it does **not** preserve run ID/parser/row
  hashes. They are deterministically recomputable by replaying the adapter
  on the SHA-256-pinned PDF, but per-row replay provenance should be
  persisted by a future schema/code increment before verification relies
  on it.
- **No artifact foreign key** on `medicine_sources`: linkage to artifact
  `eeedff29…` is by exact SHA-256 + title/URL equality (unique today), not
  a stored reference. Likewise the registry `source_id` lives on the
  artifact, not the medicine source row.
- Direct vs corroborating: all 2,030 are direct PIB extractions; the 31
  approved proposal amendments (8 generic-name, 3 strength, 19
  combination-component + 1 ingredient-strength via sibling) are
  corroborating-evidence changes applied pre-staging. Because original
  text is not persisted (above), the pre-amendment value of those rows is
  recoverable only by replay + the tracked transfer package, not from the
  medicine row alone.

## Part E — Regulatory-status separation

Verified across all 2,030: `regulatory_status='unknown'`, `verification_status=
'pending_review'`, `is_published=false`, `verified_by`/`verified_at` NULL;
all sources `is_verified=false`, `verification_status='pending_review'`,
reviewer NULL. Listing in the PIB PMBJP annexure is recorded as identity
evidence only — nothing in these rows asserts or implies Indian marketing
authorization, CDSCO approval, efficacy, safety validation, or prescription
suitability, and the public chatbot path cannot reach unpublished rows.

## Part F — Clinical evidence foundation (readiness only; nothing ingested)

Foundation already in place: six claim types (`indication`,
`contraindication`, `warning`, `interaction`, `storage`, `side_effect`)
with **no dosage claim type representable**; per-claim source + jurisdiction
provenance; claim review lifecycle (pending → verified, supersession on
correction); publication gated on verified medicine + verified claim +
verified source; fail-closed retrieval. Zero claim rows exist today.

Owner direction (2026-12-13): MediMind will cover the global market, so
non-IN clinical sources (US DailyMed, EMA/EU) are in-scope future corpora,
not gaps — each claim keeps its true jurisdiction and is never presented
as Indian approval (and vice versa).

| Candidate source | Claim content? | Jurisdiction | Licence state | Supply/adapter | Readiness |
|---|---|---|---|---|---|
| IPC National Formulary of India (`ipc_nfi`) | Best-structured Indian clinical text if licensed | IN | Decision recorded `permitted` (owner-asserted grant 2026-12-07, Phase 4.18); registry basis still requires IPC written permission — evidence file must be obtained before reliance | Manual structured (json/csv); no supply exists, no adapter mapping yet | IN-market candidate — needs licence evidence + sample + field mapping |
| Manufacturer official labels (7 MAHs: Sun, Cipla, Dr Reddy's, Lupin, Zydus, Torrent, Abbott) | Per-product Indian label text (highest fidelity) | IN | `permitted` decisions recorded under same owner grant; sampled MAH terms (CiplaMed/Sun) prohibit scraping without prior written permission | Manual structured supply only; no corpus held | Candidate per-MAH, slowest; needs per-MAH permission evidence |
| CDSCO manual submissions | Transcribed label claims possible | IN (forced) | Same grant caveat; CDSCO policy requires due permission | `CDSCOAdapter` manual path exists (attestation, always pending/unverified) | Path exists; manual throughput; no supply |
| DailyMed SPL (US) | All six claim types mapped from SPL sections (dosage section deliberately unmapped) | **US only** | US federal-works basis (permitted) | Adapter complete (Phase 2.2) | Ready for the planned global (US) corpus; claims stay US-jurisdiction and must not be attached to IN identities as Indian claims |
| EMA medicines dataset | Corpus is a product index only; no SmPC/product information held | EU | `permitted` recorded under owner grant; reuse terms uncaptured in research | xlsx index; no SmPC adapter/corpus | In scope for the planned global (EU) corpus; needs SmPC acquisition + adapter; EU jurisdiction labelled as such |
| PIB / NPPA / NLEM / Gujarat / Delhi / NHSRC / WHO EML / PMBI lists | **None** — identity/presence lists only, no clinical text | IN / GLOBAL (WHO) | Decisions recorded (Phase 4.18) | Identity adapters only | Not claim sources by content; WHO GLOBAL must never be presented as Indian approval |
| IPC pharmacopoeia monographs | Quality standards, not label claims | IN | Permission-required basis | — | Never a clinical-claim source |
| MoHFW Standard Treatment Guidelines | Guideline regimens incl. dosing | IN | Mixed/unknown | — | **Excluded** (registry); must not be ingested for claims |

Assessment: the codebase is ready to stage claims safely; the **content
supply is not yet acquired** for any jurisdiction. No claim-bearing corpus
is held in any market, no IN label/NFI field mapping exists, and the
Phase 4.18 `clinical_claims` permissions rest on the owner-asserted
2026-12-07 grant rather than per-source evidence files in-repo. Recommended
sequence: (1) human verification of identities (separate gated phase),
(2) obtain and file per-source licence evidence, (3) single-source pilot
per market — jurisdiction-general, no market privileged (e.g. NFI sample or
one MAH label set for IN; DailyMed SPL for US, where the adapter already
exists; EMA SmPC once acquired for EU) — mapping exactly the six claim
types with dosage sections discarded, claim-level provenance, then
Clinical Reviewer verification before any Publisher step.

## Part G — Verification

New focused suite `backend/tests/test_phase420_identity_audit.py` (12 tests,
in-memory fake client, no DB/network): populate/validator key contract +
Lopinavir shape (the corrected defect); FDC stages as one medicine with
per-ingredient strengths and no standalone splits; re-ingestion is a
duplicate; different-form identities stay distinct; provenance preserved
and never self-verified; invalid source hash rejected; foreign (US)
jurisdiction preserved, `GLOBAL` rejected as a medicine-source
jurisdiction; dosage claim type rejected; missing strength/form stage
honestly as NULL/`unknown`; identity staging publishes and verifies
nothing and creates zero claims.

```
python -m pytest tests/test_phase420_identity_audit.py tests/test_ingestion.py \
  tests/test_provenance.py tests/test_identity_staging_gate.py \
  tests/test_source_registry.py -q
# 64 passed (12 new Phase 4.20 + 52 adjacent), 0.46s
```

Production read-back after correction: medicines 2,030 (pending 2,030,
published 0, verified 0), sources 2,030, ingredient links 38 (NULL
strengths 0), claims 0, brands 0, identity mappings 0, audit log 2,068
(2,030 `staged` + 38 Phase 4.20 `updated`).

## Remaining identity blockers (for the verification phase)

1. 62 missing strengths, 135 missing forms (18 both), 2,030 missing routes —
   fillable only from label-grade evidence per record, never inferred.
2. 156 unbalanced-parenthesis names and other extraction artifacts —
   reviewer-controlled re-extraction from the pinned PDF.
3. 664 multi-token combinations without ingredient decomposition
   (incl. 324 deferred partial-combination conflicts) + PROP-032
   (`Feracrylum carton`, strength-in-name/pack proposal still deferred),
   NONMED-05 classification, CONF-0046 form conflict.
4. Formless-twin pairs (Cefoperazone S.No.51/53, Ceftriaxone S.No.65/70)
   and the 11 duplicate groups — merge only under reviewer control.
5. Persistence gaps: extraction run ID/parser version/row hash/original
   text and artifact FK (Part D) — schema/code increment recommended
   before verification at scale.
6. Standalone Gujarat/NLEM structured supplies still unbuilt (PDF-only
   artifacts; evidence already used via proposals).

## What this phase deliberately did not do

No verification, publication, merging, name rewriting, clinical-claim
creation, clinical-source ingestion, or schema change. The only production
write was the guarded, audit-logged restoration of 38 already-evidenced
per-ingredient strength values (NULL → value), plus the matching populate
script fix and tests in code.
