# Phase 4.10 Stage C — Artifact Lifecycle Removal (local implementation)

Status: **implemented and verified locally only.** No production migration,
deployment, upload, or deletion was performed in this stage. The B7
synthetic smoke artifact remains in production until the separately
approved runbook (`docs/phase-4.10-stage-c-b7-removal-runbook.md`) is
executed.

## Scope completed

Secure, Super Admin-only lifecycle removal for eligible synthetic test
artifacts, plus the narrow legacy exception for the exact B7 smoke
artifact. Evidence artifacts can never be removed through this path.

## Changes

### Migration 17 — `20261212260000_phase410_artifact_lifecycle.sql`

- `evidence_artifacts.artifact_purpose` — `evidence` (default for every
  pre-existing row, including B7) or `synthetic_test` (explicit disposable
  fixtures only).
- `evidence_artifacts.lifecycle_status` — `active` (default),
  `pending_removal`, `removal_failed`, `removed` (tombstone). Independent
  of the existing integrity `status` column, which is untouched.
- Removal bookkeeping columns: `removal_operation_id`,
  `removal_requested_by` (FK → admin_users), `removal_requested_at`,
  `removed_at`, `removal_reason`.
- New permission `artifacts.lifecycle.remove`, granted to **Super Admin
  only** (deny by default for every other role; existing Super Admin
  gains it through the role grant — no user-row changes).
- `evidence_artifact_events` CHECK extended with `removal_requested`,
  `removal_executed`, `removal_verified`, `removal_failed`.
- The migration deliberately does **not** reclassify the B7 row as
  synthetic; it qualifies only via the code-level legacy exception.

### Service layer — `backend/app/ingestion/artifacts.py`

- `ArtifactStore.remove(key)` added to the protocol and both stores
  (local filesystem: validated exact-key unlink; Supabase Storage:
  `bucket.remove([key])` via supabase-py 2.34, key pattern-validated).
  Absence is always verified afterwards by the service, never inferred
  from the remove response alone.
- `upload(..., purpose="evidence")` — new keyword, validated against
  `evidence`/`synthetic_test`. Duplicate-SHA uploads return the stored
  row unchanged (first writer's purpose wins; requested purpose is
  recorded in the `duplicate_upload` event detail).
- `inspect_removal(artifact_id, actor_id)` — DB eligibility (purpose or
  legacy match, zero links) → storage re-hash outside any transaction →
  row-locked recheck → `lifecycle_status='pending_removal'` with a
  server-generated `removal_operation_id` + `removal_requested` event.
  Re-inspecting a pending/failed operation is idempotent (same
  operation returned). Returns blockers instead of mutating when
  ineligible.
- `confirm_removal(...)` — requires exact artifact id, expected SHA-256,
  the inspected operation id, a mandatory reason (≤1000 chars), and the
  confirmation phrase `REMOVE {artifact_id}`. The object key always comes
  from the database row (server-generated, pattern-validated) — never
  from the client. Storage deletion happens **outside** any transaction;
  timeouts/unknown outcomes are reconciled by verified absence. Only then
  is the row tombstoned under `FOR UPDATE` with `removal_executed` +
  `removal_verified` events. Storage failures record `removal_failed`
  (lifecycle) and can be retried with the same operation; replaying a
  completed operation returns the prior result (`already_removed=true`)
  without touching storage.
- Guards: `retrieve` refuses `removed` artifacts (404, no storage
  access); `verify` returns the tombstone unchanged; `link` refuses
  removed artifacts (409). `report()` gains additive `by_lifecycle`;
  `reconcile()` no longer counts removed artifacts as missing (a
  still-present object for a removed row surfaces as an orphan).
- CLI: `upload --purpose`, plus guarded `remove-inspect` /
  `remove-confirm` subcommands (same explicit-`DATABASE_URL` and
  hosted-write-approval rules as existing write commands).

### Legacy B7 exception (exact match, fail closed)

Eligible only when **every** field matches: artifact id
`9c6d87a4-b0ef-4987-974e-90c26a2e4d62`, filename
`medimind-storage-smoke-test-cf23e3689bff514a.pdf`, SHA-256
`2dfe898f…c384fdf` (full value in code constants), size `965`,
provider `supabase_storage` — **and** zero review-item links. Any
mismatch blocks removal with `not_synthetic_test`. Never generalize.

### API — `backend/app/admin/artifact_router.py`

- `POST /api/admin/artifacts/{id}/removal/inspect` and
  `POST /api/admin/artifacts/{id}/removal/confirm` — both require the
  `artifacts.lifecycle.remove` permission (Super Admin only) **and**
  CSRF + Origin validation; actor identity comes from the validated
  session only. Responses never expose object keys.
- `POST /api/admin/artifacts/upload` gains an optional `purpose` form
  field (default `evidence`).
- Error mapping: 404 not found/removed, 409 lifecycle conflict/integrity,
  422 validation (phrase/hash/reason/purpose), 503 storage unavailable.

### Frontend

Backend-first per Stage C plan §10 allowance: no UI change in this
stage. The dashboard can display the new `artifact_purpose` /
`lifecycle_status` fields later; the Super Admin removal flow is
API/CLI-driven for now (follow-up, not a blocker).

## Verification evidence (local)

| Check | Result |
|---|---|
| Migration manifest (`scripts/check_migration_manifest.py`) | PASS (17 migrations) |
| PostgreSQL rehearsal (`scripts/rehearse_postgres.py`, fresh `postgres:16-alpine`) | **82/82 PASS** (was 74; +apply-17, +7 lifecycle probes, Super Admin permissions now 11) |
| Artifact unit tests (`test_artifacts.py`) | 15 passed (incl. local/Supabase `remove`, legacy matcher exact-only) |
| Lifecycle integration (`test_admin_artifact_lifecycle_api.py`, disposable PG) | 8 passed — synthetic e2e incl. wrong-phrase/hash rejection, tombstone retrieval/verify/link guards, replay idempotency, evidence never eligible, linked blocked, permission/CSRF/origin/anonymous enforcement, storage-failure → `removal_failed` → retry, legacy B7 exact e2e (real 965-byte fixture), legacy mismatch rejected, purpose validation |
| Existing artifact API suite | 9 passed |
| All env-gated admin suites (auth + review + artifacts + lifecycle) | 58 passed |
| Full backend suite (no DB env) | 302 passed, 73 skipped (baseline 299/65; delta = 3 unit + 8 env-gated lifecycle) |
| Frontend build | PASS (276.41 kB bundle, unchanged sources) |

## Production state (unchanged by this stage)

- Migrations applied: 16 (17 is prepared locally, **not** applied).
- Bucket `medimind-evidence`: private, 1 synthetic B7 object still present.
- `evidence_artifacts`: 1 row (B7, purpose defaults to `evidence` once
  migration 17 is applied in a future approved stage).
- Medicines / claims / review items: 0. Active Super Admins: 1.
- No commits, pushes, deploys, production SQL, or production deletions
  were performed.

## Known limitations

- A removed artifact's SHA-256 stays unique in the table: re-uploading
  the identical bytes returns the tombstone row (`created=false`,
  `duplicate_upload`) instead of restoring the object. Use fresh fixture
  bytes if a replacement synthetic is ever needed.
- A link created between inspect and confirm (requires a
  `sources.manage` actor racing the Super Admin) is rechecked before
  tombstoning and recorded as `link_count_at_confirm`; the object is
  already deleted at that point, and the tombstone still lands so state
  stays consistent (retrieval remains refused).
- No frontend removal UI yet (deliberate backend-first sequencing).

## Next step

Production execution requires separate explicit approvals — migration 17
application, backend deployment, and the B7 removal itself — following
`docs/phase-4.10-stage-c-b7-removal-runbook.md`.
