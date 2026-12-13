# Phase 4.13 — Admin & User Management + Evidence & Storage Dashboard

**Verdict: PASS (local implementation complete; production untouched)**

Phase 4.13 is local-only. No production user, role, or permission was created or
changed; no Storage object was uploaded, deleted, replaced, or modified; no
migration was applied to production; nothing was deployed, committed, or pushed.
A future production gate must separately authorize applying Migration 19 and
deploying the backend/frontend together.

## 1. Scope delivered

### Module A — Admin & User Management (`/admin/users`, permission `admin.users.manage`)

Backend (`backend/app/admin/service.py`, `backend/app/admin/router.py`):

- `GET /api/admin/users` enriched and filtered: each user carries `status`,
  `deactivated_at`, `last_login_at`, `password_changed_at`, `roles`,
  `active_session_count`, and `last_activity_at`. Supports `search` (email or
  display name), `role`, `status` (`active`/`inactive`/`all`), `limit`
  (clamped 1–500), `offset`; response includes `total`. Each row is produced by
  one SQL query (role existence and session aggregates are SQL literals, not
  per-row queries).
- `GET /api/admin/users/{user_id}` detail with user record, up to 20 most
  recent invitations for that email, and up to 20 most recent audit entries
  where the user is actor or target. Never returns `password_hash` or any
  invitation token/hash.
- `POST /api/admin/users/{user_id}/reactivate` with mandatory `reason` + CSRF.
  Self-reactivation forbidden; already-active user → 409. Clears
  `deactivated_at`; audited as `user_reactivated`. Deactivated users still
  cannot log in (Phase 4.7 gate unchanged).
- `POST /api/admin/users/{user_id}/revoke-sessions` with mandatory `reason` +
  CSRF. Revokes every active session of the target; when an admin revokes
  their own sessions the current session is preserved. Result
  `sessions_revoked` is recorded in the audit detail and returned.
- `PATCH /api/admin/users/{user_id}/profile` with CSRF. Self-service or
  `admin.users.manage`; updates display name (max 120 chars); audited.
- `GET /api/admin/invitations` with derived status (`pending`, `consumed`,
  `revoked`, `expired`, `all`) and pagination; no token material exposed.
- `POST /api/admin/invitations/{invitation_id}/revoke` (mandatory reason +
  CSRF): pending/expired invitation → revoked; consumed or already revoked →
  409. Audited with the invited email hash only.
- `POST /api/admin/invitations/{invitation_id}/resend` (mandatory reason +
  CSRF): consumed → 409; roles are re-validated; an existing admin account for
  the email → 409; the token hash is rotated, expiry refreshed, `revoked_at`
  cleared. **The raw token is returned exactly once to the authorized
  Super Admin caller for operator delivery. No email is sent; no token is
  stored in plaintext, placed in a URL, written to a log, or shown again.**
- Existing guards preserved: self-deactivation forbidden, self role-change
  restrictions, last-active-Super-Admin protection, mandatory reasons, audit
  for every mutation, anonymous → 401 and non-manager → 403 on all new routes.

### Module B — Evidence & Storage Management (`/admin/artifacts`)

Backend (`backend/app/ingestion/artifacts.py`, `backend/app/admin/artifact_router.py`,
`backend/app/main.py`):

- `GET /api/admin/artifacts` extended filters: `search` (filename, title,
  organisation, source URL, SHA-256), `status`, `source_id`, `jurisdiction`,
  `mime_type`, `purpose` (`evidence`/`synthetic_test`), `lifecycle_status`
  (`active`/`pending_removal`/`removal_failed`/`removed`); existing
  `limit`/`offset` pagination retained (limit clamped to 500).
- `GET /api/admin/artifacts/overview` (`records.view` only): database-recorded
  metadata only — total/provider/access model, active count and bytes, recorded
  bytes total (explicitly **not** provider usage), counts by
  status/lifecycle/MIME/jurisdiction/purpose/provider, counts and active bytes
  by source, unresolved-source count, pending/failed verification counts,
  pending-removal/removal-failed/tombstone counts, link counts, and replacement
  event counts. No object keys, signed URLs, credentials, or provider usage
  claims.
- Upload remains gated by the existing `sources.manage` permission with the
  existing integrity flow; no new upload permission was added or widened.
- `POST /api/admin/artifacts/{artifact_id}/replace` (`artifacts.replace` +
  CSRF + Origin; Super Admin only via Migration 19): multipart `file`,
  mandatory `reason` (≤1000 chars), optional `expected_sha256`. Replacement
  creates a **new immutable artifact**; the original row, object, metadata,
  events, and links are preserved untouched. The new row copies provenance
  fields (source URL, organisation, title, publication/retrieval dates,
  jurisdiction, purpose, `source_id`) from the predecessor and sets
  `replaces_artifact_id`. Uploaded bytes are independently sniffed, hashed,
  stored, and read back for SHA-256 verification. Identical bytes anywhere →
  409; duplicate SHA belonging to a different artifact → 409; replacing a
  removed artifact → 409; wrong `expected_sha256` → 422. Events: `uploaded`
  (method `artifact_replace`), `verified` or `verification_failed` on the new
  artifact, `replaced` on the new artifact, `replaced_by` on the predecessor.
  Links are never redirected automatically. Replacement does not grant source
  licence, identity eligibility, verification upgrade, or any clinical status.
- `GET /api/admin/artifacts/{artifact_id}/versions` (`evidence.view`):
  predecessor/successor lineage chain via the `replaces_artifact_id` graph
  (recursive CTE capped at depth 100 on both sides), nearest predecessor first.
- `GET /api/admin/artifacts/{artifact_id}/events` (`evidence.view`):
  chronological bounded event history (limit clamped to 500).
- Body-limit middleware: exact `POST /api/admin/artifacts/{uuid}/replace`
  receives the same `artifact ceiling + overhead` treatment as the upload
  endpoint. The matcher requires method `POST`, the exact prefix/suffix, and a
  single parseable UUID path segment; prefixes, trailing slashes, extra
  segments, unparseable UUIDs, and other methods receive no exemption.
  `is_artifact_replace_path(method, path)` is unit-tested directly.

### Migration 19 (local only, not applied to production)

`supabase/migrations/20261212280000_phase413_artifact_replacement.sql`
(2,520 bytes, SHA-256
`18eeb2b4e54e75f4656f15d3272b7e1b7d58a22d282cc1fdbc49fae9df6c6ad7`):

- `evidence_artifacts.replaces_artifact_id uuid` FK → `evidence_artifacts(id)`
  `ON DELETE SET NULL`, index `evidence_artifacts_replaces_idx`, nullable
  (existing rows backfill to `NULL`).
- `evidence_artifact_events` CHECK extended with `replaced` and `replaced_by`.
- Permission `artifacts.replace` inserted and granted to **Super Admin only**.

Manifest checker (`scripts/check_migration_manifest.py`) expects 19 migrations
with the new fragments and the lowercase Super Admin seed check. Rehearsal
(`scripts/rehearse_postgres.py`) applies Migration 19 and asserts Super Admin
permission count 13, NULL default, FK accept/reject, both new event types, and
Super Admin-only grant.

### Frontend

- Permission-aware navigation: Overview, Users & Admins (`admin.users.manage`),
  Sources, Evidence & Storage (`records.view`), Identity Proposals, Conflict
  Review, Duplicate Review, Non-Medicine Review, Unresolved Records, Review
  History, QA & Readiness, Audit Logs (`audit.view`). Deep links
  `/admin/users`, `/admin/artifacts`, `/admin/audit` set the initial view and
  fall back to Overview when the signed-in admin lacks permission.
- `UsersView`: searchable/filterable/paginated user list; invite form (raw
  token shown once in component state only, with "No email is sent" copy);
  detail panel with display-name/profile edit, role checkboxes (disabled for
  self), reason-gated deactivate/reactivate/revoke-sessions with confirmation,
  per-user invitations with resend/revoke, and recent audit trail.
- `ArtifactsView`: overview statistics with explicit database-recorded-bytes
  basis; upload form with XHR progress (gated `sources.manage`); filters
  (search/status/purpose/lifecycle/jurisdiction); paginated list; detail with
  metadata, backend-mediated view/download, re-verify, clickable replacement
  lineage, assign-source form, replace form (gated `artifacts.replace`, reason
  required, "original and links unchanged" copy), two-step removal using the
  backend confirmation phrase, and event history.
- `AuditLogsView`: event-type filter, paginated read-only table backed by the
  existing `GET /api/admin/audit-logs` route.
- The public chatbot (`frontend/src/api.ts`, chat components/service) is
  unchanged.

## 2. Verification (local/disposable only)

- `python -m py_compile` over modified backend/scripts: PASS.
- `python scripts/check_migration_manifest.py`: PASS (19 migrations).
- `python scripts/rehearse_postgres.py` on a fresh disposable PostgreSQL
  container: PASS 107/107, including all Migration 19 probes.
- Env-gated disposable-Postgres suites on a fresh container:
  `test_admin_users_api.py` + `test_admin_artifacts_phase413_api.py`:
  **13 passed** (enriched list/search/filter/pagination; detail without token
  hash; reactivate restores login and audits; already-active 409; revoke
  sessions for other user and self-keeps-current; profile self/admin/forbidden;
  invitation resend rotation — old token 401, new token 200, consumed resend
  409; revoke kills token, double-revoke 409; anonymous 401 / non-manager 403;
  artifact filters/search/overview; replace lineage over a 3-version chain with
  links preserved; identical-bytes 409, missing reason 422, wrong SHA 422,
  no-CSRF 403, evil Origin 403, non-Super-Admin 403, unknown 404; removed
  artifact replace 409; anonymous/auditor denial on overview/versions/events).
  Two test-fixture defects found and fixed during development (accept-invitation
  sets no session cookie; cascade truncate empties `public.sources` so the PIB
  source is reseeded) — production code was not changed for either.
- Existing env-gated suites rerun after Migration 19 fixture updates
  (`test_admin_auth_api.py`, `test_admin_artifacts_api.py`,
  `test_admin_artifact_lifecycle_api.py`, `test_admin_review_api.py`,
  `test_admin_sources_api.py`, `test_admin_review_sync.py`): **75 passed**.
  (One combined rerun hit the 120s shell timeout while passing; rerun to
  completion with a longer timeout gave 75 passed in 169.58s.)
- Full backend suite without database env (`python -m pytest backend/tests -q`):
  **396 passed, 103 skipped** (103 = env-gated suites skipped without a DSN).
- `test_request_body_limits.py`: 56 passed (exact replace boundary, matcher
  unit tests, ten no-exemption variants, real-app routing).
- Frontend: `npm run lint` exit 0 (pre-existing `set-state-in-effect` warnings
  pattern also present in the new views); `npm run build` PASS
  (`index-DrTmukcd.js` 330.95 kB, gzip 90.89 kB); Playwright
  `npm run test:e2e`: **13/13 passed**, including new unauthenticated
  `/admin/users` and `/admin/artifacts` sign-in specs.
- Disposable containers `medimind-rehearsal` (55432) and `medimind-admin-test`
  (55433) were stopped after verification.

## 3. Production-untouched evidence

- All Phase 4.13 work was performed against local files and disposable local
  PostgreSQL containers only. No production login, mutation, Storage call,
  migration, deploy, commit, or push was performed in this phase.
- Anonymous read-only probes after implementation: `GET /health` → 200,
  `GET /api/admin/users` → 401, `GET /api/admin/artifacts/overview` → 401.
  (Production still runs pre-Phase-4.13 code; `overview` as an anonymous
  segment is matched by the legacy `/{artifact_id}` route and correctly
  requires authentication, so 401 alone is not route-absence proof.)
- `git status --porcelain` shows only local Phase 4.13 files (14 modified,
  plus new views/tests/migration/report) and the two pre-existing untracked
  Phase 4.12 gate reports.

## 4. Limitations and deployment order notes

- Invitation resend returns the raw token once to the authorized caller;
  delivery to the invitee is manual operator action. The UI states no email
  is sent.
- Storage overview bytes are database-recorded `file_size_bytes` sums, never
  provider usage; there is no bucket-quota or provider-billing claim.
- `list_invitations` loads matching rows then paginates in memory (bounded by
  the admin population scale); `versions()` is capped at depth 100 both ways.
- If the backend were deployed before Migration 19 is applied, replace would
  fail closed (generic admin 503) and new event types could not be inserted;
  overview/list filters remain safe. **Migration 19 must be applied in a
  separate authorized production gate before or with the backend/frontend
  deployment.**
- New-view lint warnings follow the existing Dashboard `set-state-in-effect`
  pattern; no new lint errors.
- Phase 4.13 adds no licence decisions, no 596-item sync, no identity staging,
  no links, no verification upgrades, and no publishing.

## 5. Explicitly not performed

Production user/role/permission changes; Storage upload/delete/replace;
Migration 19 application; deploys; licence decisions; review-queue sync;
identity staging/ingestion; publishing; commit; push.
