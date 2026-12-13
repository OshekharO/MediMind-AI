# Phase 4.14 — Production Gate A: Migration 19 Application Report

**Verdict: PASS. Migration 19 applied to production; all post-migration
verification checks passed. Stopped before Gate B and Gate C as instructed.**

Gate A was explicitly authorized by the operator for Migration 19 only. The
Phase 4.13 backend/frontend were already deployed (commit
`391cddd812f1f9c53348ba35f2e1a42fefde3314`); nothing was redeployed in this gate.

## 1. Migration command and result

- Migration file: `supabase/migrations/20261212280000_phase413_artifact_replacement.sql`
  (2,520 B), SHA-256
  `18eeb2b4e54e75f4656f15d3272b7e1b7d58a22d282cc1fdbc49fae9df6c6ad7` —
  byte-identical to the file reviewed in
  `docs/phase-4.14-production-rollout-preparation.md`.
- Command (via the established in-process credential wrapper
  `C:\Users\dusky\AppData\Local\Temp\kilo\run_supabase_cli.py`, which scrubs
  the derived DB password from output):

  ```
  supabase db push --remote=ycugnrkttvrhztidjtwv --yes
  ```

- Target confirmed in CLI output: project `MediMind-AI`
  (`ycugnrkttvrhztidjtwv`), environment `production`.
- Window: `2026-12-13T06:10:05.8385530Z` → `2026-12-13T06:10:07.8508215Z`.
- Exit code: **0**. Result: applied exactly
  `["20261212280000_phase413_artifact_replacement.sql"]`, `seeds: []`,
  `roles: []`, "Finished supabase db push." No other migration was applied and
  no unrelated SQL write was executed.

## 2. Final pre-execution checks (all passed before applying)

1. **Project identity:** dry-run target `MediMind-AI (ycugnrkttvrhztidjtwv) ·
   production`. ✔
2. **History exactly 18/18:** `schema_migrations` count 18, latest
   `20261212270000`; CLI list agreed. ✔
3. **Only Migration 19 pending:** fresh `--dry-run` returned exactly
   `["20261212280000_phase413_artifact_replacement.sql"]`, RC 0. ✔
4. **SHA-256 match:** recomputed `18eeb2b4e54e75f4…c6ad7` (2,520 B) equals the
   reviewed Phase 4.14 value — therefore also proving check 5, that the file
   contains only the reviewed additive changes (column + FK, index,
   permission/grant inserts, CHECK widening). ✔
6. **No drift since preflight:** the Phase 4.14 read-only preflight was rerun
   immediately before applying and diffed programmatically against the
   archived baseline (`gate914_pre14_baseline.json`): **zero drift** across
   migrations, permissions, role counts, admin user, artifact groups, B7 row,
   event-type counts, all table counts, source assignment, FK list, CHECK
   definition, and Storage bucket/object listing. ✔

## 3. Post-migration verification (18/18 checks passed)

All verification was read-only (`SELECT` in a read-only transaction, Storage
metadata listing, anonymous HTTP GET/OPTIONS). No replacement, upload,
deletion, invitation, or login request was made.

### Migration history

- `supabase_migrations.schema_migrations` = exactly the 19 expected versions
  (`20261211170000` … `20261212280000`), Migration 19 exactly once,
  Migrations 1–18 unchanged. ✔
- CLI `migration list --remote`: local == remote 19/19. ✔

### Schema

- `evidence_artifacts.replaces_artifact_id` exists (`uuid`, nullable). ✔
- FK `evidence_artifacts_replaces_artifact_id_fkey`:
  `FOREIGN KEY (replaces_artifact_id) REFERENCES evidence_artifacts(id) ON DELETE SET NULL`
  (confdeltype `n`). ✔
- Index `evidence_artifacts_replaces_idx` exists. ✔
- Event CHECK `evidence_artifact_events_event_type_check` now lists all 19
  types: the previous 17 plus `replaced` and `replaced_by` (acceptance verified
  from the live constraint definition; no test insert was performed, to keep
  Gate A to the single authorized write). ✔
- Append-only triggers intact: `evidence_artifact_events_append_only` on
  `evidence_artifact_events`; `admin_audit_logs_no_update` /
  `admin_audit_logs_no_delete` on `admin_audit_logs`. ✔
- RLS unchanged: enabled on `evidence_artifacts`, `evidence_artifact_events`,
  `admin_permissions`, `admin_role_permissions`, `admin_users`,
  `admin_audit_logs`; zero policies on all six (same pre-migration posture). ✔
- Lineage orphans: 0 rows with non-NULL `replaces_artifact_id` pointing at a
  missing predecessor (in fact all rows NULL). ✔

### Permissions

- 13 permissions total; `artifacts.replace` exists. ✔
- Grants for `artifacts.replace`: exactly one row — **Super Admin only**. ✔
- Role counts: Super Admin 13, Publisher 3, Clinical Reviewer 3, Data
  Reviewer 3, Auditor 2 — all other grants unchanged. ✔

### Existing evidence integrity (before == after)

| Measure | Before (preflight) | After (Gate A) |
|---|---|---|
| Artifacts total | 10 | 10 |
| Active `evidence`/`verified` | 9 | 9 |
| B7 tombstone (`removed`) | 1 | 1 |
| Physical Storage objects | 9 | 9 |
| Rows with replacement pointer | n/a (no column) | 0 |
| Artifact links | 0 | 0 |
| Artifact events | 63 | 63 (identical by-type counts) |
| Medicines / claims / review items / decisions | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 |
| Sources / licence decisions | 22 / 0 | 22 / 0 |
| Admin users | 1 | 1 |

Per-row integrity was asserted exactly for all 10 artifacts — id, original
filename, SHA-256, size, `source_id`, lifecycle — against the Phase 4.4/4.11
baseline: PIB `eeedff29…`/`f54a140d…`/1,670,737/`pib_pmbjp`; NPPA
`21923530…`/`af77341d…`/1,315,974/`nppa_prices`; NLEM `fc497aa3…`/`17dfa277…`/
4,688,521/`nlem`; Gujarat `c467f75e…`/`73df2596…`/737,749/`gujarat_edl`; Delhi
`20d6856e…`/`dd0fd794…`/1,513,070/`delhi_eml`; NHSRC SHC `a938fb96…`/
`113d4e6a…`/742,559/`nhsrc_aam_shc_eml`; NHSRC PHC `ec40a1f2…`/`0677d3c5…`/
645,700/`nhsrc_aam_phc_uphc_eml`; WHO `ddc98822…`/`69daf7c8…`/1,364,687/
`who_eml_2025`; EMA `ac456078…`/`9998be54…`/910,023/`ema_medicines`; B7
`9c6d87a4…`/`2dfe898f…`/965/`source_id NULL`/`removed`. All rows remain
`artifact_purpose=evidence`, `status=verified`, `storage_provider=supabase_storage`.
Storage re-listing: same 9 SHA folders, object sizes identical per SHA;
bucket still private, limit 26,214,400 B, same 5 MIME types.

### Application health (read-only)

- `GET /health` 200 (`status ok`, database `ok`, `auth_configured true`),
  `GET /ready` 200, `GET /api/info` 200. ✔
- CORS preflight from `https://medimind-ai.pages.dev`: 200,
  `Access-Control-Allow-Origin: https://medimind-ai.pages.dev`,
  `Access-Control-Allow-Credentials: true`. ✔
- Anonymous admin routes (`/api/admin/users`, `/api/admin/invitations`,
  `/api/admin/artifacts/overview`) → 401 as expected. ✔

## 4. Warnings and limitations

- **No verified backup exists** (unchanged from preparation; `pg_dump` not
  installed locally, PITR tier unverified). Gate A proceeded on the
  operator-approved basis of a single transactional, fully idempotent,
  additive migration — which applied cleanly, so no rollback was needed.
  Rollback from this state remains clean only until the first replacement is
  created; afterwards the column/CHECK must stay and rollback would be
  code-only (see preparation report §2.3).
- Event-type acceptance was verified from the live CHECK definition rather
  than by inserting a probe event (which would have been an unauthorized
  extra write). The `versions` and `replace` endpoints are now
  schema-complete but were **not** exercised in Gate A.
- One verification-script defect (psycopg `%`-placeholder escaping in an
  FK query) aborted the first verification attempt inside its read-only
  transaction with no production effect; fixed and rerun to the 18/18 PASS
  above.
- `relforcerowsecurity=false` on the checked tables is the pre-existing
  posture for every table (owner connections bypass RLS by design;
  anon/authenticated have zero policies) — unchanged by Migration 19.

## 5. Explicit confirmation: Gate B and Gate C not executed

Per the stop condition, this gate performed **none** of the following: no
production admin login; no user creation/invitation; no role modification; no
synthetic upload; no artifact replacement; no removal inspect/confirm; no
Storage deletion; no data-changing reconciliation; no review sync; no licence
decisions; no ingestion/publishing; no deploy; no commit/push.

**STOPPED at the Gate A boundary. Gate B (authenticated read-only smoke) and
Gate C (synthetic lifecycle) await separate explicit approval.**
