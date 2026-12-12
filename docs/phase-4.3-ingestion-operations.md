# Phase 4.3 — Ingestion Operations (Pilot Runbook)

Status: prepared 2026-12-12. **Real pilot blocked**: no operator-supplied
PIB/NPPA documents were present. This runbook is the exact procedure to
execute when they are. Nothing in it contacts production until step 9,
which additionally requires explicit operator approval.

## 1. Pre-pilot audit (done, 2026-12-12)

Registry/eligibility, adapters, CLI, pipeline, duplicate detection
(fail-open probe backstopped by DB unique identity index incl.
`country_code`), rollback (unpublish-only, run-scoped, never deletes),
audit (`staged` rows carry run id), hashing (whole-file SHA-256 per
source row) — findings and fixes in the pilot report §1. Parser
hardening since Phase 4.2: `w/v` token stripping, pipe-delimited
multi-column quarantine, wrapped-fragment guard, CLI RuntimeError handling.

## 2. Document intake (per file, before any parsing)

Record in the run notes / CLI flags:

- Original source + publication/effective date (PIB release date /
  NPPA order date).
- Document URL (PIB release or NPPA page URL) — pass as `--source-url`;
  do not rely on the publisher-homepage default.
- SHA-256: computed by the adapter; cross-check with
  `Get-FileHash <file> -Algorithm SHA256`.
- Data version: `--data-version <int>`; jurisdiction: forced IN;
  eligibility: `pib_pmbjp`/`nppa_prices` supported under published
  policies (reviewer confirms PIB annexure applicability at licence
  decision time); PMBI CSV only after mail permission is documented.

## 3. Preview (offline, no writes)

```powershell
cd D:\MediMind-AI\backend
$env:MEDIMIND_OPERATOR_NAME = "<operator>"
python -m app.ingestion.cli ingest preview --source pib_pmbjp --file <annexure.pdf> --source-url <PIB release URL> --effective-at <yyyy-mm-dd> --strict
python -m app.ingestion.cli ingest preview --source nppa_prices --file <nppa_list.pdf> --source-url <NPPA URL> --effective-at <yyyy-mm-dd> --strict
```

Read the JSON report: valid/quarantined counts, every quarantine reason,
file SHA-256, gate verdict. **Stop conditions:** quarantine rate >5%
(investigate every row; fix parser or transcription, never weaken
validation), any licence restriction, any jurisdiction anomaly.

## 4. Disposable-database pilot (first real run)

Point the backend at a disposable Supabase/Postgres-backed environment
(never production). Recommended order:

```powershell
python -m app.ingestion.cli ingest run --source pib_pmbjp --file <annexure.pdf> --source-url <url> --effective-at <date>
python -m app.ingestion.cli ingest run --source nppa_prices --file <nppa.pdf> --source-url <url> --effective-at <date>
python -m app.ingestion.cli ingest status
python -m app.ingestion.cli review list --jurisdiction IN
```

Then, using the existing review CLI dossiers: manually verify **100% of
pilot fields** (name, strength, form, source reference, jurisdiction)
against the original documents; record ambiguities (route splits,
combination entries, salt wording) as review notes — never edit values
by inference; ambiguous rows stay quarantined or pending.

## 5. Idempotency and version-change checks

Re-run the identical files: expect `staged=0`, `duplicates=<valid rows>`.
When the next quarterly PIB annexure arrives: preview first (new hash),
run, expect duplicates for unchanged identities + staged only for new
ones, conflicts reported for changed claim texts (identity sources emit
no claims, so conflicts should be empty; any conflict = investigate).

## 6. Rollback rehearsal (disposable only)

```powershell
python -m app.ingestion.cli ingest rollback <run_id>
```

Expected: `rolled_back_publications=0` while nothing is published; run
status becomes `rolled_back`; staged records remain pending (rollback
unpublishes, never deletes); pre-existing records untouched — verify by
comparing medicine counts/ids before and after (pilot report §3.2 shows
the pattern, and the SQL rehearsal's `rollback-scoped-to-run` check
proves it with a published pre-existing record: 53/53).

## 7. Database reconciliation (disposable)

```sql
-- staged pilot medicines (expect pending_review, unpublished, IN)
select generic_name, strength_text, dosage_form, country_code,
       verification_status, is_published, data_version
from public.medicines where country_code = 'IN' order by generic_name;

-- provenance per medicine (expect 1 source row each, licence unknown,
-- hash = intake file hash, jurisdiction IN)
select m.generic_name, s.title, s.url, s.source_hash, s.licence_status,
       s.jurisdiction, s.accessed_at, s.effective_at
from public.medicine_sources s join public.medicines m on m.id = s.medicine_id
where m.country_code = 'IN';

-- runs + audit (expect staged actions carrying the pilot run ids)
select source_name, status, records_received, records_staged,
       records_rejected, records_duplicate from public.ingestion_runs order by created_at;
select action, count(*) from public.medicine_audit_log group by action;
```

(Adjust to the disposable project's actual staging schema/role access;
run only against the disposable target.)

## 8. Publication boundary

Identity-only pilot records **stay unpublished**: current gates require
≥1 verified claim on a verified, licence-permitted source. Do not add
claims from pricing/identity lists, do not bypass gates, do not publish.
Clinical-answer behaviour must remain the honest placeholder; rerun the
Phase 2.8 benchmark on the disposable DB to confirm fail-closed retrieval
with pilot data staged.

## 9. Production staging gate (not executed in Phase 4.3)

Requires all of: real-document pilot passed on disposable DB (100% field
verification, quarantine ≤5% or fully explained), licence decisions
recorded by reviewers, explicit operator approval naming the exact files
and hashes. Production run = §3–§4 commands against production config,
followed by `ingest status` reconciliation. Publication remains a
separate, later decision (Phase B claim licensing).

## Evidence note (Phase 4.3 demonstration hashes)

Disposable demonstration fixtures (synthetic, since deleted):
`pmbi_v1.csv` SHA-256 `CD1D1B6C8D380EF61ABA466E4744161C118386CCDB713952F2F06AD3FCD9683F`;
`pmbi_v2.csv` `20EADA383A12BF755EAB0C9484EE9D0CBC697BD5E9155E068A43D7E049374123`;
`pib_annexure.txt` `326B5810423EBA63097AFFB51354F28687ADA7C2ABEB7AFEFA68B269AF566F65`.
Disposable PostgreSQL rehearsal: 53/53 passed, container removed.
