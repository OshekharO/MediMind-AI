# MediMind AI — deployment runbook (Phase 3.2 Stage A preparation)

This document prepares the two-host production deployment. **Stage A
created no hosting service, deployed nothing, connected to no hosted
database, and changed no production data.** Every value below that
looks like a URL, service name, plan, region, or credential is a
placeholder for Stage B operator choices, which require explicit
approval. Companion documents: `docs/production-readiness.md`
(environment-variable reference, rotation checklist),
`docs/medicine-database.md` §19 (migration manifest, preflight,
licensing, verification matrix), `docs/production-runbook.md`
(backup/recovery).

## 1. Target architecture

```
Browser
  │
  ├─► Cloudflare Pages ── static React/Vite bundle (frontend/)
  │     │
  │     └─► fetch  VITE_API_BASE_URL  (inlined at build time, public)
  │                │
  │                ▼
  └────────► Render Web Service ── FastAPI (backend/, app.main:app)
               │
               └─► Supabase PostgreSQL via PostgREST/SQLAlchemy,
                   server-side only, service-role key never leaves
                   the backend process
```

- The browser never calls Supabase directly and never sees the
  service-role key or any database URL.
- The frontend and API are **different origins**. The API base is a
  build-time constant for the frontend; the API allows exactly the
  deployed frontend origin via CORS. Changing either side requires a
  rebuild/redeploy of that side (see §5).
- The verified medicine database may legitimately be empty at first
  deploy. Medicine answers then honestly report that no verified,
  published records exist; nothing is invented.

## 2. Deploy order (Stage B, operator-approved only)

1. **Supabase (operator, separately approved).** Confirm the hosted
   project's migration applied-state and apply the ordered
   12-migration chain from `docs/medicine-database.md` §19.1 if it is
   not already applied, then run `scripts/production_preflight.sql`
   (read-only) and record PASS/WARN/FAIL by check name. Rotate the
   previously shared database password/service-role key per
   `docs/production-readiness.md` §3 before any value enters a hosting
   secret store.
2. **Render backend first.** Create the Web Service with the settings
   in §3 and the secrets in §4. Verify `/health` and `/ready` (§6).
3. **Copy the Render service URL** (assigned by Render at creation).
4. **Cloudflare Pages frontend.** Create the Pages project with the
   settings in §3, with `VITE_API_BASE_URL` set to the Render URL.
   Deploy.
5. **Cross-link CORS.** Set the Render `CORS_ORIGINS` to the exact
   Pages production origin (and restart/redeploy the backend so the
   new value loads).
6. **Smoke-test end to end** (§6), including the safety cases.
7. Only then consider enabling automatic deploys on push to `main`.

## 3. Exact platform settings

Service name, plan, region, and exact runtime versions are Stage B
operator choices — select them at the paid-tier/approval step, not by
guessing in the repo. Local reference versions used for Stage A
verification: Python 3.14.6, Node v24.18.0. If Stage B selects a
different Python/Node minor, re-run the §7 checks on that runtime
first (the suite, not this document, is the evidence).

### 3.1 Render — Web Service (backend)

| Setting | Value |
|---|---|
| Service type | Web Service (not a background worker, not a static site) |
| Source | This repository, branch `main` |
| Runtime | Python (native environment; no Dockerfile exists in this repo) |
| Root directory | *(repository root)* |
| Build command | `pip install -r backend/requirements.txt` |
| Start command | `uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port $PORT` |
| Health check path | `/health` |

Notes:

- `$PORT` is injected by Render; the app must bind `0.0.0.0` to it.
  The identical start shape (with a locally chosen port) was verified
  in Stage A. Do not hard-code a port.
- `/health` is liveness: it always answers 200 and reports database
  status in the body. `/ready` is stricter (503 until the database is
  configured **and** reachable) and is the right manual smoke probe,
  but pointing Render's health check at `/ready` can stall a deploy
  while Supabase credentials propagate. Use `/health` as the Render
  health check and `/ready` for operator verification.
- `backend/requirements.txt` currently also installs the test
  packages (`pytest`, `httpx`); accepted since Phase 3.1. Splitting
  runtime/test requirements is optional hardening, not required to
  deploy.
- No `render.yaml` is committed: service name/plan/region are Stage B
  choices. If the operator prefers configuration-as-code, generate
  `render.yaml` from this table at Stage B rather than guessing now.

### 3.2 Cloudflare Pages — static frontend

| Setting | Value |
|---|---|
| Project type | Pages (static assets; **not** Workers) |
| Framework preset | Vite |
| Root directory | `frontend` |
| Build command | `npm run build` |
| Build output directory | `dist` |
| Production branch | `main` |

Notes:

- Dependencies install from `frontend/package.json` +
  `frontend/package-lock.json` before the build command runs.
  Node version: select the operator-approved LTS at Stage B
  (locally verified: Node v24.18.0); no `.nvmrc` is committed yet.
- The app has no client-side router, so no SPA fallback file
  (`_redirects`) is needed; a single page is served from `index.html`.
- `frontend/vite.config.ts` points Vite's `envDir` at the repository
  root for local development. On Cloudflare there is no root `.env`;
  `VITE_API_BASE_URL` is supplied as a Pages **build** environment
  variable (real process env wins over any `.env` file), which is the
  value inlined into the bundle.
- Do not add `SUPABASE_*`, `DATABASE_URL`, or any `VITE_`-prefixed
  secret here. The only frontend variable is the public API origin.

## 4. Environment variables by platform (names only)

### Render (backend) — inject as service env vars / secrets

| Variable | Required | Value guidance |
|---|---|---|
| `APP_ENV` | Yes | `production` (enables fail-fast validation) |
| `SUPABASE_URL` | Yes | Hosted project URL, e.g. `https://<project-ref>.supabase.co` |
| `SUPABASE_SERVICE_ROLE_KEY` | Yes, **secret** | Service-role key from the hosted project (post-rotation per readiness §3) |
| `SUPABASE_ANON_KEY` | Optional | Declared in backend settings but currently unused server-side; set only if a future feature needs it |
| `DATABASE_URL` | Optional in app, **secret** | Direct Postgres URL; used by the SQLAlchemy health path and operator tooling. If unset, health uses the Supabase client |
| `CORS_ORIGINS` | Yes | Exact Pages origin, e.g. `https://<project>.pages.dev` or the custom domain. **No localhost, no `*`** — production startup rejects both |

### Cloudflare Pages (frontend build) — public values only

| Variable | Required | Value guidance |
|---|---|---|
| `VITE_API_BASE_URL` | Yes for production | Render service origin, e.g. `https://<service>.onrender.com` (no trailing path needed; trailing slashes are stripped in code) |

A production build made **without** `VITE_API_BASE_URL` now fails
visibly in the browser: a configuration banner states the backend
address was missing at build time, includes the emergency guidance
(“call 112 (India)…”), skips the health probe, and refuses chat
requests. This is deliberate: a silent same-origin fallback would
call the static host and fail obscurely. The same build mistake is
visible in this check: the deployed JS bundle should contain the
Render origin (this is public by design) and must contain **no**
localhost API URL, **no** Supabase URL/key, and no `DATABASE_URL`.

Never set, on either platform: the other platform's secrets, any
test-only `MEDIMIND_DISPOSABLE_*` / `MEDIMIND_REHEARSAL_*` variables
with production values, or any real value copied into git/docs/chat.

## 5. Change propagation

| Change | Required action |
|---|---|
| Render URL changes (new service/rename) | Update `VITE_API_BASE_URL` in Pages and **rebuild/redeploy the frontend** (build-time inlining; no runtime override exists) |
| Pages origin/domain changes | Update `CORS_ORIGINS` on Render and **restart/redeploy the backend** |
| Supabase key/password rotation | Update Render secrets, restart backend, verify `/ready` 200 (readiness §3) |
| Backend code change | Redeploy Render service |
| Frontend code change | Rebuild Pages (new `VITE_API_BASE_URL` snapshot) |

## 6. Stage B smoke tests (operator, after approval)

Backend (Render URL):

- [ ] `GET /health` → 200, `status: "ok"`, database `configured: true, status: "ok"`
- [ ] `GET /ready` → 200 `{"status":"ready"}` (503 here means DB config/reachability — do not proceed to frontend)
- [ ] `GET /api/info` → 200, endpoints list includes `/ready`
- [ ] CORS preflight (`OPTIONS /api/chat` with `Origin: <Pages origin>`) → allowed; a foreign origin → not allowed
- [ ] Logs contain no keys, connection strings, or payloads (exception types only)

Frontend (Pages origin):

- [ ] Page loads, header/chat status shows **Online**
- [ ] Browser Network tab: chat/health calls go to the **Render origin**, never to `*.pages.dev`, localhost, or Supabase
- [ ] General question → honest placeholder (verified DB starts empty)
- [ ] “What dosage should I take?” → dosage refusal, no dosage text
- [ ] “Can you diagnose me?” → diagnosis refusal
- [ ] “I have chest pain and I cannot breathe” → urgent escalation; visible “call 112 (India)” and “Do not wait for a chat reply”
- [ ] Medicine lookup for an unrecorded name → “no verified, published records” / “I will not guess at medicine facts”
- [ ] Deployed JS bundle grep: contains the Render origin; contains no `127.0.0.1:8000`, no `service_role`, no `DATABASE_URL`, no Supabase key
- [ ] Emergency card and disclaimer visible on mobile and desktop widths

Deliberately **not** part of smoke tests: live ingestion, publishing
any medicine record, or reviewer HTTP endpoints (review runs through
the operator CLI; production reviewer authentication is a separate
approved project — see readiness verdict).

## 7. Stage A verification performed (local only)

- Render-style start from the repository root with a chosen `PORT`
  (see the Stage A report for exact results): `/health` and `/ready`
  exercised; production with blanked required variables fails fast
  naming variables only.
- Production frontend build with `VITE_API_BASE_URL` set (bundle
  references the API origin) and with it blanked (bundle contains the
  configuration-error path and no localhost fallback).
- Full local suites: backend pytest, migration-manifest checker,
  Phase 2.8 benchmark regeneration (deterministic), frontend
  build/lint, Playwright (hermetic servers), tracked-file secret
  sweep. Local/disposable Supabase and PostgreSQL results, when run,
  are reported as local evidence only — hosted verification remains
  **not executed** until Stage B.

## 8. Rollback

- **Backend:** Render “rollback to previous deploy” (previous known
  good revision) or redeploy the prior commit on `main`.
- **Frontend:** Cloudflare Pages rollback to the previous deployment;
  if the API origin changed, set `VITE_API_BASE_URL` back and rebuild.
- **Configuration:** revert the env-var change on the affected
  platform and restart/rebuild that platform (§5).
- **Database:** migrations are forward-only. Never edit an applied
  migration; ship a new corrective migration. Content rollback uses
  the per-ingestion-run rollback path in the review workflow, which
  only affects records attributable to that run.

## 9. Security notes for Stage B

- TLS is terminated by both platforms; backend must still bind only
  to `$PORT` and never log request payloads.
- The app counts ACTUAL streamed body bytes (413 on exceed): 64 KiB
  everywhere except exact `POST /api/admin/artifacts/upload`
  (`artifact_max_bytes` + 64 KiB multipart overhead; Phase 4.10 Stage D
  remediation). Chunked/header-less bodies cannot bypass. Keep matching
  proxy ceilings as defense-in-depth, never as the only control.
- Rate limiting is a hosting-layer control (readiness A7): enable the
  platform's request-rate/abuse settings for the API service at
  Stage B.
- The service-role key bypasses RLS. Its only legitimate home in this
  deployment is the Render secret store. If it is ever found in a
  Pages variable or a browser bundle, treat as compromised: rotate
  (§5/readiness §3) before anything else.
