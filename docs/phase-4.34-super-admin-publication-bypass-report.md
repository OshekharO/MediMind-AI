# Phase 4.34 — Super Admin publication-gate bypass report

Date: 2026-12-14
Commit: `ebcc1b4` (code, tests, migration 24, Phase 4.33 report), pushed to
`origin/main`; migration 24 applied to production; hosted verification
read-only (no medicine published).

## Owner order

> "Disabled until every gate passes. relax the publication super admin can
> bypass all the gates. this is my order"

## Semantics implemented

- An acting administrator whose **session-derived** role set contains
  `Super Admin` may publish a medicine even when one or more of the ten
  publication gates are blocked. The bypass is explicit and audited, never
  silent:
  - response returns `super_admin_bypass: true` and `bypassed_gate_ids`;
  - `medicine_audit_log.details` records `super_admin_bypass` and every
    `bypassed_gates` id;
  - `admin_audit_logs.reason` appends
    `super_admin_bypass=bypassed_gates:<comma-separated ids>`.
- Every other actor (Publisher included) is unchanged: any blocked gate
  still aborts publication with 422 and writes nothing.
- Request invariants that are **not** gates still apply to Super Admin:
  mandatory rationale (3–2000 chars server-side), CSRF + Origin,
  `review.publish` permission (Super Admin holds it via role), optional
  jurisdiction assertion must match the record, and already-published
  idempotency (409, single audit). Identity/verification fields are never
  rewritten by a bypass publish — a bypassed unverified medicine keeps its
  `verification_status`.
- Eligibility/list payloads now carry `super_admin_bypass` (session actor
  scope) so the UI can offer the bypass path only to Super Admins.

## Changes

- `backend/app/admin/publication_service.py`: bypass branch in `publish()`
  (relaxed conditional update only on the bypass path), audit fields,
  `super_admin_bypass` on eligibility + list payloads.
- `backend/app/admin/publication_router.py`: passes session `actor.roles`
  into list/eligibility service calls.
- `frontend/src/admin/api.ts`, `PublicationView.tsx`: bypass badge in the
  list, bypass status line naming the blocked gates, bypass-specific
  confirmation checkbox, "Publish with Super Admin bypass" action, and a
  success notice naming the bypassed gates. Non-Super-Admin UI is
  unchanged ("Disabled until every gate passes").
- `supabase/migrations/20261212330000_phase434_super_admin_gate_bypass.sql`
  (migration 24): drops the Phase 2 check constraint
  `medicines_published_requires_verified`, the database mirror of the
  `medicine_identity` gate, so the application evaluator is the single
  enforcement point and the audited bypass can take effect at the row
  level. Public retrieval is unaffected: it still independently requires
  verified medicine + verified claims + provenance before serving anything,
  so the constraint drop alone exposes nothing publicly.
- Tests: replaced `test_super_admin_cannot_bypass_blocked_gates` with three
  gated tests (audited bypass publish incl. 409 duplicate; Publisher still
  blocked 422; bypass covers unverified identity/regulatory gates while
  blank rationale still 422), flag assertions on the eligible paths, and
  an updated Phase 4.30 identity-only test (verification itself still never
  publishes; the explicit Super Admin publish POST now bypasses).

## Validation

- Gated publication tests on disposable PostgreSQL: **40 passed**.
- Full backend suite (gated): **703 passed, 15 skipped, 0 failed**.
- Frontend lint: pre-existing warnings only. Frontend build: OK.
- Migration 24 applied to production via the project database connection:
  constraint count 1 → 0; published count 0 before and after; IN status
  counts unchanged (verified 1,274 / pending 756).

## Hosted verification (read-only; no publish call made)

After push `ebcc1b4`, a single Super Admin login observed the new backend
on the first poll:

- `GET /api/admin/publication/medicines?jurisdiction=IN&published=false&limit=1`:
  `super_admin_bypass: true`, `eligible: false`, blocked gates
  `[source_verification, clinical_verification, regulatory_status,
  repository_gates]` for the sampled record.
- Eligibility detail as Super Admin: `super_admin_bypass: true`.
- Eligibility detail as Data Reviewer: `super_admin_bypass: false`.
- Deployed frontend bundle (`index-QOQPJWh1.js`) contains the bypass UI
  strings ("Publish with Super Admin bypass", "Super Admin bypass
  available").
- Published medicines after verification: **0**. The bypass capability is
  live for the Super Admin account; no medicine was published to prove it.

## Boundaries held

- Bypass authority comes only from the server-side session role; forged
  client fields remain ignored (existing test coverage).
- Non-Super-Admin publication behaviour is byte-for-byte the prior gate
  behaviour (422 on any blocked gate, no partial writes).
- Retrieval, claims verification, licence scopes, and jurisdiction rules
  are untouched. A bypass publication records what was bypassed in both
  append-only audit trails under the Super Admin's own account.
