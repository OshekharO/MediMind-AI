# Phase 4.7 — Production Readiness

Date: 2026-12-12. **Verdict: NO-GO for production cutover in this phase by
design (strict local-only restriction) — but the foundation is technically
ready for an approved, staged go-live.** The Phase 4.7 brief forbids
production operations, so this readiness is documentary: everything needed
is implemented and tested locally; nothing below has been executed against
production.

## Acceptance criteria checklist

| Criterion | Status |
| --- | --- |
| Custom server-side sessions, no JWT | ✅ Implemented + tested (rotation, expiry, revocation, malformed rejection) |
| Secure across Cloudflare Pages + Render | ✅ Config prepared: exact-origin credentialed CORS, Secure/HttpOnly/SameSite cookie rules enforced at startup; deploy-time `/admin` fallback verification still required (see blockers) |
| Every protected endpoint enforces backend authorization | ✅ Permission dependencies on all 8 protected routes; deny-by-default; denials audited |
| All five roles have tested permissions | ✅ Exact role×permission matrix asserted via `/me` and `/roles`; endpoint probes per role |
| Controlled provisioning | ✅ Invitation-only (+ explicit bootstrap CLI); no public registration; no default credentials |
| Audit events recorded | ✅ 14 event types, DB-append-only, secret-free (tested) |
| Medicine safety/retrieval unchanged | ✅ 287 backend tests, 60/60 rehearsal, benchmark clean, Playwright 11/11 |
| No production operation occurred | ✅ Migration unapplied; no deploy/commit/push; disposable DBs only (one read-only failed query against absent tables — see security review) |

## Remaining blockers (before any production use)

1. **Explicit approval + backup + credential rotation** (carried from
   Phase 3/4.6: rotate the previously pasted Supabase DB password; fresh
   backup before migration).
2. **Apply migration 13 to production** and extend
   `scripts/production_preflight.sql` to assert admin tables/RLS; re-run
   manifest checker against remote list (expect 13/13 after push).
3. **`/admin` SPA fallback verification** on Cloudflare Pages (add
   `_redirects` only if direct navigation 404s — approval-gated).
4. **Benchmark Argon2id latency** on the Render instance size; tune if
   login p95 unacceptable (parameters are env-independent constants today).
5. **Bootstrap the first Super Admin** via the CLI (operator action; never
   in runtime env), then invite real reviewers — delivery channel for raw
   invitation tokens must be chosen by the operator (no mailer exists).
6. **Reverse-proxy rate limiting** recommended as defense-in-depth behind
   the DB-backed limiter.
7. Phase 4.6's human queue is still 596/596 pending — Phase 4.8 dashboard
   must consume the seeded permissions (`review.identity.decide`, etc.)
   through the same dependencies before any review decision goes online.

## Exact next phase recommendation

**Phase 4.8 — Admin dashboard modules on the Phase 4.7 foundation
(local first):** wire the existing Phase 4.6 review queue into authenticated
endpoints (`records.view`/`evidence.view`/`review.identity.decide` for Data
Reviewers, `review.claims.verify` for Clinical Reviewers, `review.publish`
for Publishers behind the existing publish gates, `sources.manage` registry
views, `audit.view` log viewer, `admin.users.manage` account screens),
reusing `AdminAuthService` actors for the JSONL decision audit trail.
Production migration/bootstrap/deploy remain a separate approved cutover
following the sequence in `phase-4.7-deployment-configuration.md`.
