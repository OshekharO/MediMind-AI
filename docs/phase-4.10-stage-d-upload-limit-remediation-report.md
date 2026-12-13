# Phase 4.10 Stage D — Upload-Limit Remediation Report

Verdict: **PASS (local remediation complete)** — ready for a separately
authorized backend deployment gate. No deployment, production access,
upload, or commit was performed in this work; execution stops here.

Companion: `docs/phase-4.10-stage-d-production-corpus-migration-report.md`
(Stage D verdict BLOCKED on this root cause).

## Root cause

`MaxRequestBodyMiddleware` in `backend/app/main.py` applied a single
**65,536-byte (64 KiB) ceiling to every HTTP route**, checked only via an
explicit `Content-Length` header. All nine corpus documents (0.6–4.7 MB)
exceed it, so the artifact service's 25 MiB limit and the bucket's 25 MiB
limit were unreachable through the HTTP API. The header-only check also
meant chunked/header-less bodies slipped past the middleware entirely —
two defects fixed together:

1. global ceiling blocking legitimate authenticated uploads;
2. Content-Length-only enforcement bypassable by omission/chunking.

## Fix (`backend/app/main.py`)

`MaxRequestBodyMiddleware` is now path-aware and counts actual bytes:

| Route | Ceiling |
|---|---|
| Exact `POST /api/admin/artifacts/upload` | `settings.artifact_max_bytes` + 65,536 B overhead (`ARTIFACT_UPLOAD_OVERHEAD_BYTES`) |
| Everything else (all methods, all paths) | 65,536 B (`DEFAULT_BODY_MAX_BYTES`, unchanged) |

Production defaults: upload ceiling = 26,214,400 + 65,536 = **26,279,936 B**.

### Exact route matching

Exemption requires `scope["method"] == "POST"` **and**
`scope["path"] == "/api/admin/artifacts/upload"` by exact string
equality against the same path Starlette routing matches. No prefix,
trailing-slash, extra-segment, suffixed, case-variant, dot-segment, or
other-method variant qualifies (all covered by tests). Non-HTTP scopes
pass through untouched.

### Streaming enforcement strategy

Content-Length is a fast-path hint only, never the enforcement:

- Any parseable `Content-Length` already above the applicable ceiling
  rejects immediately with 413 (fail-closed, including a lying large
  header over a small body).
- Otherwise the middleware consumes the ASGI receive stream counting
  ACTUAL bytes, buffering only up to the ceiling. The moment the running
  total exceeds it, the request is rejected with
  `413 {"detail": "Request body too large"}` **without calling
  downstream** — no partial side effects, no silent truncation, no
  unbounded buffering.
- Missing, invalid (`abc`, `1.5`, `10x`), negative, empty, or lying-small
  Content-Length values are ignored for the fast path and decided solely
  by actual counting — chunked/streaming bodies cannot bypass.
- Accepted bodies are replayed to downstream as one `http.request`
  message (then `http.disconnect`), so downstream parsing/handlers see
  byte-identical content.

## Multipart overhead calculation

Upload ceiling minus the file-size ceiling is a hard **64 KiB (65,536 B)**
allowance covering, for a near-maximum file: boundary lines, per-part
headers, CRLFs, the (now length-bounded, see below) filename, and all
text fields. Worst case under the new `Form(max_length=...)` bounds
(`expected_sha256` 64, `source_url`/`source_organisation`/
`document_title` 2048 each, `publication_date` 32, `retrieved_at` 64,
`jurisdiction` 16, `purpose` 32, filename ≤1024 checked in-handler):
≈6.3 KB of field values (ASCII) + ≈3 KB of framing ≈ **10 KB**, under
6× inside the allowance; even the pathological all-4-byte-UTF-8 case
(≈30 KB) fits. Real corpus metadata overhead is <1 KiB. A near-maximum
file (exactly `artifact_max_bytes`) plus legitimate overhead therefore
passes; overhead beyond 64 KiB on a near-maximum file rejects with 413.

## Handler-level validation (unchanged, independently enforced)

Middleware passage never relaxes the upload handler/service checks in
`backend/app/admin/artifact_router.py` / `app/ingestion/artifacts.py`:

- actual file bytes ≤ `service.max_bytes` (handler reads `max_bytes+1`
  and the service rejects over-limit with 422, nothing stored);
- content-signature MIME sniffing cross-checked with extension, empty
  file rejection, filename sanitization (plus new ≤1024-char bound);
- expected SHA-256 format + hash-mismatch flagging (never silently
  "verified"), jurisdiction and purpose allow-lists;
- content-addressed idempotency: duplicate upload returns the existing
  row (`created=false`), first-writer purpose preserved;
- auth stack untouched: opaque server-side session (no JWT/Supabase
  Auth), `sources.manage` permission for upload, CSRF token, and Origin
  validation — actor identity remains session-derived.

Additive router hardening only: `max_length` bounds on the eight text
form fields and the filename bound above (422 on exceed). No service,
schema, migration, config, or frontend change was needed.

## Security test coverage (all 14 required cases)

New `backend/tests/test_request_body_limits.py` (42 tests: dummy-ASGI
with tiny exact ceilings + real-app TestClient) and two new env-gated
integration tests in `backend/tests/test_admin_artifacts_api.py`:

| # | Required case | Coverage |
|---|---|---|
| 1 | Ordinary 64 KiB limit | dummy boundary 10/11 B; existing production-config test retained |
| 2 | Chat >64 KiB → 413 | dummy + real (Content-Length and chunked generator) |
| 3 | Other admin endpoints 64 KiB | dummy parametrized (verify/links/report/login/decide); real verify route |
| 4 | Exact upload accepts within bound | dummy 21 B and ceiling-exact; real 70 KiB integration upload |
| 5 | Near-max file not rejected for overhead | dummy max+full-overhead; integration exact-70,000 B file under small service ceiling |
| 6 | Oversized actual file rejected | dummy ceiling+1; integration max+1 → 422, zero rows stored |
| 7 | Excessive overhead rejected | dummy near-max file + overhead+1 → 413 |
| 8 | Missing Content-Length cannot bypass | dummy header-less chunked |
| 9 | Chunked/streaming cannot bypass | dummy multi-chunk; real generator body |
| 10 | Invalid/negative Content-Length safe | dummy `abc/-100/empty/1.5/10x` (oversize→413, small→200, no crash) |
| 11 | Prefix/trailing variants → no exemption | dummy 9 variants (incl. `/`, `/extra`, suffix, dot-segment, `GET/PUT/DELETE`, case); real trailing/extra/suffix → 413 |
| 12 | Unauthorized upload stays unauthorized | real unauthenticated 70 KiB upload → 503 fail-closed (not 413); integration anonymous → 401, Data Reviewer → 403 |
| 13 | CSRF/Origin unchanged | integration >64 KiB no-CSRF → 403, evil Origin → 403 |
| 14 | Idempotency/hash unchanged | integration >64 KiB upload verified with expected SHA-256; duplicate → same id `created=false`. Plus exceed-while-consumed and lying-CL dummy tests, config validation, non-HTTP passthrough, and app-wiring assertion (`upload_max_bytes == settings.artifact_max_bytes`) |

## Regression results (local only)

| Check | Result |
|---|---|
| Focused: new body-limit file + `test_production_config.py` | **49 passed** (42 new + 7 pre-existing, incl. original chat-413 test unchanged) |
| `test_artifacts.py` unit | **15 passed** |
| Env-gated admin integration (auth + review + artifacts + lifecycle, disposable PostgreSQL) | **60 passed** (58 prior + 2 new) |
| Full backend suite (no DB env) | **344 passed, 75 skipped, 1 warning** (baseline 302/73; deltas exactly +42 new passing, +2 new env-gated skipped) |
| Migration manifest checker | **PASS** (17 migrations) |
| PostgreSQL rehearsal (`scripts/rehearse_postgres.py`, fresh disposable container) | **82/82 PASS** |
| Frontend lint | exit 0 (3 pre-existing `Dashboard.tsx` warnings, untouched) |
| Frontend build | PASS (bundle 276.41 kB, unchanged) |
| Playwright (hermetic uvicorn + Vite) | **11/11 passed** — exercises real-server body replay |

No tests were weakened or skipped; the pre-existing 413 test file is
byte-unchanged.

## Files changed

- `backend/app/main.py` — path-aware counting middleware, constants, wiring (`max_bytes`, `upload_max_bytes=settings.artifact_max_bytes`, overhead).
- `backend/app/admin/artifact_router.py` — `Form(max_length=...)` bounds on upload text fields; filename ≤1024 bound (422).
- `backend/tests/test_request_body_limits.py` — new (42 tests).
- `backend/tests/test_admin_artifacts_api.py` — 2 new integration tests.
- `docs/production-readiness.md` (A3), `docs/deployment-render-cloudflare.md` (§9), `docs/production-runbook.md` (proxy duties) — stale "chunked is the proxy's responsibility" claims corrected.
- This report (new).

Unchanged: `backend/app/config.py` (no new setting needed), migrations/
schema, ingestion service, frontend code, security model.

## Limitations

- Accepted bodies are buffered up to the applicable ceiling before
  replay (bounded, not streaming-to-storage). Peak memory is on the
  order of the body size; the handler already materialized the file in
  memory (`read(max_bytes+1)`), so this does not change the deployment
  memory profile class. Streaming spooling is future work, not needed
  for the 25 MiB corpus.
- A parseable over-ceiling `Content-Length` with a small actual body
  still rejects (fail-closed fast path by design).
- If `ARTIFACT_MAX_BYTES` is configured far above the bucket limit, the
  HTTP ceiling follows config while bucket/service limits still reject;
  keeping the three coherent remains an operator/preflight duty.
- Dot-segment paths (`/upload/../upload`): a raw ASGI scope path gets
  **no** exemption (dummy-tested); HTTP clients that normalize
  client-side genuinely target the exact route and still face the full
  auth/CSRF/permission stack.
- This remediation made **no production calls**: the deployed backend
  still rejects corpus uploads until a separately authorized deployment
  gate ships this change. Production state is as Stage D left it
  (bucket empty, B7 tombstone intact, 17/17 migrations, zero
  medicines/claims/review items) and must be re-verified at that gate.

## Recommended next step (separate approval required)

1. Review/commit this change; deploy the backend (Render) under a
   Gate-2-style deployment approval; confirm `/health`/`/ready`, the
   migration-17 permission surface, and that an oversized chat body
   still 413s while a >64 KiB authenticated upload passes middleware.
2. Re-run Stage D unchanged (sequential authenticated uploads of the
   nine documents with expected SHA-256/provenance), then Stages E–H.

**Stop point:** implementation and local verification are complete.
No deployment, upload, production write, or commit/push was performed;
the production bucket remains empty pending the deployment gate above.
