# Phase 4.2 — Data Quality Report

Status: 2026-12-12, local implementation verification. No real pilot data
was ingested in this phase (no licensed source file was supplied); the one
demonstration used invented structural fixture names in a disposable
in-memory store. Counts below therefore describe framework behaviour, not
medicine data quality in production.

## Automated checks implemented

| Area | Check | Where enforced |
|---|---|---|
| Missing medicine name | Row quarantined (`missing generic name`) | Adapters |
| Invalid/ambiguous strength | Bare number without unit quarantines; unit-bearing strengths normalized by existing key logic | `parse_generic_string`, validator |
| Malformed ingredients | Non-object/blank ingredient entries rejected by validator | Existing validator |
| Unsupported formulation | Unknown form suffixes simply not extracted (name kept); never invented | `parse_generic_string` |
| Incorrect jurisdiction | Forced IN on medicine/sources/claims in every adapter; structured input claiming US is overridden to IN | Adapters |
| Duplicate identities | In-file duplicates quarantined; cross-run duplicates skipped + counted by pipeline | Adapters, pipeline |
| Ambiguous brand mappings | Brands only staged from structured/manual records as transcribed; identity lists never invent brands | Adapters |
| Conflicting records | Pipeline conflict report (text + jurisdiction mismatch), records never overwritten | Existing pipeline |
| Invalid dates | Validator ISO checks on accessed/effective dates | Existing validator |
| Missing provenance | https URL required; hash stamped; validator requires ≥1 source | Adapters, validator |
| Source eligibility violations | Registry usage gate before parsing (evidence for permission-required; hard refuse for excluded) | `source_registry.eligibility` |
| Extraction failures | PDF/JSON/CSV errors become quarantine/report entries, never tracebacks to operators | Adapters, CLI |

## Pilot quality gates and current status

| Gate | Target | Status |
|---|---|---|
| Manual verification of pilot records | 100% of staged pilot identities checked in dossier | **Pending real pilot** (no licensed file supplied yet); mechanism ready (review CLI dossier) |
| No silent data loss | Every non-record row appears in quarantine/rejections with a reason | **Demonstrated**: fixture run quarantined the ambiguous-strength row with reason; strict preview reports counts |
| No fabricated values | No inference of strength/form/route/ingredients/brands | **Demonstrated** by tests (combo opaque, bare-number quarantine, MRP/price discarded) |
| Quarantine rate ≤5% | Gate computed on every preview/run; `--strict` exits 1 when breached | **Demonstrated**: clean fixtures pass; the 1-of-3 bad fixture correctly failed the gate |
| No unverified clinical claims publishable | Existing publish gates | **Demonstrated**: run staged `pending_review`/unpublished; full suite pins publish refusal without verified permitted claims |

## Test evidence (2026-12-12)

- New: `test_india_adapters.py` + `test_india_cli.py` — **19 passed**
  (eligibility incl. excluded sources, hashing, PMBI/PIB/NPPA/structured/
  NLEM/CDSCO-manual parsing, XLSX, quarantine reasons, in-file duplicates,
  dosage-claim quarantine, forced IN, CLI register/preview/run/status/
  report/rollback/review-list, operator requirement, idempotent re-run).
- Full backend suite: **244 passed, 15 skipped** (baseline 225 passed;
  +19 new; skips are pre-existing env-gated integration tests).
- Frontend: lint pass, build pass, Playwright **9/9** (no frontend changes).
- Structural pilot demonstration (temp dir, in-memory store, invented
  names): PMBI-CSV preview 2 valid / 1 quarantined (gate False as designed);
  PIB-TXT 2 valid; NPPA-CSV 1 valid with price discarded; run staged 2
  (`pending_review`, unpublished, IN); identical re-run 0 staged /
  2 duplicates. Temporary demo files deleted afterwards.

## Data-quality assessment

The framework's quality posture is conservative by construction: it would
rather quarantine a row than guess a strength, split a combination, or
accept a document without licence evidence. Expected real-world friction
at pilot time is PDF layout variance (PIB annexures, NPPA tables), which
the quarantine gate is designed to surface quantitatively before any
record is reviewed. No quality claim is made about medicine coverage:
until licensed files are ingested and human-verified, the IN dataset
remains empty and chat answers remain honest placeholders.
