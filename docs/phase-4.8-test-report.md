# Phase 4.8 — Test report

All testing was local / disposable PostgreSQL. No production database,
deployment, commit, or push was touched.

## Suites run

| Suite | Command | Result |
|---|---|---|
| Migration manifest | `python scripts/check_migration_manifest.py` | PASS (14 migrations) |
| PostgreSQL rehearsal (disposable PG16 container, all 14 migrations) | `python scripts/rehearse_postgres.py` | **65/65 checks passed**, exit 0 — includes Phase 4.8: `apply-20261212230000…`, `admin-tables-exist` (11 tables), anon-denial probes for both review tables, decisions append-only, `(item_id, version)` uniqueness |
| Backend unit/smoke (no admin DSN) | `python -m pytest backend/tests -q` | `287 passed, 56 skipped, 1 warning` in ~13s |
| Admin integration (disposable PG, Phase 4.7 + 4.8) | `MEDIMIND_ADMIN_TEST_DATABASE_URL=… pytest backend/tests/test_admin_review_api.py backend/tests/test_admin_auth_api.py -q` | `41 passed, 1 warning` in ~116s |
| Frontend lint | `npm run lint` (oxlint) | exit 0; 3 `set-state-in-effect` warnings in `Dashboard.tsx` (advisory only) |
| Frontend build | `npm run build` (tsc + vite) | PASS (`index-BjA2_yi3.js` 271.61 kB / gzip 80.61 kB) |
| Playwright E2E (hermetic frontend+backend) | `npx playwright test` | `11 passed` (9 chat + 2 admin: login page renders honestly without DB; SPA loads with no console errors) |
| CLI refusal smoke | `python scripts/phase46_review.py sync-db` (no explicit env DSN) | exit 2, clean error, no connection attempted |

## Phase 4.8 integration coverage (`test_admin_review_api.py`, 19 tests)

- Setup: drops/recreates admin tables from the real Phase 4.7 + 4.8
  migrations on disposable PostgreSQL; seeds a Super Admin via
  `bootstrap_first_super_admin`; inventories invented items through the
  real Phase 4.6 `build_review_items()` (no fabricated rows, no real
  reviewer data).
- Summary/list/detail: live counts, type/status/priority filters, search,
  pagination, 404 for unknown ids, version-aware detail payloads.
- RBAC matrix: Super Admin + Data Reviewer full access; Clinical
  Reviewer/Publisher/Auditor 403 on decision + apply-preview; Auditor
  history via `audit.view`; anonymous 401 everywhere.
- Decision path: actor from session (body `reviewer` spoof ignored),
  mandatory reason, per-type vocabulary enforcement, audit event written,
  DB timestamp, append-only enforcement.
- Concurrency: two sessions decide the same item — first commits, second
  gets 409 `version_conflict` with current version.
- Idempotency: replay returns original decision with
  `idempotent_replay: true`; same key + different payload → 409.
- CSRF/Origin: missing token 403; foreign Origin 403 (decision and
  apply-preview).
- Evidence: metadata-only responses, SHA `verified` for preserved NLEM
  file, `mismatch` after flipping a byte (never reported verified),
  SSRF-shaped strings inert, no URLs fetched.
- QA + apply-preview: read-only (`mutated: false`, DB counts unchanged),
  approved official-Indian proposal previews correctly, international-only
  proposals never auto-applied.
- Sources endpoint: 16 registry entries, usage counts match expectations.
- Secret absence: no password/hash/raw tokens/DSN/`service_role` in any
  sampled response body.

## Iteration notes (honest)

- First integration run: 17 passed, 2 failed (CSRF rotation by the invite
  helper's `/me` calls; anonymous test reusing an authenticated cookie
  jar). Fixed in the test harness only; re-run 41/41 with the combined
  Phase 4.7+4.8 suites.
- During a CLI smoke test, an empty `DATABASE_URL` env assignment was
  silently ignored by pydantic-settings (PowerShell removes empty env
  vars), so `sync-db` fell back to the local `.env` (production) URL and
  connected; the insert failed (`UndefinedTable`, Phase 4.8 migration not
  applied to production) and wrote nothing. `sync-db` was hardened to
  require explicit environment configuration with no `.env` fallback and
  re-verified to refuse (exit 2) before any connection. Production data
  was not modified by this incident; treat as a process warning for all
  future local CLI runs (see readiness doc).

## Not tested

Hosted Render/Cloudflare deployment, real Super Admin bootstrap, real
reviewer workflow on the preserved queue, load/perf, accessibility audit
beyond existing Playwright checks, or any production connectivity.
