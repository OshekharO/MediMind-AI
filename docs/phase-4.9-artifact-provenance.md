# Phase 4.9 — Artifact provenance and inventory

## What is preserved per artifact (`evidence_artifacts`)

Stable UUID, SHA-256 (unique — one row per distinct document bytes),
original filename (sanitized display name only), server-generated object
key (never exposed via API), MIME type determined by content sniffing,
file size, source URL, source organisation, document title, publication
date, retrieval timestamp, jurisdiction (`IN/US/GB/EU/GLOBAL`), status
(`stored|verified|hash_mismatch|missing|rejected`), expected SHA-256 when
supplied, uploader, verification timestamp, created/updated timestamps.
Links to review items (`evidence_artifact_links`) carry the exact locator
(page/section/item code). Every lifecycle action appends an
`evidence_artifact_events` row (append-only by trigger).

Invariants: originals are never overwritten (unique SHA-256; the local
store refuses different bytes under an existing key; no delete operation
exists in the service or API); a successful upload is recorded as
integrity evidence only — it is **not** evidence of legal reuse
permission, and `sources.manage` eligibility rules from Phase 4.2 are
untouched. Existing Phase 4.4/4.5 SHA-256 values are the expected-hash
inputs for migration (see below), never recomputed-and-replaced.

## Known local corpus (migration candidates — not uploaded in this phase)

| Document | Local path | Pages | SHA-256 (recorded Phase 4.4) | Jurisdiction / org |
|---|---|---|---|---|
| PIB PMBJP annexure (2110 medicines) | `backend/var/source_documents/pib/pib-pmbjp-annexure-2110-medicines-2025-12-31.pdf` | 97 | `f54a140d9dc82880dcbb7672c18942417e8c9fe904376c742b6319665cdf9a08` | IN / PIB |
| NPPA compendium of prices 2022 | `backend/var/source_documents/nppa/nppa-compendium-of-prices-2022.pdf` | 31 | `af77341daa9dc5e6a17823dfd62a45c504ac2efb1b8f3a9e0d48404150ff7e57` | IN / NPPA |
| NLEM 2022 (CDSCO) | `backend/var/source_documents/nlem/cdsco-nlem-2022.pdf` | 135 | `17dfa27760a73cee226392109a4e96f2594921431cfd6b7a8acfe8eab5e01533` | IN / CDSCO |
| Gujarat EDL 2025-26 | `backend/var/source_documents/gmscl-gujarat/gujarat-edl-2025-2026.pdf` | 36 | `73df25962cf941b10fb513c3fd4c896e6383e5ac8a265ed604f0f9d7dfc5f2ac` | IN / GMSCL |
| Delhi EML 2013 | `backend/var/source_documents/delhi-eml/delhi-essential-medicines-list-2013.pdf` | 68 | `dd0fd7940087188fcdcbbeb5e675efe7df7c43de4ea6161b6b6bdcf43bd1d105050` | IN / Delhi |
| NHSRC SHC EML | `backend/var/source_documents/nhsrc/nhsrc-aam-shc-eml.pdf` | — | `113d4e6a94a6a0d05b11fdaa939554ca67e961dc76bd9200ab7e26d3e78821fb` | IN / NHSRC |
| NHSRC PHC/UPHC EML | `backend/var/source_documents/nhsrc/nhsrc-aam-phc-uphc-eml.pdf` | — | `0677d3c5cd39d8f093cc37d6bdd0af03993aa123896ad9c095fae22d85a586f0` | IN / NHSRC |
| WHO Model List 24th ed. 2025 | `backend/var/source_documents/who/who-eml-2025-24th-list.pdf` | 74 | `69daf7c8399b85978ba85e143d3af34e6ccf7f3d493b1e056daa7ef909d64eb2` | GLOBAL / WHO |
| EMA medicines export (XLSX) | `backend/var/source_documents/ema/ema-medicines-output-report.xlsx` | — | `9998be545198fef589dd932ee3262b9917b4e030d69d7e2eda48653f97075fb1` | EU / EMA |

These nine documents (plus portals HTML snapshots under
`backend/var/source_documents/portals/`) are the Phase 4.10 migration
inventory. Upload order recommendation: PIB and NLEM first (the staged
corpus + primary corroboration), each with `--expected-sha256` from the
table above and `--link-item` per item locator batches handled by a
future scripted pass — the CLI links one item per upload today; bulk
linking belongs with the migration plan, not this phase. Until a document
is uploaded, the dashboard honestly shows "not yet uploaded" for it;
until its licence decision is recorded, eligibility stays unresolved
regardless of hash status.

## Integrity semantics

- At upload: server hashes received bytes; if an expected hash was
  supplied and differs, the object is still stored (evidence preservation)
  but status is `hash_mismatch` and it is never badged verified.
  Read-back re-hash after put must match before status can be `verified`.
- Duplicate bytes (same SHA-256) return the existing row
  (`created: false`) with a `duplicate_upload` event — no second object,
  no silent replacement.
- At retrieval: bytes are re-hashed; mismatch → 409 + status/event flip,
  bytes are not served. Absent object → 404 + status/event `missing`.
- `verify` re-runs the same check on demand; `reconcile` compares DB
  object keys against a full store listing and reports missing/orphans.
