# Phase 4.5 — Production Readiness Report

## Recommendation: **NO-GO** for production staging (yet)

**GO** for: (a) a reviewer session over the 31-record proposal queue,
(b) licence decisions per source, (c) continued local enrichment.

This phase ran entirely locally: no production database connection,
writes, migrations, publishing, deployment, commit, or push. All
enrichment output lives in `backend/var/enrichment/` (gitignored)
and in the six Phase 4.5 documents.

## Why NO-GO for production staging now

1. **Enrichment yield is intentionally small.** Of 2,040 records,
   388 are officially corroborated and only 31 carry proposals
   (32 fields). 536 records have conflicts and 1,143 have unresolved
   items. Staging "enriched" data to production today would mostly
   stage the raw Phase 4.4 identities plus a handful of unreviewed
   proposals.
2. **Corroboration is not verification.** Publication requires
   verified sources *and* verified claims (existing gates, untouched).
   Identity-only sources (PIB/NLEM/NPPA/Gujarat) supply no claims, so
   even fully enriched identities could not legitimately publish
   without a separate verified-claims programme. Nothing may bypass
   that.
3. **Licence decisions outstanding.** PIB and NPPA staged licence
   status is `unknown` pending reviewer recording; NLEM staging is
   registry-blocked (permission evidence required, plus CDSCO
   reproduction caution from Phase 4 research); Gujarat/Delhi/NHSRC
   sources have no registry entry or licence classification.
4. **No human approvals exist.** Duplicate groups (11), non-medicine
   classifications (10), salt-variant records (84), and all 32
   proposals await named human decisions. The agent proposed; it did
   not approve.
5. **Manual verification depth is still ~5%** (Phase 4.4) plus this
   phase's evidence review. Wrapped-row artifacts and name-only
   injectables remain reviewer-visible by design.

## What is ready

- Deterministic, tested enrichment engine (`enrichment.py`, 16 new
  tests): parsers for three official Indian corpora (2,858
  formulations), exact-match-only proposals, six-class evidence with
  full provenance (URL/org/title/dates/locator/SHA-256/jurisdiction).
- Complete review queue for all 2,040 records with
  proposal/conflict/unresolved separation.
- International supplementary layer (WHO, EMA, US DailyMed, UK emc),
  jurisdiction-labelled, never applied to Indian fields; Canada DPD
  and CDSCO/IPC portals assessed and honestly recorded unavailable.
- Regression intact: backend **262 passed, 15 skipped**; PostgreSQL
  rehearsal **53/53**; frontend lint/build pass; Playwright **9/9**
  (emergency/overdose/dosage/diagnosis/fail-closed unchanged).

## Conditions to flip to GO (production staging of identity data)

1. Reviewer completes the queue session: approves/rejects the 32
   proposals, dispositions 11 duplicate groups and 10 non-medicine
   candidates, records name/date per decision.
2. Per-source licence decisions recorded in the review workflow for
   PIB and NPPA (and any newly registered source); NLEM remains
   blocked until permission evidence exists.
3. Approved corrections applied via `apply_proposals` into a
   disposable store and re-verified (idempotency + rollback tested
   again post-apply), with audit trail intact.
4. Fresh production backup taken; staging executed as
   `pending_review` only — still unpublished, still zero claims —
   followed by the Phase 4.3 SQL reconciliation queries.
5. Explicit operator approval for the production write window.

## Explicitly not recommended

- Bulk-importing CDSCO approvals by driving the JS portal, bulk
  PharmaSahiDaam querying, or any CAPTCHA/access-control workaround.
- Treating WHO/US/UK/EU presence as Indian approval, however strong
  the match.
- Publishing any identity from this programme without verified
  claims through the existing gates.
