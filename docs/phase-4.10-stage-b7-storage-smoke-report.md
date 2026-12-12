# Phase 4.10 Stage B7 — Live Supabase Storage smoke test report

Verdict: **PASS WITH LIMITATIONS** (single limitation: cleanup — see
below; the synthetic test artifact remains in place by design).

## Preflight

- Git: HEAD `c4c5a6e` on `main`; production migrations **16/16**;
  `/health` 200, `/ready` 200.
- Super Admin: exactly 1 active (`omeepd009@gmail.com`, created in B6).
  Permissions confirmed via `/me`: `sources.manage` ✓ (the seeded name
  for upload/link gating — there is no literal `artifacts.manage`
  permission), `evidence.view` ✓, `audit.view` ✓.
- Bucket `medimind-evidence`: private (`public=false`),
  `file_size_limit=26214400`, five-type MIME allowlist, versioning
  DISABLED, **0 objects** before the test, provider `supabase_storage`.

## Synthetic document

- Filename: `medimind-storage-smoke-test-cf23e3689bff514a.pdf`
- Size: 965 bytes (valid 1-page PDF, pypdf-verified locally, no scripts/
  attachments/external refs; no medicine or patient content)
- SHA-256: `2dfe898f53119c2321d02facfe062fde259ab0a0739fd2d960a932752c384fdf`
- Created: 2026-12-12T21:39:33Z

## Upload (hosted API, authenticated, CSRF)

- `POST /api/admin/artifacts/upload` → **200**, `created=true`
- Artifact ID: `9c6d87a4-b0ef-4987-974e-90c26a2e4d62`
- Provider `supabase_storage`; status `verified` (put + read-back
  re-hash passed server-side); recorded SHA-256 and size (965) match the
  local file exactly; MIME `application/pdf`; **no `object_key` in the
  response**; server-generated key only.
- Repeat identical upload → 200, **same artifact ID**, `created=false`
  (idempotent, no duplicate object — bucket count stayed 1).

## Integrity verification

- `POST /{id}/verify` → 200, status `verified`: server re-downloaded
  from Supabase Storage and re-hashed; match with the local SHA-256 and
  size confirmed.

## Authenticated retrieval

- `GET /{id}/content?disposition=inline` → 200; downloaded bytes
  **byte-identical** to the local file (SHA matches).
- Headers: `Content-Type: application/pdf`,
  `X-Content-Type-Options: nosniff`, `Cache-Control: private, no-store`,
  `ETag: "<sha256>"`, safe `Content-Disposition` with sanitized filename.
  No public or signed URL anywhere in the flow.

## Security (negative tests)

- Anonymous metadata → 401; anonymous content → 401; anonymous upload → 401.
- Authenticated upload without CSRF token → 403.
- Foreign-origin preflight (`evil.example`) → 400, no
  `Access-Control-Allow-Origin` (no credentialed CORS access).
- Public URL pattern (`/storage/v1/object/public/medimind-evidence/…`)
  → 400, no PDF bytes returned. Bucket confirmed private; no temporary
  public policies were created at any point.

## Audit

`evidence_artifact_events` for the artifact, all with actor:
`uploaded`, `verified` (upload read-back), `verified` (endpoint),
`duplicate_upload`, `retrieved`. Admin audit additionally shows the
session login/logout and the CSRF denial. No secrets in event data
(schema has no credential fields; values inspected were types/counts).

## Cleanup — NOT performed (by spec fallback, §10)

There is **no supported cleanup mechanism**: the `ArtifactStore`
protocol and API intentionally expose no delete operation (originals are
never deleted), and §10 forbids raw SQL/broad deletion. Following the
spec's stop-and-report path, the synthetic artifact **remains** in
production:

- Artifact ID `9c6d87a4-b0ef-4987-974e-90c26a2e4d62`, SHA-256 prefix
  `2dfe898f5311…`, status `verified`, clearly named as a smoke test.
- Bucket object count after test: **1** (this synthetic object only).
- Nothing else was touched; audit events preserved append-only.

Recommended removal path for a future approved step: either an
operator-approved one-off removal (storage object + metadata row via a
scripted, exact-ID operation with audit event), or a future admin
"delete test artifact" endpoint restricted to Super Admin with CSRF —
either needs its own approval; neither was improvised here.

## Regression

`/health` 200, `/ready` 200 after the test; admin login/logout cycle
completed cleanly during the test (final `/me` after logout → 401);
medicines 0, claims 0, review items 0, decisions 0 — unchanged. Public
chatbot untouched (no frontend/backend code changes in this stage).

## Final verdict

**PASS WITH LIMITATIONS** — the complete hosted lifecycle (upload →
verify → retrieve → unauthorized denial → audit) is proven against the
real Supabase Storage bucket with hash-identical bytes. Limitation:
synthetic artifact cleanup pending a supported mechanism (above).
Stopped after B7; corpus upload, reviewer accounts, and review
decisions await explicit approval.
