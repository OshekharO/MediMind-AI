# Phase 4.9 — Production readiness

Verdict: **NO-GO for production.** The storage layer is implemented and
locally validated with a test double; the hosted provider path (Cloudflare
R2) has never touched a real bucket. No bucket was created, nothing was
uploaded anywhere real, no migration was applied, nothing deployed,
committed, or pushed.

## Ready (locally validated)

- Migration 15 (`evidence_artifacts`, `evidence_artifact_links`,
  append-only `evidence_artifact_events`), manifest 15/15, rehearsal
  71/71 on disposable PostgreSQL.
- Backend 295 passed / 65 skipped; admin integration (auth+review+
  artifacts) 50 passed on disposable PG; frontend lint/build PASS;
  Playwright 11/11. Chatbot safety behaviour unchanged (full suites green).
- Private-by-design access: backend-only S3-compatible client, no public
  URLs, no signed URLs, no object keys in API responses, integrity-checked
  fail-closed delivery, full audit events.
- Operator CLI cannot silently target production (explicit env required,
  hosted-write refusal, sanitized target print).

## Blockers before any hosted step

1. **Live-provider smoke test (first, in an approved phase)**: create the
   private R2 bucket `medimind-evidence` (no public domain), mint a
   bucket-scoped object read/write token, set Render env
   (`ARTIFACT_STORE=s3`, bucket, endpoint, `AWS_*`), then run CLI
   `check` → upload one small synthetic PDF with expected hash → verify →
   reconcile → dashboard view/download. The boto3/R2 path is unproven
   until this runs.
2. **Separate approvals**: commit/push, production migrations (13–15
   cumulative), backend deploy, frontend deploy, bucket creation — each
   explicit. Phase 4.7/4.8 blockers (Super Admin bootstrap, cookie/origin
   topology, artifact-file shipping for the review queue) still apply.
3. **Corpus migration plan**: upload the nine preserved documents
   (`docs/phase-4.9-artifact-provenance.md`) with expected hashes, link
   items in batches (needs a small bulk-link script — CLI links one item
   per upload today), then `verify --all` + `reconcile` evidence recorded.
   Decide retention/versioning on the bucket (lifecycle rule: never
   auto-delete originals) and an export/backup procedure proving a copy
   re-hashes to the recorded SHA-256 values.
4. **Licence decisions unchanged**: uploading a document to private
   storage is preservation, not reuse permission. CDSCO/manufacturer/IPC
   and state-list eligibility decisions remain pending; the dashboard
   must keep showing eligibility as unresolved where it is.
5. **Operational**: Render bandwidth for backend-mediated downloads
   (fine at reviewer scale; revisit short-TTL presigned URLs only with a
   dedicated security review); alerting on `missing`/`hash_mismatch`
   report states; local `.env` still points at production on the dev
   machine — keep using explicit env vars for every operator command.
6. **Dependency note**: `boto3` and `python-multipart` were added to
   requirements; Render build will install them (verify build time/size
   at deploy).

## Recommended next phase (Phase 4.10)

Approved hosted bring-up + corpus migration, in this order: (1) operator
approves commit/migrations/deploy; (2) R2 bucket + token + Render env;
(3) live smoke (check/upload/verify/reconcile + dashboard view); (4) bulk
upload + link script for the nine-document corpus with recorded expected
hashes; (5) `report`/`reconcile` evidence attached to the phase report;
(6) only then, human reviewer sessions against hosted originals. Identity
corrections, claim ingestion, verification, and publication remain out of
scope until their own phases and licence decisions.
