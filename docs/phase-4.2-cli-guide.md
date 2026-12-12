# Phase 4.2 — Ingestion CLI Guide

Module: `python -m app.ingestion.cli` (run from `backend/` with the
backend virtual environment; uses the same Supabase service-role
configuration as the review CLI for `run`/`rollback`/`review list`).

## Environment

| Variable | Purpose |
|---|---|
| `MEDIMIND_OPERATOR_NAME` | Named operator recorded as `submitted_by` and in audit/report metadata. Required for `source register`, `ingest run`, `ingest rollback`. |
| `MEDIMIND_INGESTION_STATE_DIR` | Where run reports + licence registry live. Default `backend/var/ingestion/` (gitignored). |
| `MEDIMIND_REVIEWER_NAME` / `MEDIMIND_REVIEWER_ROLE` | Only for `review list` delegation (existing review identity rules). |
| `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` | Only for DB-backed commands (`ingest run`, `ingest rollback`, `review list`). `preview` works fully offline. |

All output is JSON on stdout; errors go to stderr. Exit codes: `0` success,
`2` usage/configuration (missing operator, unknown source, DB not configured,
missing report), `1` run completed with failures or `--strict` gate failure.

## Source commands

```powershell
python -m app.ingestion.cli source list
python -m app.ingestion.cli source inspect pmbi_products
# Record licence evidence once (e.g. PMBI mail-permission reference):
python -m app.ingestion.cli source register pmbi_products --evidence "PMBI permission email 2026-12-20, ref ..."
```

`source list` shows each source's usage classification and whether licence
evidence is registered. Permission-required sources refuse ingestion until
evidence exists either here or via `--licence-evidence` on the ingest command.

## Preview (dry run, no database writes)

```powershell
python -m app.ingestion.cli ingest preview --source pib_pmbjp --file C:\ops\annexure.pdf --strict
python -m app.ingestion.cli ingest preview --source pmbi_products --file C:\ops\products.csv
```

Preview parses, normalizes and validates every row, writes a JSON report
to the state dir, and prints counts: adapter valid/quarantined, validation
valid/rejected, licence-restricted, quarantine rate and the 5% gate verdict.
`--strict` exits 1 when the gate fails (target: investigate every quarantined
row before proceeding).

## Run (stage to database as pending_review)

```powershell
python -m app.ingestion.cli ingest run --source nppa_prices --file C:\ops\nppa.pdf `
  --source-url https://nppa.gov.in/... --effective-at 2026-12-01 --data-version 1
```

Staging goes through the existing pipeline: duplicates are skipped, claim
conflicts reported, records enter as `pending_review`/unpublished with
licence `unknown`. **Nothing is verified or published by ingestion.**
Re-running the same file is idempotent (duplicates only).

## Status, reports, rollback, review

```powershell
python -m app.ingestion.cli ingest status                 # list local run reports
python -m app.ingestion.cli ingest report 20261212T120000-ab12cd34
python -m app.ingestion.cli ingest rollback <run_id>      # unpublish a run's publications (existing gates/audit)
python -m app.ingestion.cli review list --jurisdiction IN # delegates to the review queue
```

Review decisions themselves stay in the existing review CLI
(`python -m app.review.cli ...`): verify source, set licence, verify claims,
verify medicine, publish, correct/supersede, rollback.

## Failure handling

- Licence refusal: report shows `license_restricted` with the policy reason;
  fix by supplying evidence/permission, never by editing code gates.
- Quarantined rows: report lists index + reason (missing name, ambiguous
  strength, duplicate-in-file, unsupported claim type, malformed document…).
  Fix the source file/parse, then re-preview. Quarantined rows are never
  partially staged.
- DB not configured: `run`/`rollback`/`review list` exit 2 before any write.
- Malformed PDF/JSON: single report-level error, zero records, no crash.
- Rollback safety: `ingest rollback` unpublishes exactly what the run
  published (nothing, unless a human later published staged records);
  unpublished staged records stay pending for normal review/rejection.

## Operational procedure for the first real pilot

1. Obtain files under licence (PIB/NPPA downloads; PMBI after mail permission).
2. `source register` any permission evidence; `ingest preview --strict` per file.
3. Investigate every quarantined row; confirm quarantine rate ≤5% or fix parsing.
4. On a disposable/local database first: `ingest run`, verify 100% of staged
   identities in review dossiers, re-run to prove idempotency, rerun the
   benchmark expecting honest placeholders (nothing published).
5. Only then, with operator approval: production staging. Publication still
   requires the pre-existing verified-claim/licence gates (Phase B).
