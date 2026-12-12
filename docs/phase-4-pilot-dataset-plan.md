# Phase 4 — Pilot Dataset Plan (India, IN Jurisdiction)

Status: plan only (2026-12-12). **No medicine record or claim in this
document is data.** Candidate identities are *names of generics to look up
in the sources at ingestion time*; strengths, forms, compositions and all
other fields must be transcribed from the actual source documents when the
pilot runs, and any candidate absent from a chosen source file is dropped
from that source's run — never reconstructed from memory or other websites.

## 1. Pilot shape

- **Phase A (identity staging, recommended first):** stage 10–15 single-
  ingredient generic identities from PIB PMBJP annexure + NPPA lists,
  verify identities in review, publish nothing. Proves extraction,
  normalization, dedupe, licence workflow, audit, and fail-closed
  retrieval (§6 of architecture doc; quality gates in quality doc).
- **Phase B (publication subset):** only after a written CDSCO permission
  or a manufacturer licence exists, attach licence-permitted indication
  claims to a subset and publish through existing gates.
- Target size: 15 suitable candidates below (Phase A expects to stage
  those actually present in the chosen document versions; 10+ staged is a
  successful pilot) plus 5 explicitly unsuitable candidates recorded to
  prevent scope creep.

## 2. Suitable candidates (Phase A identity staging)

Licence key (per source research): **PIB/NPPA = usable today** under their
published reproduce-free policies (reviewer records decision; accuracy +
acknowledgement conditions); **PMBI CSV = after mail permission**;
**CDSCO = after written CDSCO permission**; **label = per-MAH licence**.
All rows: human verification of every parsed field against the document is
mandatory before any source is marked verified.

| # | Candidate identity (generic; strength/form from source at ingestion) | Potential authoritative sources | Information available | Licensing status | Verification requirements | Known limitations |
|---|---|---|---|---|---|---|
| 1 | Paracetamol, single-ingredient oral solid | PIB annexure; NPPA (scheduled); PMBI CSV | Generic identity; listed strength/form (NPPA/PMBI) | PIB/NPPA usable; PMBI pending mail permission | Confirm single-ingredient (exclude combos); parse strength/form | Ubiquitous combos (with caffeine/codeine etc.) must be excluded, not split |
| 2 | Ibuprofen, oral | PIB; NPPA; PMBI | Identity + strength/form | As above | As above | Combination products excluded |
| 3 | Diclofenac, **oral only** | PIB; NPPA; PMBI | Identity + strength/form; route must come from source text, else stage oral per source listing only if stated | As above | Route disambiguation is the pilot's key test: topical entries are separate identities or excluded in Phase A | Oral/topical ambiguity in list strings; misrouting risk highest here — quarantine ambiguous rows |
| 4 | Cetirizine, oral | PIB; PMBI | Identity + strength/form | PIB usable; PMBI pending | Standard field verification | Syrup strengths in ml/% need parser cases |
| 5 | Omeprazole, oral delayed-release | PIB; NPPA; PMBI | Identity + listed form wording | As above | Preserve exact form wording from source; do not normalize DR→tablet | Form vocabulary variance across sources |
| 6 | Metformin, immediate-release oral | PIB; NPPA; PMBI | Identity + strength | As above | Extended-release entries excluded/separate identity (Phase A: exclude) | ER/IR conflation risk in list strings |
| 7 | Amlodipine, oral | PIB; NPPA; PMBI | Identity + strength | As above | Standard | Combination entries (with telmisartan etc.) excluded |
| 8 | Atorvastatin, oral | PIB; NPPA; PMBI | Identity + strength | As above | Standard | Salt-form wording differences across sources; do not collapse salts |
| 9 | Amoxicillin, single-ingredient oral | PIB; NPPA; PMBI | Identity + strength/form | As above | Exclude co-amoxiclav (clavulanate combo) entirely in Phase A | Antibiotic stewardship sensitivity: identity-only, no claims in Phase A |
| 10 | Azithromycin, oral | PIB; NPPA; PMBI | Identity + strength | As above | As above | Same combo caution |
| 11 | Salbutamol, inhaler | PIB; PMBI | Identity; device/form strings | PIB usable; PMBI pending | Parser must handle inhaler form/strength strings or quarantine | Form/strength embedded differently (per-dose vs per-canister); high quarantine expected |
| 12 | Hydrochlorothiazide, oral | PIB; NPPA | Identity + strength | PIB/NPPA usable | Standard | Fixed-dose combos with other antihypertensives excluded |
| 13 | Losartan, oral | PIB; PMBI | Identity + strength | As above | Standard | Losartan vs losartan potassium naming per source; preserve source salt wording |
| 14 | Albendazole, oral | PIB; PMBI | Identity + strength/form | As above | Standard | Suspension strengths (ml) parser cases |
| 15 | Oral rehydration salts (ORS) | PIB; PMBI | Identity as a listed product name | As above | **Ingredients stay empty** unless a composition source is later licensed; stage as opaque identity only | Multi-ingredient by nature; pilot honesty test: proves we do not invent composition |

Notes applying to all suitable rows:

- NLEM 2022 may be used as a *corroborating checklist* to confirm a
  candidate belongs to India's essential list — but only after the NLEM
  licence question (research Q3) is resolved; until then it must not be a
  staging source, and absence/presence in NLEM is never stored as a fact.
- CDSCO/manufacturer sources are Phase B claim sources for these same
  identities; no Phase A row depends on them.
- Expected Phase A yield: whichever of the 15 are present in the specific
  PIB annexure + NPPA documents ingested. Dropped candidates are reported,
  not backfilled from memory.

## 3. Explicitly unsuitable candidates

| # | Candidate | Verdict | Reason |
|---|---|---|---|
| 16 | Insulin (any) | **Unsuitable for pilot** | Storage/cold-chain claims exist only in labels (unlicensed today); brand/device fragmentation; high harm sensitivity. Identity staging alone would strand it unpublished with misleading completeness. Revisit only with a manufacturer licence. |
| 17 | Warfarin | **Unsuitable for pilot** | Narrow therapeutic index; dosage-adjacent risk in any medicine conversation; defer until claim governance and supervision are mature. (Same deferral class: digoxin, lithium, phenytoin — not pilot candidates.) |
| 18 | Fixed-dose combinations generally (e.g. paracetamol-containing combos, co-amoxiclav) | **Unsuitable for Phase A** | Ingredient/strength mapping cannot be done honestly from list strings; splitting combos requires composition sources we do not yet hold licences for. |
| 19 | Vaccines (e.g. hepatitis B vaccine) | **Unsuitable** | CDSCO SmPC page is sparse and partly Confidential; cold-chain/storage claims have no permitted source; programme-procurement context differs from retail identity model. |
| 20 | Ayurvedic / proprietary AYUSH products | **Out of scope** | Different regulator (AYUSH ministry/licensing), different evidence model; the IN pilot is allopathic CDSCO/PMBI-scoped. Including them would fabricate a regulatory mapping we do not have. |

## 4. Execution outline for the pilot (future, approval-gated)

1. Record licence decisions (PIB, NPPA) in the source register; reviewer
   confirms PIB annexure applicability (research Q1).
2. Operator downloads the current PIB annexure PDF and chosen NPPA
   category PDFs; hashes recorded; files fed to the new adapters on a
   **disposable/local database** first (never production for a first run).
3. Inspect adapter quarantine + staging report; human-verify 100% of
   staged pilot identities against documents (dossier).
4. Re-run same files: expect duplicates-only (idempotency proof).
5. Rerun Phase 2.8 benchmark with pilot data staged: expect identical
   honest-placeholder behaviour (nothing published ⇒ nothing served).
6. Only after gates pass (quality doc §4) and operator approval: consider
   production staging of the same files. Publication remains blocked
   until Phase B claim licensing (§5).

## 5. Phase B entry criteria (publication subset)

- Written CDSCO permission received (scope: which lists/fields), **or**
  a signed manufacturer licence for specific labels, **or** IPC written
  permission for NFI facts. One is sufficient for a subset.
- For each Phase B medicine: ≥1 indication claim transcribed from the
  permitted source, bound to document hash/effective date, verified by a
  human against the document; all other claims (if any) decided
  (verified/rejected) so no undecided claims remain.
- Publish only via existing CLI gates; rollback rehearsed on disposable
  DB first.

## 6. Feasibility verdict

**Phase A is feasible now** (licence-permitted identity sources exist;
schema/review/pipeline already support it; main new work is two PDF
adapters + parsers). **Phase B publication is not feasible until a claim
licence is granted** — that dependency, not engineering, is the critical
path, and the permission requests to CDSCO (and PMBI for its CSV) should
therefore be sent early by the operator. Known unknowns that could shrink
the pilot: exact annexure PDF columns (assumed nothing; verified at
build), diclofenac/salbutamol string ambiguity (quarantine handles),
and the Q1 PIB-applicability judgement (if negative, PMBI mail permission
becomes the critical path for the same data).
