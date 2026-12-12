# Phase 4.10 Stage A — Hosted preflight (read-only inspection)

Verdict: **BLOCKED for Stage B until explicit approval** (by design).
Stage A performed **no changes**: no bucket creation, no env changes, no
migrations, no deploys, no writes of any kind. All production access was
GET probes and SELECT-only queries.

## A1. Current hosted state (verified 2026-12-12)

| Surface | Observed state |
|---|---|
| Backend `GET /health` | 200 `{"status":"ok","database":{"configured":true,"status":"ok"},"auth_configured":true}` |
| Backend `GET /ready` | 200 `{"status":"ready",...}` |
| Backend `GET /api/info` | 200, Phase-1-era description (placeholder responses) |
| Backend admin API | `GET /api/admin/auth/me`, `/api/admin/review/summary`, `/api/admin/artifacts` → **404** |
| Frontend `https://medimind-ai.pages.dev/` | 200; bundle `assets/index-Dr3GrmnT.js` (276,435 bytes) contains admin login + review API code and the Render origin |
| Frontend `/admin` | 200 (SPA shell fallback) |

**Deployed-code conclusion:** the *frontend* is current (Phase 4.9.1-era
admin UI deployed from `main` @ `c4c5a6e`, which is also `origin/main`),
but the *backend* predates Phase 4.7 — no admin endpoints exist. The
deployed backend therefore does **not** include Phase 4.7 auth, 4.8 review
API, 4.9 artifact API, or the 4.9.1 Supabase provider. (Local `main` ==
`origin/main` == `c4c5a6e`, clean tree; Render evidently has not deployed
that commit.) Public chat is unaffected; `/admin` login currently fails
honestly against the old backend.

Render/Cloudflare dashboard configuration itself could not be inspected
from this environment (no Render/Cloudflare API tokens available here);
service settings below are inferred from live responses + repo docs and
must be visually confirmed by the operator in Stage B.

## A2. Migration compatibility audit

Production `supabase_migrations.schema_migrations` (read-only SELECT):
**12 applied** (`20261211170000` … `20261212210000`), exactly the original
set. Migrations 13–16 are **pending, none partially applied**. Production
`public` tables: only the original 12; **no admin/evidence tables**.
Data: medicines 0, published 0, claims 0 — migrations 13–16 create new
empty tables only, so existing data cannot be affected.

| Migration | Depends on | Effect | Destructive? | Rollback |
|---|---|---|---|---|
| 13 `phase47_admin_auth` | original schema | 9 admin tables + role/permission seeds | No | Drop tables in reverse (no data yet) |
| 14 `phase48_review_workflow` | 13 (`admin_users`) | review items/decisions + append-only trigger | No | Drop tables |
| 15 `phase49_evidence_artifacts` | 13, 14 | artifact tables/links/events + append-only trigger | No | Drop tables |
| 16 `phase491_supabase_storage_provider` | 15 | swaps provider CHECK to `('local','supabase_storage')` | No (constraint only) | Re-add prior CHECK |

Manifest checker: PASS (16 migrations). No migration edits needed; none
of 13–16 has been applied anywhere hosted, so no applied-file conflict
exists. Deployed (old) backend compatibility: old code never touches the
new tables; new backend requires the new schema — deploy backend **after**
migrations (Stage B order already encodes this).

## A3. Bucket status — already exists, private

Read-only inspection of `storage.buckets`:

- `medimind-evidence` **exists** (created 2026-12-12T20:47Z), `public=false`
  (private ✓), 0 objects.
- `file_size_limit = NULL` (no bucket-level cap), `allowed_mime_types =
  NULL` (no allowlist configured).
- `storage` schema policies: **0** — with RLS on `storage.objects`, only
  the service role (backend) can access objects. No anonymous or
  authenticated-user access paths exist.

No creation instructions needed. Optional hardening for Stage B approval:
set bucket `file_size_limit` to 25 MiB (26,214,400) and
`allowed_mime_types` to the five document types
(`application/pdf`, `text/plain`, `text/csv`,
`application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`,
`application/json`) as defense-in-depth — the app already enforces both,
so this is belt-and-braces, not a blocker. No bucket change was made in
Stage A.

## A4. Render configuration readiness

Required production env (backend only): existing `SUPABASE_URL`,
`SUPABASE_SERVICE_ROLE_KEY`, `DATABASE_URL`, `CORS_ORIGINS`, plus
`ARTIFACT_STORE=supabase` and `ARTIFACT_SUPABASE_BUCKET=medimind-evidence`.
New code's production validation fails fast without them (intended).
The currently deployed backend ignores `ARTIFACT_*` entirely, so setting
them before the backend deploy is harmless but pointless; set them as
part of Stage B4. **Not verified from here:** whether Render currently
holds any `ARTIFACT_*` vars (no API access) — operator to confirm in the
Render dashboard during Stage B. No secret values were printed, requested,
or logged at any point in Stage A; the deployed frontend bundle contains
only the public backend origin (checked: no service-role/JWT/DSN strings
in the bundle beyond the known public origin).

## A5. Backup / recovery assessment

- Supabase Free: **no point-in-time recovery**. Logical backup must be
  produced manually (`pg_dump`); dashboard/database exports on Free are
  limited and should not be relied on as the sole copy.
- Local blocker found: **`pg_dump` is not installed on this workstation**
  and none was created in Stage A (nothing to back up yet beyond the
  empty-but-schematized original 12 tables + 0 rows of app data — risk is
  currently minimal, but Stage B1 must still run before migrations).
  Workable Stage B1 path: `pg_dump` from the `postgres:16-alpine` Docker
  image (already used for rehearsals) against the session-pooler DSN,
  then restore-test into a disposable container and record SHA-256.
- Storage recovery: bucket is empty; future recovery = re-upload from the
  preserved local originals (all nine hash-verified below) + `reconcile`.
  What cannot be recovered automatically: any production-only audit/
  decision rows created after go-live unless the B1-style dump is repeated
  on a schedule — recommend a documented manual dump cadence post-launch.

## Local corpus (Stage D readiness, verified read-only)

All nine preserved documents present locally with SHA-256 **exactly
matching** the Phase 4.9 provenance record (PIB `f54a140d…`, NPPA
`af77341d…`, NLEM `17dfa277…`, Gujarat `73df2596…`, Delhi `dd0fd794…`,
NHSRC SHC `113d4e6a…`, NHSRC PHC `0677d3c5…`, WHO `69daf7c8…`, EMA
`9998be54…`); total ≈ 13.9 MB — far under the Supabase Free 1 GB storage
cap.

## Exact operations requiring approval (Stage B, not performed)

1. B1: create + restore-verify a production logical backup (Docker
   `pg_dump`), record hash/size.
2. B2: (bucket exists — only optional hardening: file-size limit +
   MIME allowlist on `medimind-evidence`.)
3. B3: apply migrations 13–16 to production (session pooler), verify
   schema/RLS/constraints.
4. B4: set Render env (`ARTIFACT_STORE=supabase`,
   `ARTIFACT_SUPABASE_BUCKET=medimind-evidence`), deploy backend from
   `main` @ `c4c5a6e`, verify health/admin surface.
5. B5: confirm frontend (already deployed) against the new backend:
   `/admin` login, session restore, logout, evidence panel.

**Stage A: PASS as inspection; execution BLOCKED pending explicit Stage B
approval.** Production data changed: none. Storage objects created/
removed: none. Migrations applied: none. Deployments: none.
