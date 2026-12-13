# Phase 4.11 — Evidence Reconciliation & Source Registry Audit

Verdict: **PASS WITH LIMITATIONS** (audit complete; artifact integrity
and historical traceability verified end-to-end, but the
artifact↔source-registry relationship does not exist in schema for
6 of 9 documents, most licences are unresolved, and the production
review queue is empty — all pre-existing architectural gaps, none
introduced by Stage D. Identity staging remains blocked until the
P1 remediations below are separately approved and executed.)

Read-only audit window: 2026-12-13T02:24:14Z–02:25:01Z (one login).
The only production writes were the append-only `retrieved` events
created by the authorized backend-mediated retrievals in Stage C
(§Production integrity). No metadata, registry, link, medicine,
claim, or review change was made; no commit/push.

## Artifact reconciliation

Production state matches the Stage D expected state exactly
(before-audit snapshot, read-only transaction):

- **10 artifact rows**: 9 active `evidence` artifacts + B7 tombstone;
  **0 links**; **45 events** before audit retrievals (see integrity
  section for the +9); storage **9 folders × 1 object**; bucket
  private, 26,214,400 B limit, the same 5 MIME types.
- Every active artifact matches on **all** checked fields: unique
  stable ID (Stage D IDs unchanged), original filename, full SHA-256,
  exact size, MIME, provider `supabase_storage`, purpose `evidence`,
  lifecycle `active`, status `verified` (with `verified_at` present),
  `expected_sha256` == stored hash, `uploaded_by` == the sole Super
  Admin, source URL / organisation / title / jurisdiction exact, and
  publication date correct-or-NULL (PIB 2026-02-06, NPPA 2022-08-10,
  the other seven NULL — explicitly recorded in Stage D, not silent;
  see remediation R4).
- B7 tombstone: `removed`, original SHA/filename/size/provider/status
  intact, removal operation ID and requester preserved, zero links,
  no storage object (folder count 9 contains no B7 hash).

Artifact IDs (stable): PIB `eeedff29-05ea-4d09-bcac-9dfbe8237091`,
NPPA `21923530-1162-44fd-9aaa-f22d86d195ee`, NLEM
`fc497aa3-3b85-4e4b-9b56-f4276f0a9aaa`, Gujarat
`c467f75e-9657-4198-8228-e780e2e8ca48`, Delhi
`20d6856e-80ee-4043-83c6-e2d20a99d0bd`, NHSRC SHC
`a938fb96-150a-4d94-b070-2c79ec094e4c`, NHSRC PHC
`ec40a1f2-9bf5-463e-a686-e0f5279b557d`, WHO
`ddc98822-e010-4537-9fde-3fa063f85406`, EMA
`ac456078-9c30-44dd-b2d5-dbd99b8fc689`.

## Integrity verification

All nine documents were retrieved sequentially through authenticated
backend-mediated delivery (no public/signed URLs, keys never exposed);
independently computed SHA-256 and byte size match the Phase 4.4
manifest for **9/9**, with `nosniff` / `private, no-store` / SHA-ETag
headers correct. No corruption or truncation. Per artifact events
before: `uploaded 1, verified 2, retrieved 1`; after this audit's
retrieval: `retrieved 2` (the only delta, authorized — §2/§5).

## Source registry mapping

The source registry is **code-static**
(`backend/app/ingestion/source_registry.py`, 16 `SourceDefinition`
entries served read-only at `GET /api/admin/sources`). There is **no
source-registry table in the database** — the only `%source%` table is
`medicine_sources` (per-medicine/ingredient provenance requiring a
medicine row; 0 rows), and `evidence_artifacts` has **no `source_id`
column**. `SourceDefinition.jurisdiction` is a hard-coded `"IN"`
property, so GLOBAL/EU sources cannot be represented at all.

| Artifact | Registry record | Match status | Missing metadata |
|---|---|---|---|
| PIB PMBJP annexure | `pib_pmbjp` — supported | Match (publisher/jurisdiction/licence basis align; homepage `pib.gov.in` vs document host `static.pib.gov.in`) | No artifact→source FK; join by URL/org strings or document SHA only |
| NPPA Compendium 2022 | `nppa_prices` — supported | Match | Same join limitation |
| CDSCO NLEM 2022 | `nlem` — permission_required | **Partial**: registry publisher MoHFW vs artifact org "CDSCO / MoHFW"; registry formats (csv/json/xlsx, operator-transcribed) exclude the uploaded CDSCO-hosted PDF; licence basis "unresolved" | Licence evidence; PDF-format representation; publication date on artifact |
| Gujarat EDL 2025-26 | — none — | **Missing record** | Entire registry entry (licence classification never made) |
| Delhi EML 2013 | — none — | **Missing record** | Entire registry entry |
| NHSRC AAM SHC EML | — none — | **Missing record** | Entire registry entry |
| NHSRC AAM PHC/UPHC EML | — none — | **Missing record** | Entire registry entry |
| WHO EML 2025 | — none — | **Missing record** | Entry + GLOBAL jurisdiction unrepresentable today |
| EMA workbook | — none — | **Missing record** | Entry + EU jurisdiction unrepresentable today |

Live `GET /api/admin/sources` confirms: 16 entries (2 supported =
PIB/NPPA; 11 permission_required; 1 manual_only; 2 excluded; 14 listed
as blockers) — the 6 corpus documents without registry entries are
invisible to the dashboard's blocker counts, understating corpus risk.

Related-object integrity is good where it exists: the two NHSRC
documents are separate artifacts/hashes (correctly unmerged), and the
MoHFW-family documents (NLEM, NHSRC ×2) are distinct sources that must
not be collapsed. Document SHA-256 is the de-facto join key today:
Phase 4.5 evidence entries carry the exact document `sha256` of their
corroborating artifact (verified in samples), but nothing enforces or
documents that convention in schema.

## Licensing and eligibility matrix

Permissions are assessed independently from repo research records
(Phase 4 research, 4.4 provenance/licence posture, 4.5 internet
research, registry bases). "Stored" ≠ any right below it.

| Source | Downloaded & stored | Private retention | Reproduction permission established | Identity-only use | Clinical claim extraction | Publication / redistribution |
|---|---|---|---|---|---|---|
| PIB PMBJP annexure | ✓ | ✓ | ✓ PIB reuse-free policy (accurate + acknowledgement; third-party excluded — reviewer to confirm annexure applicability, per registry) | ✓ identity-only (pilot posture; per-source human `licence_status` decision still pending in workflow) | ✗ | Document: under PIB policy w/ acknowledgement. Derived data: gated (pending human licence decision + verification) |
| NPPA Compendium | ✓ | ✓ | ✓ NPPA free reproduction w/ acknowledgement | ✓ corroboration only; prices discarded | ✗ (pricing document) | Document: free w/ acknowledgement. Derived identities: none staged; gated |
| CDSCO NLEM 2022 | ✓ | ✓ | ✗ unresolved (no governing reuse text; MoHFW/CDSCO-host conflict; CDSCO reproduction restriction flagged) | ✗ not established — Phase 4.5 research *reading* for proposals occurred, but registry gate blocks staging; NLEM-sourced proposals (6/32) unusable until cleared | ✗ | ✗ |
| Gujarat EDL 2025-26 | ✓ | ✓ | ✗ no licence classification researched/recorded | ✗ not established (26/32 research proposals cite it — same caveat as NLEM) | ✗ | ✗ |
| Delhi EML 2013 | ✓ | ✓ | ✗ unresearched | ✗ | ✗ | ✗ (also superseded 2013, OCR-grade) |
| NHSRC AAM SHC EML | ✓ | ✓ | ✗ unresearched; no registry entry | ✗ (name-only; no strength/form) | ✗ | ✗ |
| NHSRC AAM PHC/UPHC EML | ✓ | ✓ | ✗ unresearched; no registry entry | ✗ (name-only) | ✗ | ✗ |
| WHO EML 2025 | ✓ | ✓ | ⚠ CC BY-NC-SA recorded in Phase 4.5 research (exact version/IGO terms to confirm from document front matter before reliance) | ⚠ supplementary international presence only, by workflow rule — never an Indian correction | ✗ (EML listing ≠ indications) | ⚠ document under CC terms (attribution, non-commercial, share-alike — legal review needed); derived data gated |
| EMA workbook | ✓ | ✓ | ✗ reuse terms not captured in repo research | ⚠ supplementary index/presence only in research | ✗ (product index, not product information) | ✗ unresolved |

No source's classification was changed by this audit. Unresolved
statuses are preserved exactly as recorded.

## Identity/enrichment provenance

Historical figures re-confirmed against the actual local outputs
(`backend/var/enrichment/review_queue.json`, `.../review/review_items.json`),
not production (production medicines/claims remain 0 — the 2,040 PIB
records were staged only in a disposable database during Phase 4.4):

- 2,040 PIB records researched; **388** official-Indian-corroborated;
  **31 records / 32 proposals** (generic_name 9, strength 3,
  combination_components 19, ingredient_strength 1 — **no dosage-form
  proposals**); **536** records with conflicts; **1,143** with
  unresolved items; **407** international-supplementary (WHO);
  671 combination records.
- Review queue: **596 items** in `backend/var/review/review_items.json`
  = 32 proposals + 536 conflicts + 11 duplicate groups + 10
  non-medicines + 7 unresolved groups (covering the 1,143 records).
- Traceability per evidence entry (2,619 entries) is strong: original
  value, proposed value, `reference_identifier`
  (`PIB annexure p.<n> S.No.<serial> DrugCode.<code>`) resolving to the
  exact PIB page, source URL/organisation/title, publication +
  retrieval dates, page/section/item **locator**, **document SHA-256**
  (equals the uploaded artifact hash for corroborating sources),
  jurisdiction, evidence class, workflow status, reason.
  **Gaps:** no parser/extraction-version field anywhere; no
  per-record (row) hash — the PIB row is identified by reference only;
  enrichment `source_id`s (`nlem2022`, `gujarat_edl`, `nppa_compendium`,
  `who_eml_2025`) are a third namespace distinct from registry IDs
  (`nlem`, `nppa_prices`) and from artifacts (no source_id at all).
  Reviewer status in these files is workflow state, not human
  decisions — no approvals are recorded (correctly; humans decide in
  Phase 4.8 workflow only).
- Safety rules verified in code/data: all 32 proposals are
  `official_indian_confirmed` (Gujarat 26, NLEM 6; NPPA produced
  corroboration entries but zero proposals); international evidence
  is tagged supplementary and cannot correct Indian fields;
  combination ingredients are preserved opaquely (`ingredient_parts`
  alongside the combined display name, 671 records); strength
  mismatches remain conflicts (536, tiered e.g. `strength_mismatch`);
  salt/spelling variants remain duplicate-group candidates (11) with
  no silent merges; NPPA prices are stripped by regex in both the
  adapter and enrichment parser and never stored; missing dosage
  forms were not fabricated (non-medicine sample keeps
  `dosage_form: null`).

## Review workflow readiness

Verified live (read-only): `/api/admin/artifacts` 200 (total 10),
`/api/admin/sources` 200 (16 entries), `/api/admin/review/summary`
200 with `total_items: 0` — the Phase 4.6 queue has **never been
synced to production**, so all review queues are empty in the hosted
dashboard today. `ensure_synced()` auto-syncs from
`backend/var/review/review_items.json` on read when the table is
empty, but that gitignored file is absent from the deployed tree
(verified: `backend/var` empty in HEAD), so production reads are
currently (and only contingently) write-free.

Capabilities present: item-type-distinguished queues (proposals /
conflicts / duplicates / non-medicines / unresolved) with tier
labels; evidence viewer showing original vs proposed values, evidence
class, reason, conflicting evidence, source URL/org/title/locator/SHA;
per-item artifact panel with backend-mediated retrieval (hash-checked,
fail-closed); many-to-many artifact↔item links with free-text
locators (schema-ready, FK to review items) supporting multiple
documents per identity and page/row references; decisions with
mandatory reason, session-derived actor, server timestamps,
versioned append-only history and audit views; source-eligibility
visibility (usage badges + licence basis text, blockers list).

Missing: (1) artifact→source navigation record (no `source_id`
anywhere; 6 corpus sources invisible in registry/blocker views);
(2) production review items and artifact links (both 0 — sync +
linking are separate write phases); (3) link-*creation* UI (API-only
today); (4) source version history/supersession (static registry;
hash-distinct artifacts only); (5) a reviewable licence-blocker item
type (eligibility is a sources-view stat, not queue work);
(6) metadata-correction path for artifacts (no update endpoint).

## Clinical claim readiness

**Blocked by design — no document in this corpus is suitable for
clinical claim extraction.** By type: PIB annexure, the three EMLs
(Delhi/Gujarat is a state EDL; NHSRC ×2), and NLEM are
essential-medicine **lists** (identity/presence evidence); NPPA is
**pricing** information (identity corroboration, prices discarded);
WHO EML is a **guideline list** used as supplementary terminology/
presence evidence; EMA workbook is a **product index**. None is
regulatory product information (no SmPC/labels) and none states
approved indications/contraindications per product. Per existing
rules an essential-medicine listing (NLEM, WHO, state EMLs) is never
proof of approved indications or contraindications. The clinical
gate is unchanged: claims require verified, provenance-valid,
jurisdiction-matched sources, medication-specific evidence, and
human clinical review — none satisfiable from this corpus. No dosage
information exists or was created.

## Remediation plan (prioritized; all require separate approval)

| # | Issue (severity) | Affected | Root cause | Data/schema | Migration? | Frontend? | Backend? | Prod writes? | Proposed tests | Approval |
|---|---|---|---|---|---|---|---|---|---|---|
| R1 | No registry entries for 6 corpus sources; licences unresearched/unresolved (**High**) | Gujarat, Delhi, NHSRC×2, WHO, EMA (+NLEM resolution) | Research never classified them; registry is code-static | Data (research) + code | No (code registry) — DB registry is R2 option | No (view renders entries automatically) | Yes — add entries; `jurisdiction` field must become data (today hard-coded IN) | Deploy only | Registry unit tests (eligibility gates per source); rehearsal n/a; dashboard sources view shows 22 entries, blockers recount | Operator licence decisions per source + deploy gate |
| R2 | No artifact↔source relationship (**High**) | All 9 artifacts | Schema has no `source_id`; registry namespaces diverged (registry vs enrichment vs artifact) | Schema | **Yes** — migration 18: nullable `source_id text` on `evidence_artifacts` (+ index/check vs registry list), backfill 9 rows in same gate | Optional grouping later | Backfill script/gate only | **Yes** (migration + 9-row backfill) | Disposable rehearsal probes (constraint, backfill counts, RLS unchanged); artifact API regression; manifest checker 18; sources endpoint cross-check | Migration + production-write gate |
| R3 | Review queue not in production; links impossible (FK targets absent items) (**High** for staging readiness) | 596 items; 0 links | Sync is a write never yet authorized in prod; link creation API-only | Data | No | No (link UI is R6) | No (existing sync/links) | **Yes** — `sync_items` (596) + link inserts designed from evidence locators (proposals→evidence artifact; conflicts→PIB + candidate artifacts) | Disposable-DB rehearsal of exact sync+link counts (596 items; links reconcile per item type); idempotent re-run; link-count audit query | Production-write gate with mapping rules reviewed first |
| R4 | Publication dates NULL on 7 artifacts (**Medium**) | NLEM (2022-09-13 in enrichment evidence), WHO (year only — date column cannot store it; keep NULL), others need front-matter research | Stage D omitted rather than fabricated | Data | No | No | No new API recommended — one-off approved SQL update (precedent: Gate 1) or defer | **Yes** (≤7 updates) | Before/after snapshot diff limited to date columns; research citations recorded in report | Production-write gate; per-value source verification |
| R5 | Write-on-read `ensure_synced()` in review reads (**Medium**) | Review summary/list/detail paths | Sync-on-read design; prod-safe only because `backend/var` is absent from the deploy tree | Code | No | No | Yes — explicit sync only (CLI/admin action), reads pure | Deploy only | Disposable test: reads insert 0 rows with file present; explicit sync still populates | Deploy gate |
| R6 | Dashboard gaps: no link-creation UI, no per-artifact eligibility/source grouping, blocker undercount (**Low–Medium**) | Reviewer workflow | Backend-first delivery | Code (frontend + minor API reads) | No (needs R1/R2 data first) | Yes | Small reads only | Deploy only | Playwright specs (link flow on disposable backend, eligibility badge per artifact) | Deploy gate after R1–R3 |
| R7 | No parser-version / row-hash in extraction outputs (**Low**) | Future staging runs | Enrichment artifacts predate the fields | Code (local tooling) | No | No | Local ingestion code only | None (local) | Unit tests asserting stamped fields on fixture documents | Normal code-review gate |
| R8 | No source-version/supersession model (**Low**, defer) | Future document versions | Hash-addressed artifacts store versions implicitly without relations | Schema (future) | Future migration when first new version arrives | Future | Future | Future | Design note only now | Future phase approval |

Clinical-claim source readiness is **not** remediated by R1–R8: it
requires separately licensed regulatory product-information sources
and its own governance phase; this corpus remains identity-evidence
only.

Suggested sequencing: R5 + R1 research/code (deploy-gated, no writes)
→ R2 migration/backfill (write-gated) → R3 sync+links (write-gated,
disposable rehearsal first) → R4 date backfill (write-gated) →
R6 frontend (deploy-gated) → R7 local tooling anytime → R8 deferred.

## Production integrity

Before → after this audit (all other counts identical):

| Resource | Before | After | Note |
|---|---:|---:|---|
| Migrations | 17 | 17 | unchanged |
| Artifacts / links | 10 / 0 | 10 / 0 | unchanged |
| Artifact events | 45 | 54 | +9 `retrieved` from authorized Stage C retrievals |
| Storage objects | 9 | 9 | unchanged; bucket private/limits/MIMEs unchanged |
| Medicines / claims / medicine_sources | 0 / 0 / 0 | 0 / 0 / 0 | unchanged |
| Review items / decisions | 0 / 0 | 0 / 0 | unchanged (summary read caused no sync — file absent from deploy tree) |
| Admin users | 1 | 1 | unchanged |
| Sessions / audit rows | 12 / 28 | 13 / 30 | +1 login session; +login & +logout audit rows from this audit |

Pre-audit delta since Stage D (sessions 11→12, audit 26→28 at audit
start) is explained by legitimate subsequent activity recorded in
the append-only audit log: an operator `login_success` at
2026-12-13T02:16:12Z and a `session_expired` audit at 02:16:09Z for
the lingering first-attempt session. No other writes occurred.

## Stop point

Per instructions, execution stops here. Production retains the nine
verified evidence artifacts with complete Stage D metadata; no
source records, links, staging, decisions, migrations, deployments,
or commits were made (this report is the only new file, uncommitted).
Awaiting separate approval for the remediation sequence above —
identity staging remains blocked until at least R1–R3 land.
