# Phase 4.29 — Production Rollout and Hosted Verification Report

Date: 2026-12-14
Deployed commit: `1882f033ebd4d95d43a77174079268961deb3148` (`1882f03`)
Migration applied: 23 — `20261212320000_phase428_global_jurisdiction.sql`

## Outcome

Phases 4.27–4.28 are rolled out to production: migration 23 applied and read
back, backend and frontend serving the new code, hosted publication/QA/RBAC
surfaces verified read-only. **No medicine was published.** Production
published count remains **0**. The production publication endpoint was
**never called** in this phase; no synthetic production records were created.

Real-medicine publication remains **NOT READY by design** (see Deferred).

## Pre-migration backup and restore rehearsal

Before applying migration 23, logical backups were taken with the Supabase
CLI (session pooler) into a temp directory outside the repository:

- Schema dump: 99,541 bytes, 32 `CREATE TABLE` statements.
- Data dump: 5,236,152 bytes.

A restore rehearsal into a disposable PostgreSQL 17 container (with platform
shims for Supabase-only schemas/roles/functions, none of which touch
application tables) completed with exit 0, 3 non-application error lines and
0 public-application errors. Restored counts matched production exactly
(`medicines=2032`, `published=0`, DailyMed licence rows 13, admin users 3,
`IN=2030, US=2`, pre-migration `character(2)` column types). The rehearsal
container was removed afterwards.

Limitation recorded honestly: the `supabase_migrations` history table is not
part of the CLI dump, so applied-migration history could not be checked
inside the rehearsal database. Production history was verified separately
(CLI `migration list --remote` and direct SQL read-back, below). This did not
block the rollout.

After hosted verification passed, the backup dumps were **deleted** (they
contained production data including credential hashes) and deletion was
confirmed. They were never committed to the repository.

### PITR / native backup status: BLOCKED (compensated)

Native Supabase PITR/backups status could **not** be verified in-process:
no `SUPABASE_ACCESS_TOKEN` is available in the environment (Management API
keyring unavailable) and the dashboard is not accessible from this session.
Compensating control: the verified logical backup + successful restore
rehearsal above. Residual risk: point-in-time recovery capability and backup
retention on the hosted project remain unverified and depend on the project
plan/dashboard — recorded here rather than assumed.

## Migration 23 application and read-back

- Dry run (`supabase db push --remote --dry-run`) confirmed exactly one
  pending migration: `20261212320000_phase428_global_jurisdiction.sql`.
- Applied with `supabase db push --remote` (exit 0, "Finished supabase db
  push."), password supplied in-process only, output sanitized.
- Read-back verification (production SQL, read-only):
  - All four widened columns are `text`: `medicines.country_code`,
    `medicine_brands.country_code`, `medicine_sources.jurisdiction`,
    `medicine_claims.jurisdiction`.
  - Constraints present: `medicines_country_code_known`,
    `medicine_brands_country_code_known`,
    `medicine_sources_jurisdiction_known`,
    `medicine_claims_jurisdiction_known` (each allowing
    `IN/US/GB/EU/GLOBAL`).
  - Data unchanged: medicines 2032, published 0, `IN=2030, US=2`.
  - Applied migrations 23; latest version `20261212320000`;
    `supabase migration list --remote` local/remote aligned.

## Deployment evidence

- `git push origin main`: "Everything up-to-date" (commits already on
  remote). `git ls-remote origin main` =
  `1882f033ebd4d95d43a77174079268961deb3148`; commits ahead of origin: 0.
- Backend `GET /ready`: HTTP 200, `{"status":"ready","database":{"configured":true,"status":"ok"}}`
  (proves database connectivity only, not schema).
- Backend `GET /openapi.json`: HTTP 200, 54 admin paths including all three
  publication routes (`GET /api/admin/publication/medicines`,
  `GET /api/admin/publication/medicines/{medicine_id}/eligibility`,
  `POST /api/admin/publication/medicines/{medicine_id}/publish`).
- Frontend `https://medimind-ai.pages.dev/`: bundle
  `assets/index-C-cV2C9j.js` contains the Publication view
  ("Publication management", "Eligibility gates", `review.publish`).

## Hosted verification (read-only)

Performed with a Super Admin session (password read in-process from the
local credential file; never printed or stored). No mutating calls except
login.

| Check | Result |
|---|---|
| Anonymous `GET /api/admin/publication/medicines` | 401 (fail-closed) |
| `POST /api/admin/auth/login` | 200 |
| `GET /api/admin/auth/me` includes `review.publish` | true |
| Publication list `jurisdiction=IN` | 200, total 2030 |
| Publication list `jurisdiction=US` | 200, total 2 |
| Publication list `jurisdiction=GLOBAL` | 200, total 0 |
| Eligibility ASPIRIN (`61a30879-…`) | 200, `eligible=false` |
| Eligibility IBUPROFEN (`394fbd97-…`) | 200, `eligible=false` |
| Eligibility unknown medicine | 404 |
| Clinical claims `status=pending_review` | 200, total 4 |
| Review QA `GET /api/admin/review/qa` | 200, `available=true`, `records_source=database`, `queue_source=database_proposals`, 224 checks / 213 passed / 11 failed |

ASPIRIN gate detail (honest blocked state): blocked —
`medicine_identity`, `source_verification`, `conflict_resolution`,
`regulatory_status`, `repository_gates`; passed —
`clinical_verification`, `provenance_metadata`,
`jurisdiction_consistency`, `licence_scopes`, `publisher_authorization`.

Operator UI corroboration: the hosted Evidence QA screen shows the same
224/213/11 result and apply-preview `applied` over 2,030 records loaded
from the database fallback.

RBAC (production SQL, read-only): the only active user holding
`review.publish` is the Super Admin (`omeepd009@gmail.com`). The Publisher
role carries the seeded permission but has no active assigned user; this is
recorded, not changed, in this phase.

## Final production safety probe

- `published_count = 0`; pilot published count (ASPIRIN/IBUPROFEN) = 0.
- Medicines total 2032 (`IN=2030, US=2`); GLOBAL rows: 0 in medicines,
  medicine_sources, medicine_claims and medicine_brands.
- DailyMed licence rows 13; latest decision per scope all `permitted`
  (identity_only, store, extract, display, reproduce, publish,
  clinical_claims) — unchanged Phase 4.25 owner-attested history.

## Rollback posture

- Code: revert/redeploy the previous commit on the externally
  git-connected Render/Cloudflare Pages deployments.
- Database: migration 23 is an additive widening (`char(2)` → `text`) plus
  constraint replacement. A destructive `text` → `char(2)` rollback is
  **not** recommended: it risks truncation/failure if GLOBAL values ever
  exist (currently 0 rows) and gains nothing — the previous code remains
  compatible with the wider `text` columns. Forward-fix is the preferred
  path. Note the pre-migration logical dumps were deleted after verified
  rollout (sensitive-data handling), so schema rollback would rely on
  forward-fix or hosted restore options, whose PITR status is the blocked
  item recorded above.

## Deferred / residual items (unchanged by this phase)

- Identity-quality queue (1,021 items) and duplicate merging not addressed.
- No IN claim-bearing corpus; EMA SmPC corpus/adapter not built.
- 11 automated QA checks still fail (pre-existing; automated QA is not
  human approval).
- Super Admin password file rotation/copy to password manager/delete still
  pending operator action.
- Clinical Reviewer qualification/display-name provenance gap from Phase
  4.27 remains open; claim verification still does not require a verified
  source (verified source remains a publication gate).
- Hosted PITR/backup verification blocked (no access token); see above.

## Verdict

- Engineering rollout: PASS — migration 23 applied and read back, backend
  and frontend serving commit `1882f03`, hosted read-only verification
  green.
- Security posture: PASS — anonymous access blocked (401), session-derived
  RBAC confirmed, production publish endpoint never called, published
  count unchanged at 0, sensitive backups deleted.
- Real-medicine publication: NOT READY by design — no real medicine is
  eligible, and none was published.
