# Phase 4.10 Stage C — Production Gate 1: Migration 17 Application Report

Verdict: **PASS WITH LIMITATIONS**

Exactly one migration (`20261212260000_phase410_artifact_lifecycle.sql`)
was applied to production Supabase project `ycugnrkttvrhztidjtwv`.
Production migration history is now 17/17. No backend/frontend deployment,
artifact removal, storage deletion, upload, account creation, review
decision, publishing, commit, or push occurred in this gate.

Limitations (non-blocking, recorded honestly):

1. Authenticated login/session behavior was **not** exercised with real
   credentials post-migration, because a login attempt writes an audit
   row and Gate 1 authorized no writes beyond the migration itself.
   Compatibility was instead verified via `/health`, `/ready`, and
   anonymous admin-route 401s (below).
2. An initial RLS probe in this session misread "SELECT did not error"
   as exposure; a corrected probe (below) shows anon/authenticated see
   **0 rows** on admin/artifact tables. Supabase default table grants
   exist for those roles (pre-existing posture, unchanged by migration
   17), but RLS is enabled with zero permissive policies, so no rows are
   visible. Write-denial for anon/authenticated was proven in the
   disposable rehearsal, not probed with writes in production.

## 1. Local state (Stage A)

- Branch: `main`; HEAD: `14bab7be74801ff863648841138c87ecc724216b`
  ("Implement Phase 4.10 Stages B6-C…", committed by the operator).
- Working tree: clean before execution (this report is the only new
  file, left uncommitted per Gate 1 authorization).
- Migration manifest: PASS (17 migrations). Stage C implementation
  report and B7 removal runbook present and inspected.
- Supabase CLI: 3.6.0. Credentials were taken only from the existing
  local `.env` configuration (presence verified; values never printed).
  The CLI was driven through the same in-process password-derivation
  wrapper used for the Stage B3 production push, with output scrubbed.

## 2. Migration file verification

- File: `supabase/migrations/20261212260000_phase410_artifact_lifecycle.sql`
- SHA-256: `1be8166ff8962d35182a602b83a8c2b7fc1afc321141e2cc185185bd57fd6f93` (3216 bytes)
- Identical to the version rehearsed on disposable PostgreSQL 16
  (82/82 rehearsal checks PASS, including all Stage C lifecycle probes).
  The file was not modified during this gate.

## 3. Production preflight (Stage B, read-only)

All checks read-only (session-level read-only transactions; storage
list/download only, bytes hashed in memory):

- Migration history (DB + CLI agree): exactly 16/16; migration
  `20261212260000` local-only/pending; no unexpected migration.
  CLI `db push --dry-run` confirmed it would apply **exactly one**
  migration (`20261212260000_phase410_artifact_lifecycle.sql`), no
  seeds, no roles.
- Admin: 1 admin user, exactly 1 active Super Admin; 5 roles;
  10 permissions (Super Admin 10; Data Reviewer 3; Clinical Reviewer 3;
  Publisher 3; Auditor 2).
- B7 artifact: present with full SHA-256
  `2dfe898f53119c2321d02facfe062fde259ab0a0739fd2d960a932752c384fdf`
  matching the Stage B7 report, filename
  `medimind-storage-smoke-test-cf23e3689bff514a.pdf`, 965 bytes,
  provider `supabase_storage`, mime `application/pdf`, status
  `verified`, 0 links, events {uploaded 1, verified 2,
  duplicate_upload 1, retrieved 1}. Storage: bucket
  `medimind-evidence` holds exactly 1 object; downloaded bytes hashed
  to the recorded SHA-256 at 965 bytes (content never printed/saved).
- RLS: enabled on all 14 admin/artifact tables; zero policies on them.
  Append-only triggers intact (admin_audit_logs ×2,
  admin_review_decisions ×2, evidence_artifact_events ×1).
- Health: `/health` 200, `/ready` 200 (noted: proves DB connectivity
  only, not schema).

No unexpected state was found; execution proceeded.

## 4. Migration application (Stage C)

- Command (via the established credential-scrubbing wrapper):
  `supabase db push --remote=ycugnrkttvrhztidjtwv --yes`
  — after the dry-run above confirmed exactly one pending migration.
- Window: `2026-12-12T22:50:58Z` → `22:51:00Z`; exit code **0**;
  `dryRun=false`, migrations applied:
  `["20261212260000_phase410_artifact_lifecycle.sql"]`, no seeds/roles.
- Statements were never executed manually; no raw-SQL repair was needed
  or performed.

## 5. Post-migration verification (Stage D, read-only)

- History: 17/17 in both DB (`supabase_migrations.schema_migrations`)
  and CLI `migration list --remote` (local == remote for all 17).
- Artifact metadata columns present with correct defaults/nullability:
  `artifact_purpose` (`'evidence'::text`, NOT NULL),
  `lifecycle_status` (`'active'::text`, NOT NULL),
  `removal_operation_id`, `removal_requested_by`,
  `removal_requested_at`, `removed_at`, `removal_reason` (all nullable).
  CHECK constraints verified verbatim, including purpose
  `('evidence','synthetic_test')` and lifecycle
  `('active','pending_removal','removal_failed','removed')`.
  Event-type CHECK now includes `removal_requested`,
  `removal_executed`, `removal_verified`, `removal_failed` alongside
  all 12 pre-existing types.
- Permissions: `artifacts.lifecycle.remove` exists; granted **only** to
  Super Admin (`lifecycle_remove_granted_roles = ["Super Admin"]`);
  totals now 11 permissions, Super Admin 11, others unchanged
  (3/3/3/2).
- RLS/audit: still enabled on all 14 admin/artifact tables, still zero
  policies on them; corrected probe shows anon and authenticated see
  0 rows on `evidence_artifacts`, `admin_users`,
  `evidence_artifact_events`. Append-only triggers unchanged (same 5,
  same 13 non-internal public triggers). Audit/event counts unchanged
  (below) — nothing deleted or rewritten.
- B7 artifact unchanged: purpose `evidence`, lifecycle `active`, all
  removal bookkeeping columns NULL, SHA-256/size/provider/status
  identical, 0 links, same 5 events (no removal event created),
  storage object still present with matching hash/size. Removal
  inspect/confirm were **not** invoked.
- Backend compatibility (old deployed backend, no deploy performed):
  `/health` 200, `/ready` 200, anonymous `GET /api/admin/auth/me` 401,
  anonymous `GET /api/admin/artifacts` 401 — admin auth stack responding
  normally against the migrated schema. Authenticated login not
  exercised (limitation 1 above).

## 6. Record counts before → after

| Table | Before | After |
|---|---|---|
| medicines | 0 | 0 |
| medicine_claims | 0 | 0 |
| admin_review_items | 0 | 0 |
| admin_review_decisions | 0 | 0 |
| evidence_artifacts | 1 | 1 |
| evidence_artifact_links | 0 | 0 |
| evidence_artifact_events | 5 | 5 |
| admin_users | 1 | 1 |
| admin_sessions | 6 | 6 |
| admin_audit_logs | 14 | 14 |
| Storage objects (bucket) | 1 | 1 |
| Migrations applied | 16 | 17 |
| Permissions (total / Super Admin) | 10 / 10 | 11 / 11 |

## 7. Warnings / failures / skipped checks

- No failures. One self-corrected probe misread (RLS visibility),
  resolved with the corrected 0-rows probe recorded above; no exposure.
- Skipped by design (Gate 1 authorization): authenticated login test
  (would write audit), production anon/authenticated write probes,
  removal inspect/confirm, any deployment.
- No commit or push was made; this report is an uncommitted working-tree
  file awaiting operator review.

## Stop point

Per Gate 1 instructions, execution stops here. The Stage C backend is
**not** deployed and the B7 artifact has **not** been removed. Next step
requires explicit operator approval of Stage C Gate 2 (backend
deployment), after which Gate 3 (B7 removal) follows the runbook in
`docs/phase-4.10-stage-c-b7-removal-runbook.md`.
