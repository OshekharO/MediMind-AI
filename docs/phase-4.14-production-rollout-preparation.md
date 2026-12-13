# Phase 4.14 — Production Deployment Preparation & Controlled Rollout

**Verdict: READY, pending explicit operator approvals. No production write performed.**

Phase 4.14 is preparation only. Migration 19 was not applied; no user was
created or modified; no artifact was uploaded, replaced, or deleted; nothing
was deployed by this phase. All production evidence below is read-only
(anonymous HTTP GET/OPTIONS, `SELECT` in a read-only transaction, Storage
metadata listing, CLI `migration list` / `db push --dry-run`).

## Critical sequencing finding (read first)

After the Phase 4.13 local session ended, the operator committed and pushed
the Phase 4.13 changes as commit
`391cddd812f1f9c53348ba35f2e1a42fefde3314` ("feat: add Audit Logs and Users &
Admins views…", 2026-12-13 11:03:39 +0530, 23 files). That push triggered the
normal Render (backend) and Cloudflare Pages (frontend) production-branch
auto-deployments. Read-only probes in this phase confirm **both deployments
are already live**, while **Migration 19 has not been applied** (schema and
permission evidence in §1).

Consequence: the Phase 4.13 code is running against the pre-19 schema. Almost
everything is backward compatible (§3), but two endpoints are degraded until
Migration 19 lands:

- `GET /api/admin/artifacts/{id}/versions` references `replaces_artifact_id`
  and will fail closed (generic 503) until the column exists. Read-only; no
  write hazard.
- `POST /api/admin/artifacts/{id}/replace` stores the uploaded object
  (`store.put`, `artifacts.py` line 771) **before** the database insert that
  references the missing column. Calling it pre-migration would return 503
  **and orphan one Storage object** with no database row. **The replace
  action must not be used in production until Migration 19 is applied.**
  The UI currently shows the replace form to the Super Admin; until Gate A
  below is executed, avoid submitting it.

No revert-and-redo deployment sequence is recommended: the deployed code is
the exact commit intended for rollout, and Migration 19 is purely additive.
Applying Migration 19 (Gate A) completes the rollout safely.

## 1. Gate 1 — Read-only preflight results

| # | Check | Result |
|---|-------|--------|
| 1 | Migration history exactly 18/18 | **PASS.** `supabase_migrations.schema_migrations` count 18, latest `20261212270000` (`phase412_source_registry_provenance`). CLI `migration list --remote` agrees: 1–18 remote-present; only `20261212280000` has empty remote. |
| 2 | Backend/frontend deployment versions | **Backend:** commit `391cddd812f1f9c53348ba35f2e1a42fefde3314` (local `main` == `origin/main` after `git fetch`, clean tree). Triangulated live (no Render API/CLI access): anonymous `GET /api/admin/invitations` → 401 "Authentication required." and `GET /api/admin/users/{uuid}` → 401 — both routes exist only in Phase 4.13 code (pre-4.13 backend would 404). `/api/info` reports static version `0.1.0` (not commit-identifying). **Frontend:** bundle `/assets/index-Ba1IqmGQ.js`, 330,976 B, contains Phase 4.13 UI strings and the production backend host (§4). |
| 3 | Migration 19 only pending migration | **PASS.** CLI list shows only `20261212280000` unapplied; `db push --dry-run` returned exactly `["20261212280000_phase413_artifact_replacement.sql"]`, `seeds: []`, `roles: []`, RC 0. Local manifest checker: PASS (19), Migration 19 SHA-256 `18eeb2b4e54e75f4656f15d3272b7e1b7d58a22d282cc1fdbc49fae9df6c6ad7`, 2,520 B. |
| 4 | Schema & permission matrix | **PASS, pre-19 state as expected.** 12 permissions; role grants: Super Admin 12, Publisher 3, Clinical Reviewer 3, Data Reviewer 3, Auditor 2. `artifacts.replace` absent. `evidence_artifacts.replaces_artifact_id` absent (`information_schema` empty). Current event CHECK is the 17-type Phase 4.12 vocabulary. |
| 5 | Super Admin unchanged | **PASS.** Exactly 1 admin user: `omeepd009@gmail.com`, active, never deactivated, roles `[Super Admin]`. |
| 6 | Nine active artifacts + B7 tombstone | **PASS.** Artifacts grouped: 9 × (`evidence`, `active`, `verified`, `supabase_storage`) + 1 × (`evidence`, `removed`, `verified`). B7 row exact: id `9c6d87a4-b0ef-4987-974e-90c26a2e4d62`, filename `medimind-storage-smoke-test-cf23e3689bff514a.pdf`, 965 B, SHA-256 `2dfe898f…84fdf`, `source_id NULL`, operation `c9b81a1f-3a53-496f-9773-7239aa8483b0`, removed-at/reason present. Events total 63 (`uploaded 10, verified 20, retrieved 20, source_assigned 9, duplicate_upload 1, removal_requested/executed/verified 1 each`); zero `replaced`/`replaced_by`. Active source assignment: 9 assigned, 0 unresolved. |
| 7 | Nine private Storage objects | **PASS.** Bucket `medimind-evidence`: `public=false`, `file_size_limit=26214400`, same 5 MIME types. Exactly 9 SHA folders, 1 object each, sizes match the Phase 4.4 manifest per SHA (645,700 / 742,559 / 4,688,521 / 1,364,687 / 737,749 / 910,023 / 1,315,974 / 1,513,070 / 1,670,737 B). B7 SHA folder absent (object deleted in Phase 4.10 Gate 3). Listing only; no object downloaded. |
| 8 | No unexpected replacements/lifecycle changes | **PASS.** No `replaces_artifact_id` column, no replacement events, lifecycle distribution exactly 9 active + 1 removed, counts elsewhere unchanged: medicines/claims/medicine_sources/review_items/review_decisions/links all 0, sources 22, licence decisions 0, admin_users 1. |
| 9 | Existing routes & chatbot health | **PASS (read-only subset).** `GET /health` 200 (`status ok`, database `ok`, `auth_configured true`), `/ready` 200, `/api/info` 200. CORS preflight from `https://medimind-ai.pages.dev` to `/api/admin/users`: 200, `Access-Control-Allow-Origin: https://medimind-ai.pages.dev`, credentials `true`. Anonymous admin routes → 401. SPA deep routes `/admin`, `/admin/users`, `/admin/artifacts`, `/admin/audit`, `/admin/review` → 200 SPA index. `POST /api/chat` was **not** probed (it is a state-changing request; reserve for an approved smoke gate if desired). |
| 10 | Backup limitations & rollback options | **LIMITATION (unchanged).** No verified backup exists; `pg_dump` is not installed locally; Supabase PITR/backup tier was not verified in this phase. Prior gates proceeded on the operator-accepted basis that migrations are single transactional files. Rollback analysis in §2.3: clean only before any replacement activity. |

### Migration 19 SQL review (object inventory)

`supabase/migrations/20261212280000_phase413_artifact_replacement.sql` creates
or modifies exactly five things:

1. `evidence_artifacts.replaces_artifact_id uuid` — `ADD COLUMN IF NOT EXISTS`,
   FK → `evidence_artifacts(id) ON DELETE SET NULL`.
2. Index `evidence_artifacts_replaces_idx` — `CREATE INDEX IF NOT EXISTS`
   (non-concurrent; table has 10 rows, lock impact negligible).
3. `admin_permissions` row `artifacts.replace` — `INSERT … ON CONFLICT DO NOTHING`.
4. `admin_role_permissions` grant — Super Admin only
   (`where r.name = 'Super Admin'`), `ON CONFLICT DO NOTHING`.
5. `evidence_artifact_events` CHECK — drop-if-exists + re-add with the previous
   17 types plus `replaced`, `replaced_by` (verified superset against
   Migration 18's list).

Checks requested:

- **FK validity:** new column is NULL for all existing rows; validation is
  trivially satisfied. Self-reference; `ON DELETE SET NULL` semantics only
  matter on hard row deletion, which the removal lifecycle never performs
  (tombstones keep the row).
- **Lineage integrity:** replacement inserts set the pointer atomically with
  both events in one transaction; cycles are impossible through the service
  (predecessor must pre-exist) and `versions()` caps depth at 100 regardless.
- **Permission seeding/restrictions:** deny-by-default; exactly one grant to
  Super Admin; API re-enforces via `require_permission("artifacts.replace")`
  + CSRF + Origin. Upload permission (`sources.manage`) untouched.
- **Append-only behavior:** no trigger/policy changes. `evidence_artifact_events`
  append-only trigger (Migration 49) unchanged; CHECK widening adds vocabulary,
  never permits update/delete. `admin_audit_logs.event_type` is free text
  (Phase 4.7 schema), so new Phase 4.13 audit event names insert cleanly both
  pre- and post-migration.
- **Existing artifact compatibility:** all statements additive; no backfill, no
  data rewrite; the 9 corpus rows and B7 tombstone are untouched (hashes,
  source assignments, lifecycle all preserved — same pattern as Migrations
  17/18 in production).
- **RLS behavior:** no policy changes; the new column inherits the table's
  existing RLS (enabled, zero policies ⇒ anon/authenticated see nothing).
  Permission tables likewise unchanged.
- **Idempotency/retry safety:** every statement is idempotent
  (`IF NOT EXISTS` / `ON CONFLICT DO NOTHING`), and Supabase applies the file
  in one transaction recorded once in the ledger — a failed apply rolls back
  wholly; a retry after failure re-runs the same file safely. A manual second
  run outside the ledger would also be a no-op.
- **Production-compatibility caveat:** local rehearsal (107/107) proves the
  file against an empty-schema replay, not against production's data. The
  production-specific risks are nevertheless minimal and enumerated: 10-row
  table (no lock/backfill risk), exact Super Admin role name present (verified
  in preflight), existing CHECK vocabulary verified as a strict subset.

## 2. Gate 2 — Migration preparation (not executed)

### 2.1 Exact command sequence (for Gate A approval)

```powershell
# 1) Re-confirm the pending set (read-only; already proven in this phase, RC 0)
python "C:\Users\dusky\AppData\Local\Temp\kilo\run_supabase_cli.py" supabase db push --remote=ycugnrkttvrhztidjtwv --dry-run
#    Expected: {"upToDate":false,"dryRun":true,"migrations":["20261212280000_phase413_artifact_replacement.sql"],"seeds":[],"roles":[]}

# 2) Apply (the only production write in this gate; single transaction)
python "C:\Users\dusky\AppData\Local\Temp\kilo\run_supabase_cli.py" supabase db push --remote=ycugnrkttvrhztidjtwv --yes
#    Expected: applied exactly ["20261212280000_phase413_artifact_replacement.sql"], seeds [], roles []
```

The wrapper reads `D:\MediMind-AI\.env` in-process, derives the DB password,
scrubs it from output, and targets project `MediMind-AI`
(`ycugnrkttvrhztidjtwv`, production). No `db reset`, no manual SQL bypass, no
ledger repair, no blind retry: on any failure, stop and inspect.

### 2.2 Pre/post expectations and verification SQL

Pre-migration baseline (measured in §1): migrations 18 · permissions 12 ·
Super Admin grants 12 · artifacts 10 (9 active + B7 removed) · events 63 ·
links 0 · sources 22 · licence decisions 0 · admin_users 1 · medicines/claims/
review rows 0 · Storage 9 objects.

Expected post-migration deltas (everything else identical):

- Migrations 19/19, `20261212280000` ledger row exactly once.
- Permissions 13; Super Admin grants 13; `artifacts.replace` granted to Super
  Admin only.
- `replaces_artifact_id` exists, NULL on all 10 rows; index present; FK present.
- Event CHECK lists 19 types (previous 17 + `replaced` + `replaced_by`).

Verification SQL (read-only transaction; run immediately after apply):

```sql
select version, name from supabase_migrations.schema_migrations
 where version = '20261212280000';                       -- expect exactly 1 row
select count(*) from information_schema.columns
 where table_schema='public' and table_name='evidence_artifacts'
   and column_name='replaces_artifact_id';                -- expect 1
select count(*) from public.evidence_artifacts
 where replaces_artifact_id is not null;                  -- expect 0
select indexname from pg_indexes
 where tablename='evidence_artifacts'
   and indexname='evidence_artifacts_replaces_idx';       -- expect 1 row
select p.name, r.name as role from public.admin_permissions p
 join public.admin_role_permissions rp on rp.permission_id=p.id
 join public.admin_roles r on r.id=rp.role_id
 where p.name='artifacts.replace';                        -- expect 1 row: Super Admin
select count(*) from public.admin_permissions;             -- expect 13
select pg_get_constraintdef(oid) from pg_constraint
 where conname='evidence_artifact_events_event_type_check';
   -- expect the 19-type list including 'replaced' and 'replaced_by'
select count(*) as artifacts from public.evidence_artifacts;          -- expect 10
select count(*) as events from public.evidence_artifact_events;       -- expect 63
select count(*) as orphans from public.evidence_artifacts a
 left join public.evidence_artifacts p on p.id=a.replaces_artifact_id
 where a.replaces_artifact_id is not null and p.id is null;           -- expect 0
```

Plus: CLI `migration list --remote` shows 19/19; anonymous HTTP re-probe
(`/health`, `/ready`, admin 401s, CORS) unchanged; Storage re-list shows the
same 9 objects (metadata only).

### 2.3 Rollback limitations

- **Before any replacement is created** (i.e., if rolled back immediately
  after Gate A), a manual down-migration is clean in principle:
  drop the index, drop the column, delete the Super Admin grant and the
  permission row, restore the 17-type CHECK. It must still be executed as a
  separately approved production write; Supabase has no automatic down-migration.
- **After any replacement exists**, the column and extended CHECK must stay:
  dropping the column destroys lineage, and restoring the 17-type CHECK would
  fail validation while `replaced`/`replaced_by` events exist — and the
  append-only trigger forbids deleting them. Rollback then means code-only
  (revert/redeploy), leaving the additive schema in place.
- No verified backup/PITR was established (§1 item 10). The mitigations are
  the single-transaction apply, full idempotency, and zero data mutation.
  If the operator wants a dump first, arrange it before Gate A (e.g. Supabase
  dashboard backup/PITR check or installing `pg_dump`); this phase neither
  took nor verified any backup.

## 3. Gate 3 — Backend deployment readiness

- **Exact commit:** `391cddd812f1f9c53348ba35f2e1a42fefde3314` on `main`;
  local HEAD == `origin/main` (verified after `git fetch`); tree clean.
  **Deployment already occurred** via push-triggered Render auto-deploy;
  evidence: new-route anonymous 401 discriminators (§1 item 2). Render deploy
  ID/timestamp remain unobservable (no Render API/CLI), same limitation as
  prior gates; commit identity is triangulated by pushed SHA + live routes.
  No further backend deployment is required for this rollout.
- **Environment compatibility:** Phase 4.13 changed no settings —
  `backend/app/config.py` is untouched in the commit. Production validation
  already requires `ARTIFACT_STORE=supabase` + bucket (proven live: artifacts
  served from `supabase_storage`). No environment variable changes are needed
  or proposed.
- **Body-size limits:** defaults give the upload/replace ceiling
  `artifact_max_bytes (26,214,400) + 65,536 = 26,279,936` B for exact
  `POST /api/admin/artifacts/upload` and exact
  `POST /api/admin/artifacts/{uuid}/replace`; 65,536 B elsewhere. Counts
  actual streamed bytes (deployed remediation unchanged). Bucket limit
  (26,214,400) remains the tighter bound and is enforced by Storage.
- **Session/CSRF:** unchanged by Phase 4.13 (opaque HttpOnly sessions,
  synchronizer CSRF + Origin on all mutations, including every new POST/PATCH).
- **Storage provider:** unchanged (`supabase_storage`, private bucket,
  backend-mediated download with `nosniff`/`private, no-store`/SHA ETag).
- **API backward compatibility (pre-Migration-19 window, current live state):**
  - Users list/detail/invitations/reactivate/revoke-sessions/profile/resend:
    operate on pre-existing tables; audit event names are free text ⇒ fully
    functional now.
  - Artifacts list/get/events/overview/upload/verify/source-assign/removal:
    `SELECT *` + guarded `_public_row` (absent key skipped) and CHECK-free
    replacement counting ⇒ fully functional now. `/overview` is registered
    before `/{artifact_id}` (lines 116 vs 164), so it is not shadowed.
  - `versions` and `replace`: degraded/fail-closed until Gate A (§0 finding).
    `replace` additionally has the put-before-insert orphan hazard pre-19 —
    the single most important sequencing constraint in this rollout.

## 4. Gate 4 — Frontend deployment readiness

- **Deployed bundle:** `/assets/index-Ba1IqmGQ.js` (330,976 B) served at
  `https://medimind-ai.pages.dev`. Contains the production backend host
  (`medimind-ai-backend-76e2.onrender.com` — correct build-time
  `VITE_API_BASE_URL`), Phase 4.13 UI markers (`Users & Admins`,
  `Evidence & Storage`, `Audit Logs`, `revoke-sessions`), and **none** of:
  `service_role`, `sb_secret`, `postgresql://`, `DATABASE_URL`, `localhost`,
  `127.0.0.1`. No further frontend deployment is required.
- **Deep links:** `/admin`, `/admin/users`, `/admin/artifacts`, `/admin/audit`
  all return 200 SPA index anonymously (Cloudflare Pages fallback intact).
- **Smoke instructions (browser, operator-performed at Gate B):**
  1. Open `/admin` signed out → sign-in form only, no dashboard data.
  2. Sign in as Super Admin → redirected to Overview; navigation shows
     Users & Admins, Evidence & Storage, Audit Logs among others.
  3. Open `/admin/users` directly → user table loads (1 Super Admin row),
     filters present; open the operator row → detail panel, no token material.
  4. Open `/admin/artifacts` directly → overview stats load (total 10,
     tombstones 1, recorded-bytes basis note), filters present; **do not
     submit the replace form** until Gate A is confirmed applied.
  5. Open `/admin/audit` directly → audit table loads.
  6. Sign out → replaying any prior API cookie locally is invalid (server-side
     session revoked); `/admin` again shows sign-in.

## 5. Gate 5 — Smoke-test preparation (not executed)

All steps below are **prepared only**. Phase 5A is read-only apart from the
operator's own login session; Phase 5C performs production writes and needs
its own explicit approval. **No additional production users or invitations
are created in this plan** (see the note at the end of Phase 5B).

### Phase 5A — Authenticated read-only checks (Gate B approval: operator login)

1. Login; `GET /api/admin/auth/me` shows Super Admin with `artifacts.replace`
   present (post-Gate-A) among 13 permissions.
2. `GET /api/admin/users`, `GET /api/admin/users/{self}`, `GET /api/admin/invitations`
   → 200, no `password_hash`/`token_hash` fields anywhere.
3. `GET /api/admin/artifacts/overview` → total 10, active 9, tombstones 1,
   `bytes_basis` = database-recorded (not provider usage), replacements 0/0.
4. `GET /api/admin/artifacts?lifecycle_status=removed` → exactly B7.
5. `GET /api/admin/artifacts/{corpus-id}/versions` (post-Gate-A) → chain `[self]`,
   empty predecessors/successors.
6. `GET /api/admin/artifacts/{B7}/events` → removal_requested/executed/verified visible.
7. `GET /api/admin/audit-logs` → 200.
8. Negative (already proven anonymously in Gate 1): 401s + CORS. Optional
   authenticated negative after Gate A: Data Reviewer role does not exist as a
   second account — skip (creating one is out of scope).

### Phase 5B — User-management non-destructive checks

Read-only only (5A items 2–3). Deliberately **not** planned as smoke writes:
creating a test invitation, resending, revoking, deactivating, role changes,
or session revocation against the sole Super Admin (self-guards block most,
and any accepted invitation would create a real second account). The full
invitation/resend/revoke lifecycle is already covered by env-gated tests
(`test_admin_users_api.py`, 13-test combined run in Phase 4.13). If the
operator later wants a live invitation-lifecycle test, it needs its own
approval, a dedicated throwaway email, revoke-as-cleanup, and **never**
acceptance.

### Phase 5C — Synthetic artifact lifecycle (Gate C approval: production writes)

Uses only a newly generated synthetic fixture — never a real source document:

1. **Upload v1:** generate a small valid PDF locally (distinct bytes from B7
   and from all corpus files; e.g. a minimal generated PDF with a random
   marker) → upload with `purpose=synthetic_test`, filename
   `medimind-phase414-smoke-<random>.pdf`, via the Artifacts UI or API as
   Super Admin (`sources.manage`). Expect 201, `status=verified` (read-back
   SHA match), `lifecycle=active`.
2. **Negative (no write occurs):** attempt replace of v1 with identical bytes
   → expect 409 (identical-bytes check precedes storage put).
3. **Replace with v2:** distinct v2 bytes + mandatory reason → expect new
   artifact id, `replaces_artifact_id = v1`, v1 row/object/events unchanged,
   `replaced` event on v2, `replaced_by` on v1, `versions(v1)` chain
   `[v1, v2]`, `versions(v2)` predecessors `[v1]`. v2 inherits
   `synthetic_test` purpose from v1 (provenance copy), preserving removability.
4. **Remove v2, then v1** via the existing two-step workflow
   (`inspect` → confirm with returned `confirmation_phrase`
   `REMOVE {artifact_id}` + echoed SHA-256 + reason; `artifacts.lifecycle.remove`
   + CSRF). Each is eligible (`synthetic_test`, zero links). Removal deletes
   only the Storage object; rows become tombstones (lineage pointers unaffected
   because rows persist).
5. **Negative (no write occurs):** attempt replace of removed v2 → expect 409
   (removed check precedes storage put).
6. **Reconcile:** artifacts total 12 (9 corpus + B7 + 2 synthetic tombstones),
   Storage objects back to **9**, events gain the synthetic
   uploaded/verified/replaced/replaced_by/removal_* series; overview
   `tombstones=3`, replacements 1/1. Residue is permanent by design (same
   precedent as B7): two tombstone rows + events, zero objects.

Expected production deltas for 5C, stated plainly: +2 artifact rows (both end
`removed`), +2 Storage objects created then deleted (net 0), +~10 artifact
events, +audit rows for login/upload/replace/removals. No users, invitations,
licences, links, review items, or medicine/claim rows are touched.

## 6. Proposed execution sequence (with approval gates)

| Step | Action | Approval required |
|------|--------|-------------------|
| 0 | **This preparation (complete).** Read-only preflight; dry-run proven. | — |
| 1 | **Gate A:** apply Migration 19 via the exact command in §2.1, then run §2.2 verification SQL + CLI list + HTTP/storage re-probes. | Explicit approval to apply Migration 19 to production. |
| 2 | **Gate B:** operator login; Phase 5A read-only authenticated checks + §4 browser smoke (including `/admin/users`, `/admin/artifacts`, `/admin/audit`); logout. | Explicit approval for a production login session (normal operator action, still a write). Note: until Gate A completes, do not submit the UI replace form. |
| 3 | **Gate C:** Phase 5C synthetic lifecycle (upload v1 → identical-bytes 409 → replace v2 → remove v2 → remove v1 → 409-on-removed → reconcile). | Explicit approval enumerating these production writes. |
| 4 | Final read-only reconciliation (§1 counts re-measured; Storage = 9 objects; tombstones = 3). | — |
| 5 | Stop. No commit/push/deploy is part of this rollout (code already live at `391cddd`); no licence decisions, sync, staging, or user changes. | — |

## 7. Blockers and risks

- **Blocker for Gate C only (by design):** replace must not be called before
  Gate A (orphan-object hazard, §0/§3). No other technical blocker to Gate A:
  schema, permissions, storage, and deployment state all match preparation
  assumptions exactly.
- **Residual risk until Gate A executes:** the live UI exposes the replace
  form to the Super Admin against a pre-19 schema. Operator discipline (don't
  submit) or prompt Gate A execution closes this window.
- **Backup limitation:** no verified backup/PITR (§2.3). Gate A approval
  should explicitly accept this, as prior migration gates did, or arrange a
  backup first.
- **Single-account limitation (unchanged, out of scope):** one Super Admin;
  licence self-approval remains fail-closed and no second reviewer exists.
  This rollout neither needs nor creates one.
- **Observability limitation:** Render deployment metadata (ID/timestamp)
  unobservable without Render API access; commit identity triangulated.

## 8. Required operator approvals

1. **Gate A** — apply Migration 19 (`20261212280000`) to production project
   `ycugnrkttvrhztidjtwv` via the §2.1 command, accepting the no-verified-backup
   limitation in §2.3.
2. **Gate B** — production Super Admin login for Phase 5A/§4 smoke checks.
3. **Gate C** — Phase 5C synthetic upload/replace/remove writes and their
   stated permanent residue (2 tombstone rows + events, net 0 Storage objects).

## 9. Explicitly not performed in Phase 4.14

Migration 19 application (dry-run only); any deploy; user/invitation creation
or modification; artifact upload/replace/delete; licence decisions; review
sync; identity staging; publishing; commit; push; authenticated production
login; `POST /api/chat` probe; any credential/token printing.

**Stopping here. No production write will occur until Gate A is explicitly
approved.**
