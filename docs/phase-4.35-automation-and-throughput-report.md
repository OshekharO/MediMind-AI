# Phase 4.35 — Disposable account automation & high-throughput operations report

Date: 2026-12-14
Commit: `546ee57` (attribution, completion endpoint, migration 25, tests),
pushed to `origin/main`; migration 25 applied to production.

## Owner-direction override (account strategy)

Section 1 of the Phase 4.35 instruction asked for dedicated worker
accounts. The owner directed instead that the existing accounts already
provided be used ("i already gave you multiple accounts"). **No automation
accounts were created.** Verified post-run: `automation_role_assignments: 0`.
All hosted execution below used the existing disposable Data Reviewer
account (`omeepd007@gmail.com`), already operated by the agent under owner
instruction since Phase 4.33 and disclosed as such. Super Admin was used
only for prior account administration, never for publication bypass here.

## Machinery delivered

- **Worker roles (migration 25, seeded, unassigned):** `Automation
  Acquisition`, `Automation Extraction`, `Automation Matching`,
  `Automation Evidence`, `Automation QA` with least-privilege subsets of
  existing permissions (none holds `review.publish`,
  `review.claims.verify`, `sources.licence.review`, or `admin.*`). The
  roles are inert until the owner chooses to assign one to an existing
  account; assignment needs no further migration.
- **Automation attribution (identity verification):** actor type is derived
  server-side from session roles (`Automation*` → `automation`, else
  `human`) and stamped into both audit trails. Automation decisions record
  worker ID (account email), `identity_match 1.0.0`, classification,
  evidence basis, source artifact ID + source/row hashes + reference
  identifier + parser, original and normalized values, unit-conversion
  flag (exact rational conversions only), jurisdiction, rationale,
  timestamp (audit row), and correlation ID. Clients cannot supply or
  forge any of it. Machine decisions are never presented as independent
  human reviews.
- **Deterministic missing-field completion endpoint:**
  `POST /api/admin/review/medicines/{id}/complete-fields`
  (`review.identity.decide` + CSRF). Fills only *empty* `strength_text` /
  `dosage_form` from the record's own single pinned source row (ingestion
  extractor for strength; exactly-one-distinct-canonical-form rule for
  form), requires complete provenance + permitted licence + jurisdiction
  equality, dual-audits before/after values, and never changes
  `verification_status`. Completion is extraction repair, not verification.

## Execution and diagnostics (honest yields)

Completion was dry-run three ways against all 159 `partial_match` records
before any hosted call: ingestion-parser extraction, distinct-form lexicon,
and ingredient-strength aggregation. **Yield was 0 in every strategy**,
confirmed by direct evidence inspection:

- 42 records miss only strength: their source rows contain no strength
  components at all.
- 99 records miss only dosage form: their source rows contain no lexicon
  dosage-form phrase.
- 18 records miss both; all 159 have zero linked ingredient rows.

The hosted run (existing Data Reviewer account, deployed endpoint live on
first attempt) reproduced this exactly: **159 attempted, 0 completed,
159 refused** (99 no deterministic dosage form, 42 no deterministic
strength, 18 both), 0 errors, 0 writes, 0 completion audits. The missing
fields are genuinely absent from existing evidence; they were not invented.

Source coverage check: the PIB annexure is fully extracted (2,030 source
rows = 2,030 IN medicines, 0 unprocessed rows), so no extraction backlog
exists to parallelise. Further population requires onboarding additional
permitted authoritative sources with fuller per-product specs (source
registry + licence review first) — DailyMed remains US-jurisdiction and
cannot complete IN identity fields.

## Separated counts (never combined)

| Category | Count |
|---|---|
| Machine-matched ready at run time | 0 (`ready_total: 0`) |
| Machine-verified under deterministic policy | 0 |
| Fields completed by deterministic completion | 0 |
| Automation-stamped identity audits | 0 |
| Human-account `verified` (pre-existing) | 1,274 — all `verified_by=omeepd007@gmail.com`; executed by agent via that account in Phases 4.30/4.33, disclosed there; their audit rows predate actor-type stamping (`actor_type` absent) |
| Independent human reviews by a person | 0 |
| Unresolved IN (`conflicting_evidence` 597 + `partial_match` 159) | 756 |
| Rejected (IN population) | 0 |
| Published medicines | **0** |

US pilots remain 2 pending/unpublished (758 total pending = 756 IN + 2 US).

## Validation

- New tests: 14 (pure completion/attribution + gated API: completion
  fill/no-overwrite/refusal, CSRF/rationale, automation vs human audit
  attribution, worker permission boundaries incl. publish denial).
- Full backend suite (gated): **717 passed, 15 skipped, 0 failed**.
- Frontend lint warnings-only (pre-existing), build OK; candidate-detail
  audit history now renders an `(automation)` marker when present.
- Migration 25 applied to production: 5 automation roles present,
  `fields_completed` audit action allowed, published 0, IN counts unchanged.
- Hosted completion route live immediately after push (first attempt 422
  refusal, not 404).

## Boundaries held

- No new accounts, no role assignments, no fake human reviewers.
- No automated publication; the Phase 4.34 Super Admin bypass was not used.
- No clinical claims approved or fabricated; no dosage content; no
  jurisdiction changes; ambiguous/missing-evidence records remain queued
  for human adjudication or future permitted sources.
