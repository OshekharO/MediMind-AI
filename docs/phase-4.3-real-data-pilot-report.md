# Phase 4.3 — Real Data Pilot Report

Status: **BLOCKED for real-data validation; disposable-environment pilot
demonstrated.** No operator-supplied PIB/NPPA document exists anywhere in
the repository or local temp workspace (searched 2026-12-12: repo tree,
`*.pdf`/`*.xlsx`/`*annexure*`/`*nppa*`/`*pmbi*` globs, temp kilo dir — no
matches). Per the phase rules, no replacement records were invented and
nothing was downloaded. What follows separates (a) the pre-pilot audit,
(b) the blocked real-data item, and (c) the disposable demonstration that
was executed instead, with synthetic fixtures explicitly labelled.

## 1. Pre-pilot audit findings

| Area | Finding | Action |
|---|---|---|
| Registry/eligibility | 16 sources declared; permission-required refuse without evidence; excluded hard-refuse. PIB/NPPA `supported` relies on reviewer confirming policy applicability per document | No change; operational checklist in operations doc |
| Duplicate detection | `find_duplicate` fails open (returns None) on DB error. Backstop: DB unique index `medicines_identity_unique(normalized_name, strength_normalized, dosage_form_normalized, route_normalized, country_code)` (Phase 2.2) — a raced duplicate insert fails at staging and is counted rejected, never silently merged | Documented; no schema change |
| Parser: `w/v` concentration tokens | `"Examplemycin 5% w/v Suspension"` would have staged name `"Examplemycin w/v"` | **Fixed**: w/v, w/w, v/v tokens stripped from name part (test-pinned) |
| Parser: multi-column PDF lines | Pipe-delimited lines could stage polluted names (e.g. `"… Tablet \| Generic"`) | **Fixed**: pipe lines quarantine with explicit reason |
| Parser: wrapped-line fragments | Fragment `"mg Tablet"` could stage as a medicine named "mg" | **Fixed**: names <3 chars or unit/form words quarantine as fragments |
| Rollback | `rollback_run` unpublishes only that run's published medicines (via `staged` audit rows); staged-unpublished records remain pending by design; nothing is deleted | Verified at SQL level (below) and CLI level; documented |
| Audit | `stage_record` writes `staged` audit with `ingestion_run_id`, source/claim counts; licence/verify/publish/rollback all audited (existing suite) | Verified in harness (audit actions listed) |
| Hashing/provenance | Whole-file SHA-256 stamped on every source row; `source_url` defaults to publisher homepage if operator omits `--source-url` (provenance weaker) | Operational rule: always pass document URL (operations doc); adapter emits `unknown` licence regardless |
| CLI errors | Pipeline `RuntimeError` (e.g. DB down mid-run) escaped as traceback | **Fixed**: caught, exit 1 with JSON-side error |
| Changed source versions | Re-ingesting a changed file skips existing identities as duplicates; the new document is *not* attached to existing medicines (provenance of corroboration not recorded) | Documented limitation; new/changed identities stage normally (harness v2) |
| Tests/docs | 244 backend tests green pre-hardening; Phase 4.2 docs accurate to code except the three parser items above | Hardening + tests added this phase |

No issue found that would corrupt or silently mis-associate records:
worst case under parser failure is quarantine (visible) or a pending_review
record a human must verify field-by-field. Nothing auto-publishes.

## 2. Real source documents — blocked

Required before any real ingestion: operator-supplied PIB PMBJP annexure
and NPPA list/order files with (per document) original URL/identifier,
publication/effective date, data version, jurisdiction IN, SHA-256, and
eligibility confirmation under PIB/NPPA policies. **None were available.**
Consequently: zero real medicine identities were extracted, zero real
fields were manually verified, and extraction accuracy against real PIB/
NPPA layouts remains unproven. The runbook to unblock is in
`phase-4.3-ingestion-operations.md` §2.

## 3. Disposable-environment demonstration (synthetic fixtures)

Two disposable environments were exercised. All names are invented
structural fixtures (Examplecin, Examplemycin, Examplolol, Examplexine,
ExampleTablet); no fixture value is a medicine fact.

### 3.1 Disposable PostgreSQL rehearsal (real migrations, vanilla PG 16)

`scripts/rehearse_postgres.py` against a throwaway Docker `postgres:16`
container (removed afterwards): **53/53 checks passed**, including
`rollback-scoped-to-run: PASS (rolled=[...], preexisting_published=True)` —
rolling back one run left a pre-existing published record untouched —
plus RLS checks (anon/authenticated denied, service-role scoped) and the
synthetic end-to-end review flow at SQL level.

### 3.2 CLI harness on in-memory disposable store

Fixture files (temp dir, deleted after reporting):
`pmbi_v1.csv` SHA-256 `CD1D1B6C…9683F`, `pmbi_v2.csv` `20EADA38…374123`,
`pib_annexure.txt` `326B5810…7AFEFA68B269AF566F65` (full hashes in
operations doc evidence note; truncated here for readability — the stored
per-source hashes in a real run are appended to every source row).

Sequence and results:

1. **Pre-existing record** staged via pipeline (1 medicine) — the record
   rollback must not touch.
2. **Preview PMBI v1** (4 rows incl. 1 seeded ambiguous-strength row):
   3 valid, 1 quarantined (`ambiguous strength (number without unit)`),
   quarantine rate 25% → 5% gate correctly **False**.
3. **Preview PIB txt** (3 lines): 2 valid (incl. `5% w/v` parsed to name
   without token pollution), 1 quarantined (pipe-delimited multi-column
   line), gate False as designed.
4. **Run PMBI v1**: staged 3, rejected 0, duplicates 0. Audit log gained
   `staged` rows (4 total incl. pre-existing). All pilot medicines:
   `country_code=IN`, `verification_status=pending_review`,
   `is_published=false`, licence `unknown`, zero adapter-emitted claims.
5. **Duplicate re-ingestion** of identical v1: staged 0, duplicates 3.
6. **Changed version v2** (same 3 + 1 new identity): staged 1 new,
   duplicates 3 — existing records untouched, new identity staged pending.
7. **Rollback of v1 run**: `rolled_back_publications=0` (nothing was ever
   published), run status `rolled_back`, medicine count unchanged (5),
   **pre-existing record byte-identical** before/after.
8. **Final reconciliation**: 5 medicines (1 pre-existing + 4 pilot:
   Examplecin, Examplemycin, Examplolol, Examplexine), all IN /
   pending_review / unpublished; 5 source rows (whole-file hashes);
   4 ingestion runs with correct staged/duplicate counts
   (pre-existing fixture run: staged 1; v1: rolled_back, staged 3;
   v1-rerun: duplicates 3; v2: staged 1, duplicates 3); audit actions
   all `staged` (×5). Store claim rows belong solely to the pre-existing
   fixture record; pilot adapters emit `claims=[]` (test-pinned).

## 4. Sample extraction results (fixture fields, programmatically verified)

| Input string | generic_name | strength | dosage_form | Outcome |
|---|---|---|---|---|
| `Examplecin 250 mg Tablet` | Examplecin | 250 mg | Tablet | Staged |
| `Examplemycin 5 ml Syrup` | Examplemycin | 5 ml | Syrup | Staged |
| `Examplolol 10 mg Tablet` | Examplolol | 10 mg | Tablet | Staged |
| `Examplemycin 250 Tablet` | — | — | — | Quarantined: ambiguous strength |
| `Examplemycin 5% w/v Suspension` | Examplemycin | 5% | Suspension | Valid (preview) |
| `Examplecin 250 mg Tablet \| Generic` | — | — | — | Quarantined: multi-column line |
| `Examplexine 20 mg Capsule` (v2 only) | Examplexine | 20 mg | Capsule | Staged on version change |

Field comparison was against the fixture inputs themselves (expected vs
parsed, asserted in tests) — this is **not** the 100% manual
field-verification against original government documents that the real
pilot still requires.

## 5. Conclusion

Framework behaviour on disposable stores is correct and safe (stage-only,
idempotent, rollback-scoped, provenance-hashed, jurisdiction-forced).
**Real-data validation remains blocked** solely on operator-supplied
documents. No production staging is recommended or performed until §2's
inputs exist and the operations runbook is executed against them.
