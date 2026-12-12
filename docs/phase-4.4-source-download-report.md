# Phase 4.4 — Source Download Report

Operator authorisation (Phase 4.4): downloading and processing publicly
accessible official government documents using the development
environment's HTTP capability. No login-protected portal was accessed,
no CAPTCHA/access control bypassed, each URL fetched once with a
descriptive User-Agent. Original bytes are preserved unmodified under
`backend/var/source_documents/` (gitignored local evidence store);
SHA-256 was computed on the preserved file before any extraction.

## 1. Primary source — PIB PMBJP annexure (retrieved)

| Field | Value |
|---|---|
| Document URL | https://static.pib.gov.in/WriteReadData/specificdocs/documents/2026/feb/doc202626781701.pdf |
| Official release | https://www.pib.gov.in/PressReleasePage.aspx?PRID=2224371&lang=1&reg=1 (Release ID 2224371) |
| Retrieved (UTC) | 2026-12-12T13:13:13Z |
| Saved as | `backend/var/source_documents/pib/pib-pmbjp-annexure-2110-medicines-2025-12-31.pdf` |
| Original filename | `doc202626781701.pdf` |
| Size | 1,670,737 bytes |
| SHA-256 | `f54a140d9dc82880dcbb7672c18942417e8c9fe904376c742b6319665cdf9a08` |
| Pages | 97 |
| Publication date | 06 FEB 2026 (release page; PDF created 2026-02-06 +05:30) |
| Coverage | List of 2,110 generic medicines under PMBJP till 31.12.2025 |
| Source organisation | Press Information Bureau, Government of India — annexure to the Union Minister for Chemicals & Fertilizers' Lok Sabha written reply |
| Jurisdiction | IN |
| Registry | `pib_pmbjp` — supported, identity-only |
| Licence classification | PIB reuse-free policy per Phase 4 research; staged `licence_status` remains `unknown` for reviewer decision |

Metadata sidecar: `backend/var/source_documents/pib/metadata.json`.
The release page text independently confirms "The list of 2110 generic
medicines is enclosed as Annexure" (fetched once during this pilot).

## 2. Secondary source — NPPA (retrieved)

Discovery pages fetched once each: `/en/compendiumofprice`,
`/en/view_more`, `/en`. Findings:

- The compendium page links the **2022** and **2016** compendium PDFs.
  **No 2026 compendium PDF link was present at retrieval** (recorded,
  not retried repeatedly).
- `view_more` / homepage links were overwhelmingly tender sheets and
  registration forms, not formulation price notifications; not pursued.

Downloaded (2022 compendium):

| Field | Value |
|---|---|
| Document URL | https://nppa.gov.in/storage/uploads/pdf/Compendium-Prices-2022pdf-464b22085495ff4e3f8700c0e00cf45d.pdf |
| Landing page | https://nppa.gov.in/en/compendiumofprice |
| Retrieved (UTC) | 2026-12-12T13:13:13Z |
| Saved as | `backend/var/source_documents/nppa/nppa-compendium-of-prices-2022.pdf` |
| Size | 1,315,974 bytes |
| SHA-256 | `af77341daa9dc5e6a17823dfd62a45c504ac2eFB1b8f3a9e0d48404150ff7e57` |
| Pages | 31 |
| Document date | Updated as on 10.08.2022 (disclaimer page); table references Gazette S.O. 1499(E) 30.03.2022 |
| Source organisation | National Pharmaceutical Pricing Authority, Dept. of Pharmaceuticals, Ministry of Chemicals & Fertilizers |
| Jurisdiction | IN |
| Registry | `nppa_prices` — supported, identity corroboration only; prices discarded |

Metadata sidecar: `backend/var/source_documents/nppa/metadata.json`.

## 3. Additional operator-supplied URLs (assessed)

All fetched once on 2026-12-12 with the same polite single-request
method. Full provenance/licence disposition is in
`docs/phase-4.4-provenance-report.md`; download outcomes:

| URL | HTTP | Saved file | Bytes | SHA-256 (prefix) | Pages |
|---|---|---|---|---|---|
| https://cdsco.gov.in/opencms/resources/UploadCDSCOWeb/2018/UploadConsumer/nlem2022.pdf | 200 PDF | `nlem/cdsco-nlem-2022.pdf` | 4,688,521 | `17dfa277…` | 135 |
| https://cdscoonline.gov.in/CDSCO/Drugs | 200 HTML | `cdsco/cdscoonline_drugs_page.html` | 15,806 | `05baef15…` | n/a (web page) |
| https://gmscl.gujarat.gov.in/images/pdf/EDL_2025_2026.pdf | 200 PDF | `gmscl-gujarat/gujarat-edl-2025-2026.pdf` | 737,749 | `73df2596…` | 36 |
| https://aaagh.delhi.gov.in/sites/default/files/aaagh/circulars-orders/essentialmedicineslist2013_1.pdf | 200 PDF | `delhi-eml/delhi-essential-medicines-list-2013.pdf` | 1,513,070 | `dd0fd794…` | 68 |
| https://qps.nhsrcindia.org/sites/default/files/2026-06/AAM-SHC-EML.pdf | 200 PDF | `nhsrc/nhsrc-aam-shc-eml.pdf` | 742,559 | `113d4e6a…` | 5 |
| https://qps.nhsrcindia.org/sites/default/files/2026-06/AAM-PHC_UPHC-EML.pdf | 200 PDF | `nhsrc/nhsrc-aam-phc-uphc-eml.pdf` | 645,700 | `0677d3c5…` | 7 |
| https://www.fda.gov/media/71494/download | **404** | — (10-byte error body discarded) | — | — | — |

CDSCOOnline `/CDSCO/Drugs` is a JavaScript portal landing page
(navigation links only in static HTML): it is not a downloadable
document, and the portal was **not** scraped beyond this single page
fetch. The FDA media URL returned 404 and was not retried repeatedly;
the document identity could not be confirmed (and a US document would
be out of scope for this IN pilot in any case).

## 4. Handling guarantees

- Originals preserved byte-for-byte; extraction never overwrites them.
- Hash computed before extraction; the CLI preview re-computes and
  matches the same SHA-256 (`file_sha256` in preview reports).
- No document was taken from any non-official mirror.
- Nothing was connected to production Supabase; downloads landed only
  in the local gitignored evidence store.
