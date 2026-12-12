# Phase 4.7 — Deployment Configuration

Date: 2026-12-12. **Nothing here has been deployed.** This document is the
preparation checklist for a separately approved go-live. No real secrets
appear in this file or in `.env.example` (placeholders only).

## Cloudflare Pages (frontend, incl. `/admin`)

- Build as today (root `frontend`, Vite, `npm run build`, output `dist`).
- `VITE_API_BASE_URL=https://<render-service>.onrender.com` (build-time;
  required, no localhost fallback in production builds).
- No secrets in frontend env: no service-role key, no database URL, no
  passwords/tokens. Admin session cookie is HttpOnly server-set; the CSRF
  token lives only in page memory.
- `/admin` deep link: the app gates on `window.location.pathname` at load.
  **Verify at deploy** that Cloudflare Pages serves `index.html` for direct
  `/admin` navigation (SPA fallback). If it returns 404, add
  `frontend/public/_redirects` containing `/* /index.html 200` under the
  same approval — do not ship it speculatively without checking first,
  since existing behaviour for `/` must not change.
- The public chatbot at `/` is unchanged by the admin shell.

## Render (backend)

Environment (names only; values operator-set):

| Variable | Production guidance |
| --- | --- |
| `APP_ENV` | `production` |
| `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` | existing Phase 3 values |
| `DATABASE_URL` | **now startup-required** (admin service); use the session-pooler URL already proven in Phase 3.3 |
| `CORS_ORIGINS` | exact Pages origin(s), e.g. `https://medimind-ai.pages.dev` — no `*`, no localhost (startup rejects) |
| `ADMIN_COOKIE_SAMESITE` | `none` for cross-site Pages→Render (forced `Secure`); `lax` only if ever same-site |
| `ADMIN_COOKIE_SECURE` | `true` (default derives true in production; validation enforces) |
| `ADMIN_SESSION_IDLE_MINUTES` / `ADMIN_SESSION_ABSOLUTE_HOURS` | defaults 30 / 12 unless tuned |
| `ADMIN_LOGIN_MAX_FAILURES` / `ADMIN_LOGIN_WINDOW_MINUTES` | defaults 5 / 15 |
| `ADMIN_INVITATION_TTL_HOURS` / `ADMIN_PASSWORD_RESET_TTL_HOURS` | defaults 48 / 2 |
| `ADMIN_BOOTSTRAP_*` | **never** in runtime env; only in the operator shell for the one-time bootstrap CLI |

- CORS now runs `allow_credentials=True` with the exact allow-list above and
  allows `PATCH` + `X-CSRF-Token` (admin mutations). Wildcard remains a
  startup error.
- HTTPS: both origins are HTTPS in production (Render TLS + Pages TLS);
  `Secure` cookies require it. Do not terminate admin traffic over plain HTTP.
- Logging: admin code logs only exception types; tokens/passwords are never
  logged by construction (hashes/fingerprints only in DB audit).

## Cutover sequence (when separately approved)

1. Fresh production backup; rotate the previously pasted DB password first.
2. Apply migration `20261212220000_phase47_admin_auth.sql` to production
   (12→13 migrations; re-run preflight + rehearsal parity first).
3. Deploy backend with the env above; smoke `GET /api/admin/auth/me` (401),
   `POST /api/admin/auth/login` wrong creds (generic 401, audit row).
4. Run `scripts/bootstrap_admin.py --confirm-create-super-admin` once from
   an operator shell with `ADMIN_BOOTSTRAP_EMAIL/PASSWORD` set locally.
5. Deploy frontend; verify `/admin` deep link + login + `/me` restore.
6. Verify public chat safety smoke unchanged; keep Phase 4.6 queue state
   (still all-pending) until real reviewers act through Phase 4.8 tooling.

## Rollback

Backend redeploy without the admin env / previous commit disables the admin
API (503 fail-closed branch); the Phase 4.7 tables are additive and inert
if unreferenced. Public chat already tolerates no-database degradation.
