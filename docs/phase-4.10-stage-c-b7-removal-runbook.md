# Phase 4.10 Stage C — B7 Synthetic Artifact Removal Runbook

Purpose: remove the single B7 storage-smoke artifact from production
through the Stage C lifecycle API, after migration 17 and the Stage C
backend are live. **Do not execute any step without explicit operator
approval for that step.** Three separate gates: (1) migration 17,
(2) backend deployment, (3) the removal itself.

Target artifact (exact-match legacy exception; any deviation stops the
procedure):

- id: `9c6d87a4-b0ef-4987-974e-90c26a2e4d62`
- filename: `medimind-storage-smoke-test-cf23e3689bff514a.pdf`
- sha256: `2dfe898f53119c2321d02facfe062fde259ab0a0739fd2d960a932752c384fdf`
- size: `965` bytes, provider `supabase_storage`, zero review links

Never delete via raw SQL, direct storage-console deletes, or broad
purges. The API tombstones the row and appends audit events; direct
deletion would orphan metadata/history.

## 1. Preflight (read-only)

1. `supabase migration list --remote ycugnrkttvrhztidjtwv` → confirm 16
   applied (17 not yet), then confirm the local file
   `20261212260000_phase410_artifact_lifecycle.sql` is the one reviewed
   in the Stage C report. Use the session pooler; never `--skip-pooler`.
2. Confirm production artifact state (read-only query or admin API after
   login): exactly 1 artifact, matching every field above,
   `link_count = 0`, status `verified`.
3. Confirm bucket `medimind-evidence` still holds exactly 1 object and
   medicines/claims/review items are still 0.

If anything differs, stop and investigate — do not improvise.

## 2. Apply migration 17 (gate 1)

1. `supabase db push --remote ycugnrkttvrhztidjtwv` (session pooler).
   The migration is additive (new columns with defaults, one new
   permission for Super Admin, extended event CHECK); the currently
   deployed backend keeps working during the window before redeploy.
2. Verify: migration list shows 17 applied; the existing Super Admin now
   holds 11 permissions including `artifacts.lifecycle.remove`
   (visible via `GET /api/admin/roles` after login, or the users/roles
   admin UI).

## 3. Deploy Stage C backend (gate 2)

1. Commit/push the Stage C changes through the normal reviewed path
   (not part of Stage C itself) and let Render deploy from `main`.
2. Confirm `/health` and `/ready` return 200.
3. Smoke (non-mutating): anonymous
   `POST /api/admin/artifacts/9c6d87a4-b0ef-4987-974e-90c26a2e4d62/removal/inspect`
   must return **401** (route exists, authentication enforced) — not 404.
   Do not use any authenticated mutating call as a smoke test.

## 4. Inspect (gate 3 — mutating: opens the removal operation)

As the Super Admin (browser login at `/admin`, or a cookie jar):

1. `POST /api/admin/auth/login` with the Super Admin credentials
   (password from the operator's password manager, not the bootstrap
   file). Keep the HttpOnly session cookie.
2. `GET /api/admin/auth/me` → take the fresh `csrf_token`.
3. `POST /api/admin/artifacts/{id}/removal/inspect` with headers
   `Origin: https://medimind-ai.pages.dev` and `X-CSRF-Token: <token>`.
4. Expect: `eligible: true`, `is_legacy_b7_exception: true`,
   `link_count: 0`, `storage_verified: true`, a
   `removal_operation_id`, and
   `confirmation_phrase: "REMOVE 9c6d87a4-b0ef-4987-974e-90c26a2e4d62"`.

If `eligible` is false or any blocker is present, stop. Re-inspecting is
safe and idempotent (returns the same pending operation).

## 5. Confirm (gate 3 — irreversible object deletion)

`POST /api/admin/artifacts/{id}/removal/confirm` with the same cookie,
Origin, and CSRF headers, body:

```json
{
  "expected_sha256": "2dfe898f53119c2321d02facfe062fde259ab0a0739fd2d960a932752c384fdf",
  "removal_operation_id": "<from step 4>",
  "reason": "B7 storage smoke cleanup after Phase 4.10 Stage C verification",
  "confirmation_phrase": "REMOVE 9c6d87a4-b0ef-4987-974e-90c26a2e4d62"
}
```

Expect HTTP 200 with `lifecycle_status: "removed"`,
`storage_absent: true`, `already_removed: false`.

Failure handling:

- `503` / `removal_failed`: storage outcome was unknown or failed.
  Re-inspect (expects `eligible: true`, same operation), then re-confirm
  with the same operation id. Never issue a second operation while the
  first is unresolved, and never delete storage objects directly.
- `409`: state conflict (e.g. already removed under another operation)
  — stop and read the artifact/events before acting.
- `422`: phrase/hash/reason mismatch — nothing was mutated; correct the
  input and retry.

Replaying step 5 with the same operation after success is safe
(`already_removed: true`).

## 6. Post-verification (read-only)

1. Authenticated `GET /api/admin/artifacts/{id}/content` → **404**.
2. `GET /api/admin/artifacts/{id}` → `lifecycle_status: "removed"`,
   metadata retained; events include `removal_requested`,
   `removal_executed`, `removal_verified`.
3. Bucket `medimind-evidence` → 0 objects. `GET /api/admin/artifacts/report`
   → `by_lifecycle: {"removed": 1}`.
4. Medicines/claims/review items still 0; migrations list shows 17.

## 7. Rollback notes

- Migration 17 is additive; no down-migration is needed to roll back the
  backend (previous code ignores the new columns; uploads through old
  code simply default to `evidence`).
- Object removal itself is intentionally irreversible. The tombstone row
  and event history remain auditable. Re-uploading the identical bytes
  returns the tombstone (`created=false`) by design — use fresh fixture
  bytes if a synthetic is ever needed again.
- Do not use `DELETE` SQL, storage-console deletion, or bucket purges at
  any point in this procedure.
