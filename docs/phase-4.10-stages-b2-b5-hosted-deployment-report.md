# Phase 4.10 Stages B2–B5 — Hosted deployment report

Verdict: **PASS WITH LIMITATIONS** (see Limitations). Backup was skipped
by explicit operator decision. No Super Admin bootstrap, no evidence
uploads, no medicine/claim writes, no commits/pushes were performed.
Stopping after B5 as instructed; B6 (bootstrap) requires separate approval.

## Stage B2 — Storage bucket hardening: PASS

- Bucket `medimind-evidence` (existing, reused; no second bucket):
  `public=false` before and after; `versioning_status=DISABLED` (already);
  0 objects before and after.
- Applied via SQL on `storage.buckets`: `file_size_limit=26214400`
  (25 MiB) and `allowed_mime_types=[application/pdf, text/plain, text/csv,
  application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,
  application/json]`. Verified by re-reading the row.
- Public-access verification: bucket private; 0 storage policies
  (service-role-only access path); no public URLs introduced. Backend
  independently enforces size/sniffing/SHA-256 regardless (Phase 4.9).

## Stage B3 — Production migrations 13–16: PASS

- Pre-checks: HEAD `c4c5a6e` on `main` (== origin/main); manifest PASS
  (16); production history re-read via CLI and SQL: exactly 12 applied,
  13–16 pending, project `ycugnrkttvrhztidjtwv` (MediMind-AI), session
  pooler target.
- Applied with the established CLI workflow, one invocation, in order:
  `supabase db push --remote=ycugnrkttvrhztidjtwv --yes` → RC 0,
  `dryRun=false`, applied `20261212220000_phase47_admin_auth`,
  `20261212230000_phase48_review_workflow`,
  `20261212240000_phase49_evidence_artifacts`,
  `20261212250000_phase491_supabase_storage_provider`.
- Verification after: history = 16/16 (last four as above, no gaps/
  dupes); 14 new tables (9 admin + 2 review + 3 evidence) all with RLS
  enabled; 0 policies on admin/evidence tables; seeds intact (5 roles,
  Super Admin = 10 permissions); provider constraint =
  `CHECK (storage_provider IN ('local','supabase_storage'))` (R2 values
  rejected); **0 admin users** (no bootstrap); data preservation:
  medicines 0, claims 0, review items 0, artifacts 0 — unchanged.
- Production preflight (`scripts/production_preflight.sql`, run
  read-only): 15 PASS, 1 FAIL (`triggers_present`). Root-caused as a
  connection-role artifact: the CLI read-only role's
  `information_schema.triggers` view omits the eight legacy triggers,
  while direct `pg_trigger` inspection (pooler `postgres` role) confirms
  all eight present plus the new Phase 4.7/4.8/4.9 triggers (25 total).
  Not a schema defect; recorded here rather than hidden.

## Stage B4 — Render backend: PASS WITH LIMITATIONS

- Deployed surface changed during this stage window: at Stage A probes
  the admin endpoints returned **404**; at B4 probes they return **401**
  (`/api/admin/auth/me`, `/api/admin/review/summary`, `/api/admin/
  artifacts`, `/api/admin/sources`). `/health` 200 (db ok), `/ready` 200.
- Interpretation: the current (Phase 4.7–4.9.1) backend is now live on
  the existing Render service. Because `main.py` calls
  `require_production_config()` at import, a live process implies the
  production validation passed — i.e. Render env satisfies APP_ENV,
  Supabase pair, DATABASE_URL, secure-cookie, exact CORS, and (since
  Phase 4.9.1) `ARTIFACT_STORE=supabase` + bucket.
- Limitations (honest): no Render API token/CLI exists in this
  environment, so exact env values, deploy timestamp, and deployed
  commit hash could not be read directly, and no deploy was triggered
  from here. The operator should visually confirm the B4 env table in
  the Render dashboard (notably `ARTIFACT_STORE`, `ADMIN_COOKIE_*`)
  during B6 preparation. No production login was attempted (bogus
  logins would write audit rows; bootstrap is B6).
- CORS verified live: preflight from `https://medimind-ai.pages.dev` →
  200 with exact `Access-Control-Allow-Origin` + credentials allowed;
  from `https://evil.example` → 400, no allow-origin header.

## Stage B5 — Cloudflare Pages / browser verification: PASS

- Frontend already deployed current (`index-Dr3GrmnT.js`); no redeploy
  needed or performed. Bundle scan: no `service_role`/`sb_secret_`/
  `postgresql://`/`DATABASE_URL`, no localhost API fallback, no Supabase
  client/JWT strings.
- Live browser (`https://medimind-ai.pages.dev/admin`): login screen
  renders correctly; session check reaches the Render backend
  (`/api/admin/auth/me` 401 expected — the sole console entry is that
  expected 401 resource log, not a JS error); no protected data shown
  unauthenticated; emergency 112 guidance present.
- Public chat (`/`): renders normally; `/health` call to Render 200.
  Dashboard data views and permission-aware navigation could not be
  exercised without an authenticated session (B6) — by design.

## Testing (this stage)

- Backend full suite: `299 passed, 65 skipped` (baseline unchanged).
- Admin integration (auth+review+artifacts, disposable PG): `50 passed`.
- Migration rehearsal (all 16, disposable PG16): `74/74`.
- Manifest: PASS (16). Frontend: no code changes this stage; production
  bundle verified live (above) instead of a local rebuild. Skips/warning
  are the known env-gated disposable-DB suites + 1 starlette warning.

## Security confirmations

No JWT; no Supabase Auth; evidence bucket private with size+MIME limits
and zero policies; no secrets exposed (bundle + responses scanned);
**no admin bootstrap** (0 admin users); no medicine publishing; **no
evidence uploads** (bucket still 0 objects); no signed/public URLs; no
D1 integration; migrations outside 13–16: none applied.

## Remaining blockers / next approved stage

1. Operator visual confirmation of Render env values (B4 table) — minutes
   in the dashboard; exact deployed commit/timestamp likewise.
2. **B6 Super Admin bootstrap** (separate approval): one-time bootstrap
   with strong password, then invitation-only admin provisioning.
3. **B7 / Stage C**: live storage smoke with a synthetic test artifact
   (upload → verify → retrieve → public-access denial → cleanup).
4. Stage D: nine-document corpus migration + links; reviewer acceptance
   with real humans. Licence decisions remain pending and are not
   altered by storage.
