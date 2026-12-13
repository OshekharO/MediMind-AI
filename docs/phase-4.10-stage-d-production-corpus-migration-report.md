# Phase 4.10 Stage D — Production Evidence Corpus Migration Report (Authorized Rerun)

Verdict: **PASS** (all nine documents uploaded as new artifacts via the
deployed authenticated API, independently verified and hash-matched;
no medicine/claim/review/publication data touched)

Supersession note: this report replaces the first-attempt report at
this path (verdict BLOCKED, HTTP 413 before the handler, no partial
state). That record is preserved in commit `170724e`. Remediation
`170724e` was deployed and verified by
`docs/phase-4.10-stage-d-upload-limit-deployment-verification-report.md`
(PASS WITH LIMITATIONS, 2026-12-13T01:39Z) before this rerun.
Execution window: 2026-12-13T02:00:43Z–02:03:11Z, one Super Admin
session, strictly sequential uploads, no retries. No credential,
cookie, CSRF token, DSN, or storage object key was printed or stored
in the working result file.

## Corpus inventory (Stage A — PASSED before any production call)

Recomputed read-only from the preserved originals under
`backend/var/source_documents/`; every size and full SHA-256 matches
the Phase 4.4 primary provenance records exactly. Total **13,589,020
bytes**. As previously documented, the Phase 4.9 document's Delhi
SHA-256 contains a one-character typo; the Phase 4.4 record above and
the recomputed local hash (identical) are authoritative.

| # | Filename | Bytes | Full SHA-256 |
|---|---|---:|---|
| 1 | `pib-pmbjp-annexure-2110-medicines-2025-12-31.pdf` | 1,670,737 | `f54a140d9dc82880dcbb7672c18942417e8c9fe904376c742b6319665cdf9a08` |
| 2 | `nppa-compendium-of-prices-2022.pdf` | 1,315,974 | `af77341daa9dc5e6a17823dfd62a45c504ac2efb1b8f3a9e0d48404150ff7e57` |
| 3 | `cdsco-nlem-2022.pdf` | 4,688,521 | `17dfa27760a73cee226392109a4e96f2594921431cfd6b7a8acfe8eab5e01533` |
| 4 | `gujarat-edl-2025-2026.pdf` | 737,749 | `73df25962cf941b10fb513c3fd4c896e6383e5ac8a265ed604f0f9d7dfc5f2ac` |
| 5 | `delhi-essential-medicines-list-2013.pdf` | 1,513,070 | `dd0fd7940087188fcdcbbe675efe7df7c43de4ea6161b6b6bdcf43bd1d105050` |
| 6 | `nhsrc-aam-shc-eml.pdf` | 742,559 | `113d4e6a94a6a0d05b11fdaa939554ca67e961dc76bd9200ab7e26d3e78821fb` |
| 7 | `nhsrc-aam-phc-uphc-eml.pdf` | 645,700 | `0677d3c5cd39d8f093cc37d6bdd0af03993aa123896ad9c095fae22d85a586f0` |
| 8 | `who-eml-2025-24th-list.pdf` | 1,364,687 | `69daf7c8399b85978ba85e143d3af34e6ccf7f3d493b1e056daa7ef909d64eb2` |
| 9 | `ema-medicines-output-report.xlsx` | 910,023 | `9998be545198fef589dd932ee3262b9917b4e030d69d7e2eda48653f97075fb1` |

Provenance supplied on upload (existing API fields only): original
filename, source URL, source organisation, document title, jurisdiction
(IN ×7, GLOBAL for WHO, EU for EMA), publication date where recorded
to day precision (PIB 2026-02-06; NPPA 2022-08-10; omitted rather than
fabricated for the other seven), retrieval timestamps as recorded in
Phase 4.4/4.5 (PIB/NPPA `2026-12-12T13:13:13Z`, others `2026-12-12`),
full expected SHA-256, purpose `evidence`. No source identifier or
artifact link was created: the API's link mechanism requires existing
review items (count is 0), so no relationship was invented.

## Production preflight (Stage B — PASSED)

- `/health` 200 (first attempt), `/ready` 200, `/api/info` 200;
  deployed behavior already verified as remediation commit `170724e`
  in the preceding gate; no new migration required or applied.
- DB snapshot (read-only transaction): migrations **17/17** (latest
  `20261212260000`), 1 admin user, 1 active Super Admin, 11 permissions;
  artifacts exactly 1 (B7 tombstone `removed`, SHA/metadata intact),
  links 0, events 9; medicines/claims/review items/decisions all 0;
  no artifact present for any of the nine corpus hashes.
- Storage: bucket `medimind-evidence` private, limit 26,214,400 B
  (25 MiB), the expected 5 MIME types, **0 SHA folders/objects**.
- Login (single): 200; `/me` Super Admin, email matches, `sources.manage`
  + `evidence.view` present, CSRF issued.

## Upload contract (Stage C)

Deployed implementation confirmed in commit `170724e` (see deployment
verification report §6): exact `POST /api/admin/artifacts/upload`,
ceiling `artifact_max_bytes + 64 KiB`, actual streamed-byte counting
with bounded buffering, and independent handler checks (actual file
size, MIME sniffing, SHA-256, purpose/jurisdiction validation,
provenance fields, content-addressed idempotency, session + RBAC +
CSRF + Origin). The existing contract was used unchanged; no synthetic
production upload was sent.

## Upload results (Stages E/F — all PASS)

Per file: local SHA/size rechecked immediately before upload,
pre-existing-hash conflict check via listing (none found), upload HTTP
200 with `purpose=evidence`, server-side `verify` → `verified`,
authenticated content retrieval re-hashed equal, `nosniff` +
`private, no-store` + SHA ETag headers present, no `object_key` in any
response, `uploaded_by` == the authenticated Super Admin (DB-verified
for every artifact).

| # | Filename | Artifact ID | Upload (UTC) | Size / SHA | Retrieval |
|---|---|---|---|---|---|
| 1 | PIB annexure PDF | `eeedff29-05ea-4d09-bcac-9dfbe8237091` | 02:01:24Z | 1,670,737 B, `f54a140d…cdf9a08` ✓ | hash+size match |
| 2 | NPPA Compendium 2022 PDF | `21923530-1162-44fd-9aaa-f22d86d195ee` | 02:01:39Z | 1,315,974 B, `af77341d…04150ff7e57` ✓ | match |
| 3 | NLEM 2022 PDF | `fc497aa3-3b85-4e4b-9b56-f4276f0a9aaa` | 02:01:50Z | 4,688,521 B, `17dfa277…eb5e01533` ✓ | match |
| 4 | Gujarat EDL 2025-26 PDF | `c467f75e-9657-4198-8228-e780e2e8ca48` | 02:02:02Z | 737,749 B, `73df2596…5f2ac` ✓ | match |
| 5 | Delhi EML 2013 PDF | `20d6856e-80ee-4043-83c6-e2d20a99d0bd` | 02:02:11Z | 1,513,070 B, `dd0fd794…105050` ✓ | match |
| 6 | NHSRC AAM SHC EML PDF | `a938fb96-150a-4d94-b070-2c79ec094e4c` | 02:02:21Z | 742,559 B, `113d4e6a…88f7fb` ✓ | match |
| 7 | NHSRC AAM PHC/UPHC EML PDF | `ec40a1f2-9bf5-463e-a686-e0f5279b557d` | 02:02:31Z | 645,700 B, `0677d3c5…586f0` ✓ | match |
| 8 | WHO EML 2025 PDF | `ddc98822-e010-4537-9fde-3fa063f85406` | 02:02:40Z | 1,364,687 B, `69daf7c8…909d64eb2` ✓ | match |
| 9 | EMA medicines report XLSX | `ac456078-9c30-44dd-b2d5-dbd99b8fc689` | 02:02:49Z | 910,023 B, `9998be54…75fb1` ✓ | match |

Every row: `created=true` (all nine new), provider `supabase_storage`,
purpose `evidence`, lifecycle `active`, status `verified`.

## First-upload gate (PIB — PASSED before document 2)

Independent read-only DB + Storage reconciliation immediately after
the PIB upload/verify/retrieve cycle, before NPPA was attempted:

- Artifacts total 2; active artifacts exactly 1 (the new PIB row);
  B7 tombstone intact (`removed`, SHA unchanged).
- New artifact: `uploaded_by` == session actor; events include
  `uploaded`, `verified`, `retrieved`.
- Storage: exactly 1 SHA folder with exactly 1 object; that object's
  bytes downloaded read-only and re-hashed — **matches** the PIB SHA
  and size. No duplicate or partial object.

## Security (Stage G)

- Anonymous metadata / content / listing → 401 (all denied).
- Authenticated verify without CSRF token → 403; with valid token but
  evil Origin → 403 (both blocked before the handler; the verify
  endpoint used is non-destructive).
- Authenticated metadata → 200 with no `object_key`; retrieved content
  carried `nosniff`, `Cache-Control: private, no-store`, SHA ETag.
- Bucket remains private; no public or signed URL was created or seen
  in any response.

## Audit (Stage H)

- Per-artifact DB provenance verified equal to the manifest for all
  nine: filename, source URL, organisation, title, jurisdiction,
  publication date (where supplied), retrieval date, size, MIME,
  provider, purpose, lifecycle, status — and `uploaded_by` is the
  authenticated Super Admin on every row.
- Append-only events: total 9 (B7) → **45** (9 new artifacts ×
  uploaded + verified-at-upload + verified-by-operation + retrieved),
  each event carrying the uploading actor. Nothing was rewritten.
- Admin audit rows 23 → 25 at final snapshot (this run's login +
  CSRF-deny); logout returned 200 after the snapshot and its audit
  row follows by the same mechanism as prior gates. Secret scan of
  the working result file: no passwords, cookies, CSRF tokens,
  DSN/service-key values, or object keys present.

## Final inventory (Stage I)

| Resource | Expected | Actual |
|---|---:|---|
| New evidence artifacts | 9 | **9** (all `created=true`) |
| Active evidence artifacts | 9 | **9** |
| Storage objects | 9 | **9** (9 folders × 1 object) |
| B7 tombstones | 1 | **1**, intact |
| Total artifact rows / links | 10 / 0 | **10 / 0** |
| Medicines / claims | 0 / 0 | **0 / 0** |
| Review items / decisions | 0 / 0 | **0 / 0** |
| Admin users | 1 | **1** |
| Migrations | 17 | **17** (unchanged) |

Total uploaded source bytes 13,589,020 reconcile per-file above.
`/health` 200, `/ready` 200 at finish; public frontend root 200 with
the app shell present (no chat POST sent); authenticated admin
listing/retrieval verified per file; bucket private with limits/MIME
restrictions unchanged. Logout 200; pre-logout cookie replay → 401.

## Limitations

- Publication day-precision dates are recorded only for PIB and NPPA;
  the other seven artifacts store NULL publication dates rather than
  fabricated values (retrieval dates are recorded for all nine).
- Independent direct Storage download hashing was performed for the
  first-upload gate object (PIB) per instructions; documents 2–9 are
  proven by backend-mediated retrieval hashing (reads the stored
  object) plus per-folder object counts.
- The final DB snapshot was taken before logout, so admin audit rows
  exclude this session's logout row; sessions count includes revoked
  session rows by design (including one pre-existing lingering
  session from the first Stage D attempt, left to expire).
- No artifact-to-review-item links were created (no review items
  exist); provenance is carried in the artifact metadata fields.
- Frontend verified at HTTP level only (root 200 + app shell); no
  browser drive and no chat POST, per gate instructions.

## Stop point

Per instructions, execution stops here. The nine-document evidence
corpus now resides in the private bucket as nine active, verified,
hash-matched artifacts with full Super Admin attribution. No
ingestion, enrichment application, review decision, clinical
verification, publishing, deployment, migration, or commit/push was
performed. Awaiting separate approval for the next phase.
