# Phase 4.10 Stage D — Production Deployment Verification Report

Verdict: **PASS WITH LIMITATIONS** (deployed backend verifiably contains
the upload-limit remediation and production integrity is intact; Render
deployment metadata is not directly observable without API access — see
Limitations). No upload, artifact creation, migration, write (other
than this gate's own login/logout audit + session rows), or deployment
was performed.

Gate window (UTC): 2026-12-13T01:38:52Z–01:39:27Z, single Super Admin
login. Probe script and sanitized results retained locally outside the
repository; no credential, cookie, CSRF token, or DSN value was printed
or stored in the result file.

## 1. Local remediation commit

- Branch: `main`; HEAD `170724ee9fbe45f1126568038f25cab63a77de8e`
  ("Add Phase 4.10 Stage C and D reports; implement upload limit
  remediation"), committed 2026-12-13T01:30:40Z.
- Working tree: **clean** (`git status --porcelain` empty).
- `git ls-remote origin main` = same SHA: the remediation commit is the
  pushed `origin/main` tip and the only candidate commit since `14bab7b`.
- Commit contents verified via `git show HEAD:…`: path-aware
  `MaxRequestBodyMiddleware` (`ARTIFACT_UPLOAD_PATH`,
  `ARTIFACT_UPLOAD_OVERHEAD_BYTES = 65_536`, `_limit_for` exact
  method+path match, actual-byte counting with `more_body` streaming and
  single-message replay) in `backend/app/main.py`, and the upload
  `Form(max_length=…)` bounds + filename bound in
  `backend/app/admin/artifact_router.py`. Tests and the remediation
  report are in the same commit.

Local end-to-end evidence (supporting only, from the remediation gate):
42 new body-limit tests, 60 env-gated integration tests, full suite
344 passed/75 skipped, rehearsal 82/82, Playwright 11/11. Probe shapes
used below were rehearsed locally first and produce the same
413-vs-pass-through differential under the reviewed code.

## 2. Actual Render deployed commit

**Not directly observable**: no `RENDER_API_KEY` in the environment and
no Render CLI installed (`render` = NONE), so deployment ID/status/
completion timestamp cannot be read from Render. Established by
triangulation:

1. `origin/main` == local HEAD == remediation commit `170724e…` — it is
   the only pushed candidate; Render auto-deploys `main` on push per the
   deployment documentation and prior gates' observed behavior.
2. **Decisive behavioral evidence**: under the previous commit
   (`14bab7b`) the middleware rejected *every* route with an explicit
   `Content-Length` > 65,536 B, so a 70,000-byte request to the upload
   path would return 413. In production at 01:39Z the same 70,000-byte
   request to the exact upload path returned **401** (middleware passed
   it to the auth gate), while identical bodies to a trailing-slash
   variant, another admin route, and the chat path all returned **413**.
   That exact-path-only behavior exists only in the remediation commit.
3. `/health` succeeded on the first attempt (no cold-start delay) and
   already served the new behavior; the commit was authored 01:30:40Z
   and present on `origin/main` before the gate began (01:38:52Z), so
   deployment completed no later than the probe window. Exact Render
   deploy timestamp remains unobservable (Limitation L1).

## 3. Deployment timestamp/status

Status: live and serving the remediation (behavioral proof §2).
Render-reported status/timestamp: unavailable (L1). First successful
health response 2026-12-13T01:38:52Z gate start; new-code behavior
observed 01:39:12Z–01:39:27Z.

## 4. Health and readiness

| Check | Result |
|---|---|
| `GET /health` | 200 (attempt 1) `status=ok`, `version=0.1.0`, DB configured + `status=ok`, `auth_configured=true` |
| `GET /ready` | 200 `status=ready` |
| `GET /api/info` | 200 `MediMind AI`, `0.1.0` |

## 5. Authentication

Single login attempt with the existing Super Admin (password read
in-process from the operator's local file; never printed):

- Login 200 at 01:39:12Z; session cookie present with `HttpOnly`,
  `Secure`, `SameSite=None`, `Path=/api/admin`.
- `GET /api/admin/auth/me` 200: roles `[Super Admin]`, 11 permissions
  including `sources.manage`, `evidence.view`, `records.view`,
  `artifacts.lifecycle.remove`; CSRF token issued.
  (The probe script initially read a top-level `email` field that the
  `/me` payload nests under `user`, logging a false mismatch; an
  independent read-only DB check confirms the sole admin user is the
  authorized `omeepd009@gmail.com`, active, and is the B7 removal
  requester. No second login was needed or made.)
- Logout 200; replaying the captured pre-logout cookie against `/me`
  returned **401** (session revoked).

## 6. Request-body implementation verification (static, deployed commit)

Confirmed in the deployed-commit source (§1) and behaviorally in §7:

- Exact matching: `scope["method"] == "POST"` and
  `scope["path"] == "/api/admin/artifacts/upload"` equality only.
- Only that route gets the larger ceiling
  (`artifact_max_bytes + 65,536` overhead); all other routes retain
  64 KiB.
- Missing/invalid/negative/lying `Content-Length` cannot bypass: valid
  over-ceiling CL fails fast; everything else is decided by counting
  actual streamed bytes (chunked included).
- Buffering bounded by the applicable ceiling; exceed-while-consumed
  aborts 413 before downstream; accepted bodies replayed byte-identical;
  no silent truncation.

## 7. Production HTTP probe results (non-mutating)

| Probe | Result | Meaning |
|---|---|---|
| Anonymous `POST /api/admin/artifacts/{uuid}/verify`, 70,000 B JSON | **413** | Other admin routes retain 64 KiB; middleware precedes auth |
| `GET /api/chat` with 70,000 B body (no chat POST sent) | **413** | Chat path keeps 64 KiB (middleware is method-agnostic; local POST tests cover the POST form) |
| Anonymous `POST /api/admin/artifacts/upload`, 70,000 B JSON (no multipart/file) | **401, not 413** | Exact upload route recognized: >64 KiB passes middleware to the auth gate; anonymous stays denied; no artifact created (events unchanged, §8) |
| Anonymous `POST /api/admin/artifacts/upload/`, 70,000 B JSON | **413** | Trailing-slash variant gets no exemption |
| `GET /api/admin/artifacts` anonymous | 401 | Anonymous listing denied |
| `GET /api/admin/artifacts/{B7}/content` anonymous | 401 | Anonymous content denied |

No actual upload or malformed multipart was sent, per gate rules.
Production therefore directly proves middleware recognition of the
exact route; full multipart acceptance is proven locally (§1).

## 8. Bucket and artifact inventory (before == after)

- Artifact table: **exactly 1 row** — B7 tombstone: lifecycle `removed`,
  purpose `evidence`, status `verified`, provider `supabase_storage`,
  965 B, SHA-256 and filename match the Gate 3 record, removal
  operation ID matches Gate 3, requester/at/removed-at/reason present.
- Links: 0. Artifact events: **9, unchanged** by every probe
  (`uploaded 1, duplicate_upload 1, verified 2, retrieved 2,
  removal_requested/executed/verified 1 each`).
- Authenticated list/detail/report: total 1, `by_status {verified: 1}`,
  `by_lifecycle {removed: 1}`; content GET on the tombstone → 404;
  `object_key` absent from all responses (no storage keys/URLs exposed).
- Storage: **0 SHA folders/objects** before and after; bucket
  `medimind-evidence` private (`public=false`), `file_size_limit`
  26,214,400 (25 MiB), the same 5 allowed MIME types
  (pdf/plain/csv/xlsx/json).

## 9. Database counts (before → after gate)

| Resource | Before | After | Expected |
|---|---:|---:|---:|
| Migrations | 17 (latest `20261212260000`) | 17 | 17/17 ✓ |
| Admin users / active Super Admins | 1 / 1 | 1 / 1 | 1 / 1 ✓ |
| Artifacts / links / events | 1 / 0 / 9 | 1 / 0 / 9 | 1 tombstone ✓ |
| Storage objects | 0 | 0 | 0 ✓ |
| Medicines / claims | 0 / 0 | 0 / 0 | 0 ✓ |
| Review items / decisions | 0 / 0 | 0 / 0 | 0 ✓ |
| Permissions (lifecycle-remove holders) | 11 (1) | 11 (1) | 11 (Super Admin only) ✓ |
| RLS enabled on 5 key admin/artifact tables | 5/5 | 5/5 | ✓ |

Only expected deltas: sessions 9 → 10 and audit rows 20 → 23 from this
gate's own login, CSRF-deny audit, and logout (session revoked;
§5). The 9th pre-existing session is the lingering Stage D aborted
attempt noted in prior reports, left to expire untouched.

## 10. Security and regression checks

- CORS: preflight from `https://medimind-ai.pages.dev` → 200 with exact
  `Access-Control-Allow-Origin` + credentials `true`; `https://evil.example`
  preflight → 400 with no ACAO; `/health` ACAO exact for the frontend
  origin, absent for evil.
- CSRF: authenticated tombstone-verify POST without `X-CSRF-Token` → 403.
- Origin: same POST with evil Origin + valid token → 403.
- RBAC surface: `/me` shows the Super Admin 11-permission superset;
  anonymous artifact access denied (401). Negative role denial was not
  re-probed live (only one authorized account exists; L3) — covered by
  the local integration suite.
- No `object_key`, signed/public URLs, secrets, tokens, or DSN values
  appeared in any probed response or in the sanitized result file.

## 11. Limitations and skipped checks

- **L1 (deployed SHA/timestamp):** no Render API key/CLI, so deployment
  ID, status, and completion time are not directly readable. Deployed
  commit established by triangulation (§2): pushed-tip identity +
  behavior that exists only in the remediation commit. Visual Render
  dashboard confirmation would close this fully.
- **L2 (full upload):** no multipart upload was sent (prohibited). The
  401-vs-413 differential proves the deployed middleware recognizes the
  exact route at >64 KiB; end-to-end multipart acceptance (near-max,
  hashing, idempotency) is proven by the local suites in §1.
- **L3 (RBAC negative):** no second account may be created/used in this
  gate, so non-privileged denial (e.g. Data Reviewer upload 403) was
  not re-probed in production; verified locally in integration tests.
- **L4 (chat POST):** no chat POST was sent per instructions; the
  64 KiB chat-path limit was proven with a GET carrying a 70,000-byte
  body (same middleware path) and locally via POST tests.
- **L5 (frontend):** no browser UI drive and no frontend deployment in
  this gate (frontend unchanged by the remediation; origin acceptance
  verified at HTTP level). Local Playwright 11/11 covers the UI flows.
- Expected own-gate writes (login/logout audit + session rows, §9) are
  the only production changes; all §8/§9 integrity values are otherwise
  byte-identical before/after.

## Stop point

Per gate instructions, execution stops here. The deployed backend
contains the reviewed remediation (triangulated §2, behaviorally proven
§7), all integrity counts match expectations, and production is
otherwise unchanged: bucket empty, B7 tombstone intact, zero
medicines/claims/review data. The nine-document corpus was **not**
uploaded. Awaiting separate approval to rerun Stage D.
