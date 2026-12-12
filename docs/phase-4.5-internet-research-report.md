# Phase 4.5 — Internet Research Report

Objective: actively research missing/ambiguous fields of the 2,040
PIB-derived identity records against authoritative sources, with full
provenance, without inventing data or weakening verification gates.

## Workflow built

- `backend/app/ingestion/enrichment.py` — deterministic parsers for
  NLEM 2022 (compressed section rows), Gujarat EDL 2025-26 (item
  table) and NPPA Compendium 2022 (hierarchical section/dosage rows);
  a conservative matcher that proposes corrections **only** on exact
  official-Indian matches; six-class evidence records; an
  `apply_proposals` helper that appends provenance sources and never
  verifies/publishes.
- `scripts/phase45_research.py` — reproducible research runner
  (Indian corpora + WHO supplementary + bounded US/UK probes);
  `scripts/phase45_ema_index.py` — EMA INN/active-substance indexing.
- Outputs: `backend/var/enrichment/review_queue.json` (full evidence
  per record) and `international_evidence.json`. All fetches were
  single polite requests with a descriptive User-Agent; failed or
  JS-portal sources were recorded, never hammered or bypassed.

## Tier 1 — Indian government sources

| Source | Access outcome | Use in this phase |
|---|---|---|
| NLEM 2022 PDF (CDSCO-hosted, preserved Phase 4.4) | Downloaded document, SHA `17dfa277…01533`, 135 pp | Parsed: **997 formulations** (section-code entries segmented into form/strength rows). Note: research *reading* for corroboration proposals; staging NLEM as a source still requires the registry licence decision (Phase 4.4 blocker stands) |
| NPPA Compendium 2022 (preserved) | SHA `af77341d…ff7e57`, 31 pp | Parsed: **843 formulations** (section + dosage rows) |
| Gujarat EDL 2025-26, GMSCL (preserved Phase 4.4) | SHA `73df2596…f5f2ac`, 36 pp | Parsed: **1,018 formulations** (item-code rows; interleaved combination strengths preserved) |
| CDSCO approved-drugs portal `cdscoonline.gov.in/CDSCO/cdscoDrugs` | HTTP 200 HTML (31,101 B, SHA `0c3d6575…365805`) — JS/AJAX table ("Recent Approvals by CDSCO", year/month/type selectors), no static data, no form | **Unavailable for offline extraction**; portal not driven/scraped. robots.txt fetch returned 404 |
| NPPA PharmaSahiDaam `searchMedicine` | HTTP 200 HTML (67,636 B, SHA `56bd9bf6…032afa`) — POST search form application | Not bulk-queried (would be portal automation at scale; prices discarded by policy anyway). NPPA compendium already covers scheduled formulations |
| IPC `ipc.gov.in` | HTTP **500** response body saved (68,120 B, SHA `94450c26…968ebd`); links show reference-substance lists, no bulk monograph dataset | No pharmacopoeia dataset retrieved; recorded as unavailable |
| PIB / MoHFW homepages | Not fetched separately: PIB annexure and the MoHFW NLEM list are already preserved documents with stronger evidence value than landing pages | — |

## Tier 2 — Other official regulators (supplementary only)

International evidence can **never** create or correct an Indian
identity in this workflow; it is tagged
`official_international_confirmed` + `supplementary_only`.

| Source | Access outcome | Result |
|---|---|---|
| WHO Model List of Essential Medicines, 24th list 2025 (`iris.who.int` PDF, 1,364,687 B, SHA `69daf7c8…64eb2`, 74 pp, CC BY-NC-SA) | Downloaded once | Full-text ingredient presence: **407 records / 542 evidence entries** supplementary-only |
| EU — EMA medicines output workbook (`ema.europa.eu` XLSX, 910,023 B, SHA `9998be54…75fb1`, generated 12/12/2026) | Downloaded once; header row located by scan; INN + active-substance columns indexed (**2,806 names**) | **172 of 1,378** PIB ingredients present; **145** of those have no Indian confirmation (international-only) |
| US — FDA DailyMed public API (`drugnames.json`) | Bounded probes: 20 deterministic sampled ingredients with no Indian confirmation, 0.5 s spacing, responses preserved with hashes | Rows returned for **9/20** (e.g. metformin hydrochloride 44, olopatadine 16, cyclobenzaprine 13); note the API is substring search — hits are supplementary presence evidence, not exact-identity confirmation. Contains artifact samples (`calcium pant` → 28 partial rows) documented as such |
| UK — emc (`medicines.org.uk/emc/search`) | Bounded probes: 8 ingredients, search pages preserved with hashes | Products found for **2/8** (benzoyl peroxide 21 products; `calcium pant` 1 partial); others 0 |
| Canada — Health Canada Drug Product Database | Page fetched once (41,687 B, SHA `c36008f5…e3da93`): server form-query portal ("Search criteria") | **Not bulk-queried**; recorded unavailable for dataset extraction in this phase |

## Tier 3 — Secondary sources

None used as evidence. No Wikipedia, blogs, snippets, or commercial
databases were consulted to establish any field; the deterministic
sample artefacts in the US/UK probe list (truncated PIB ingredient
keys) are reported transparently in `international_evidence.json`.

## Evidence classification applied

`official_indian_confirmed` (exact name + strength/form match in
NLEM/Gujarat/NPPA) · `official_international_confirmed`
(WHO/EMA/US/UK supplementary) · `conflicting_sources` (official
candidates exist but disagree or do not match the PIB strength/form)
· `not_found` · (`multiple_secondary_sources` /
`single_secondary_source` — defined, unused: no secondary evidence
was admitted).

Every evidence record in `review_queue.json` carries: original value,
proposed value, source URL, organisation, document title,
publication date, retrieval date (2026-12-12), page/section/item
locator, document SHA-256, jurisdiction (IN/US/GB/EU/GLOBAL), evidence
class, status (`proposed` / `corroborated` / `conflict` /
`unresolved` / `supplementary_only`), and reason.

## Headline research outcome

- Records researched: **2,040**
- Official-Indian corroborated records: **388**
- Records with ≥1 proposed correction: **31** (32 proposals) —
  deliberately conservative; see enriched-dataset report
- Records with conflicts: **536**; with unresolved items: **1,143**
- International-supplementary records (WHO): **407**

The low proposal yield is the correct behaviour for this evidence
standard: most PIB fields are either already corroborated as-is,
genuinely ambiguous across official formulations (multiple strengths
per ingredient is the norm), or absent from the scheduled-formulation
corpora. Guessing was never substituted for evidence.
