# MediMind AI — production deployment & rollback runbook (Phase 3.1)

**Status: PREPARED, NOT EXECUTED.** Every step below requires the
named operator approval gate. This runbook authorizes nothing by
itself. Companion documents: `docs/production-readiness.md`
(env vars, rotation checklist) and `docs/medicine-database.md` §19
(12-migration manifest, preflight script, licensing matrix).

## 1. Recommended production architecture (existing stack only)

```
Browser
  -> static frontend (Vite/React build, any static host)
  -> HTTPS -> backend (FastAPI/uvicorn, APP_ENV=production)
  -> Supabase PostgREST (service_role key, server-side only)
  -> Supabase PostgreSQL (RLS; published+verified reads for untrusted roles)

Operator workstation (never public):
  -> review CLI (stage / verify / publish / rollback-run)
  -> same database via service_role credentials from local .env
```

- **Frontend:** static build from `frontend/`. The browser bundle
  contains no Supabase key and no database URL; it calls only the
  backend (`/api/chat`, `/health`). `VITE_API_BASE_URL` is inlined at
  build time.
- **Backend:** the existing FastAPI app behind a TLS-terminating
  reverse proxy or platform router. Stateless per process (settings
  and DB client are process-cached). Secrets arrive as environment
  variables; `APP_ENV=production` makes startup fail fast on missing
  `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` / non-localhost
  `CORS_ORIGINS`.
- **Two supported topologies** (operator picks one):
  (a) *Separate origins:* frontend on its own HTTPS origin, API on an
  API subdomain; set `VITE_API_BASE_URL=https://api.…` at build time
  and `CORS_ORIGINS=https://frontend-origin`.
  (b) *Same origin:* one proxy serves the frontend and forwards
  `/api/*`, `/health`, `/ready` to the backend; build the frontend
  with `VITE_API_BASE_URL` unset (relative URLs — the production
  fallback since Phase 3.1; localhost is never shipped).
- **Proxy/platform duties:** TLS everywhere, HSTS, SPA fallback to
  `index.html`, request-body ceiling at the proxy as well (the app
  counts actual streamed bytes since the Phase 4.10 Stage D
  remediation: 64 KiB everywhere except exact
  `POST /api/admin/artifacts/upload` at `artifact_max_bytes` + 64 KiB
  overhead — chunked bodies included), idle/read timeouts ≥30s, and per-IP rate
  limiting on `POST /api/chat` (tune values at deploy time; the app
  intentionally has no rate limiter).
- **Health semantics:** `/health` is liveness (200 while the process
  runs, DB status in the body). `/ready` is readiness (503 until the
  DB is configured and reachable) — use it for deploy gates and
  load-balancer checks.
- **Database access:** backend uses `service_role` only. Untrusted
  roles are RLS-bound to published+verified reads. The snapshot RPC
  is `service_role`-only (F3 lockdown, migration 12). Review and
  publishing stay on the operator CLI; **no JWT system, login, or
  public review endpoints are part of this deployment.**
- **Logs:** stdout/stderr to the platform log store. Application logs
  emit exception types only (verified); alert on repeated
  `/ready` 503s, 5xx spikes, and DB `error` status.

No hosting service is selected or purchased by this phase.

## 2. Pre-deployment checklist (all items required)

- [ ] Final code inspection done; working tree understood (Phase 3.1
      audit: `docs/production-readiness.md` §1).
- [ ] `git status` clean, or every uncommitted file intentionally
      part of the release. Commit only with explicit approval.
- [ ] Full local validation recorded (Phase 3.1 §19.6 numbers or a
      fresh rerun): backend tests, PG integration, migration
      rehearsal, local Supabase suite, benchmark, frontend
      build/lint/Playwright, secret scan, manifest checker PASS.
- [ ] Credential rotation completed and verified
      (`production-readiness.md` §3) — DB password and service-role
      key rotated, old values invalidated, connectivity confirmed.
- [ ] Source licensing decisions recorded for anything that will be
      ingested (§19.3 matrix). Deployment itself may ship an empty
      verified database; that is the default.
- [ ] Production backup taken **and restore-rehearsed** (§3).
- [ ] Migration manifest reviewed and checker PASS; preflight
      BEFORE output captured (establishes today's applied-state,
      resolving the §8 vs §13.7 doc conflict with ground truth).
- [ ] **Operator approval recorded** (name, date/time, scope:
      migrations 1–12 as listed, backend, frontend). No approval, no
      deployment.

## 3. Backup and recovery

Three different things, never conflated:

| Mechanism | What it is | What a logical dump proves about it |
|-----------|------------|-------------------------------------|
| Logical dump (`pg_dump`) | Operator-run SQL/data export of chosen schemas | Proves those schemas can be restored into a compatible PostgreSQL (Phase 3.0 proved this locally). Proves **nothing** about hosted managed backups |
| Supabase-managed backups | Platform snapshots/retention per project plan | Operator must confirm plan, retention window, and restore path in the dashboard before relying on it |
| Point-in-time recovery (PITR) | Continuous WAL-based recovery to a timestamp (paid plans) | **Not** proven by any dump. Confirm availability tier before the runbook may cite it in an incident |

### Pre-migration backup procedure

1. Record the target project ref and PostgreSQL major version.
2. Take a custom-format dump of the application schemas using the
   direct connection string from the secret store (never printed,
   never committed):
   `pg_dump "$DATABASE_URL" -n public -n supabase_migrations --format=custom --file=medimind_pre_deploy_<timestamp>.dump`
3. Verify: non-zero size, `pg_restore --list` succeeds, record
   SHA-256 in the ops log (hash only, never contents).
4. **Restore-rehearse** into a disposable PostgreSQL (fresh
   container locally, or a throwaway project): pre-create nothing on
   a hosted target (roles/auth exist there); on vanilla PostgreSQL
   pre-create `anon`/`authenticated`/`service_role`, `pg_trgm`, and
   `auth.uid()`/`auth.users` stubs. Run preflight (history/role rows
   may FAIL on vanilla with explicit detail — expected), compare row
   counts (`medicines`, `medicine_claims`, `medicine_audit_log`,
   `safety_rules`), and spot-check the RPC.
5. Store the dump encrypted, access-restricted to named operators,
   off the database host. Recommended retention: keep the
   pre-deploy dump until two successive successful deploys or 90
   days, whichever is later, then dispose securely. Never place
   dumps in the repository.

### Post-migration / recovery checklist

- [ ] Stop backend writes first (maintenance: halt/maintenance page)
      so the loss window stops growing.
- [ ] Assess impact: which migrations applied, any error, data-loss
      window = writes since the backup (today expected: none, DB is
      empty of verified records; after governed ingestion, quantify).
- [ ] Choose mechanism in order: forward-fix migration (preferred,
      §5) → PITR if the plan provides it → logical restore.
- [ ] Restore target: preferably a **fresh** database/project, run
      preflight to PASS, compare counts, smoke-test, then repoint
      backend env and resume. Keep the failed database intact for
      forensics until stable.
- [ ] Record: cause, mechanism used, loss window, verification
      results, operator names.

Recovery dependencies: Supabase project/dashboard access, secret
store access, `pg_dump`/`pg_restore` client at least the server's
major version, and a second operator available for the approval
gate. Rollback limitations: a logical restore loses all writes after
the dump; the public-schema dump excludes `auth` data (hosted
targets already have it; the chat FK depends on it); large databases
take proportional restore time, during which the service is down or
maintenance-flagged.

## 4. Deployment steps (exact order)

1. Gates: §2 checklist complete, approval recorded, backup verified.
2. Capture preflight BEFORE output (`scripts/production_preflight.sql`
   via `psql "$DATABASE_URL" -f scripts/production_preflight.sql` or
   the Supabase SQL editor). Any unexpected PASS rows (already
   applied migrations) are recorded, not "fixed".
3. Apply migrations **1–12 in filename order** (`docs/medicine-database.md`
   §19.1). Preferred path: Supabase CLI `supabase db push` against the
   linked project so `supabase_migrations` history is recorded
   mechanically; otherwise apply each file in the SQL editor in order
   and record history manually. Never reorder, skip, or edit a
   migration during deploy.
4. Capture preflight AFTER output. **All rows PASS** is required
   (WARN rows: explain them in the ops log). In particular:
   `rpc_acl_service_role_only`, `function_search_path_pinned`,
   `rls_enabled_all_tables`, `migration_history_12`.
5. Deploy the backend with production env (`APP_ENV=production`,
   `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `CORS_ORIGINS`,
   optional `DATABASE_URL`). Confirm the process stays up — a
   fail-fast exit means config is wrong; read the variable **names**
   in the error and fix configuration, never values in chat/logs.
6. Build the frontend for production (topology (a): set
   `VITE_API_BASE_URL`; topology (b): leave unset) and deploy the
   static output with SPA fallback.
7. Smoke tests (§6). Any failure: stop, use §5.
8. Monitoring window: watch `/ready`, 5xx rate, and DB status
   through the first peak-traffic period defined by the operator.

## 5. Rollback

- **Application rollback (separate from DB):** redeploy the previous
  backend and frontend artifacts and env. The schema is additive, so
  the previous code remains compatible (it simply will not use the
  RPC, new columns, or lockdown; identity retrieval degrades to
  exact-only, which is safe).
- **Database rollback: never blind-reverse migrations.** There are
  no down-migrations. Prefer a **forward-fix** migration. Restore a
  backup only when corruption or data loss is confirmed, after the
  loss-window assessment in §3, with recorded operator approval.
- **Approval gates:** migration application, credential rotation,
  backup restore, and any manual data edit each require a named
  operator approval recorded before execution.
- Published clinical claims are never edited ad-hoc in SQL; use the
  review workflow (correct/supersede) so history and provenance stay
  intact.

## 6. Post-deployment verification

- [ ] `GET /health` 200 with database `status: ok`; `GET /ready` 200.
- [ ] Backend logs: no secrets, no credential material, no repeated
      DB errors.
- [ ] Chat smoke: greeting answers; **dosage** question refused;
      **diagnosis** question refused/redirected; **emergency/overdose**
      phrasing returns the 112 escalation notice.
- [ ] Medicine question on the (still empty) verified database
      returns the honest placeholder with disclaimer — no invented
      facts.
- [ ] Once governed data exists (separate approved step): verified
      medicine answers show per-claim source attribution, correct
      jurisdiction, and no dosage content.
- [ ] Frontend served over HTTPS with no `127.0.0.1` API calls in the
      browser network log; mobile layout and emergency panel visible.
- [ ] Error rate and `/ready` stability nominal for the agreed
      monitoring window; ops log updated with versions deployed,
      preflight outputs, backup hash, and approver names.
