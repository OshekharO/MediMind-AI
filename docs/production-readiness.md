# MediMind AI — production readiness (Phase 3.1)

Preparation, audit, and hardening only. This phase made **no**
production connection, migration, write, deployment, credential
rotation, or live ingestion. Companion documents:
`docs/medicine-database.md` §19 (12-migration manifest, preflight,
source licensing matrix, verification matrix) and
`docs/production-runbook.md` (backup/recovery, architecture,
deployment and rollback runbook).

## 1. Audit summary and dispositions

Full repository inspection was repeated in Phase 3.1 (migrations,
RLS/grants, Supabase config, backend config/CORS/logging, frontend
env/build, tracked-file secret sweep). Tracked files contain no
committed secrets (0 JWT-shaped strings, 0 `sb_secret_` values, 0
service-role key values; only documented placeholders, test fixtures,
and the public local rehearsal credential). The untracked root `.env`
on the operator machine holds real production credentials and is the
file covered by the rotation checklist in §3.

| # | Finding | Severity | Disposition |
|---|---------|----------|-------------|
| A1 | `APP_ENV` existed but was unused; production could silently start without any database configuration | Should-fix | **Fixed in 3.1:** `APP_ENV=production` fails fast at startup unless the Supabase pair and a non-localhost `CORS_ORIGINS` are set (variable names only in the error) |
| A2 | `/health` is liveness-only (200 even with DB down); no readiness signal | Should-fix | **Fixed in 3.1:** new `GET /ready` returns 503 until the DB is configured and reachable |
| A3 | No request-body size limit (chat message itself is capped at 4000 chars) | Should-fix | **Fixed in 3.1, hardened in Phase 4.10 Stage D remediation:** 64 KiB ceiling middleware (413) counting ACTUAL streamed bytes (chunked/header-less bodies included); sole exemption is exact `POST /api/admin/artifacts/upload` at `artifact_max_bytes` + 64 KiB multipart overhead. See `docs/phase-4.10-stage-d-upload-limit-remediation-report.md` |
| A4 | Frontend production build silently fell back to `http://127.0.0.1:8000` when `VITE_API_BASE_URL` was unset; dev-only error text shipped to prod users | Blocker if shipped as-is | **Fixed in 3.1:** error text generic in prod builds. **Superseded in 3.2 Stage A:** the same-origin production fallback was removed for the separate-origin (Pages + Render) architecture; a prod build without `VITE_API_BASE_URL` now shows a configuration error with emergency guidance and makes no backend call |
| A5 | `scikit-learn` in runtime requirements with zero imports (heavy, unused) | Note | **Fixed in 3.1:** removed from both requirements files |
| A6 | Dev test packages (`pytest`, `httpx`) sit in the runtime requirements file | Note | Accepted for now; runbook installs in a build environment. Split only when a container image is adopted |
| A7 | No rate limiting at app level | Should-fix at hosting layer | Documented: enforce at reverse proxy/host in the runbook; not app code in this phase |
| A8 | Frontend clear button had no accessible name on mobile (icon-only) | Should-fix | **Fixed in 3.1:** `aria-label="Clear conversation"` |
| A9 | Docs internally inconsistent on migration applied-state (§8 "UNAPPLIED" vs §13.7 six-migration record) | Should-fix | Not rewritten (historical record). §19 manifest marks production applied-state **UNVERIFIED**; the preflight script establishes ground truth at deploy time |
| A10 | Supabase local config enables signup, no email confirmation, weak password floor; realtime/storage/edge/analytics on | Note (local only) | Production project settings are operator-owned; checklist in runbook §2. Local `config.jsonc` defaults are development-only and must not be copied to hosted settings blindly |
| A11 | Broad default table grants to `anon`/`authenticated` on Supabase-provisioned DBs; RLS is the write boundary | Note | Accepted Supabase model, verified Phase 3.0/3.1. Preflight checks RPC ACL and schema CREATE explicitly; table-grant narrowing is optional defense-in-depth, not required |
| A12 | No Dockerfile, CI/CD, reverse proxy, or TLS configuration in repo | Note | Architecture and runbook (§7 in runbook) specify requirements; no hosting selected or purchased in this phase |

Backend logging was verified safe: log lines emit exception **types**
and context strings only, never keys, URLs with passwords, or payloads.
No global exception handler exists, but FastAPI's default 500 body
leaks no tracebacks or SQL. The frontend bundle contains no Supabase
key of any tier; the only inlined value is the public API base URL.

## 2. Environment-variable reference

Backend reads `.env`, `backend/.env`, or `../.env` (first found per
working directory) plus real environment variables (which win).
Hosting platforms should inject real variables, not files. **Secret
values must never be written in this document, chat, tickets, or git.**

| Variable | Purpose | Required | Location | Secret | Placeholder example |
|----------|---------|----------|----------|--------|---------------------|
| `APP_ENV` | `development` (default) or `production`; production enables fail-fast validation | Required in production (`production`) | Backend | No | `development` |
| `SUPABASE_URL` | Supabase API/PostgREST base URL for the backend client | Required in production | Backend only | No (project ref; still infra-private) | `https://your-project-ref.supabase.co` |
| `SUPABASE_SERVICE_ROLE_KEY` | Backend Supabase client credential; bypasses RLS; trusted server-side only | Required in production | Backend only. Never `VITE_`-prefixed, never in frontend, git, or logs | **YES** | `your-service-role-secret-key` |
| `SUPABASE_ANON_KEY` | Declared in backend `Settings` but currently unused by backend code; the frontend does not call Supabase directly | Optional | Backend config only | No (publishable by design) | `your-anon-public-key` |
| `DATABASE_URL` | Direct PostgreSQL connection string (SQLAlchemy health path, operator tooling); contains the DB password | Optional in app; required for operator `psql` work | Backend/operator only | **YES** (embeds password) | `postgresql://postgres:your-password@db.your-project-ref.supabase.co:5432/postgres` |
| `CORS_ORIGINS` | Comma-separated browser origins allowed to call the API | Required in production, must not contain localhost or `*` (wildcard rejected in 3.2 Stage A) | Backend | No | `https://your-frontend-origin.example` |
| `VITE_API_BASE_URL` | Backend base URL inlined into the frontend bundle **at build time** | Required at production build (3.2 Stage A: missing/empty in prod = loud configuration error with 112 guidance, no silent same-origin fallback); unset in dev = `http://127.0.0.1:8000` | Frontend build only | No (public by design) | `https://api.your-domain.example` |

Production startup (`APP_ENV=production`) exits immediately, naming
the missing variables, when `SUPABASE_URL` or
`SUPABASE_SERVICE_ROLE_KEY` is unset or `CORS_ORIGINS` is empty or
contains a localhost or wildcard (`*`) origin. Development keeps the documented
degraded mode: honest `not_configured` health, fail-closed medicine
retrieval, chat works with placeholders. Removed in Phase 3.1 (unused
drift): `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY`.

Test-only variables (never set in production): 
`MEDIMIND_DISPOSABLE_SUPABASE_URL`,
`MEDIMIND_DISPOSABLE_SUPABASE_SERVICE_ROLE_KEY` (secret),
`MEDIMIND_DISPOSABLE_SUPABASE_ANON_KEY`,
`MEDIMIND_DISPOSABLE_DATABASE_URL` (secret),
`MEDIMIND_DISPOSABLE_CONFIRMED=1`, and
`MEDIMIND_REHEARSAL_DATABASE_URL` (secret). These gate the disposable
integration suites; production values must never be substituted into
them.

## 3. Credential rotation checklist (operator action, not executed)

Affected credential: the production PostgreSQL **database password**
(previously shared in conversation; value intentionally never recorded
here), embedded in `DATABASE_URL` in the untracked root `.env`. The
same local `.env` also holds the service-role key, so rotating both
is recommended. **Nothing in this section was executed in Phase 3.1;
each step requires explicit operator approval.**

1. **Identify (by name only).** Confirm where the affected values
   live: hosting secret store, operator `.env` files, CI secrets.
   Record variable **names**, never values, in the ops log.
2. **Rotate the database password.** Supabase dashboard → Project
   Settings → Database → reset database password (or the approved
   management API/CLI equivalent). Copy the new value straight into
   the secret store; do not paste it into chat, docs, or git.
3. **Rotate the service-role key.** Dashboard → Project Settings →
   API → reset service role key. Note: this invalidates the old key
   after propagation and does not change the JWT secret or anon key.
   Rotate the JWT secret only if compromise is suspected beyond the
   password, understanding it invalidates all outstanding tokens.
4. **Update configuration.** Replace `DATABASE_URL` and
   `SUPABASE_SERVICE_ROLE_KEY` in the hosting environment and local
   `.env`; redeploy/restart the backend.
5. **Verify connectivity.** `GET /health` shows database `ok`;
   `GET /ready` returns 200; one direct `psql "$DATABASE_URL"` query
   succeeds; a smoke chat request succeeds. Confirm logs show no
   credential material.
6. **Invalidate the old credential.** A password reset invalidates
   the old password for direct connections immediately; a service-key
   reset invalidates the old key. Confirm no stale copy remains in
   any deployment config (search by variable name and by secret-store
   version, never by printing values).
7. **Close out.** Record date, operator, and which credentials were
   rotated (names only). Re-run the tracked-file secret sweep to
   confirm nothing leaked into the repository.

## 4. Configuration separation rules

- Production values live only in the hosting secret store; `.env`
  files are for local development on operator machines and stay
  gitignored (`.env.*` ignored except `.env.example`).
- `.env.example` contains placeholders only and is the single
  committed template.
- Frontend builds receive exactly one public variable
  (`VITE_API_BASE_URL`); changing it requires a rebuild/redeploy.
- Development defaults (localhost CORS, degraded-without-DB) are
  unreachable in production because `APP_ENV=production` validation
  rejects them; local `supabase/config.jsonc` auth defaults apply to
  the local stack only.

## 5. Validation results and verdict

Phase 3.1 reran the full local matrix (exact counts in
`docs/medicine-database.md` §19.6): backend 220 passed / 15 skipped;
benchmark 54/54 deterministic (SHA-256 unchanged); vanilla PG
rehearsal 53/53; PG integration 6/6 on fresh PG17; local Supabase
reset 12/12 with preflight **16/16 PASS** and PostgREST suite 8/8;
frontend build/lint PASS, Playwright 9/9; manifest checker PASS;
secret scan clean (placeholders and one local fixture only).

**Verdict: NO-GO for production.** Nothing was verified on hosted
Supabase in this phase. Blockers remain: hosted disposable rehearsal
not executed, production migration applied-state unverified and the
chain unapplied there, reviewer JWT authentication absent, licence
decisions per §19.3 of the database document, credential rotation
awaiting operator approval (§3), and an intentionally empty verified
medicine database. Stop here pending explicit approval for any
production connection, rotation, migration, deployment, or ingestion.
