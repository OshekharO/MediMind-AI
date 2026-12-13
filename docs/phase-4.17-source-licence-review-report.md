# Phase 4.17 — Operational Source Licence Review and Evidence Assessment

**Date:** 2026-12-13
**Verdict:** **WORKSHEET COMPLETE — stopped for operator review. No licence
decision was recorded or recommended.** Production licence decisions
remain **0** across all 22 sources and 7 scopes. No source record,
permission, artifact, or queue item was changed; nothing was ingested,
staged, synchronized, or published.

This report is the reviewer worksheet for the hosted Source Registry
dashboard (`/admin` → Source registry → “Review source”). It inventories
the live registry, classifies the evidence actually on record for each
source, and states what remains unknown. It makes **no legal conclusions**
and **no permitted / not-permitted recommendations**: every outcome must
be decided by the independent human Data Reviewer from inspected evidence,
with evidence reference + reason (and restrictions text where applicable),
through the existing dashboard form.

## 1. Live registry snapshot (fetched 2026-12-13, authenticated reads)

- 22 sources present; `unresolved_artifact_count = 0`.
- Every source: all 7 stored licence scopes `pending`; licence history
  **empty** (0 entries per source, verified per-source).
- 9 sources have one associated verified/active artifact each (the Phase
  4.10 corpus); 13 sources have no associated artifact.
- Super Admin self-approval flag is `true` exactly on the 9 corpus sources
  (the Super Admin uploaded those artifacts); the Data Reviewer is blocked
  on none of them.
- Registry `publication_date` is null on all 22 rows; artifact-level
  publication dates exist only for PIB (2026-02-06) and NPPA (2022-08-10).

## 2. Scope vocabulary: requested concepts vs stored scopes

The dashboard records decisions against **7 stored scopes**. Phase 4.17
names five permission concepts. The mapping below is a *presentation
proposal for operator approval* (no code was changed in this phase);
stored scope keys remain the system of record in the interim.

| Phase 4.17 concept | Stored scope(s) | Notes / ambiguity the reviewer must resolve |
|---|---|---|
| Identity extraction | `identity_only` (+ general `extract`) | Identity staging requires latest `identity_only = permitted` exactly. `extract` is the broader extraction scope (includes claim-bearing extraction). |
| Evidence storage | `store` | Private retention of the document itself. Storage never implies any other right. |
| Internal review | `display` (proposed label) | Dashboard shows the raw key `display`. Operator to confirm `display` means internal reviewer viewing only, not public display. |
| Reproduction / redistribution | `reproduce` + `publish` | Two stored scopes: reproducing the source document vs publishing/redistributing derived data. Reviewer should decide them independently. |
| Clinical claim extraction | `clinical_claims` (+ general `extract`) | No source in the current corpus is a regulatory product-information source except the permission-gated label sources; see per-source notes. |

**Dashboard adequacy against Phase 4.17 objectives:** objectives 1
(identity fields/artifacts/SHA/history), 2 (per-scope status), 4
(pending vs decided, restrictions shown), 6 (four outcomes), 7
(evidence + reason required; restrictions required for restricted
approvals — enforced in UI and server), 8 (self-approval hidden form +
server 409), and 9 (append-only history, per-scope independence) are
already supported by the Phase 4.16 panel and were **not rebuilt**.
Remaining presentation gaps, recorded as operator-approval items in §6:
raw scope keys without human labels; no in-dashboard per-source evidence
assessment (this worksheet fills that gap); full SHA-256 available via
truncation + `title` attribute and in full below.

## 3. Evidence summary matrix (all 22 sources)

Evidence classes used below (assessment of *evidence on record*, not of
rights): **policy-on-record** = published policy text captured in repo
research; **permission-required** = explicit permission requirement or
prohibition on record; **unresolved** = no licence classification
researched; **excluded** = registry usage excludes the source by design.

| # | Source | Jur. | Usage | Artifact | Evidence class | Legal/human review needed |
|---|---|---|---|---|---|---|
| 1 | `pib_pmbjp` | IN | supported | ✓ | policy-on-record | Confirm annexure is PIB/GoI material, not excluded third-party material (research Q1) |
| 2 | `nppa_prices` | IN | supported | ✓ | policy-on-record | Confirm policy covers the stored compendium PDF |
| 3 | `cdsco_manual` | IN | manual_only | — | permission-required | CDSCO written permission scope |
| 4 | `cdsco_sugam_web` | IN | excluded | — | permission-required (excluded) | None unless un-excluding (governance decision) |
| 5 | `mohfw_stg` | IN | excluded | — | unresolved (excluded) | Governance decision before any revisit |
| 6 | `nlem` | IN | permission_required | ✓ | unresolved | Written clarification of governing reuse text (research Q3) |
| 7 | `ipc_nfi` | IN | permission_required | — | permission-required | IPC written/database licence (research Q4) |
| 8 | `ipc_pharmacopoeia` | IN | permission_required | — | permission-required | IPC subscription terms |
| 9 | `pmbi_products` | IN | permission_required | — | permission mechanism defined, not obtained | Send permission request by mail; record grant |
| 10 | `gujarat_edl` | IN | permission_required | ✓ | unresolved | Licence research + classification |
| 11 | `delhi_eml` | IN | permission_required | ✓ | unresolved | Licence research (also superseded 2013 list) |
| 12 | `nhsrc_aam_shc_eml` | IN | permission_required | ✓ | unresolved | Licence research |
| 13 | `nhsrc_aam_phc_uphc_eml` | IN | permission_required | ✓ | unresolved | Licence research |
| 14 | `who_eml_2025` | GLOBAL | permission_required | ✓ | partial (CC BY-NC-SA recorded, unverified) | Confirm exact licence/version from document front matter; legal review |
| 15 | `ema_medicines` | EU | permission_required | ✓ | unresolved | Reuse-terms research |
| 16 | `abbott_india` | IN | permission_required | — | permission-required (sampled terms) | Per-MAH terms + written licence |
| 17 | `cipla` | IN | permission_required | — | permission-required (sampled terms) | Per-MAH terms + written licence |
| 18 | `dr_reddy` | IN | permission_required | — | permission-required (sampled terms) | Per-MAH terms + written licence |
| 19 | `lupin` | IN | permission_required | — | permission-required (sampled terms) | Per-MAH terms + written licence |
| 20 | `sun_pharma` | IN | permission_required | — | permission-required (sampled terms, express scraping ban) | Per-MAH written licence; no automated fetching |
| 21 | `torrent_pharma` | IN | permission_required | — | permission-required (sampled terms) | Per-MAH terms + written licence |
| 22 | `zydus` | IN | permission_required | — | permission-required (sampled terms) | Per-MAH terms + written licence |

Global rules the reviewer must keep in view for every row below:
government ownership, public accessibility, and ability to download
establish **none** of the five concepts; “supported” registry usage is a
planning posture, not a licence decision; `permitted_with_restrictions`
and `deferred` never satisfy the identity-staging gate; WHO (`GLOBAL`)
and EMA (`EU`) evidence must never be presented as Indian approval.

## 4. Source-by-source worksheet

Common state for every source unless stated otherwise: licence history
empty; all 7 scopes `pending`; no decision may be inferred from the
research recorded here.

### 4.1 Sources with a published reuse policy on record

**`pib_pmbjp` — PIB PMBJP medicine-list annexure (IN, supported)**
- Official URL: https://static.pib.gov.in/WriteReadData/specificdocs/documents/2026/feb/doc202626781701.pdf (homepage https://pib.gov.in/)
- Publication: registry date null; artifact publication date 2026-02-06.
- Artifact: `pib-pmbjp-annexure-2110-medicines-2025-12-31.pdf`, application/pdf, 1,670,737 B, verified/active; SHA-256 `f54a140d9dc82880dcbb7672c18942417e8c9fe904376c742b6319665cdf9a08`.
- Evidence on record: PIB Copyright Policy — material may be reproduced free of charge with no prior approval, accurately and with prominent source acknowledgement; third-party material excluded. Registry notes: identity fields only; annexure republishes PMBJP list values quarterly.
- Confirmed / restrictions / prohibited: *confirmed on record* — free reproduction with accuracy + acknowledgement conditions. *Unknown* — whether “reproduce” covers transformation into a database (research Q1; contrast NPPA’s explicit “any format or media”), and whether the annexure is PIB/GoI material rather than excluded third-party material. *Not established* — any clinical-claim use (content is an identity list).
- Reviewer action: inspect the PIB policy and the stored PDF; if annexure applicability is confirmed, record per-scope decisions with that evidence reference. Any restriction (e.g. acknowledgement form) belongs in `restrictions` text on restricted approvals.

**`nppa_prices` — NPPA ceiling-price lists and Gazette orders (IN, supported)**
- Official URL: https://nppa.gov.in/storage/uploads/pdf/Compendium-Prices-2022pdf-464b22085495ff4e3f8700c0e00cf45d.pdf (homepage https://nppa.gov.in/)
- Publication: registry date null; artifact publication date 2022-08-10.
- Artifact: `nppa-compendium-of-prices-2022.pdf`, application/pdf, 1,315,974 B, verified/active; SHA-256 `af77341daa9dc5e6a17823dfd62a45c504ac2efb1b8f3a9e0d48404150ff7e57`.
- Evidence on record: NPPA Copyright Policy — material may be reproduced free of charge in any format/media without specific permission, accurately and with prominent acknowledgement; third-party material excluded. Registry notes: scheduled formulations only; prices parsed solely to be discarded; MediMind stores no prices.
- Confirmed / restrictions / prohibited: *confirmed on record* — free reproduction in any format with accuracy + acknowledgement. *Unknown* — confirmatory check that the stored compendium PDF sits under that policy (registry research treats this as lower risk than the PIB annexure). *Prohibited by project rule* — storing/using price data; pricing documents are never clinical evidence.
- Reviewer action: as for PIB, per scope, with the NPPA policy as evidence reference; identity corroboration only.

### 4.2 Sources with an explicit permission requirement or prohibition on record

**`cdsco_manual` — CDSCO manual submissions (IN, manual_only)**
- Official URL: https://cdsco.gov.in/ · Formats: json · No artifact.
- Evidence on record: CDSCO Copyright Policy — contents may not be reproduced partially or fully without due permission from CDSCO. Manual transcription still needs operator licence attestation and, for claims, a permission scope.
- Unknown: whether CDSCO permission, if sought, would cover identity fields, claim extraction, storage, display, or publication (research Q2 — conservative planning answer is that permission is required until CDSCO says otherwise).
- Reviewer action: no automated supply exists; any future use needs inspected CDSCO permission evidence recorded per scope. Requires regulator correspondence — flag for operator/counsel track, not a quick dashboard decision.

**`cdsco_sugam_web` — CDSCO SUGAM search website (IN, excluded)**
- Official URL: https://cdsco.gov.in/ · No artifact. Registry: excluded — no automated collection from the approvals-search UI; search-UI JSON is not a licensed API.
- Reviewer action: none. Revisit only via `cdsco_manual` with permission scope.

**`ipc_nfi` — National Formulary of India (IN, permission_required)**
- Official URL: https://ipc.gov.in/ · Formats: json/csv · No artifact.
- Evidence on record: NFI is sold (digital/print) under IPC copyright; edition notices prohibit reproduction without prior written permission of IPC. Registry: best-structured Indian claim source *if licensed*.
- Unknown: whether IPC would grant a database licence for monograph facts, and at what scope/price (research Q4).
- Reviewer action: requires IPC written permission evidence before any scope can be decided affirmatively. Long-lead operator/counsel item.

**`ipc_pharmacopoeia` — Indian Pharmacopoeia monographs (IN, permission_required)**
- Official URL: https://ipc.gov.in/ · No artifact.
- Evidence on record: IP sold by subscription (IP Online); terms prohibit unauthorised circulation/copying. Registry: quality standards, not label claims; identity corroboration at most; never a clinical-claim source.
- Reviewer action: subscription/permission evidence required; clinical-claims scope should be assessed against content nature, not assumed.

**`pmbi_products` — PMBI Jan Aushadhi product and MRP list (IN, permission_required)**
- Official URL: https://pmbi.co.in/ · Formats: csv/xlsx · No artifact.
- Evidence on record: PMBI Copyright Policy — reproduction allowed after taking proper permission by mail, accurately and with prominent acknowledgement. Registry: identity fields only; MRP/unit-size columns discarded by adapter.
- Unknown: permission has not been requested/granted on record.
- Reviewer action: defined mechanism exists (mail request). Decision-ready only after a grant is received and cited as evidence.

**Manufacturer label sources — `abbott_india`, `cipla`, `dr_reddy`, `lupin`, `sun_pharma`, `torrent_pharma`, `zydus` (IN, permission_required, official_label)**
- Official URLs: **none recorded** in the registry for any of the seven (homepage/canonical empty) — the reviewer must locate each MAH’s official label source before any supply is contemplated.
- Evidence on record: manufacturer copyright. Sampled Indian MAH terms (CiplaMed, Sun Pharma) allow personal/non-commercial use only and prohibit scraping without prior written permission; Sun’s sampled terms include an express scraping prohibition. Registry posture: structured/manual supply only under a recorded per-MAH licence; no automated fetching.
- Unknown: per-MAH terms for Abbott India, Dr. Reddy’s, Lupin, Torrent, and Zydus were not individually sampled — the sampled-terms basis is a flagged planning assumption (research §4), not per-company evidence.
- Reviewer action: per-MAH terms inspection + written licence per company before any scope decision. Seven separate human/legal reviews; do not generalize one MAH’s terms to another.

### 4.3 Unresolved sources (no licence classification on record)

**`nlem` — National List of Essential Medicines (IN, permission_required)**
- Official URL: https://cdsco.gov.in/opencms/resources/UploadCDSCOWeb/2018/UploadConsumer/nlem2022.pdf (homepage https://www.mohfw.gov.in/)
- Artifact: `cdsco-nlem-2022.pdf`, application/pdf, 4,688,521 B, verified/active; SHA-256 `17dfa27760a73cee226392109a4e96f2594921431cfd6b7a8acfe8eab5e01533`. Registry formats (csv/json/xlsx, operator-transcribed) do not describe this PDF; publication date not recorded.
- Evidence on record: unresolved — no single governing reuse text located (MoHFW vs host-domain policies conflict); written clarification required (research Q3). Phase 4.5 research *read* this document for proposals (6 of 32); reading/research does not establish a usage right, and the staging gate blocks use until decided.
- Reviewer action: obtain/inspect governing text or MoHFW clarification; until then every scope lacks a basis for an affirmative decision.

**`gujarat_edl` — Gujarat Essential Drugs List 2025-26 (IN, permission_required)**
- Official URL: https://gmscl.gujarat.gov.in/images/pdf/EDL_2025_2026.pdf
- Artifact: `gujarat-edl-2025-2026.pdf`, application/pdf, 737,749 B, verified/active; SHA-256 `73df25962cf941b10fb513c3fd4c896e6383e5ac8a265ed604f0f9d7dfc5f2ac`.
- Evidence on record: none — no licence classification researched or recorded. 26 of 32 Phase 4.5 proposals cite this document; that research reading establishes no right.
- Reviewer action: licence research/classification first (GMSCL/GoG terms), then per-scope decisions.

**`delhi_eml` — Delhi Essential Medicines List 2013 (IN, permission_required)**
- Official URL: https://aaagh.delhi.gov.in/sites/default/files/aaagh/circulars-orders/essentialmedicineslist2013_1.pdf
- Artifact: `delhi-essential-medicines-list-2013.pdf`, application/pdf, 1,513,070 B, verified/active; SHA-256 `dd0fd7940087188fcdcbbe675efe7df7c43de4ea6161b6b6bdcf43bd1d105050`.
- Evidence on record: none (unresearched). Registry notes: superseded 2013 list; identity/presence evidence only; OCR-grade source.
- Reviewer action: licence research first; also weigh superseded status before any identity_only reliance.

**`nhsrc_aam_shc_eml` / `nhsrc_aam_phc_uphc_eml` — NHSRC Ayushman Arogya Mandir lists (IN, permission_required)**
- Official URLs: https://qps.nhsrcindia.org/sites/default/files/2026-06/AAM-SHC-EML.pdf and https://qps.nhsrcindia.org/sites/default/files/2026-06/AAM-PHC_UPHC-EML.pdf (homepage https://nhsrcindia.org/)
- Artifacts: `nhsrc-aam-shc-eml.pdf`, 742,559 B, SHA-256 `113d4e6a94a6a0d05b11fdaa939554ca67e961dc76bd9200ab7e26d3e78821fb`; `nhsrc-aam-phc-uphc-eml.pdf`, 645,700 B, SHA-256 `0677d3c5cd39d8f093cc37d6bdd0af03993aa123896ad9c095fae22d85a586f0`; both application/pdf, verified/active.
- Evidence on record: none — licence classification unresearched; no prior registry entry existed before Phase 4.12. Name-only identity evidence; the two lists are distinct sources and must be decided separately.
- Reviewer action: licence research for each list independently.

**`who_eml_2025` — WHO Model List of Essential Medicines 2025, 24th (GLOBAL, permission_required)**
- Official URL: https://iris.who.int/server/api/core/bitstreams/17642505-ecd3-4940-a691-4f1dfa0d835a/content (homepage https://www.who.int/)
- Artifact: `who-eml-2025-24th-list.pdf`, application/pdf, 1,364,687 B, verified/active; SHA-256 `69daf7c8399b85978ba85e143d3af34e6ccf7f3d493b1e056daa7ef909d64eb2`.
- Evidence on record: recorded in Phase 4.5 research as CC BY-NC-SA — exact version and IGO terms **unverified** from document front matter. Jurisdiction GLOBAL; supplementary international presence evidence only; never Indian approval.
- Reviewer action: confirm licence text/version from the document itself and obtain legal review of NC/SA implications before any affirmative scope decision; Indian identity staging remains unavailable for this source by jurisdiction design regardless of licence outcome.

**`ema_medicines` — EMA medicines output report (EU, permission_required)**
- Official URL: https://www.ema.europa.eu/en/documents/report/medicines-output-medicines-report_en.xlsx (homepage https://www.ema.europa.eu/en)
- Artifact: `ema-medicines-output-report.xlsx`, spreadsheet, 910,023 B, verified/active; SHA-256 `9998be545198fef589dd932ee3262b9917b4e030d69d7e2eda48653f97075fb1`.
- Evidence on record: none — reuse terms not captured in repo research. EU product index, not product information; must never be presented as Indian approval.
- Reviewer action: reuse-terms research first; jurisdiction limits any use to supplementary non-Indian evidence.

### 4.4 Excluded source

**`mohfw_stg` — MoHFW Standard Treatment Guidelines (IN, excluded)**
- Official URL: https://clinicalestablishments.mohfw.gov.in/standard-treatment-guidelines
- Evidence on record: mixed/unknown portal policies; documents contain dosing regimens. Registry: excluded — guideline statements are not medicine-label claims and dosage annexures must not be ingested; revisit only under a dedicated governance decision.
- Reviewer action: none under the current registry posture.

## 5. What the independent reviewer can do next (in readiness order)

This ordering reflects *evidence readiness only*; it does not pre-decide
any outcome.

1. **PIB (`pib_pmbjp`) and NPPA (`nppa_prices`)** — policy text is already
   captured in repo research. Inspect the live policy + stored PDFs,
   resolve the recorded caveats (PIB annexure applicability / database
   transformation; NPPA compendium coverage), then record per-scope
   decisions with evidence + reason. Identity scopes are the only ones
   with any content basis; clinical_claims has none for either source.
2. **PMBI (`pmbi_products`)** — mechanism is defined (permission by mail)
   but no grant is on record; decision-ready only after requesting it.
3. **Unresearched six** (`nlem`, `gujarat_edl`, `delhi_eml`, NHSRC×2,
   `ema_medicines`) plus **`who_eml_2025`** verification — licence
   research/clarification must precede decisions; `deferred` with a reason
   is available in the form where evidence is intentionally pending.
4. **Permission-gated regulated/label sources** (`cdsco_manual`, IPC×2,
   seven manufacturers) — require written permissions/licences from the
   rights holders; several are long-lead operator/counsel tracks. The
   seven manufacturers additionally need their official URLs and
   per-company terms recorded (currently absent/sampled).
5. **Excluded** (`cdsco_sugam_web`, `mohfw_stg`) — no reviewer action
   without a separate governance decision to un-exclude.

For every recorded decision: choose the scope deliberately (the five
concepts in §2 map to seven stored scopes), cite the inspected evidence,
state the reason, and use `permitted_with_restrictions` + restrictions
text where conditions (accuracy, acknowledgement, identity-only limits,
price discarding) must bind. Remember that only an exact latest
`identity_only = permitted` satisfies identity staging, and that no
licence decision in this phase stages, ingests, or publishes anything by
itself.

## 6. Dashboard change proposals (not implemented; operator approval required)

1. **Human scope labels:** show the §2 concept labels alongside stored
   keys (e.g. `identity_only` — “Identity extraction”) in the scope
   status list and decision form, after the operator confirms the
   `display` → “Internal review” and `reproduce`/`publish` split semantics.
2. **Manufacturer URLs:** record official label-source URLs for the seven
   MAH sources (registry data change — needs approval; none invented here).
3. **Registry publication dates:** populate where known (currently null on
   all rows; artifact dates partially cover PIB/NPPA).
4. **Evidence pointers:** optionally surface a per-source evidence link
   (policy URL/document) in the review panel so the reviewer inspects from
   one place. No licence text should be paraphrased by the system into a
   conclusion.

## 7. Boundaries respected in this phase

No licence decision was recorded or recommended; no legal conclusion was
drawn; no source record, permission, artifact, or user was changed or
created; no synchronization, ingestion, staging, or publication occurred;
the dashboard was inspected but not modified (Phase 4.16 already supports
the workflow). Production reads were authenticated GETs only (registry +
per-source histories), plus the normal login/logout audit footprint.

**Stopped for operator review.** Next step requires the operator’s
independent Data Reviewer to inspect evidence in the hosted dashboard and
record decisions per scope; this report should be read alongside the
“Review source” panel for each source.
