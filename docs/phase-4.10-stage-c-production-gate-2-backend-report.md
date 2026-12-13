# Phase 4.10 Stage C — Production Gate 2: Backend Deployment Report

Verdict: **PASS WITH LIMITATIONS**

The Stage C backend (commit `14bab7b`) is live on the existing Render
service and fully compatible with the production schema at migration 17.
Super Admin authentication, the new lifecycle permission, artifact
listing/retrieval, CSRF/Origin enforcement, logout revocation, CORS, and
the public frontend were all verified. No artifact removal or upload
occurred; the B7 artifact ends Gate 2 exactly as required
(`evidence` / `active` / removal bookkeeping NULL / object present).

Limitations (each explained in §8): Render deployment ID/timestamps are
not observable from this environment (no Render API token/CLI — the
deployment auto-completed on the operator's earlier push, before this
session); the positive B7 removal-inspect was deliberately **not**
executed because a successful inspect opens the removal operation
(`pending_removal` + operation id), which would violate Gate 2 §14's
mandated end-state — substituted with equally strong non-mutating proofs;
the confirm endpoint was not called at all per instructions; frontend
JavaScript runtime behavior was not browser-verified; no chat POST was
made; non-Super-Admin denial rests on the local integration suite run
against the identical commit.

## 1. Source verification

- Branch `main`; HEAD `14bab7be74801ff863648841138c87ecc724216b`;
  `origin/main` (`git ls-remote`) is the same SHA (0 ahead / 0 behind) —
  the intended commit was already pushed by the operator, so Gate 2
  required no commit/push (none was made).
- Working tree: clean except the uncommitted Gate 1 report
  (`docs/phase-4.10-stage-c-production-gate-1-migration-report.md`,
  untracked, outside the deployed source tree). Nothing uncommitted was
  included in the deployment.
- Intended commit `14bab7b` contains the reviewed Stage C implementation:
  migration 17, `backend/app/ingestion/artifacts.py` lifecycle service,
  `backend/app/admin/artifact_router.py` endpoints, and the lifecycle
  test suite, plus the Stage C / Gate 1 / runbook docs.
- Migration 17 SHA-256
  `1be8166ff8962d35182a602b83a8c2b7fc1afc321141e2cc185185bd57fd6f93`
  matches the migration applied in Gate 1; manifest PASS (17); no
  migration 18 exists locally.
- Tests against this exact tree (Stage C session): full backend suite
  302 passed / 73 skipped; lifecycle integration 8 passed; all env-gated
  admin suites 58 passed; disposable-PostgreSQL rehearsal 82/82;
  frontend build PASS. No code was modified to make deployment pass.

## 2. Deployment

- Mechanism: the service's existing path — Render auto-deploy on push to
  `main`. The operator's push of `14bab7b` (before Gate 1) had already
  triggered it; at Gate 2 start the Stage C-only route was already live
  (anonymous `POST …/removal/inspect` → 401, which the pre-Stage-C
  backend would answer 404). No manual trigger was available or needed,
  and no environment variables, CORS, credentials, bucket, or frontend
  settings were changed. No second service was created.
- Deployment ID / start / completion timestamps: **not recorded** — no
  Render API token or CLI exists in this environment (`RENDER_API_KEY`
  absent), and inventing dashboard values would be fabrication. Build
  and runtime success are instead proven behaviorally (§3–§5) at checks
  performed 2026-12-12T23:08Z–23:17Z, with the new routes, new DB
  columns, and new permission all functioning in production.
- Deployed commit identity: established by triangulation —
  `origin/main` == intended `14bab7b`; Stage C-only inspect route live;
  authenticated `/me` resolves the migration-17 permission; artifact
  listing returns the new `artifact_purpose`/`lifecycle_status` fields.
  No other commit could produce that behavior.

## 3. Health

- `GET /health` 200 (`status ok`, database ok, auth configured) —
  before and after authenticated checks (final recheck 23:17:26Z).
- `GET /ready` 200 (`status ready`, database ok).
- `GET /api/info` 200 (name/version/description; version string remains
  `0.1.0` — it does not carry a commit SHA, hence §2 triangulation).
- No startup errors observed behaviorally (all routes below respond
  correctly; no 5xx). No repeated-restart evidence available without
  Render logs access (limitation).
- CORS: preflight `OPTIONS /api/admin/artifacts` from
  `https://medimind-ai.pages.dev` → 200, `Access-Control-Allow-Origin`
  exactly that origin, `Access-Control-Allow-Credentials: true`.
  No CORS regression.

## 4. Authentication and RBAC (Super Admin `omeepd009@gmail.com`)

Performed via the production API with the credential read in-process
from the operator's existing local password file (labeled token;
value never printed/logged; exactly one successful login attempt after
one pre-handler 422 caused by submitting the whole labeled notes file —
that attempt never reached credential checking and incremented no
failure counter).

- Login: 200. `Set-Cookie` flags verified from attributes only:
  HttpOnly ✓, Secure ✓, SameSite=None ✓ (required for cross-site
  Cloudflare→Render), Path=/api/admin ✓. Cookie value never printed.
- Session restoration: `GET /api/admin/auth/me` 200; email matches;
  roles `["Super Admin"]`; **11 permissions including
  `artifacts.lifecycle.remove`** ✓ (deployed backend + migrated DB agree).
- CSRF: token issued on login/`/me` (presence verified, value never
  printed); enforcement proven in §5 (403 without token).
- Logout: 200 (`logged_out`); the pre-logout cookie value was then
  replayed manually and rejected with 401 — revocation proven.

## 5. Artifact API compatibility

- Listing (authenticated): 200, exactly 1 artifact (B7), no
  `object_key` anywhere in the payload, no credentials/URLs leaked;
  B7 entry shows `artifact_purpose: evidence`,
  `lifecycle_status: active`, full SHA-256 match.
- Retrieval (authenticated content GET): 200, 965 bytes, SHA-256
  re-verified in memory against the recorded hash. (Appended one
  legitimate `retrieved` inspection event — §7.)
- Removal inspection — negative/proof checks against the exact B7 id:
  anonymous → 401; authenticated without CSRF → 403; authenticated
  with CSRF but foreign Origin → 403 (all dependency-layer, zero
  mutation). Authenticated inspect of a random UUID with valid
  session+CSRF+Origin → 404, proving the authenticated handler/service
  path executes (permission recognized, eligibility lookup runs,
  fail-closed not-found) without touching B7.
- Positive B7 inspect: **not executed** (see Limitations). The
  confirm endpoint was **not called at all**, and the
  `REMOVE {id}` phrase was never submitted.
- Eligibility logic itself (legacy exact-match incl. bucket/provider/
  size/link checks, fail-closed blockers) is proven by the local
  integration suite on this commit, including a real-fixture legacy-B7
  end-to-end inspect+confirm against disposable PostgreSQL.

## 6. Public application

- Frontend `GET https://medimind-ai.pages.dev/` with a browser
  user-agent: 200, SPA shell served (`id="root"` present). The same URL
  with a bare Python user-agent returns Cloudflare 403 — a bot heuristic
  affecting non-browser clients only, not application behavior.
- Backend reachability from the frontend origin: CORS preflight (§3)
  confirms the deployed frontendorigin is still the allowlisted,
  credentialed origin.
- No production chat POST was performed (would create chat records;
  not authorized in Gate 2), so the emergency-response path was not
  re-exercised against production in this gate; it remains covered by
  the hermetic test suites. No admin data is exposed by public routes
  (`/health`, `/ready`, `/api/info` contain no admin data).

## 7. Integrity (before → after Gate 2 checks)

| Record | Before | After |
|---|---|---|
| medicines | 0 | 0 |
| medicine_claims | 0 | 0 |
| admin_review_items | 0 | 0 |
| admin_review_decisions | 0 | 0 |
| evidence_artifacts | 1 | 1 |
| evidence_artifact_links | 0 | 0 |
| evidence_artifact_events | 5 | 6 |
| admin_users | 1 | 1 |
| admin_sessions | 6 | 7 |
| admin_audit_logs | 14 | 17 |
| Storage objects | 1 | 1 |

Deltas are exactly the legitimate verification activity: one
`retrieved` artifact event (content GET), one login session row
(retained revoked after logout), and three audit rows
(`login_success`, `logout`, `csrf_failed` from the deliberate
no-CSRF negative check). No other audit events appeared.

B7 end-state (read-only DB + storage re-verification): purpose
`evidence`, lifecycle `active`, `removal_operation_id` /
`removal_requested_by` / `removal_requested_at` / `removed_at` /
`removal_reason` all NULL, 0 links, no removal events, full SHA-256
unchanged, 965 bytes, provider `supabase_storage`, storage object
present with matching hash. Migration history still 17/17;
`artifacts.lifecycle.remove` still granted only to Super Admin;
exactly 1 active Super Admin.

## 8. Limitations / skipped checks

1. **Render metadata unavailable**: no API token/CLI/dashboard access
   in this environment, so deployment ID, build logs, exact
   start/completion timestamps, and restart history could not be read.
   Deployment success is proven behaviorally (§2–§5) on the
   already-pushed intended commit. Rollback was not needed and not
   attempted; migration 17 remains in place regardless.
2. **Positive B7 inspect not executed**: Stage C inspect is
   state-opening by design (sets `pending_removal` + operation id +
   `removal_requested` event). Gate 2 §F.B/§14 require both an
   inspection result and an untouched `active`/NULL end-state, which
   cannot both hold against production B7. The conflict was resolved
   in favor of §14/zero-mutation: endpoint reachability, permission
   recognition, CSRF/Origin/anonymous enforcement, and the
   authenticated service path (random-UUID 404) were proven in
   production; full inspect semantics were proven locally on the
   identical commit (including the real legacy fixture). Gate 3's
   first inspect will therefore be a genuine first opening.
3. **Confirm endpoint never called** (per instructions): its route
   existence is inferred from the same deployed router module as the
   proven inspect route; its behavior is covered by local integration
   tests.
4. **Non-Super-Admin production denial not re-probed**: creating
   production users for role tests was not authorized. Data
   Reviewer/Auditor 403s (including for the lifecycle permission) are
   covered by the local integration suite on this commit.
5. **Browser-level frontend verification not performed**: no browser
   session/tooling was available to the agent; homepage load was
   verified by HTTP fetch with a browser UA. JavaScript console errors
   were therefore not observed (only the shell HTML could be checked).
6. **Chat/emergency path not re-exercised in production** (POST would
   create records; unauthorized). Covered hermetically in CI/local
   suites.
7. **Login verified via API**, using the operator's existing local
   credential file read in-process — not via an interactive browser
   session (none available to the agent). Cookie attributes were
   verified from the `Set-Cookie` header without exposing the value.
8. One pre-handler 422 during verification (whole notes-file submitted
   as the password; schema length rejection before credential checking,
   no audit/counter effect), corrected by parsing the labeled
   `Password:` line in-process. No password material was printed.

## Stop point

Per Gate 2 instructions, execution stops here. The B7 artifact remains
in production (`evidence` / `active` / bookkeeping NULL / object
present), no removal was performed, and nothing was uploaded, migrated,
published, committed, or pushed. Gate 3 (B7 removal) requires separate
explicit approval and then follows
`docs/phase-4.10-stage-c-b7-removal-runbook.md` (whose step order —
migrate, deploy, inspect, confirm — is now satisfied through deploy,
with inspect/confirm still to come).
