# Phase 4.7 — Authentication Architecture

Date: 2026-12-12. Status: implemented locally, **not committed, not deployed,
migration not applied to production**. No JWT, no Supabase Auth, no OAuth,
no bearer tokens anywhere in this design.

## Components

| Piece | Location |
| --- | --- |
| Crypto primitives (Argon2id, tokens) | `backend/app/admin/security.py` |
| Auth/RBAC service (psycopg, `DATABASE_URL`) | `backend/app/admin/service.py` |
| FastAPI router (`/api/admin/...`) | `backend/app/admin/router.py` |
| DB schema + seeds | `supabase/migrations/20261212220000_phase47_admin_auth.sql` |
| First-Super-Admin bootstrap CLI | `scripts/bootstrap_admin.py` |
| Frontend foundation | `frontend/src/admin/` + `/admin` path gate in `main.tsx` |

## Login & password storage

- Email + password login. Passwords hashed with **Argon2id**
  (`argon2-cffi` `PasswordHasher`, explicit `Type.ID`, m=65536, t=3, p=4);
  verified with constant-shape handling and transparent rehash on login
  when parameters age. Plaintext is never stored or logged.
- Password policy: 12–128 chars, ≥1 letter, ≥1 digit, not blocklisted
  ("password1234", …), not equal to the account email.
- Failure responses are indistinguishable (`401 Invalid email or password.`)
  for wrong password, unknown account, inactive account, and locked-out
  account. Unknown/locked/inactive paths still run a real Argon2id verify
  against a per-process dummy hash to blunt timing-based enumeration.
- Rate limiting is DB-backed: ≥5 `login_failed` audit events for the email
  hash (or IP hash) within 15 minutes locks further attempts (generic 401,
  audited as `locked_out`). Works across backend instances since it reads
  the shared audit table. Tune via `ADMIN_LOGIN_MAX_FAILURES` /
  `ADMIN_LOGIN_WINDOW_MINUTES`.

## Sessions (opaque, server-side)

- Session id: `secrets.token_urlsafe(32)` (256-bit). Only its SHA-256 hash
  is stored (`admin_sessions.session_token_hash`, unique index).
- The raw id travels **only** in an HttpOnly cookie (`mm_admin_session`,
  `Path=/api/admin`). Never in URLs, logs, or web storage.
- Cookie flags: `Secure` derived from production (env-overridable),
  `SameSite` from `ADMIN_COOKIE_SAMESITE` (default `lax`; `none` for the
  cross-site Cloudflare→Render deployment, which production validation
  forces to require `Secure`).
- Lifetime: idle expiry 30 min (sliding, throttled renewal) + absolute
  expiry 12 h (env-tunable). Expired rows are revoked in place and audited
  (`session_expired`).
- **Rotation:** login always mints a new session id and revokes any
  presented existing session (fixation defense, tested). Logout revokes
  and clears the cookie. Password change revokes all *other* sessions;
  password reset and deactivation revoke *all* sessions.
- Malformed/oversized/unknown/revoked tokens resolve to no actor (401).

## CSRF protection

Synchronizer-token pattern: each session row stores a SHA-256 hash of a
random CSRF token. Login returns the raw token once; `GET /auth/me`
rotates and re-issues it (stored hash replaced). State-changing
authenticated requests must send `X-CSRF-Token`; compared via
`hmac.compare_digest` on hashes. Failures are 403 + audited (`csrf_failed`).
Origin validation runs ahead of the token check on every state-changing
admin request (including unauthenticated login/invitation-accept/reset):
an `Origin` (or fallback `Referer`) outside the exact CORS allow-list is
403. SameSite is a backstop, never the mechanism. Known trade-off: because
`/me` rotates the token, a second browser tab must refresh via `/me`
before mutating — acceptable for an admin surface.

## Authorization model

Database-backed roles/permissions (see `phase-4.7-rbac-permission-matrix.md`).
Dependencies: `get_current_actor` (session → actor; identity never from
request bodies), `require_permission("…")` factory per endpoint,
`csrf_protect` for mutations. Deny-by-default; denials audited
(`access_denied`). Guards in the service: no self role changes, no
self-deactivation, last active Super Admin cannot be demoted/deactivated,
Super Admin role grantable only by a Super Admin.

## Provisioning & recovery (no public registration, no email invented)

- **Bootstrap:** `scripts/bootstrap_admin.py` requires an explicit
  `--confirm-create-super-admin` flag plus `ADMIN_BOOTSTRAP_EMAIL` /
  `ADMIN_BOOTSTRAP_PASSWORD` from the operator's environment, and refuses
  when any active Super Admin exists. Never runs at startup; no defaults.
  Refusal paths smoke-tested; success path tested at service level.
- **Invitations:** Super Admin (`admin.users.manage`) creates one; raw
  token (hash-only storage, 48 h TTL) is returned **once** in the API
  response for operator-chosen delivery. Accepting sets the password,
  creates the account with the invited roles, consumes the token
  (reuse/expiry tested). No mailer is configured or faked.
- **Password reset:** Super Admin issues a single-use token (2 h TTL,
  returned once, hash-only storage); acceptance revokes all sessions.
  Self-service email reset is intentionally **not** offered until a real
  mail provider is configured and approved — documented limitation.

## Fail-closed behaviour

No `DATABASE_URL` → admin API 503 "not configured" (public chat unaffected).
`DATABASE_URL` set but migration not applied → generic 503 via exception
handler scoped to `/api/admin` (no 500s, no internals leaked). Production
startup now also requires `DATABASE_URL` and a Secure admin cookie.
