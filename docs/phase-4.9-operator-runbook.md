# Phase 4.9 — Operator runbook: evidence artifacts

> **Phase 4.9.1 update**: hosted store is now Supabase Storage —
> `ARTIFACT_STORE=supabase` with existing `SUPABASE_URL` /
> `SUPABASE_SERVICE_ROLE_KEY` env vars and `ARTIFACT_SUPABASE_BUCKET`
> (default `medimind-evidence`). No AWS/R2 variables. All CLI safety
> rules below unchanged.

All commands run from `backend/` (so `app` is importable) or with
`PYTHONPATH=backend` from the repo root:

```
python -m app.ingestion.artifacts <command>
```

## Environment safety (read first)

- Every command requires `DATABASE_URL` in the **process environment**.
  The CLI never reads `.env` files or app settings — there is no fallback
  to whatever a local `.env` points at (this closes the Phase 4.8
  wrong-target incident class).
- Before running, the CLI prints a sanitized target line, e.g.
  `target db_host=127.0.0.1 db_name=postgres store=local local_root=... hosted_looking=False`.
  Read it. If `hosted_looking=True` and you did not intend a hosted
  target: stop.
- Writes (`upload`, `verify`, `reconcile`) against hosted-looking targets
  (Supabase pooler/project hosts, AWS, Render, or
  `MEDIMIND_TARGET_ENV=production`) are **refused** unless
  `MEDIMIND_HOSTED_WRITE_APPROVAL=APPROVED-HOSTED-WRITE` is set for that
  exact invocation. Setting it is the operator approval act — do not
  set it speculatively.
- Store selection: `ARTIFACT_STORE=local` (+ optional
  `ARTIFACT_LOCAL_ROOT`) or `ARTIFACT_STORE=s3` with
  `ARTIFACT_S3_BUCKET`, `ARTIFACT_S3_ENDPOINT`, and `AWS_*` credentials.
  Never print or paste credential values into tickets/chat.

## Commands

Connectivity check (read-only):

```
python -m app.ingestion.artifacts check
```

Inventory + integrity reports (read-only):

```
python -m app.ingestion.artifacts inventory
python -m app.ingestion.artifacts report     # by_status + missing/mismatch lists
```

Upload one original document (write; idempotent on identical bytes):

```
python -m app.ingestion.artifacts upload --file <path/to/document.pdf> \
  --expected-sha256 <recorded sha256 from docs/phase-4.4-*> \
  --source-url <original publisher URL> \
  --source-org "CDSCO, Government of India" \
  --title "National List of Essential Medicines 2022" \
  --publication-date 2022-09-13 --retrieved-at 2026-12-12 \
  --jurisdiction IN \
  --link-item PROP-001 --locator "NLEM 2022 p.25 6.4.1"
```

- `--expected-sha256` mismatch → object stored but status
  `hash_mismatch` (never shown verified); investigate before linking.
- Re-uploading identical bytes returns the existing artifact
  (`created=False`); a different document under the same filename is a
  new artifact (content-addressed), never a silent replacement.
- `--link-item` is optional and singular in this phase; bulk linking is
  a later migration script.

Verify / reconcile (writes — audit events appended):

```
python -m app.ingestion.artifacts verify --artifact-id <uuid>
python -m app.ingestion.artifacts verify --all
python -m app.ingestion.artifacts reconcile   # DB keys vs store listing
```

## Dashboard/API equivalents

Super Admins can also upload/link via the API (`sources.manage` + CSRF);
all admins with `evidence.view` can view/download/re-verify from the item
detail "Original documents" panel. Prefer the CLI for bulk migration
(it runs outside request timeouts and prints the sanitized target).

## Failure handling

- `Document missing` in the panel / `missing` in report: object absent
  from store — re-upload the identical bytes (idempotent) or investigate
  bucket lifecycle rules. Never edit the DB status by hand.
- `Hash mismatch`: stored bytes no longer match the recorded SHA-256.
  Do not link or cite the document; re-upload from the preserved local
  original and compare hashes.
- Storage unavailable (503): check bucket/token/endpoint env on the
  backend; the app fails closed — there is no local-file fallback in
  production configuration.
