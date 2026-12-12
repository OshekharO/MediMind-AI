# Phase 4.9 — Test report

All testing local/disposable. No production database, bucket, deploy,
commit, or push. Disposable containers `medimind-rehearsal` (55432) and
`medimind-admin-test` (55433) were removed after the runs.

## Results

| Suite | Command | Result |
|---|---|---|
| Migration manifest | `python scripts/check_migration_manifest.py` | PASS (15 migrations) |
| PostgreSQL rehearsal (all 15 migrations, disposable PG16) | `python scripts/rehearse_postgres.py` | **71/71 checks passed**, exit 0 — new probes: `apply-20261212240000…`, RLS enabled on all 3 evidence tables, anon-denial ×3, `evidence-artifacts-sha-unique`, `evidence-artifact-events-append-only` |
| Artifact unit tests | `pytest backend/tests/test_artifacts.py` | PASS within full run (sniffing accept/reject matrix incl. masquerade/HTML/exe, filename sanitization, local-store roundtrip + no-overwrite-different-bytes, traversal key rejection, CLI no-env refusal exit 2, hosted-target detection) |
| Backend full (no DSN) | `pytest backend/tests -q` | `295 passed, 65 skipped, 1 warning` — includes emergency/overdose/dosage/diagnosis safety suites, identity benchmark, Phase 4.7 unit security |
| Admin integration (disposable PG): review + auth + artifacts | `MEDIMIND_ADMIN_TEST_DATABASE_URL=… pytest test_admin_review_api.py test_admin_auth_api.py test_admin_artifacts_api.py` | `50 passed, 1 warning` (41 prior + 9 new artifact API tests) in ~122s |
| Frontend lint/build | `npm run lint`, `npm run build` | exit 0 (3 pre-existing set-state advisories); build PASS (`index--OlgPnzp.js` 276.41 kB / gzip 81.71 kB) |
| Playwright | `npx playwright test` | `11 passed` (9 chat incl. empty-DB fallback + 2 admin) |
| CLI refusal smoke | `python -m app.ingestion.artifacts inventory` (no explicit env DSN) | exit 2, sanitized error, no connection attempted |

## Phase 4.9 artifact integration coverage (9 tests)

- Upload success → `verified` (read-back re-hash), SHA matches content,
  no `object_key` in response; identical re-upload → `created: false`,
  same id (idempotent).
- Expected-hash mismatch → stored with `hash_mismatch`, never verified.
- Unsupported content (exe bytes as `.pdf`) and HTML → 422.
- Authorization: Data Reviewer upload → 403 (needs `sources.manage`);
  missing CSRF → 403; foreign Origin → 403; anonymous content → 401;
  Auditor content → 403 (no `evidence.view`); Data Reviewer content → 200.
- Content delivery: exact bytes, `Content-Disposition` inline with
  sanitized filename (`../../etc/passwd.pdf` → `passwd.pdf`), `nosniff`,
  `Cache-Control: private, no-store`, ETag = SHA-256.
- Corruption: tampered object → content 409, verify → `hash_mismatch`.
- Missing: deleted object → content 404, verify → `missing`, report
  lists it.
- Linking: success + locator round-trip via item artifacts; unknown
  item → 404; no `object_key` leakage.
- Events/audit: `uploaded` + `downloaded` recorded; metadata response
  contains no password, CSRF token, or object key.
- Reconcile service: clean state → no missing/orphans; after unlink →
  reported missing.

## Iteration notes (honest)

- First integration run: 7 failed on stale CSRF after invites (known
  Phase 4.7 rotation behaviour) — fixture fixed to refresh `/me`.
- Auditor expectation corrected: the seeded Auditor role has
  `records.view`+`audit.view` only, so content denial is correct
  behaviour; test asserts 403 and uses Data Reviewer for the allowed case.
- Two production-config test files needed the new complete-config fields
  (`artifact_store="s3"`, bucket) — the Phase 4.9 config contract.
- `python-multipart` had to be added (requirements + local install) for
  FastAPI multipart uploads; two pre-existing tests errored until then.

## Not tested

Live Cloudflare R2 (no bucket/credentials exist — the `boto3` S3 path is
code-complete but unverified against a real endpoint), Supabase Storage,
signed URLs (not implemented by design), bandwidth/load, browser PDF
rendering of real corpus files through the blob flow beyond Playwright's
hermetic admin smoke, backup/restore of a real bucket.
