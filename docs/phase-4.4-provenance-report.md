# Phase 4.4 — Provenance Report

Every document fetched in this pilot, with exact URL, hash, and
disposition. Originals preserved under `backend/var/source_documents/`
(gitignored). Retrieval date for all: 2026-12-12 (UTC), single polite
request each, descriptive User-Agent, no retries against failures.

## Per-document provenance

| # | Document | Source URL | Saved file | Bytes | SHA-256 | Pages | Organisation / jurisdiction | Registry | Disposition |
|---|---|---|---|---|---|---|---|---|---|
| 1 | PIB PMBJP annexure (2,110 medicines till 31.12.2025) | static.pib.gov.in/…/doc202626781701.pdf | `pib/pib-pmbjp-annexure-2110-medicines-2025-12-31.pdf` | 1,670,737 | `f54a140d9dc82880dcbb7672c18942417e8c9fe904376c742b6319665cdf9a08` | 97 | PIB, Govt. of India / IN | `pib_pmbjp` supported | **Staged disposable only**: 2,040 `pending_review`, unpublished, 0 claims. Page+serial+drug-code reference on every record; file hash on every source row |
| 2 | NPPA Compendium of Prices 2022 | nppa.gov.in/storage/uploads/pdf/Compendium-Prices-2022pdf-…pdf | `nppa/nppa-compendium-of-prices-2022.pdf` | 1,315,974 | `af77341daa9dc5e6a17823dfd62a45c504ac2eFB1b8f3a9e0d48404150ff7e57` | 31 | NPPA, Govt. of India / IN | `nppa_prices` supported | **Corroboration only**: analytically compared (292 section ingredients; 133 exact / 195 full-text matches vs PIB). No identities staged; prices discarded; provenance kept independent — no merging with PIB records |
| 3 | NLEM 2022 (CDSCO-hosted PDF) | cdsco.gov.in/opencms/resources/UploadCDSCOWeb/2018/UploadConsumer/nlem2022.pdf | `nlem/cdsco-nlem-2022.pdf` | 4,688,521 | `17dfa27760a73cee226392109a4e96f2594921431cfd6b7a8acfe8eab5e01533` | 135 | CDSCO / MoHFW, Govt. of India / IN | `nlem` **permission-required** | **Not staged — BLOCKED**: registry gate requires licence evidence (none presented; evidence not bypassed). Layout assessed (compressed single-line section rows). Phase 4 research also records CDSCO may restrict reproduction of its contents without permission — reviewer must clear both points |
| 4 | Gujarat EDL 2025-26 | gmscl.gujarat.gov.in/images/pdf/EDL_2025_2026.pdf | `gmscl-gujarat/gujarat-edl-2025-2026.pdf` | 737,749 | `73df25962cf941b10fb513c3fd4c896e6383e5ac8a265ed604f0f9d7dfc5f2ac` | 36 | Gujarat Medical Services Corp. / IN | *none* | **Not staged — BLOCKED (no registry entry)**: clean item table (~1,295 item rows) identified as a future adapter candidate pending a licence classification decision |
| 5 | Delhi Essential Medicines List 2013 | aaagh.delhi.gov.in/sites/default/files/aaagh/circulars-orders/essentialmedicineslist2013_1.pdf | `delhi-eml/delhi-essential-medicines-list-2013.pdf` | 1,513,070 | `dd0fd7940087188fcdcbbe675efe7df7c43de4ea6161b6b6bdcf43bd1d105050` | 68 | Directorate of Health Services, Govt. of NCT Delhi / IN | *none* | **Not staged — BLOCKED (no registry entry)**; also superseded (2013) and OCR-grade scanned PDF — low value |
| 6 | NHSRC AAM SHC EML | qps.nhsrcindia.org/sites/default/files/2026-06/AAM-SHC-EML.pdf | `nhsrc/nhsrc-aam-shc-eml.pdf` | 742,559 | `113d4e6a94a6a0d05b11fdaa939554ca67e961dc76bd9200ab7e26d3e78821fb` | 5 | NHSRC (MoHFW) / IN | *none* | **Not staged — BLOCKED (no registry entry)**; name-only list (~80 medicines, no strength/form columns) |
| 7 | NHSRC AAM PHC/UPHC EML | qps.nhsrcindia.org/sites/default/files/2026-06/AAM-PHC_UPHC-EML.pdf | `nhsrc/nhsrc-aam-phc-uphc-eml.pdf` | 645,700 | `0677d3c5cd39d8f093cc37d6bdd0af03993aa123896ad9c095fae22d85a586f0` | 7 | NHSRC (MoHFW) / IN | *none* | **Not staged — BLOCKED (no registry entry)**; name-only list (~132 medicines) |
| 8 | CDSCOOnline Drugs page | cdscoonline.gov.in/CDSCO/Drugs | `cdsco/cdscoonline_drugs_page.html` | 15,806 | `05baef157cbfec56d76c3c9aed1beddfc6336e4e2bbd41af2114eddcf795f07a` | n/a | CDSCO / IN | `cdsco_manual` (manual only) | **Not a document**: JS portal landing page; no portal scraping performed; manual-submission path unchanged |
| 9 | FDA media/71494 | fda.gov/media/71494/download | — | — | — | — | US FDA / US | *none* | **Retrieval failed (HTTP 404)**; 10-byte error body discarded; not retried repeatedly; US jurisdiction outside this IN pilot regardless |

## Licence posture summary

- **PIB annexure**: PIB reuse-free policy (Phase 4 research finding:
  PIB content reusable with accuracy/acknowledgement, excluding
  third-party material). Pilot treated it as identity-only under the
  existing registry policy; staged `licence_status='unknown'` —
  a human reviewer still records the licence decision per source
  before any production use. No claims taken from it.
- **NPPA compendium**: official publication, freely downloadable;
  Phase 4 research records NPPA lists may be reproduced free.
  Used for corroboration only; prices discarded; staged status
  would likewise remain `unknown` if ever staged.
- **NLEM 2022**: registry gate (`permission-required`) not bypassed.
  Evidence required to proceed: written MoHFW/CDSCO permission for
  NLEM list reproduction/extraction, or a documented policy decision
  classifying the official NLEM PDF as free-to-use — plus reviewer
  confirmation given Phase 4's CDSCO reproduction restriction.
- **State/NHSRC lists (rows 4–7)**: official government publications,
  but no registry source exists. Required before any staging:
  reviewer licence classification per source, registry entries, and
  dedicated adapters (Gujarat is the only one with strength/form
  columns; NHSRC lists are name-only).
- **CDSCOOnline**: portal scraping was not performed and CDSCO
  manual-submission rules (forced `pending_review`, licence
  attestation) remain unchanged.

## Provenance mechanics verified in this pilot

- Whole-file SHA-256 stamped on every staged source row; CLI preview
  reports carry `file_sha256` matching the preserved originals.
- Per-record reference (`PIB annexure p.<n> S.No.<serial>
  DrugCode.<code>`) resolves every staged identity to its exact
  source page; automated page-match verified 2,040/2,040.
- NPPA corroboration kept independent provenance: matches are
  reported analytically with NPPA page references; no PIB record was
  merged with, attributed to, or verified by NPPA data.
- Source authenticity was never conflated with licence permission or
  clinical verification: all staged records remain `pending_review`
  with `licence_status='unknown'` and unverified sources.

## Unresolved issues

1. Reviewer licence decisions pending for PIB/NPPA (record per source
   in the review workflow) and for NLEM/state/NHSRC sources above.
2. NLEM 2022 needs a dedicated compressed-row parser before any
   extraction beyond assessment.
3. Gujarat EDL adapter + registry entries are future work pending
   licence classification.
4. FDA media/71494 URL is dead (404) — operator to supply a corrected
   official URL if US corroboration is wanted later.
5. NPPA 2026 compendium link absent at retrieval — recheck manually
   at next pilot; do not hammer the endpoint.
6. Serial-2111 anomaly and name-only duplicate groups (11) need
   reviewer disposition before any production staging.
