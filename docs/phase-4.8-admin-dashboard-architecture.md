# Phase 4.8 — Admin dashboard architecture

Status: implemented and validated locally (disposable PostgreSQL only).
Production: NOT deployed. No production connection, migration, deployment,
commit, or push was performed in this phase.

## What exists now

`/admin` (served by the existing Vite SPA; no router library was added) is a
functional dashboard over the Phase 4.6 identity-review workflow, using the
Phase 4.7 server-side session/RBAC authentication. The public chat UI at `/`
is unchanged.

```
frontend/src/main.tsx          pathname startsWith /admin -> AdminRoot
frontend/src/admin/AdminRoot.tsx
  - checking session (/me) -> login form -> Dashboard | expired -> login
frontend/src/admin/api.ts      Phase 4.7 auth client + Phase 4.8 review client
frontend/src/admin/Dashboard.tsx
  Overview | Identity Proposals | Conflict Review | Duplicate Review |
  Non-Medicine Review | Unresolved Records | Source Registry |
  Review History | QA & Apply Preview | item detail (+ evidence panel,
  SHA badge, decision form, append-only history)
```

## Single source of truth

There is exactly one review engine. The dashboard, the Phase 4.6 operator
CLI, and the tests all call the same Phase 4.6 code
(`backend/app/ingestion/review_queue.py`: `PROPOSAL_DECISIONS`,
`DUPLICATE_DECISIONS`, `NONMEDICINE_DECISIONS`, `CONFLICT_DECISIONS`,
`UNRESOLVED_DECISIONS`, `validate_decision`, `apply_approved`,
`automated_evidence_qa`). Phase 4.8 added
`allowed_decisions_for(item_type)` there as the shared vocabulary accessor;
`validate_decision` now uses it. No parallel decision logic exists in the
frontend or the API. CLI and dashboard differ only in storage: the CLI reads
human JSONL decisions locally; the dashboard reads/writes PostgreSQL. Both
keep original values, evidence provenance, jurisdiction isolation, and the
"unresolved is a valid explicit state" rule.

Layout note (deviation, recorded honestly): `/admin` is a client-side route
inside the single-page app rather than a separate static page. The production
host must return `index.html` for `/admin` (Cloudflare Pages SPA fallback
does this by default for unknown paths when the app has no `_redirects`
rules; verify at deploy time — see production readiness).

## Backend (`backend/app/admin/review_service.py`, `review_router.py`)

- `ReviewService.sync_items` / `sync_items_from_file`: insert-if-missing sync
  of the preserved Phase 4.6 queue (`backend/var/review/review_items.json`)
  into `admin_review_items`. Existing rows are never overwritten, so this is
  safe to re-run. `ensure_synced` loads the file only when the table is
  empty; a deployment with no items file and a populated table works without
  it. The Phase 4.6 CLI gained `sync-db` (explicit `DATABASE_URL` required in
  the environment; never falls back to `.env`) to run the same sync manually.
- Decisions are append-only PostgreSQL rows (`admin_review_decisions`) with
  per-item monotonic `version`, optional unique `idempotency_key`, and an
  append-only trigger. `decide()` runs one transaction: lock item row,
  idempotency replay/conflict check, optimistic-version check, insert
  decision, insert `review_decision` audit event, commit. Reviewer identity
  and timestamp come from the validated Phase 4.7 session and the database —
  never from the request body (a `reviewer` field in the payload is ignored;
  `DecisionRequest` has no such field).
- Evidence endpoint returns stored metadata only (see evidence viewer doc).
- QA and apply-preview are read-only computations over stored proposals and
  decisions; they never write and never apply corrections to medicine rows
  (there is still no identity-field update service in
  `medicine_repository.py`; that remains a separate approved phase).
- Source registry endpoint exposes the Phase 4.2 `source_registry.py`
  definitions (read-only; no modify endpoint in this phase).

## Data model (migration `20261212230000_phase48_review_workflow.sql`)

- `public.admin_review_items` (`item_id` PK, `item_type`, `priority`,
  `tier_label`, JSONB `payload`, `reference_identifier`, `created_at`).
- `public.admin_review_decisions` (UUID PK, FK to item and to admin user,
  decision CHECK over the Phase 4.6 vocabulary, non-blank reason CHECK,
  `version > 0`, `unique(item_id, version)`, unique nullable idempotency
  key, correlation id, `decided_at` default `now()`).
- Append-only trigger on decisions; RLS enabled with no policies on both
  tables (backend service connection only, direct `psycopg` like Phase 4.7;
  no browser-to-database access).

## Dashboard behaviour

- Navigation is filtered by the permissions returned by `/me`; backend
  authorization remains authoritative and every view handles 401/403 with
  honest messages (401 -> session-expired state, 403 -> permission notice).
- Overview numbers, lists, filters (search, status, priority), detail,
  history, sources, QA, and apply-preview all come from live API responses.
  No Phase 4.6 statistic is hardcoded in the frontend.
- Decision form: only rendered for sessions with `review.identity.decide`;
  reason is mandatory; submission sends `expected_version` and a generated
  `Idempotency-Key`; HTTP 409 shows a "reload and review the latest
  decision" message instead of overwriting.
- No fake/demo data path, no frontend-only approval logic, no automatic
  merge (there is deliberately no merge UI), no delete of original records.

## Security invariants carried from Phase 4.7

Session cookie (`HttpOnly`, `Secure` in production, `SameSite` configurable),
CSRF synchronizer token for all state-changing calls (including the
read-only apply-preview POST), Origin/Referer validation, per-endpoint
permission checks, sanitized error responses, no secrets in responses.
Details in `docs/phase-4.8-security-review.md`.
