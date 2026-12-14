# Phase 4.31 — Release Hardening and Rollout Report

**Date:** 2026-12-14
**Scope:** Fix the two unexplained full-suite failures carried over from
Phase 4.30, review the outstanding release diff, push/deploy the reviewed
commits (`db5ad88`, `0e65c4d`, `aa1029a`, `7d6f51c`), verify hosted
behaviour, and record production safety read-back. No migration. No
publication. No synthetic production records.

## Release gates

| Gate | Result |
|---|---|
| Full backend suite, two consecutive runs, zero unexplained failures | PASS (675 passed, 15 skipped, 0 failed ×2) |
| Frontend lint / build / Playwright e2e | PASS (lint exit 0, pre-existing warnings only; build OK; 18/18 e2e) |
| Migration manifest | PASS (23 migrations, prefix `fbadad1494c9a0c5` unchanged) |
| Diff review (secrets, dumps, temp artifacts, no unintended migration) | PASS |
| Production safety read-back | PASS (published remain 0) |

## Failure 1 — `test_sources_registry_readonly` returned 1 row instead of 23

**Symptom (Phase 4.30 full suite):** `assert 1 == 23` at
`backend/tests/test_admin_review_api.py:250`.

**Root cause.** `SourceService._db_sources`
(`backend/app/admin/source_service.py`) treats any non-empty
`public.sources` table as authoritative and only falls back to the
23-row code registry when the table is missing or empty. All test
modules share one disposable database. The artifacts module fixture
(`backend/tests/test_admin_artifacts_phase413_api.py`) truncates
`admin_users CASCADE` — which empties `public.sources` through the
`registered_by` foreign key — and then reseeds exactly one synthetic
row (`pib_pmbjp`). When the review-API module ran later in the same
process/DB, the endpoint correctly served that leaked single-row
registry. The test was non-hermetic; the production code behaved as
designed.

**Fix (test-only, no assertion weakened).**
`backend/tests/test_admin_review_api.py` now resets `public.sources`
in its autouse `clean` fixture via `_reset_sources_registry()`:
truncate cascade and re-seed all 23 rows from
`app.ingestion.source_registry.list_sources()` (no-op if the table
does not exist yet, in which case the code-registry fallback already
yields 23). A regression test,
`test_sources_registry_reset_recovers_from_single_synthetic_row`,
simulates the leak (truncate + one synthetic row), re-runs the reset,
and pins `total == 23` including the US `dailymed_spl` row. On a fresh
database it bootstraps the table with the real Phase 4.9 → 4.10 → 4.12
migrations.

## Failure 2 — `Address already in use (10048)` mid-suite

**Symptom (Phase 4.30 full suite, Phase 4.28 file):**
`psycopg.OperationalError: Address already in use (10048)` /
ephemeral-port exhaustion. Both affected tests passed in isolation.

**Root cause.** Every admin/ingestion service opened a fresh
`psycopg.connect()` per operation through its `_connect()` method.
Connections close correctly on context exit (a probe showed 0 client
backends after sequential connect/close cycles — this was churn, not a
leak), but at full-suite volume the create/close cycle exhausts
Windows client ephemeral ports.

**Fix.** One shared bounded pool per DSN in the new
`backend/app/db_pool.py` (`POOL_MAX_SIZE = 8`, `dict_row` factory,
thread-safe lazy creation), used by all six `_connect` sites:
`backend/app/admin/service.py`, `clinical_service.py`,
`review_service.py`, `publication_service.py`, `source_service.py`,
and `backend/app/ingestion/artifacts.py`. `psycopg[binary]` became
`psycopg[binary,pool]` in both `backend/requirements.txt` and the
root `requirements.txt`. Write paths in this codebase commit
explicitly before returning a connection; the pool rolls back any
transaction still open on check-in, so no state leaks between
operations.

**Regression tests.** `backend/tests/test_phase431_connection_pooling.py`
asserts that 120 pooled connections and 60 alternating
service-instance connections leave at most `POOL_MAX_SIZE` client
backends in `pg_stat_activity` (and at least 1 reused backend).

## Verification runs (disposable PostgreSQL)

Environment: fresh `postgres:17` container `medimind-431`, host port
55434, `MEDIMIND_ADMIN_TEST_DATABASE_URL` pointed at it; targeted tests
first (4 passed), then the full suite twice consecutively:

- Run 1: **675 passed, 15 skipped, 0 failed** (192s)
- Run 2: **675 passed, 15 skipped, 0 failed** (192s)

Frontend: lint exit 0 (pre-existing `set-state-in-effect` warnings
only), production build OK, Playwright e2e **18/18 passed**.
`python scripts/check_migration_manifest.py`: PASS (23 migrations).
The disposable container was removed after the runs.

## Diff review

- `1882f03..aa1029a` (already on `origin/main` at Phase 4.31 start):
  12 files — Phase 4.29/4.30 reports, QA already-applied logic,
  identity-verification endpoint/service, publication `source_id`
  filter, admin frontend (Intl fix, QaView, PublicationView), tests.
  No migration files; no destructive SQL.
- `7d6f51c` (this phase): 11 files — `db_pool.py`, six `_connect`
  migrations, both requirements files, hermeticity + pooling tests.
  No migration; production code paths unchanged apart from connection
  sourcing.
- Secret scan of both diffs: clean (the only `SuperAdmin-Horse` hit is
  a pre-existing synthetic test-fixture constant in context lines,
  present since Phase 4.8; no added lines).

## Deployment

`7d6f51c` was pushed to `origin/main`
(`7d6f51c94e9e7f836898c14a907aa125341b0875`), triggering the
git-connected Render (backend) and Cloudflare Pages (frontend)
deploys. Backend `/ready` returned 200 continuously throughout the
deploy window (16 polls over ~5 minutes, no downtime observed).

Honest limitation: connection pooling is not externally observable, so
backend redeploy completion is evidenced by the continuous readiness
responses plus the functional probes below, not by a version string.
The hosted frontend bundle is `assets/index-By2uZ8Tl.js` (unchanged by
this commit, which touches no frontend files; it already contains the
Phase 4.30 `identity-verification` and publication code, verified by
string inspection).

## Hosted verification (production, read-only)

Super Admin session (password read in-process only):

| Probe | Result |
|---|---|
| Anonymous publication list | 401 |
| Super Admin login / `review.publish` | 200 / held |
| Evidence QA | total 224, passed 224, failed 0, **already_applied 11** |
| QA sources | `records_source=database`, `queue_source=database_proposals` |
| Publication filter `source_id=pib_pmbjp` | total 2030 |
| Publication filter `source_id=dailymed_spl` | total 2 |
| Publication unfiltered | total 2032 |
| ASPIRIN eligibility | `eligible: false` |
| IBUPROFEN eligibility | `eligible: false` |

The publish endpoint was not called. No production mutation was made
in this phase.

## Production safety read-back (direct SELECTs)

| Check | Value |
|---|---|
| Published medicines | **0** |
| Total medicines | 2032 (IN 2030, US 2) |
| IN identity-verified medicines | 3 (unchanged from Phase 4.30) |
| Medicine claims by `verification_status` | pending_review 4, verified 7, superseded 1 |
| `medicine_identity_mappings` rows | 0 |
| DailyMed licence rows / latest permitted scopes | 13 / 7 of 7 |
| `medicine_identity_verified` audit rows | 3 |

## Credential rotation — not performed (owner instruction)

Rotation of the three shared disposable accounts was prepared but
**cancelled by the owner** ("no need to rotate") before execution. The
unrun rotation script was deleted; no passwords were changed, no
handoff file was created, and no credential values were printed. The
previously shared disposable password therefore remains in effect for
`rizul@gmail.com`, `omeepd001@gmail.com`, and `omeepd007@gmail.com`;
this residual risk is recorded here rather than silently dropped, and
the Super Admin password file in the owner's Documents folder likewise
still awaits the owner's move to a password manager.

## Backup / PITR limitation (unchanged)

Native PITR status remains unverified (no Supabase access token
available in-process; dashboard not accessible from this environment).
This release proposes **no database migration and no production
mutation**, so rollback is redeployment of the prior commit
(`aa1029a`); PITR is not claimed or relied upon.

## Remaining blockers (unchanged, by design)

- No medicine is publication-eligible: identity, source verification,
  conflict resolution, and regulatory status gates remain honestly
  unmet for the US pilots (and IN records lack a claim-bearing corpus).
- 533 conflicted IN identities remain undecided (genuine strength
  mismatches, partial combinations, 2 form mismatches); only the 3
  evidence-exact cases were converted in Phase 4.30.
- Identity queue: 1,021 items (incl. PROP-032 deferral, 7 unresolved
  groups) still require human adjudication.
- EMA SmPC corpus/adapter not built; claim verification still does not
  require a verified source (verified source remains a publication
  gate).
