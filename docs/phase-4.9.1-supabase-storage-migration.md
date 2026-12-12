# Phase 4.9.1 — Supabase Storage migration (provider replacement)

Status: implemented and validated locally (fake-client unit tests +
disposable PostgreSQL). No production bucket was created or touched, no
migration applied anywhere hosted, nothing deployed/committed/pushed.
The live Supabase Storage path is **not yet exercised against the real
project** — bucket creation and a smoke upload remain an approved
hosted step (see Prerequisites).

## Why

Cloudflare R2 requires payment-card verification, which this project
cannot provide. Phase 4.9 had already concluded Supabase Storage was a
viable option; its two drawbacks (broad service-role credential, egress
pricing) are acceptable here: the service-role key already lives
server-side for the existing Supabase integration, retrieval is
backend-mediated at reviewer scale, and free-tier egress covers it.
Target stack is now: Cloudflare Pages (frontend) + Render (FastAPI) +
Supabase Free PostgreSQL + **Supabase Free Storage** (private evidence
bucket). Cloudflare D1 is explicitly out of scope and untouched.

## What changed (and what did not)

Unchanged: `ArtifactStore` protocol, `ArtifactService` (upload sniffing,
SHA-256 identity, expected-hash checks, idempotency, verify/retrieve
integrity, links, report, reconcile, audit events), all API endpoints
and RBAC/CSRF behaviour, dashboard, provenance model, local test double.

Changed:

- `S3CompatibleStore` (boto3/R2) **replaced** by `SupabaseStorageStore`
  in `backend/app/ingestion/artifacts.py`, using the installed official
  supabase-py client (`client.storage.from_(bucket).upload/download/
  exists/list`). Client created lazily from `SUPABASE_URL` +
  `SUPABASE_SERVICE_ROLE_KEY` (existing env conventions, reused — no new
  credential variables), injectable for tests. No Supabase Auth, no JWT
  flow, no public/signed URLs anywhere; `get_public_url` and signed-url
  helpers are never called.
- Semantics preserved: strict server-generated key pattern; put refuses
  to overwrite different bytes under an existing key (pre-download
  compare, `upsert:false`); missing object → `None`; folder-walking
  `list_keys` for reconcile; provider name now `supabase_storage`.
- Config: `ARTIFACT_STORE=supabase`, `ARTIFACT_SUPABASE_BUCKET=
  medimind-evidence` (new field; `ARTIFACT_S3_*` removed). Production
  validation requires the supabase store plus the already-required
  Supabase pair. Router factory fails closed (503) when the supabase
  config is absent.
- CLI: `ARTIFACT_STORE=supabase` selects the same store from
  `SUPABASE_URL`/`SUPABASE_SERVICE_ROLE_KEY` process env; all Phase 4.9
  target-safety guards unchanged (explicit env, hosted-write refusal,
  sanitized target print).
- `boto3` removed from both requirements files (the `supabase` package
  was already a dependency; `python-multipart` from 4.9 stays).
- Migration 16 (`20261212250000_phase491_...`) swaps the
  `storage_provider` CHECK to `('local','supabase_storage')`; manifest
  16/16; rehearsal 74/74 including accept-supabase/reject-r2 probes.
  Migration 15 (Phase 4.9) is superseded in its provider list only —
  its tables are unchanged.

## Security posture (unchanged guarantees)

Private bucket `medimind-evidence` (to be created private in the hosted
step); browsers never access storage directly; every operation goes
through the FastAPI backend after session + RBAC (+ CSRF for writes);
objects resolved from DB records by UUID; keys never exposed; integrity
re-hash before serving; append-only audit events. The service-role key
exists only in Render/backend env and never appears in responses, logs,
or the frontend bundle (server-side client only, same as existing
`app.db` usage).

## Validation

- New unit tests with an injected fake supabase client mimicking the
  supabase-py 2.34 storage surface: roundtrip, idempotent put,
  overwrite-with-different-bytes refusal, folder-walking list, bad-key
  rejection, unconfigured → unavailable.
- Backend `299 passed, 65 skipped`; admin integration (auth + review +
  artifacts, disposable PG) `50 passed`; rehearsal `74/74`; manifest
  PASS (16); frontend build PASS; Playwright `11 passed`. Config tests
  updated to the new complete-production-config fields.

## Prerequisites before hosted use (separate approval)

1. Create private bucket `medimind-evidence` in the existing Supabase
   Free project (dashboard or SQL `insert into storage.buckets ...` with
   `public=false`) — **never** a public bucket.
2. Apply migrations 13–16 to production; deploy backend with
   `ARTIFACT_STORE=supabase` (existing `SUPABASE_URL`/
   `SUPABASE_SERVICE_ROLE_KEY` already required) on Render.
3. Smoke: CLI `check` (explicit env, sanitized target printed) → upload
   one synthetic PDF with expected hash → `verify` → `reconcile` →
   dashboard view/download. Confirm no public URL is reachable.
4. Then migrate the nine-document corpus per
   `docs/phase-4.9-artifact-provenance.md` (bulk-link script still a
   follow-up). Free-tier note: 1 GB storage cap on Supabase Free —
   the current corpus (~5–6 MB of PDFs + 0.9 MB XLSX) fits comfortably;
   re-evaluate only if the corpus grows toward the cap.
