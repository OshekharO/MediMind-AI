# Phase 4.9 — Storage provider assessment

> **Superseded by Phase 4.9.1** (`docs/phase-4.9.1-supabase-storage-migration.md`):
> Cloudflare R2 requires payment-card verification and is not viable for
> this project. The hosted provider is now **Supabase Storage** (private
> bucket `medimind-evidence`, service-role client server-side only). The
> comparison below is retained as the historical record; backend-mediated
> delivery and all security guarantees carry over unchanged.

Status (Phase 4.9, historical): implemented and validated locally

## Recommendation

**Cloudflare R2, accessed only from the FastAPI backend via its
S3-compatible API, with backend-mediated delivery (no browser-to-storage
access, no signed URLs in this phase).** Implementation: one S3-compatible
store implementation usable for R2 (and any other S3-compatible private
bucket), plus a local-filesystem store used as the disposable test double.
Supabase Storage was evaluated and is viable, but R2 is the simpler fit for
this stack. Nothing here was provisioned: no bucket was created and no
production credential exists. The R2 path is implemented behind a lazy
`boto3` import and is **untested against a live bucket** (see test report).

## Comparison

| Criterion | Cloudflare R2 (S3-compatible) | Supabase Storage | Generic S3-compatible (e.g. MinIO/self-hosted, other clouds) |
|---|---|---|---|
| Private bucket by default | Yes — buckets are private unless a public r2.dev/custom domain is explicitly enabled; we will never enable one | Yes — buckets can be private with RLS-style storage policies | Depends on operator |
| Server-side auth | API tokens scoped per bucket (read/write object tokens exist); credentials live only in Render env | Service-role key (broad: full project) or storage-signed JWTs; service role is a very powerful credential to hold in the app tier for file access | Varies; self-hosting puts patching/backup on us |
| Access-control model | Coarse at bucket/token level — exactly what we want: the backend is the only client, FastAPI does fine-grained RBAC | Fine-grained per-object policies possible, but then browser access patterns creep in; backend-mediated use reduces this to service-role only | Varies |
| Signed URLs | Supported (S3 presigning) if ever needed | Supported (signed URLs with expiry) | Usually supported |
| Retention / deletion controls | Lifecycle rules, versioning on buckets, delete protection via token scope; object-lock (compliance mode) is a paid/enterprise feature — not needed now | Versioning/lifecycle more limited; overwrites behave per bucket settings | Varies |
| Max file size | Large (5 GiB single PUT via multipart beyond that); our cap is 25 MiB by policy | 50 MiB default project limit (configurable) | Varies |
| Cost | Free tier: 10 GB-months storage, **zero egress fees** — decisive for document delivery from Render | Storage included in Supabase plans; egress billed — evidence downloads would incur egress | Self-hosted: infra cost + ops burden; other clouds: egress fees |
| Render integration | Plain HTTPS + env vars (endpoint URL, access key, secret, bucket); no addon needed | Works over HTTPS with service-role key; couples storage availability to the DB vendor account | Self-hosted MinIO on Render would need a persistent disk — a known anti-pattern for this app |
| Backup/recovery | Bucket replication rules available; plus our DB-stored SHA-256 inventory makes any copy verifiable/rebuildable | Backups tied to Supabase project backups; export is manual | Our responsibility entirely |
| Developer complexity | One `boto3` S3 client (endpoint_url=R2) — standard | Supabase Storage API is REST-ish but vendor-specific; duplicating it would mean a second bespoke client alongside our `psycopg` code | Same S3 client, but we own the server |

## Why not Supabase Storage

It is a reasonable option (private buckets, signed URLs, already have a
Supabase project), and this design's store abstraction could accommodate
it later. It loses on two grounds for this phase: (1) the only safe
server-side credential is the project-wide service-role key, which is
broader than an R2 bucket-scoped token — least privilege favours R2;
(2) egress pricing punishesexactly the download-heavy evidence workflow,
while R2 egress is free. Storage-object RLS would matter if browsers
accessed storage directly; our model forbids that.

## Why not signed URLs now

Backend-mediated delivery (authenticated GET → service streams bytes with
safe headers) gives one authorization point, no URL lifetime to manage, no
`object_key` leakage, and audit logging of every retrieval. Files are
capped at 25 MiB, so streaming through FastAPI is operationally fine.
Presigned R2 URLs remain a documented future option if bandwidth/latency
ever justifies it; they would be generated only after server-side
authorization, with short TTLs, and never persisted.

## Decision recorded

- Provider: Cloudflare R2 (private bucket `medimind-evidence`, to be
  created by an operator in a later approved phase — not now).
- Access: bucket-scoped R2 token (object read/write) held only in backend
  environment (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`,
  `AWS_ENDPOINT_URL_S3`, `MEDIMIND_ARTIFACT_BUCKET`); never in frontend,
  never in the database, never logged.
- Keys: server-generated `artifacts/<sha256>/<uuid>` — client filenames
  never become paths.
- Local development/tests: `LocalFilesystemStore` under an explicit root
  (test double with identical semantics), selected by
  `MEDIMIND_ARTIFACT_STORE=local`. Production must select `s3`; the app
  refuses to start artifact writes against a local store in production
  mode (fail-closed; see architecture doc).
