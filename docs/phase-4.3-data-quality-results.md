# Phase 4.3 — Data Quality Results

Status: 2026-12-12. Real PIB/NPPA documents were not available locally, so
real-data quality metrics do not yet exist. Results below come from
(a) the automated test suites and (b) the disposable demonstration with
labelled synthetic fixtures (invented names; see pilot report). Fixture
quarantine rates were seeded high on purpose to prove the gate fires;
they say nothing about real document layouts.

## Check-by-check results

| Check (phase requirement) | Method | Result |
|---|---|---|
| Duplicate medicine identities | In-file duplicate quarantine; cross-run pipeline dedupe; identical re-run | In-file duplicate row quarantined (test); re-run staged 0 / duplicates 3 (harness) |
| Similar names, different strengths | Identity key includes normalized strength (DB unique index + `find_duplicate`) | Suite-pinned behaviour; different strength = different identity (no merge path exists) |
| Combination medicines | `+` strings kept opaque, `ingredients=[]`, never split | Test-pinned (`Examplecin + Examplemycin` preserved verbatim) |
| Ambiguous pharmaceutical forms | Unknown suffixes not extracted; bare-number strengths quarantine | Harness: `Examplemycin 250 Tablet` quarantined with reason |
| Malformed rows | Blank names, invalid JSON/PDF, pipe-delimited lines | All quarantine/report, never crash (tests + harness pipe-line case) |
| Missing values | Missing generic → quarantine; missing strength/form → staged with nulls for human review (never inferred) | Test-pinned |
| Source conflicts | Pipeline conflict report on duplicate-with-different-claims; undecided claims block publish | Existing suite (review workflow 14 tests) |
| Repeated ingestion | Same file twice | Harness: staged 0, duplicates = row count |
| Changed source versions | v2 file (3 same + 1 new) | Harness: duplicates 3, staged 1 new; existing records untouched. Limitation: new document not attached as corroborating source to existing identities |
| Jurisdiction enforcement | Adapters force IN on medicine/sources/claims; structured US input overridden to IN (test) | Pass (tests + harness final state all IN) |
| Provenance preservation | Whole-file SHA-256 on every source row; publisher/URL/accessed/effective fields; licence starts `unknown` | Pass (tests assert hash + status); operator must pass document `--source-url` (homepage default otherwise) |
| Quarantine investigation | Every quarantined fixture row inspected | 2/2 seeded rows explained: ambiguous strength; multi-column pipe line. Both are parser-limitation quarantines, not data loss |
| Quarantine rate ≤5% | Preview computes rate + gate flag; `--strict` exits 1 | Gate correctly **failed** on seeded fixtures (25% PMBI, 33% PIB) — by design; real-document rate unknown until files supplied. Validation was never weakened to meet it; parser was hardened only to *classify* bad rows correctly |
| 100% manual field verification | Required vs original documents | **Not done — blocked** (no real documents). Fixture fields were verified programmatically against fixture inputs only |
| No fabricated values | No inference paths in adapters | Pass by construction + tests (w/v stripping, fragment guard added this phase) |
| No unverified clinical claims publishable | Publish gates (`_assert_publishable`) | Pass (suite + harness: everything pending/unpublished) |

## Regression results

- Backend full suite: **244 passed, 15 skipped** (includes 19 Phase 4.2
  India adapter/CLI tests and the 21 ingestion/review tests; skips are
  pre-existing env-gated disposable-Supabase integration tests).
- Frontend: lint pass, build pass, Playwright **9/9** — emergency
  escalation (incl. new standalone forms via local backend), overdose,
  dosage/diagnosis refusals, fail-closed medicine fallback all unchanged.
- Disposable PostgreSQL rehearsal: **53/53** (migrations, constraints,
  RLS, rollback-scoped-to-run with pre-existing published record intact).

## Assessment

Quality machinery behaves as designed on every path that could be
exercised without real documents. The open unknowns are exclusively
real-world layout questions: PIB annexure columnization/wrapping, NPPA
table geometry, and strength-string variants in the wild. The pilot
runbook (operations doc) measures them via the quarantine report on first
contact with real files, with the 5% gate as a stop-and-fix rule rather
than a target to game.
