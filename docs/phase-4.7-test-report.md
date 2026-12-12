# Phase 4.7 — Test Report

Date: 2026-12-12. All runs local/disposable. No production database was
written to (see security review for the one read-only smoke attempt against
missing tables, which failed before any write).

## New tests

| File | Count | Kind |
| --- | --- | --- |
| `backend/tests/test_admin_security.py` | 15 | Unit: Argon2id hash/verify/rehash, dummy verify, password policy (parametrized), token generation/hash-compare, production cookie/DATABASE_URL config rules |
| `backend/tests/test_admin_auth_api.py` | 22 | Integration (env-gated `MEDIMIND_ADMIN_TEST_DATABASE_URL`): login valid/invalid/enumeration-equal, role-spoof body ignored, session rotation, logout, malformed cookie, idle + absolute expiry, change-password (+other-session revoke), rate-limit lockout, invitation lifecycle/reuse/expiry/hash-storage, password-reset flow (+session revoke, reuse), RBAC matrix via `/me` & `/roles`, endpoint enforcement per role, anonymous denied, self-modification + last-Super-Admin guards (API & service), escalation guard, deactivation revocation, bootstrap refusal, CSRF missing/wrong + evil Origin, audit events + no-secrets + append-only trigger |

Integration fixture applies the real migration to a disposable PG16 after
dropping admin tables, and truncates admin state per test. Run before
cleanup: **37 passed** (22 integration + 15 unit) in 25s.

## Regression suites

| Suite | Result |
| --- | --- |
| Full backend (`pytest tests/`, admin DSN unset) | **287 passed, 37 skipped, 1 warning** (skips = 15 env-gated Supabase + 22 env-gated admin integration) |
| PostgreSQL rehearsal (13 migrations incl. Phase 4.7) | **60/60 checks passed**, exit 0 — incl. `admin-tables-exist` (9), seed roles/permissions (5 roles, Super Admin = 10 perms), `rls-anon-no-access-admin-{users,sessions,audit-logs}`, `admin-audit-logs-append-only`; all 53 prior checks unchanged |
| Migration manifest checker | PASS (13 migrations) |
| Identity benchmark | unchanged from Phase 4.6 run this session-set: 54 cases, FP 0/7, leakage 0/6, safety regressions 0 |
| Frontend lint + build | PASS (oxlint clean; `tsc` + Vite build ok) |
| Playwright | **11 passed** (9 pre-existing chat/safety + 2 new admin: sign-in renders + fails closed without admin backend; public route unaffected) |

## Bootstrap CLI smoke (no DB contact)

- Without `--confirm-create-super-admin` → exit 2 refusal.
- With flag but missing `ADMIN_BOOTSTRAP_EMAIL` → exit 2 refusal.
- Success/refusal-with-existing-super paths are covered at service level in
  integration tests against disposable PG (no production bootstrap attempted).

## Bugs found by tests and fixed in-phase

1. `_failure_count`: `None` IP hash in boolean context → PostgreSQL
   `IndeterminateDatatype`. Simplified predicate (column-typed params).
2. `_revoke_user_sessions` / audit-list filters: same indeterminate-type
   class → python-side branching / `::text` casts.
3. Test-setup defects (for honesty): one integration test never logged in
   before inviting; one asserted a self-demotion the guard correctly
   blocks; CSRF token reuse after `/me` rotation. All fixed in tests —
   production code behavior was correct in each case.

## Environment notes

- Disposable containers used: rehearsal PG16 (`127.0.0.1:55432`) and admin
  test PG16 (`127.0.0.1:55433`); both removed after runs.
- `argon2-cffi>=23.2,<26` added to `backend/requirements.txt` and root
  `requirements.txt`; installed locally for test runs.
