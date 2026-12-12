# Phase 4.6 — Data Quality Report

Date: 2026-12-12. All figures from live runs this phase (not carried over).

## Review-queue integrity (automated QA)

- Checks run: **224** (32 proposals × 7 checks: Indian evidence class,
  jurisdiction `IN`, HTTPS URL, locator present, SHA-256 format, SHA-256
  matches recomputed hash of the preserved PDF, original value still matches
  the adapter record).
- **Passed: 224 · Failed: 0.** Flagged `automated_qa_not_human_approval: true`.
- Records loaded for QA: 2040 (PIB adapter rebuild from the preserved
  annexure, SHA-256 `f54a140d…cdf9a08`).

## Decision-store integrity

- Queue built: 596 items (32 proposals, 536 conflicts, 11 duplicate groups,
  10 non-medicine, 7 unresolved groups).
- Decisions file initialized empty; status: 596 pending, 0 decided.
- Zero-decision apply preview: `no_changes`, 0 applied, 32 not approved —
  proving the apply path cannot mutate records without human approvals.
- Refusal path proven by CLI test: short reviewer name → exit 2, nothing
  appended. Empty reason and unlawful decision vocabulary likewise refused
  by `validate_decision` unit tests.

## Unresolved groups (informational, 7 groups / 1143 entries)

| Group | Reason | Entries |
| --- | --- | --- |
| UNRES-03 | `not_found_in_official_indian_sources` | 698 |
| UNRES-01 | `combination_not_found_in_official_indian_sources` | 328 |
| UNRES-07 | `salt_or_spelling_variant_only` | 84 |
| UNRES-06 | `parser_artifact_without_exact_official_match:suspect_tail_word:per` | 24 |
| UNRES-02 | `multiple_official_strength_candidates` | 5 |
| UNRES-04 | `official_candidates_carry_no_strength` | 3 |
| UNRES-05 | `parser_artifact_without_exact_official_match:suspect_tail_word:bottle` | 1 |

These stay unresolved by design: no majority choice, no merge by similar
names, no spelling overwrite. Each needs either better official evidence or
an explicit reviewer request-more-evidence/defer decision.

## Test and regression results (Phase 4.6)

| Suite | Result |
| --- | --- |
| New `test_review_queue.py` | 10 passed |
| Full backend suite | 272 passed, 15 skipped, 1 warning |
| PostgreSQL rehearsal (disposable PG16) | 53/53 checks passed |
| Identity benchmark (54 cases) | exact/identity 48, chat safety 6/6, false-positive 0/7, jurisdiction leakage 0/6, safety regressions 0 |
| Frontend lint + build | PASS |
| Playwright safety regression | 9 passed |

Safety behaviour is unchanged: emergency escalation (including standalone
"emergency"), overdose, dosage refusal, diagnosis refusal, and honest
fallback when no verified record exists all still pass. The 15 skipped tests
remain the env-gated disposable-Supabase suite (not run against hosted
disposable environment).

## Known quality caveats carried forward

- PIB assembly heuristics leave artifacts (`… per` tails: 24 unresolved);
  proposals exist only where official Indian evidence matches exactly.
- 536 conflict records and 1143 unresolved entries dwarf the 32 proposals —
  the dataset is corroborated for identity in 388/2040 records, not complete.
- Food/nutraceutical and device rows remain staged-pending until NONMED
  decisions are recorded.
- Manual verification of the PIB extraction remains a ~5% sample; automated
  page-match was 2040/2040 but that is not 100% human verification.
