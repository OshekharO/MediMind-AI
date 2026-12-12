# Phase 4.10 Stage B6 — Super Admin bootstrap & authentication verification

Verdict: **PASS WITH LIMITATIONS** (one operator action remains: the
browser login from §6, which only the operator can perform — password
delivery below). Exactly one Super Admin created; no other accounts;
no uploads, decisions, migrations, or code changes.

## Password delivery (operator action required)

A 24-character cryptographically random password (letters+digits+
specials, validated against the app policy before use) was generated
locally and written **only** to:

`C:\Users\dusky\Documents\medimind-super-admin-password.txt`

ACLs were restricted to the current Windows user (inheritance removed).
The password was never printed to any log, chat, or repository file.
**Operator: open that file, store the password in your password manager,
log in at https://medimind-ai.pages.dev/admin, then delete the file.**
The browser login itself was not automated and no browser cookie was
extracted; API-level verification (below) was performed in-process with
the same credentials, printing only statuses/booleans.

## Pre-bootstrap checks (all PASS)

- Git: HEAD `c4c5a6e` on `main` (== origin/main); only untracked docs.
- Production migrations: 16/16. `/health` 200, `/ready` 200,
  `/api/admin/auth/me` 401 unauthenticated. `/admin` loads (Stage B5).
- Read-only counts before bootstrap: admin users 0, active Super Admins
  **0**, audit events 0. (Render env *values* cannot be read from here;
  cookie behaviour below empirically confirms Secure/SameSite config.)
- Script inspected: env-only password (`ADMIN_BOOTSTRAP_PASSWORD`, never
  an argv), requires `--confirm-create-super-admin`, refuses when an
  active Super Admin exists, prints only id+email.

## Execution

Ran exactly once with explicit env email `omeepd009@gmail.com`, explicit
`DATABASE_URL`, and `--confirm-create-super-admin`. Exit 0:
`created Super Admin id=051b3cb2-… email=omeepd009@gmail.com`
(user UUID per script output; no password/hash captured anywhere).

## Database verification

Exactly **1** admin user, active, role `Super Admin`, created
2026-12-12T21:30:25Z. Audit: `bootstrap_super_admin_created/success`
with actor set. Audit columns contain no password/token fields; a
reason-text scan for password/token/secret/argon2 patterns: 0 hits.

## Authentication verification (production API, in-process)

- Wrong password → 401 (generic). Correct login → 200.
- `Set-Cookie`: **HttpOnly ✓, Secure ✓, SameSite=None ✓,
  Path=/api/admin ✓**; raw session token absent from `/me` and all
  sampled response bodies (not JS-exposed; HttpOnly enforced).
- `/api/admin/auth/me` → 200: `user.email` matches, roles =
  [Super Admin], permissions = full 10-permission Super Admin superset
  (users/roles/config/sources/audit/records/evidence/identity-decide/
  claims-verify/publish), CSRF token present (value never printed).
- Protected GETs authenticated: `/review/summary` 200, `/artifacts` 200,
  `/audit-logs` 200. Unauthenticated: 401 everywhere (probed).
- CSRF: verify-POST without token → 403 (+ `csrf_failed` audit);
  with token → reaches handler (404 unknown id, no write).
- Logout → 200; old cookie then gets 401 from `/me` (server-side
  revocation confirmed). Second login succeeds; final logout clean,
  `/me` 401 again. Audit trail afterwards: bootstrap ×1, login_success
  ×4, logout ×3, login_failed ×1, csrf_failed ×1 — all with actor,
  timestamps, no secrets; history append-only (triggers verified B3).

## RBAC verification

DB seeds + `/me` permissions confirm the full Super Admin set (§7 list
maps to the 10 seeded permissions). Frontend navigation is
permission-filtered by `/me` and backend checks remain authoritative
(local integration matrix, 50 tests, unchanged). No destructive or
data-changing operation was exercised; the only POSTs were login,
logout, and one CSRF-negative/404 probe pair.

## Regression

`/health`, `/ready` 200 after bootstrap; anonymous artifact access 401;
medicines 0, claims 0, artifacts 0, review items/decisions 0, storage
objects 0; admin users exactly 1. No code changed in this stage, so no
test suite was rerun (baseline from B2–B5 stands). Public chatbot
unaffected (Stage B5 browser check).

## Limitations / remaining operator actions

1. **Browser login by operator** with the delivered password (their
   §6 step) — expected to succeed identically; API verification above
   is equivalent evidence minus the literal keystrokes.
2. Delete the password file after copying to the password manager.
3. Render env *values* still not directly read (no API access);
   behaviour confirms the security-relevant ones. Visual check remains
   a nice-to-have, not a blocker.

Stop condition honoured: B7 storage smoke, corpus upload, reviewer
accounts, and review decisions all await separate approval.
