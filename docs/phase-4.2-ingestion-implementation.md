# Phase 4.2 — Ingestion Implementation

Status: implemented locally (2026-12-12), uncommitted, not deployed. No
production database was contacted; no real source file was ingested; the
pilot demonstration used labelled structural fixtures with invented names
(Examplecin/Examplemycin) in a disposable in-memory store. Real pilot
records require operator-supplied licensed files (PIB/NPPA downloads).

## What was built

| Piece | File | Behaviour |
|---|---|---|
| Source registry + eligibility | `backend/app/ingestion/source_registry.py` | 16 declared sources with publisher, IN jurisdiction, formats, licence basis and usage (`supported` / `permission_required` / `manual_only` / `excluded`). Eligibility is checked before any parsing. |
| Document adapter framework | `backend/app/ingestion/document_adapters.py` | File-based adapters: SHA-256 of input bytes stamped on every source row; row-level quarantine with reasons; in-file duplicate quarantine; jurisdiction forced to IN; licence_status always starts `unknown`. |
| Operator CLI | `backend/app/ingestion/cli.py` | `source list/inspect/register`, `ingest preview/run/status/report/rollback`, `review list`. JSON stdout, named-operator attribution, local JSON run reports. |
| Dependencies | `backend/requirements.txt`, `requirements.txt` | Added `pypdf` (PDF text) and `openpyxl` (XLSX). No other dependency changes. |
| Operator state ignore | `.gitignore` | `backend/var/` (local reports + licence registry) untracked. |

Existing components reused unchanged: `IngestionPipeline` (stage/dedupe/
conflict reporting), validator (dosage-claim rejection retained),
normalizer, repository (staging, brands, publish gates, rollback_run),
review service/CLI, CDSCO manual adapter, DailyMed/RxNorm adapters.

## Workflow as implemented

```
choose source (registry) -> eligibility check (evidence if required)
-> operator-supplied file -> SHA-256 -> adapter extraction
-> parse_generic_string / structured mapping -> validator
-> quarantine (adapter errors + validation rejections, each with reason)
-> pipeline: duplicate detection + conflict report -> stage pending_review
-> human review (existing CLI) -> verify -> publish (existing gates only)
-> rollback via ingest rollback <run_id> (existing rollback_run)
```

## Key safety properties (all test-pinned)

- Preview never touches a database; run stages `pending_review`,
  `is_published=false`, licence `unknown` — publication still requires
  the pre-existing verified-claim + verified-source + licence-permitted
  gates. Identity-only records therefore remain unpublished by design.
- Permission-required sources (PMBI, NLEM, IPC, manufacturers) refuse to
  parse without recorded licence evidence (CLI flag or prior
  `source register` entry in the local registry file).
- Excluded sources (MoHFW STGs, CDSCO SUGAM web) always refuse.
- Dosage claim types are quarantined at adapter level and rejected by
  the validator; prices (MRP/ceiling) are parsed only to be discarded —
  no price field is written anywhere.
- Combination strings stay opaque (`Examplecin + Examplemycin`), never
  split; strengths without units quarantine as ambiguous.
- Re-running the same file stages 0 and reports duplicates (idempotent);
  rollback of a run that published nothing reports 0 and marks the run
  `rolled_back`.

## Migration assessment

**No migration.** The applied schema (medicines/brands/ingredients/
sources with hash+dates+licence, six claim types, identity mappings,
ingestion runs, audit) covers prevalence of needs; run-level content
hash and licence-history remain documented future options (Phase 4
architecture §8), neither required by this implementation. RLS, publish
gates and jurisdiction separation untouched, as verified by the full
suite (244 passed).

## Verification performed

- New tests: `test_india_adapters.py` (13) + `test_india_cli.py` (6).
- Full backend: **244 passed, 15 skipped** (baseline 225; +19 new).
- Frontend lint/build/Playwright 9/9: pass (no frontend changes).
- Pilot-format demonstration (temp dir, in-memory store, invented names):
  PMBI-CSV preview valid 2 / quarantined 1 (ambiguous-strength row
  correctly excluded, 5% gate flagged False); PIB-TXT preview valid 2;
  NPPA-CSV preview valid 1 (price discarded); run staged 2 as
  pending_review/unpublished; re-run reported 2 duplicates, 0 staged.
  These are structural demonstrations only — **zero real pilot records
  exist** until licensed source files are supplied.
