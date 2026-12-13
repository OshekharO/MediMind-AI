# Phase 4.21 — Clinical Evidence Acquisition Foundation & Provenance Hardening

**Date:** 2026-12-13
**Verdict:** **COMPLETE (foundation).** Provenance is now reproducible and
persisted for all 2,030 staged identities; the identity-quality remediation
queue is loaded; acquisition is licence/jurisdiction-gated in code. No
clinical document was acquired, no claim created, nothing verified or
published. **Published clinical claims: 0.**
**Scope:** global product (owner direction, Phase 4.20) — jurisdictions are
handled per-market with true labelling, never rewritten to another market.

## 1. Baseline verification (preserved §1)

Verified read-only before changes and again after every production gate:

| Measure | Before | After |
|---|---|---|
| Medicine identities | 2,030 | 2,030 (unchanged rows) |
| `pending_review` + unpublished | 2,030 | 2,030 |
| Published / verified medicines | 0 / 0 | 0 / 0 |
| Clinical claims (total / verified) | 0 / 0 | 0 / 0 |
| Ingredient links with strength | 38/38 | 38/38 |
| Source rows quarantined (4.19) / excluded non-medicines | 71 / 10 | unchanged (historical) |
| Licence decisions | 159 rows, 154 latest-per-scope `permitted` | unchanged |
| Medicine audit log | 2,068 (2,030 staged + 38 updated) | unchanged |
| Migrations applied | 20 | 21 (this phase, additive) |

## 2. Schema and migration changes

Migration 21 `20261212300000_phase421_provenance_hardening.sql`
(SHA-256 prefix `a0b7807b9960b457…`), applied to production via Supabase
CLI (`db push --remote`, 1 migration) after a rolled-back probe on the
production database proved syntax, trigger behaviour, and queue inserts.
Manifest checker updated and passing (21 migrations). The disposable
rehearsal script’s migration list was updated; the rehearsal itself was
not re-run (Docker unavailable in this environment) — the rolled-back
production probe plus the CLI apply are the executed evidence.

Additive only — no existing column altered or removed:

- `medicine_sources`: `source_id` (FK → `sources`), `artifact_id` (FK →
  `evidence_artifacts`, restrict), `parser_name`, `parser_version`,
  `extraction_run_id`, `ingestion_run_id` (FK), `source_row_hash`
  (64-hex check), `original_text`, `normalized_text`, `extracted_at`,
  `licence_decision_id` (FK), `provenance_schema_version`,
  `provenance_status` (`current` | `legacy_unavailable` |
  `replayed_backfill`, default `legacy_unavailable`).
- Immutability trigger: once set, `original_text`, `source_row_hash`,
  `artifact_id`, `parser_name`, `parser_version`, `extraction_run_id`
  cannot be rewritten to a different value; first fill from NULL (the
  backfill) stays legal. Probe-verified live in production.
- `medicine_claims`: `evidence_locator`, `document_sha256` (64-hex),
  `parser_name`, `parser_version`, `extraction_run_id`,
  `evidence_classification` (`direct_extraction` |
  `manual_transcription` | `corroborated_correction`). The Phase 2.1
  claim-type check is untouched — dosage remains unrepresentable.
- `identity_quality_issues` + append-only `identity_quality_issue_events`
  (RLS on, service-role only), status starting at `open`.

Rollback/recovery is documented in the migration header: additive shape
keeps the prior application working; supported back-out is restore from
pre-migration backup/PITR (last-resort object removal in one transaction);
never rewrite staged identity rows to undo provenance.

## 3. Provenance gaps closed and remaining

Closed for all 2,030 legacy rows (status `replayed_backfill`):
artifact FK, registered `source_id='pib_pmbjp'`, parser identity
(`pib_annexure`/`1.1.0` — the identity stamped by `provenance.py`, whose
code is unchanged since Phase 4.12, i.e. in effect for the 4.19 run;
verified via git history), deterministic `source_row_hash`, lossless
`original_text` from the SHA-256-pinned PDF replay, `normalized_text`
(canonical form), `ingestion_run_id` (the single Phase 4.19 run), and the
licence decision in effect at staging (latest `identity_only` permitted
decision at run start). Backfill: `scripts/backfill_provenance.py`
(dry-run default, guarded single-transaction write, 2,030/2,030 matched,
0 unmatched; summary in `backend/var/phase421_backfill_report.json`).

Remaining (honest NULLs, **not** fabricated): the original 4.19
`extraction_run_id` and per-row `extracted_at` were never persisted and
are unrecoverable — both stay NULL under `replayed_backfill`. Staging
timestamps remain available via `created_at`/`ingestion_runs`. From this
phase on, the staging path persists the full block (`current` status):
validator maps the adapter `extraction` block, `stage_record` writes it,
and claims carry evidence fields (below).

## 4. Identity-quality review queue (§3)

Loaded by `scripts/populate_identity_quality_queue.py` (dry-run default,
idempotent on `issue_key`, one `created` event per issue, actor
`phase421-queue-population`). **1,021 issues, all `open`, zero medicine
rows altered:**

| Category | Count | Severity |
|---|---|---|
| `missing_ingredient_decomposition` | 664 | low |
| `unbalanced_parenthesis` | 156 | medium |
| `missing_form` | 135 | medium |
| `missing_strength` | 62 | high |
| `formless_twin` | 4 (Cefoperazone pair + Ceftriaxone pair) | high |

Each issue carries stable `issue_key` (`phase421-<S.No.>-<category>`),
medicine + source-row references, evidence text snapshot, exact source
locator, and a supported proposed action (reviewer guidance only — no
invented ingredients/strengths/forms/routes). DB queue only this phase;
no admin UI was built.

## 5. Source acquisition coverage by jurisdiction (§4)

Foundation implemented in `backend/app/ingestion/acquisition.py` (pure
evaluation, **no fetching performed in this phase**):

- **IN:** registry sources gate on usage + exact latest `permitted`
  decision for the requested scope (`store`/`extract`);
  `cdsco_manual` flagged manual-only (attestation path); NFI/manufacturer
  labels remain permission-required with structured/manual supply only.
- **US:** DailyMed declared (`dailymed_spl`, jurisdiction US); SPL
  document identity requires setid + version + effective date + https URL
  (`dailymed_document_identity`). The Phase 2.2 SPL adapter already maps
  the six claim types and deliberately skips the dosage section.
- **EU:** EMA product-information identity requires the exact SmPC
  document (product, document type `smpc`, version, https URL) —
  a product page alone blocks acquisition, honestly recorded
  (`ema_document_not_smpc` etc.). No EMA SmPC adapter/corpus exists yet.
- **GLOBAL:** WHO remains `GLOBAL`; any attempt to acquire it as `IN`
  blocks on `jurisdiction_mismatch` and the jurisdiction is never rewritten.

Excluded sources (`cdsco_sugam_web`, `mohfw_stg` by registry usage) block
acquisition unconditionally, even with a `permitted` decision. No CAPTCHA/
auth bypass exists or was added; no excluded source was collected.

## 6. Licence and governance enforcement results

154 latest-per-scope licence decisions unchanged (159 total rows);
identity staging still requires exact `permitted` for `identity_only`
(unchanged gate). Acquisition evaluation tested for: excluded sources
blocked despite permitted; `permitted_with_restrictions` / `deferred` /
`not_permitted` / missing all block permission-required acquisition;
exact `permitted` allows `store` and `extract`; unknown source and bad
scope block; jurisdiction mismatch blocks without rewriting. Foreign
evidence (US) stages with `regulatory_status='unknown'` and its true
jurisdiction — never Indian approval.

## 7. Evidence-to-claim traceability demonstration (synthetic only)

Clearly-labelled synthetic fixtures (in-memory client + pre-existing
`SPL_XML` test fixture; nothing synthetic touches production):

- A synthetic claim carrying locator, document SHA-256, parser identity,
  extraction run ID and `direct_extraction` classification persists all
  fields verbatim and remains `pending_review`/unverified/unpublished.
- DailyMed demo: synthetic SPL yields exactly indication/side_effect/
  storage claims with locators `SPL section LOINC 34067-9`, `34084-4`,
  `44425-7`; the dosage section (34068-7) produces **no** claim.
- DailyMed adapter now stamps `evidence_locator` +
  `direct_extraction`; CDSCO manual adapter stamps
  `manual_transcription` (+ operator locator when supplied, never invented).
- Conflicting synthetic claims coexist as pending/unresolved — neither
  auto-verified, medicine stays unpublished.

## 8. Dosage and publishing safety-gate results

Dosage claim type rejected at validation (with or without evidence
fields); migration adds no dosage type; all six permitted types accepted;
unknown evidence classification (`model_generated`) rejected. No code path
in this phase verifies or publishes anything; identity staging still
forces pending/unpublished and unverified sources/claims. Emergency/
dosage-refusal/diagnosis-refusal chatbot behaviour untouched (full suite
green, §9).

## 9. Test results and regression results

- New `backend/tests/test_phase421_provenance.py`: **30 passed** —
  provenance persistence/legacy honesty, malformed-hash rejection, hash
  drift detection, migration intent (immutability/queue, no dosage),
  acquisition gates (excluded/licence/jurisdiction/manual/EMA/DailyMed
  identity), foreign≠Indian approval, six claim types, dosage impossible,
  unknown classification rejected, conflicts unresolved, synthetic
  DailyMed traceability demo.
- Focused adjacent suites (420 identity audit, ingestion, provenance,
  adapters, staging gate, source registry, India adapters): **125 passed**
  in the combined focused run.
- Full backend suite: **440 passed, 125 skipped** (env-gated live-DB
  suites), 0 failures.
- `check_migration_manifest.py`: **PASS (21 migrations)**.

## 10. Production changes vs local work

Production (this phase, explicitly): migration 21 applied (additive
columns/tables + trigger); provenance backfill updated provenance columns
on 2,030 `medicine_sources` rows only (identity fields untouched);
1,021 queue issues + 1,021 created events inserted. Licence decisions,
identities, ingredient links, claims (0), review queue/decisions, and
audit history unchanged (verified §1 table).

Local/code: provenance persistence through validator/repository/adapters,
`acquisition.py`, backfill + queue scripts, manifest/rehearsal updates,
tests, and this report. No deployment change was needed (backend code
deploys from `main` via the existing Render pipeline; no env/config
change). The disposable rehearsal was not re-run (Docker unavailable);
mitigation was the rolled-back production probe + CLI apply + post-gate
verification.

## 11. Remaining blockers and recommended next step

1. Original 4.19 extraction run IDs/timestamps are unrecoverable (NULL,
   accepted); future staging now persists them (`current`).
2. No claim-bearing corpus acquired in any market; licence *evidence
   files* for the owner-asserted grant are still not in-repo — obtain
   per-source evidence before any acquisition (IN: NFI/manufacturer;
   EU: EMA SmPC supply + adapter; US: DailyMed adapter ready).
3. Queue has no admin UI yet — reviewer workflow for the 1,021 issues
   (status transitions already audited in DB) is the natural next build,
   alongside identity verification of the 2,030 staged records.
4. Schema/pipeline readiness must not be mistaken for clinical readiness:
   claims remain 0 and must stay 0 until a licensed corpus, per-claim
   provenance, and Clinical Reviewer verification exist per jurisdiction.

Recommended next step: a gated identity-verification phase that works the
queue (twins/high-severity first) and verifies a sample of identities —
still without publishing — before any clinical acquisition pilot.
