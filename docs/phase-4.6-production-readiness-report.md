# Phase 4.6 — Production Readiness Report

Date: 2026-12-12. **Verdict: NO-GO for production staging. GO for a human
reviewer session using the Phase 4.6 workflow.**

Nothing in Phase 4.6 touched production: no writes, no ingestion run against
the hosted database, no deploy, no commit/push. Production still holds the
12-migration schema with zero medicines (verified Phase 3.3), so medicine
answers remain honest placeholders — correct fail-closed behaviour.

## What Phase 4.6 delivered

- Auditable human-review workflow (`review_queue.py` + `phase46_review.py`):
  596 review items built from the real Phase 4.5 queue, append-only JSONL
  decisions requiring real reviewer name + reason + timestamp.
- Automated evidence QA: 224/224 checks passed against preserved documents.
- Atomic, idempotent, provenance-appending apply path for approved Indian
  proposals — proven inert with zero decisions (`no_changes`, 32 not approved).
- Tests: 10 new workflow/CLI tests; regression suites all green (backend
  272 passed, PG rehearsal 53/53, benchmark clean, frontend PASS, Playwright 9/9).

## Blockers to production staging (unchanged in kind, now precisely scoped)

1. **Zero human decisions.** 596 items pending: 32 proposals, 536 conflicts,
   11 duplicate groups, 10 non-medicine candidates, 7 unresolved groups.
   A named reviewer must work the queue (proposals and tier-1 conflicts
   first). Automated QA passing is not approval.
2. **Licence decisions still pending** per source (PIB reuse basis to confirm
   with reviewer; NLEM/Gujarat/Delhi/NHSRC classifications; CDSCO and
   manufacturer permissions). Staged sources carry `licence_status: unknown`
   until recorded.
3. **DB-level identity correction does not exist.** Phase 4.6 applies
   approved proposals to staging-dict records only. The repository has no
   medicine identity-field update/correction service (only `correct_claim`
   for claims). Applying approvals to already-staged rows needs a separately
   approved service/migration design — do not improvise it.
4. **Production reviewer authentication not implemented.** Env-var reviewer
   identity is an operator assertion, not authentication; review endpoints
   must not be network-exposed until Supabase Auth JWT (actor from verified
   `sub`) is enforced (already the design for service-layer review, but the
   ingestion-side workflow has no HTTP surface at all — keep it that way
   until auth exists).
5. **Operational follow-ups still open:** rotate the previously pasted
   Supabase DB password and any shared-looking local `.env` credentials;
   verify backup/PITR status and take a fresh backup before first ingestion;
   verify runtime deployment of emergency-fix commit `e5c3cbd` (production
   showed the standalone-`emergency` bug at release-review time);
   reapply/commit/deploy sanitized SQLSTATE health diagnostics only under
   separate approval.
6. **Data completeness:** 1143 unresolved entries and 536 conflicts mean most
   records are identity-only at best. Publication additionally requires the
   existing gates (verified source, ≥1 verified claim, no undecided claims,
   jurisdiction match) — Phase 4.6 deliberately cannot satisfy those.

## Exact next phase

**Phase 4.7 — Human reviewer session + licence decisions (operator-led).**
A real reviewer works `backend/var/review/review_items.json` with
`phase46_review.py decide …` (name + reason per item), starting with the 32
proposals, then tier-1 conflicts (210), duplicate groups, and non-medicine
candidates (NONMED-05 before DUP-05). In parallel the operator records
per-source licence decisions. Only after decisions exist does
`apply-preview` produce changed records; staging any of them to the hosted
database still requires explicit approval, a fresh backup, and the
identity-correction design in blocker 3.

Until then: production stays read-only and empty-by-design, and no automated
finding may be presented as human approval.
