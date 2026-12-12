# Phase 4.9 — Security review

Scope: private evidence artifact storage + backend-mediated delivery on
top of Phase 4.7 sessions/RBAC and Phase 4.8 review. Local/disposable
testing only; the live R2 path is untested (no bucket exists yet).

## Verified controls

- **Private by construction**: bucket is addressed only by the backend
  (S3-compatible client, bucket-scoped token from env). No public base
  URL, no r2.dev domain, no signed URLs in this phase, no browser→storage
  path. `object_key` is stripped from every API response (tested).
- **Authorization**: metadata/content/verify require `evidence.view`;
  inventory/report/item-artifacts require `records.view`; upload/link
  require `sources.manage` (Super Admin). Anonymous → 401; Auditor
  (records.view+audit.view only) → 403 on content (tested); Data Reviewer
  → 403 on upload, 200 on content (tested). Deny-by-default, backend
  authoritative.
- **CSRF/Origin**: upload, verify, and link are state-changing POSTs
  behind the Phase 4.7 CSRF + Origin dependencies — missing token 403,
  foreign Origin 403 (tested). Content GET is read-only and still
  session+permission gated; retrieval is audit-logged.
- **Path traversal / IDOR**: clients address artifacts by UUID only;
  object keys are server-generated and pattern-validated
  (`artifacts/<64hex>/<uuid>`) in both stores before any filesystem/S3
  call. Filenames are basename-sanitized for display/download headers
  (`../../etc/passwd.pdf` → `passwd.pdf`, tested). Reviewed-item links
  are validated by FK (unknown item → 404, tested).
- **SSRF**: no server-side fetching of any user-supplied URL exists in
  this module; `source_url` is stored/displayed metadata only.
- **Upload validation**: 25 MiB cap enforced before acceptance
  (multipart read is capped at max+1 in the router); content sniffing by
  magic bytes cross-checked with extension — PDF (`%PDF-`), XLSX (zip
  with workbook entries, names listed only, never executed), JSON
  (parses, object/array root), CSV/TXT (strict UTF-8, no NULs). HTML/XML
  and executables rejected (tested). No content is executed, rendered
  server-side, or macro-processed.
- **Integrity fail-closed**: put + read-back re-hash at upload; re-hash
  before every serve; corruption → 409 and status flip, missing → 404
  and status flip (tested end-to-end). Expected-hash mismatches are
  stored but permanently flagged `hash_mismatch`, never badged verified.
- **Headers/cache**: `X-Content-Type-Options: nosniff`,
  `Cache-Control: private, no-store`, ETag = SHA-256, safe
  Content-Disposition with sanitized filename (tested). No shared/public
  caching of evidence.
- **Audit**: uploaded/duplicate_upload/verified/verification_failed/
  retrieved/downloaded/missing/hash_mismatch/rejected_upload/linked/
  reconciled/storage_error events with actor id where applicable;
  append-only trigger (rehearsal-probed). Events record no passwords,
  session ids, signed URLs, tokens, or auth headers (tested).
- **RLS**: enabled, no policies on all three tables; anon PostgREST
  denied (rehearsal probes). No credentials in any tested response.
- **Operator CLI safety**: requires explicit process-env `DATABASE_URL`
  (no `.env`/settings fallback — the Phase 4.8 near-miss class is closed
  by construction); hosted-looking targets
  (`*.supabase.*`, `pooler.supabase.com`, `amazonaws.com`, `onrender`,
  `MEDIMIND_TARGET_ENV=production`) refuse writes without
  `MEDIMIND_HOSTED_WRITE_APPROVAL=APPROVED-HOSTED-WRITE`; sanitized
  target printed first (host + store kind/bucket name only); errors
  surface type names only. Refusal smoke-verified (exit 2, no connection).

## Residual risks / unverified

- **Live R2 integration untested**: bucket creation, token scoping,
  endpoint URL form, CORS (irrelevant — browsers never call R2), and
  boto3 behaviour against R2 all need a smoke test in the first approved
  hosted phase. Until then treat the S3 path as code-reviewed, not
  proven.
- Backend-mediated delivery costs Render egress/bandwidth per download
  (R2 egress is free; Render bandwidth is the constraint). Acceptable at
  reviewer scale (25 MiB cap); revisit with short-TTL presigned URLs only
  if usage grows — that change needs its own review (URL lifetime,
  auditability, key leakage surface).
- XLSX sniffing lists zip entries only; a hostile zip (zip bomb) is
  bounded by the 25 MiB upload cap and never extracted to disk.
- `python-multipart` and `boto3` are new runtime dependencies; both are
  pinned in requirements. boto3 is lazily imported (local-store deploys
  never touch it).
- No penetration/load testing; no production configuration was exercised.
