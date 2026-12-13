# Phase 4.10 Stage D — Production Evidence Corpus Migration Report

Verdict: **BLOCKED** (inventory and preflight passed; upload via the
authorized API is impossible with the currently deployed backend —
root cause identified, no bypass attempted, no corpus uploaded)

## Original corpus (Stage A inventory gate — PASSED)

All nine documents were identified from the Phase 4.4 provenance /
source-download reports, cross-checked against the Phase 4.5 internet
research report and the Phase 4.9 artifact-provenance inventory, and
re-hashed directly from the preserved originals under
`backend/var/source_documents/`. Every size and full SHA-256 matches
the recorded provenance exactly (NPPA hash in the 4.4 report is
mixed-case; computed value matches case-insensitively. The 4.9 doc's
Delhi hash contains a one-character typo; the file matches the primary
4.4 record). Total: **13,589,020 bytes**.

| # | Filename | Bytes | SHA-256 (recomputed = recorded) | Source URL |
|---|---|---|---|---|
| 1 | `pib-pmbjp-annexure-2110-medicines-2025-12-31.pdf` | 1,670,737 | `f54a140d9dc82880dcbb7672c18942417e8c9fe904376c742b6319665cdf9a08` | static.pib.gov.in/WriteReadData/specificdocs/documents/2026/feb/doc202626781701.pdf |
| 2 | `nppa-compendium-of-prices-2022.pdf` | 1,315,974 | `af77341daa9dc5e6a17823dfd62a45c504ac2efb1b8f3a9e0d48404150ff7e57` | nppa.gov.in/storage/uploads/pdf/Compendium-Prices-2022pdf-…pdf |
| 3 | `cdsco-nlem-2022.pdf` | 4,688,521 | `17dfa27760a73cee226392109a4e96f2594921431cfd6b7a8acfe8eab5e01533` | cdsco.gov.in/opencms/resources/UploadCDSCOWeb/2018/UploadConsumer/nlem2022.pdf |
| 4 | `gujarat-edl-2025-2026.pdf` | 737,749 | `73df25962cf941b10fb513c3fd4c896e6383e5ac8a265ed604f0f9d7dfc5f2ac` | gmscl.gujarat.gov.in/images/pdf/EDL_2025_2026.pdf |
| 5 | `delhi-essential-medicines-list-2013.pdf` | 1,513,070 | `dd0fd7940087188fcdcbbe675efe7df7c43de4ea6161b6b6bdcf43bd1d105050` | aaagh.delhi.gov.in/sites/default/files/aaagh/circulars-orders/essentialmedicineslist2013_1.pdf |
| 6 | `nhsrc-aam-shc-eml.pdf` | 742,559 | `113d4e6a94a6a0d05b11fdaa939554ca67e961dc76bd9200ab7e26d3e78821fb` | qps.nhsrcindia.org/sites/default/files/2026-06/AAM-SHC-EML.pdf |
| 7 | `nhsrc-aam-phc-uphc-eml.pdf` | 645,700 | `0677d3c5cd39d8f093cc37d6bdd0af03993aa123896ad9c095fae22d85a586f0` | qps.nhsrcindia.org/sites/default/files/2026-06/AAM-PHC_UPHC-EML.pdf |
| 8 | `who-eml-2025-24th-list.pdf` | 1,364,687 | `69daf7c8399b85978ba85e143d3af34e6ccf7f3d493b1e056daa7ef909d64eb2` | iris.who.int/server/api/core/bitstreams/17642505-ecd3-4940-a691-4f1dfa0d835a/content |
| 9 | `ema-medicines-output-report.xlsx` | 910,023 | `9998be545198fef589dd932ee3262b9917b4e030d69d7e2eda48653f97075fb1` | ema.europa.eu/en/documents/report/medicines-output-medicines-report_en.xlsx |

Retrieval date for all: 2026-12-12 (UTC) per the Phase 4.4/4.5 records
(PIB/NPPA carry exact timestamp 2026-12-12T13:13:13Z). No file was
modified, re-saved, or normalized; hashing was read-only.

## Production preflight (Stage B — PASSED)

- `/health` 200, `/ready` 200; Stage C backend live; migrations 17/17.
- Exactly 1 active Super Admin; authenticated `/me` confirms
  `sources.manage` and `evidence.view` present (11 permissions).
- Bucket `medimind-evidence` private, 25 MiB file limit, 5 allowed
  MIME types, **0 objects**; artifact DB holds only the B7 tombstone
  (lifecycle `removed`); no hash collisions with the nine corpus
  documents; medicines/claims/review items/decisions all 0.

## Upload attempt and blocker (Stages C/D — STOPPED at document 1)

Sequential upload began with document 1 (PIB, 1,670,737 bytes) via the
authenticated artifact API (`POST /api/admin/artifacts/upload`,
purpose `evidence`, full expected SHA-256 and provenance fields
supplied). The request was rejected before the handler:

```
HTTP 413  {"detail": "Request body too large"}
```

Root cause (deployed code, commit `14bab7b`, `backend/app/main.py`):
`MaxRequestBodyMiddleware` applies a **65,536-byte (64 KiB) ceiling to
every HTTP route** based on `Content-Length`. All nine corpus documents
(0.6–4.7 MB) exceed it, so no corpus upload can ever pass the HTTP API
as deployed. The Stage B7 smoke upload succeeded only because that
file was 965 bytes. The artifact service's own 25 MiB limit and the
bucket's 25 MiB limit are unreachable through HTTP today.

State reconciliation after the rejection (read-only): artifacts still
exactly 1 (B7 tombstone), artifact events still 9, storage folders 0
(bucket empty) — **nothing was partially created**. The only deltas
are this attempt's `login_success` audit row (19 → 20) and its session
row (8 → 9; the aborted script exited before logout, so that session
remains until natural expiry/revocation — no credential material was
printed or exposed). `/health` and `/ready` remain 200.

### Why execution stopped instead of working around it

- Sending bodies without `Content-Length` (chunked) would slip past
  the middleware's explicit check — that is circumventing a security
  control, expressly against Stage D safety rules. Not attempted.
- The local CLI also calls the same `ArtifactService`, but (a) Stage D
  §7 mandates the authenticated artifact API, (b) CLI uploads record a
  NULL actor, violating Stage D §10's requirement that audit events
  identify the uploading Super Admin, and (c) silently switching
  channel mid-gate would exceed the authorization as written. Not used.
- Fixing the middleware requires a code change plus redeployment,
  neither authorized in Stage D.

## Required remediation (separate approval)

Minimal, scoped fix in `backend/app/main.py`: make
`MaxRequestBodyMiddleware` path-aware — keep the 64 KiB ceiling for all
routes **except** `POST /api/admin/artifacts/upload`, which gets a
ceiling of `settings.artifact_max_bytes` plus a small multipart
overhead allowance. Preserve the existing chat-side 413 tests
(`test_production_config.py`) and add coverage: oversized chat body
still 413; upload-sized body (>64 KiB, ≤ max) passes middleware to the
handler; body above the artifact ceiling still 413. Then redeploy via
a Gate 2-style backend deployment approval, re-run this Stage D gate
unchanged (the sequential upload script is idempotent-safe: hashes
absent → upload; the just-proven 413 left no partial state).

Alternative if the operator prefers: explicitly authorize the CLI
channel for this migration, accepting NULL uploaded-by attribution
(or approve a CLI `--actor-id` enhancement under the same code-change
gate). The API fix is recommended — it restores the intended contract
(bucket limit = service limit = HTTP limit) and keeps authenticated
actor attribution.

## Limitations / skipped checks

- Stages E (retrieval verification), F (access-control spot checks on
  corpus artifacts), G (provenance/audit of uploads), and H (final
  inventory) were not executed because no document was uploaded; the
  Gate 2 session already evidenced anonymous/CSRF/Origin behavior of
  the same deployed API.
- Provenance metadata for upload (URLs, organisations, titles,
  jurisdictions IN×7/GLOBAL/EU, publication dates where recorded,
  retrieval timestamps) was fully prepared and validated locally; it
  is recorded in §Original corpus above and in the upload manifest
  used for the attempt. Two publication dates (NLEM, state lists,
  WHO, EMA) are not recorded in the Phase 4.4/4.5 reports to day
  precision and would be omitted rather than fabricated.
- One documentation typo noted: Delhi SHA-256 in
  `docs/phase-4.9-artifact-provenance.md` differs by one character
  from the primary Phase 4.4 record; the local file matches the 4.4
  record exactly (verified by recomputation).

## Stop point

Per Stage D instructions, execution stops here. No corpus document was
uploaded, no object exists in the bucket, no medicine/claim/review/
publication data changed, and no code, schema, configuration, commit,
or push was touched. Awaiting operator decision on the remediation
path above (middleware fix + redeploy gate, or explicit CLI-channel
authorization) before Stage D is re-attempted.
