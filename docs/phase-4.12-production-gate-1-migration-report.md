# Phase 4.12 Production Gate 1 — Migration 18 Application Report

**Date:** 2026-12-13
**Verdict:** **PASS WITH LIMITATIONS**
**Supabase project:** `ycugnrkttvrhztidjtwv` (MediMind-AI, production)
**Repository:** `main` @ `43adfc00e3a57bd75ba078b7a40fd189fab552` (clean tree at gate start)
**Migration:** `20261212270000_phase412_source_registry_provenance.sql`
**Migration SHA-256:** `8b5fa8d54a8771106b6222c03f7f1dc9b2f40b795e4e582f0a0f4b55d9dbc09b` (21,863 B — identical to the locally rehearsed file; manifest checker PASS 18)

---

## 1. What was done (complete list of production operations)

1. Read-only production preflight (DB queries in a read-only transaction; Storage bucket/object **metadata listing only** — no downloads).
2. Supabase CLI dry-run confirming exactly one pending migration.
3. **Applied Migration 18 only** via the established CLI workflow (see §3).
4. Read-only post-migration verification (independent SQL + CLI history + GET health checks).

No other production operation was performed. Explicit confirmations are in §9.

---

## 2. Preflight results (all read-only, before any change)

### Repository / migration
- Branch `main`, HEAD `43adfc0…`, working tree clean.
- Migration file present at the expected path; SHA-256 as above; manifest check PASS (18 migrations, order/fragments intact).
- Migrations 1–17 local↔remote identical (`supabase migration list`); Migration 18 remote-empty before apply.

### Production database
- Reachable; history exactly **17/17**, latest `20261212260000_phase410_artifact_lifecycle`.
- Counts: medicines `0`, medicine_claims `0`, medicine_sources `0`, admin_review_items `0`, admin_review_decisions `0`, admin_users `1`, artifact links `0`, artifact events `54`, permissions `11`.
- Exactly **1 active Super Admin**; its 11 permissions unchanged from Phase 4.10 (incl. `artifacts.lifecycle.remove`, `sources.manage`).
- RLS enabled on all core tables checked; **0 policies** on admin/review/artifact tables.
- `evidence_artifacts.source_id` column absent; `public.sources` absent (expected pre-migration state).

### Production artifacts / Storage
- 9 active `evidence` artifacts (`verified`, `supabase_storage`) + B7 tombstone (`removed`/`evidence`/`verified`, 965 B, SHA `2dfe898f5311…`, smoke-test filename, removal operation preserved).
- All 9 active DB SHA-256 values equal the Phase 4.4 manifest values; sizes match metadata.
- Bucket `medimind-evidence`: `public=false`, `file_size_limit=26214400`, MIME list exactly the 5 established types.
- Storage listing: 9 SHA folders × 1 object; **all 9 object sizes match DB sizes**. (Byte-level re-hash not performed: object download is outside this gate's authorization; byte identity was last proven in Phase 4.11 and nothing has written to Storage since per event history.)

### Pending-migration plan
`supabase db push --remote=ycugnrkttvrhztidjtwv --dry-run` → RC 0:
```json
{"upToDate":false,"dryRun":true,"migrations":["20261212270000_phase412_source_registry_provenance.sql"],"seeds":[],"roles":[]}
```
Exactly Migration 18 pending; no seeds, no roles, nothing else. Proceeded.

---

## 3. Migration application

- **Command:** `supabase db push --remote=ycugnrkttvrhztidjtwv --yes` (run via the established `run_supabase_cli.py` wrapper: DB password derived in-process from `.env`, output scrubbed; no `db reset`, no manual SQL bypass, no history repair).
- **Window:** `2026-12-13T03:42:01Z` – `2026-12-13T03:42:03Z`.
- **Exit status:** `0`. Applied exactly `["20261212270000_phase412_source_registry_provenance.sql"]`; `seeds: []`, `roles: []`. No warnings or errors.

---

## 4. Post-migration verification

### A. Migration history
- CLI `migration list`: local == remote for **18/18**; Migration 18 present exactly once on remote.
- Independent SQL: first 17 versions identical before/after; latest now `20261212270000`.

### B. Source registry (`public.sources`)
- Table exists; **exactly 22 rows**. The original 16 IDs preserved; the 6 new sources present: `gujarat_edl`, `delhi_eml`, `nhsrc_aam_shc_eml`, `nhsrc_aam_phc_uphc_eml`, `who_eml_2025`, `ema_medicines`.
- Jurisdictions: **IN 20, GLOBAL 1 (WHO), EU 1 (EMA)** — as seeded.
- `registered_by` NULL on all rows; **zero licence decisions recorded** — every source's licence state remains unresolved/pending exactly as seeded. Nothing marked licence-approved.

### C. Artifact associations
- All 9 active artifacts carry the expected `source_id` via exact SHA-256 match (PIB→`pib_pmbjp`, NPPA→`nppa_prices`, NLEM→`nlem`, Gujarat→`gujarat_edl`, Delhi→`delhi_eml`, NHSRC SHC→`nhsrc_aam_shc_eml`, NHSRC PHC→`nhsrc_aam_phc_uphc_eml`, WHO→`who_eml_2025`, EMA→`ema_medicines`). No filename/approximate matching exists in the migration.
- **B7 tombstone `source_id = NULL`** (unchanged).
- Field-by-field comparison vs preflight snapshot: id, filename, SHA-256, size, MIME, provider, purpose, lifecycle, integrity status, and uploader attribution **all unchanged** for all 10 rows. No rows deleted or duplicated (10 before, 10 after).

### D. Licensing decisions
- `public.source_licence_decisions` exists; **0 rows** (no decisions created).
- Append-only trigger `source_licence_decisions_append_only` present.
- RLS enabled; **0 policies** on both new tables.
- Role probe (`SET ROLE anon` / `authenticated`, rolled back): **0 rows visible** on `sources`, `source_licence_decisions`, and `evidence_artifacts`. (Queries execute but RLS filters everything — the established no-policy model.)

### E. Permissions / RBAC
- `review.queue.sync` exists; assigned **only to Super Admin**.
- Per-role permission counts: Super Admin `11 → 12` (only change); Data Reviewer 3, Clinical Reviewer 3, Publisher 3, Auditor 2 — unchanged. `artifacts.lifecycle.remove` and all other pre-existing assignments unchanged.
- RLS enabled on both new tables; no new policies anywhere.

### F. Data preservation (before → after)
| Count | Before | After | Expected |
|---|---|---|---|
| Medicines | 0 | 0 | unchanged ✓ |
| Medicine claims | 0 | 0 | unchanged ✓ |
| Medicine sources | 0 | 0 | unchanged ✓ |
| Review items | 0 | 0 | unchanged ✓ |
| Review decisions | 0 | 0 | unchanged ✓ |
| Admin users | 1 | 1 | unchanged ✓ |
| Active artifacts | 9 | 9 | unchanged ✓ |
| B7 tombstone | 1 | 1 | unchanged ✓ |
| Artifact links | 0 | 0 | unchanged ✓ |
| Artifact events | 54 | **63** | +9 `source_assigned` backfill events (intended migration effect) ✓ |
| Permissions | 11 | **12** | +`review.queue.sync` (intended) ✓ |
| Sources | — | **22** | seed (intended) ✓ |
| Licence decisions | — | **0** | no new decisions ✓ |
| Storage objects | 9 | 9 (sizes re-verified) | unchanged ✓ |

The only deltas are exactly Migration 18's intended effects.

### G. Application health (non-mutating GETs only)
- `GET /health` → 200; `GET /ready` → 200; `GET /api/info` → 200.
- No login/logout performed (would create session/audit writes). New Phase 4.12 endpoints were **not** invoked.

---

## 5. Warnings and limitations

1. **Code not yet deployed (by gate design).** Production backend/frontend remain the pre-Phase-4.12 build: `/api/admin/sources` still serves the 16-source code registry, and the new endpoints (licence decisions, review sync, staging readiness, artifact source assignment) are not live until the separate backend-deploy gate. This gate intentionally applied schema first.
2. **Storage byte-hash not re-verified** (download not authorized here). Verification = DB SHA values vs Phase 4.4 manifest + Storage object sizes vs DB sizes + folder structure, all matching. Last byte-level proof: Phase 4.11.
3. The RLS probe initially reported `anon_sources_read: allowed` (query executes under Supabase default grants); refined probe proves **0 rows visible** to `anon` and `authenticated` — enforcement intact.
4. No backup was taken for this gate (consistent with the operator's Phase 4.10 B2–B5 decision); migration is additive with a documented transactional rollback (`docs/phase-4.12-source-registry-provenance-remediation-report.md` §3).

---

## 6. Exact production operations performed

- Read-only SQL preflight + post-verification (read-only transactions; one `SET ROLE` probe rolled back).
- Storage bucket/object metadata listings (GET/list only).
- `supabase db push --remote=ycugnrkttvrhztidjtwv --dry-run` (no changes).
- `supabase db push --remote=ycugnrkttvrhztidjtwv --yes` → applied Migration 18 only (RC 0, 2026-12-13T03:42:01Z–03:42:03Z).
- `supabase migration list --remote=ycugnrkttvrhztidjtwv` (before and after).
- Anonymous GETs: `/health`, `/ready`, `/api/info`.

## 7. Prohibited operations NOT performed — explicit confirmation

- ❌ No backend or frontend deployment.
- ❌ No admin users created/invited/modified; no second reviewer account.
- ❌ No licensing decisions recorded or tested.
- ❌ No review-queue sync (596 items remain local-only; production queue still 0).
- ❌ No review decisions created.
- ❌ No artifact links created/modified.
- ❌ No Storage objects uploaded, downloaded, replaced, or deleted.
- ❌ No medicine identities staged/ingested; no medicine or claim rows inserted/updated; nothing verified or published.
- ❌ No migration other than 18 applied; no `db reset`; no manual SQL bypass; no migration repair/history manipulation.
- ❌ No commit or push (this report is uncommitted working-tree state, like the Phase 4.12 code).
- ❌ No production credentials, cookies, CSRF tokens, or passwords printed anywhere (password-derived in-process only, CLI output scrubbed).

---

## STOP

Migration 18 is applied and independently verified (18/18). Per instructions, **no further action** is taken: no deployment, no second reviewer, no sync, no licence decisions, no staging, no additional migration, no commit/push. Awaiting explicit approval for the next production gate (backend deployment verification recommended next, per the Phase 4.12 report §10 gate order).
