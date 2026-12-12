# Phase 4.9 — Storage architecture

> **Provider updated by Phase 4.9.1**: the S3/R2 store was replaced with
> `SupabaseStorageStore` (private Supabase Storage bucket). Architecture,
> endpoints, and guarantees below otherwise stand; see
> `docs/phase-4.9.1-supabase-storage-migration.md`.

Status: implemented and validated locally (local-filesystem test double +
disposable PostgreSQL). The Cloudflare R2 path is implemented behind a
lazy `boto3` import and is **not yet exercised against a live bucket** —
no bucket exists, by design, in this phase. Nothing was deployed,
committed, or written to production.

## Design in one paragraph

Original evidence documents live in a **private** object store addressed
only by the FastAPI backend. The browser never talks to storage: no
credentials, no bucket names, no object keys, and no signed or public URLs
ever reach the frontend or the database. Reviewers see documents through
authenticated backend endpoints that check the Phase 4.7 session, a named
RBAC permission, re-hash the bytes against the recorded SHA-256 before
serving them, audit every retrieval, and stream them back with safe
headers. Storage failures fail closed (503/404/409), never fall back to
local files.

## Components

- `backend/app/ingestion/artifacts.py`
  - `ArtifactStore` protocol: `put/get/exists/list_keys`.
  - `LocalFilesystemStore` — disposable test double / local dev. Strict
    server-generated key pattern (`artifacts/<sha256>/<uuid>`) enforced
    before any filesystem touch; refuses to overwrite existing objects
    with different bytes.
  - `S3CompatibleStore` — Cloudflare R2 (or any private S3-compatible
    bucket) via lazy `boto3`; credentials from standard `AWS_*` env vars,
    server-side only. Untested against a live bucket (see test report).
  - `ArtifactService` — upload (size cap, content-sniff validation,
    server-side SHA-256, expected-hash comparison, put + read-back
    verification, idempotent duplicates), get/list, verify (re-hash →
    verified / hash_mismatch / missing), integrity-checked retrieve,
    link-to-review-item, report, reconcile. All writes append
    `evidence_artifact_events` rows. `object_key` is stripped from every
    public row.
  - Operator CLI (`python -m app.ingestion.artifacts …`): inventory,
    upload, verify, report, reconcile, check. Requires an explicit
    process-environment `DATABASE_URL` (never reads `.env`/settings),
    prints a sanitized target (DB host + store kind/bucket only), and
    refuses hosted-looking write targets unless
    `MEDIMIND_HOSTED_WRITE_APPROVAL=APPROVED-HOSTED-WRITE` is set
    deliberately. See the runbook.
- `backend/app/admin/artifact_router.py` — endpoints below; store chosen
  by `ARTIFACT_STORE` (`local`|`s3`), production config validation
  rejects `local`.
- Migration `20261212240000_phase49_evidence_artifacts.sql` (manifest
  entry 15/15, rehearsal 71/71).
- Config (`ARTIFACT_*` env vars): store kind, local root, S3 bucket and
  endpoint, `ARTIFACT_MAX_BYTES` (default 25 MiB).

## API

| Method & path | Permission | CSRF | Purpose |
|---|---|---|---|
| `GET /api/admin/artifacts?status=&limit=&offset=` | `records.view` | — | Metadata inventory (no object keys) |
| `GET /api/admin/artifacts/report` | `records.view` | — | Counts by status; missing/mismatch lists |
| `POST /api/admin/artifacts/upload` (multipart) | `sources.manage` | yes | Validated, hash-verified, idempotent upload |
| `GET /api/admin/artifacts/{id}` | `evidence.view` | — | Metadata incl. provenance and status |
| `POST /api/admin/artifacts/{id}/verify` | `evidence.view` | yes | Re-hash stored object; update status + audit |
| `POST /api/admin/artifacts/{id}/links` | `sources.manage` | yes | Link artifact to a review item with locator |
| `GET /api/admin/artifacts/{id}/content?disposition=inline\|attachment` | `evidence.view` | — (GET) | Backend-mediated bytes after integrity check; `nosniff`, `Cache-Control: private, no-store`, ETag = SHA-256 |
| `GET /api/admin/review/items/{item_id}/artifacts` | `records.view` | — | Hosted documents linked to a review item |

Content delivery is inline for PDF viewing in a new tab (the frontend
fetches an authenticated blob and opens an object URL; uploaded HTML is
rejected at sniffing, XLSX is never rendered as HTML) or attachment for
download. Corrupted objects return 409 and are never served; missing
objects return 404 and flip status to `missing`.

## Relationship to the Phase 4.8 evidence viewer

The existing stored-metadata evidence panel (Phase 4.5 payloads, local
SHA recomputation over `backend/var/source_documents/`) is unchanged and
still authoritative for already-extracted proposals. Phase 4.9 adds a
hosted-documents section under it: artifacts linked to the item, with
view/download/re-verify actions. The two never contradict silently — if
a hosted artifact's hash mismatches its recorded SHA-256, the panel says
so in red and refuses to present it as verified.

## Configuration summary

Local dev/tests: `ARTIFACT_STORE=local` (default), optional
`ARTIFACT_LOCAL_ROOT`. Production (future): `ARTIFACT_STORE=s3`,
`ARTIFACT_S3_BUCKET=medimind-evidence`,
`ARTIFACT_S3_ENDPOINT=https://<account-id>.r2.cloudflarestorage.com`,
bucket-scoped R2 token in `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`.
Production startup validation fails without these (fail-closed).
