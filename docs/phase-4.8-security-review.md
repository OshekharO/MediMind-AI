# Phase 4.8 — Security review

Scope: the hosted `/admin` dashboard over the Phase 4.6 review workflow,
built on Phase 4.7 server-side session auth. Assessment is local-code and
disposable-PostgreSQL based; no production system was contacted.

## Controls verified

- **Authentication**: opaque server-side sessions; only SHA-256 token/CSRF
  hashes stored; raw session id only in `HttpOnly` cookie (`Secure` in
  production, configurable `SameSite`); idle (30 min) + absolute (12 h)
  expiry with revocation audit; Argon2id verify with dummy-hash timing
  equalization and DB-backed login throttling (5 failures/15 min).
  Unchanged from Phase 4.7; dashboard adds no new auth surface.
- **Authorization**: every Phase 4.8 endpoint checks a Phase 4.7 permission
  server-side (`records.view`, `evidence.view`, `review.identity.decide`,
  `audit.view`). Deny-by-default. Roles tested: Data Reviewer allowed to
  decide; Clinical Reviewer/Publisher/Auditor denied 403 on decision and
  apply-preview; Auditor allowed history via `audit.view`; anonymous 401 on
  every endpoint. Frontend permission filtering is cosmetic only.
- **CSRF/Origin**: all state-changing calls (decision, apply-preview even
  though read-only) require the session CSRF token (header) and pass the
  Phase 4.7 Origin/Referer allowlist check. Missing token → 403; foreign
  Origin → 403 (both tested). `SameSite` is not relied upon alone.
- **Actor integrity**: decision reviewer/timestamp derive from the session
  and DB `now()`. A request body containing `"reviewer": "mallory"` does not
  change the recorded actor (tested). `DecisionRequest` has no reviewer
  field.
- **Concurrency/idempotency**: per-item `version` with row lock inside one
  transaction; stale writers get 409 (tested with two interleaved
  sessions); `Idempotency-Key` replay returns the original decision,
  conflicting reuse gets 409 (tested). Append-only trigger prevents
  UPDATE/DELETE of decisions (tested against bypass attempts).
- **Audit**: every decision writes a `review_decision` event in the same
  transaction (actor id, item, decision, version, idempotency key — no
  reason text, no secrets). Audit log itself is append-only (Phase 4.7).
- **Evidence/SSRF**: no server-side fetching of user-controlled URLs; fixed
  server-side file map for hash checks; responses contain metadata only
  (tested with `file://`, `169.254.169.254`, and `localhost` strings in
  payloads — inert).
- **Secrets**: test asserts no response body contains the test password,
  Argon2 hash, raw session/CSRF tokens, DSN, or `service_role`. Service-role
  key and database URL never reach the frontend bundle (credentialed
  `fetch` to the API only; no Supabase client in admin code).
- **Data exposure**: RLS enabled with no policies on both new tables
  (anon/authenticated PostgREST access denied — rehearsal probes), direct
  `psycopg` service connection only. List/detail payloads are the Phase 4.6
  review items (no credentials, no session fields, no filesystem paths).
- **Input validation**: decision vocabulary per item type, mandatory reason
  (API + DB CHECK), version types, pagination clamping; unknown ids 404.
- **CLI safety**: `phase46_review.py sync-db` now refuses to run without an
  explicit `DATABASE_URL` in the process environment (no `.env` fallback),
  fails cleanly (exit 2, no traceback/DSN leak) — motivated by a near-miss
  during this phase where a local `.env` production URL was reachable from
  a misconfigured smoke test. The failed attempt wrote nothing (relation
  absent); the code path is now closed by construction.

## Residual risks / notes

- Session cookie `SameSite` must be set correctly per deployment topology
  (cross-site Cloudflare→Render requires `none` + `Secure`); production
  config validation already enforces Secure-when-`none`.
- `/admin` is an SPA route: the static host must serve `index.html` for
  `/admin` deep links (verify at deploy; Cloudflare Pages does this by
  default). If it 404s in production, the dashboard is unreachable but no
  security boundary is affected (API still requires session+CSRF).
- Apply-preview payload echoes in-memory corrected values; sizes are
  bounded by the stored queue. No persistence, so no injection surface.
- Lint emits 3 `set-state-in-effect` advisories in `Dashboard.tsx`
  (warnings only; build passes). Cosmetic; revisit when the UI next changes.
- No penetration test, load test, or hosted-environment verification was
  performed. Production readiness remains NO-GO (see readiness doc).
