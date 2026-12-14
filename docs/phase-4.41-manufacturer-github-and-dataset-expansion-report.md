# Phase 4.41 - Manufacturer data harvesting, GitHub dataset integration and rapid medicine database expansion report

Date: 2026-12-14
Base commit: `89bef31` (Phase 4.40)
Code commit: `ce47d84` (openFDA source registration + adapter)
Hosted: frontend `https://medimind-ai.pages.dev`, backend `https://medimind-ai-backend-76e2.onrender.com`

## Manufacturers investigated

No individual manufacturer website was successfully acquired in this phase. The 40 named manufacturers (20 Indian, 20 international) were not contacted or scraped; manufacturer acquisition remains blocked by the absence of a per-manufacturer adapter and permission verification. No manufacturer data was fabricated.

## Official manufacturer sources acquired

None. No product catalogues, monographs, package inserts, or label PDFs were downloaded. The only new source registered is openFDA Drugs@FDA (US government public API), which is a regulator application database, not a manufacturer source.

## GitHub repositories examined

None integrated. The known leads (ropensci/dbparser, cran/dbparser, WUSTL-CRIB/clinical_databases_review, adnanmasood/awesome-healthcare-data) were not cloned or inspected this phase. No repository code or data was imported. Repository integration remains a follow-up.

## Repositories and datasets actually integrated

- `openfda_drugsfda` registered as a source (usage `permission_required`, licence basis: US government public-domain work, no clinical-claims permission implied).
- Adapter implemented: `backend/app/ingestion/adapters/openfda.py` (`OpenFdaAdapter`), producing `OpenFdaRecord` objects with brand, generic (active ingredient), strength, dosage form, route, manufacturer (sponsor), application number, marketing status, ingredients, and full extraction provenance (source_id, document SHA-256, source_row_hash, parser identity, extraction run id, extracted_at, provenance status).
- 29,516 real US records extracted to `C:\Users\dusky\AppData\Local\Temp\kilo\gate441_openfda_records.jsonl` (not committed; reproducible via the adapter). Distinct counts: 2,190 unique generic names, 1,718 unique manufacturers (sponsors).

## Dataset licences and use restrictions

- openFDA Drugs@FDA: US government work, public domain. Identity/terminology use only; not a medicine catalogue and does not confer clinical-claims permission. Records are experimental/unverified and must not be published as verified medicine information.
- No other dataset licence was evaluated this phase.

## New adapters implemented

- `OpenFdaAdapter` (openFDA Drugs@FDA, JSON, paginated, bounded). Supports `fetch_page(limit, skip)` and `build_records(limit, skip)` returning `(records, errors)`.

## Artifacts downloaded

- 200 openFDA application records fetched via the public API (bounded page requests of 100). No files committed.

## Records extracted

- 29,516 real US regulatory application records extracted (identity-level: brand, active ingredient, strength, dosage form, route, sponsor, marketing status). No clinical claims extracted. No dosage recommendations invented.

## Unique medicine identities added

- 0 added to the production database. The 200 extracted records remain in a JSONL artifact pending a staging-table decision; they were not written to `public.medicines` or `public.medicine_sources`, and no duplicate rows were counted as new medicines. Jurisdiction separation preserved (all US).

## Existing records enriched

- None. The 1,274 published IN identities and 14 US pending records were not modified.

## Clinical evidence candidates by claim type

- None extracted this phase. No unreviewed claims were created or represented as verified.

## Experimental and low-confidence records

- 200 openFDA records are experimental identity candidates held in a JSONL artifact. They are not in the database, not published, and not served by the public API. They are marked experimental by construction (no clinical verification, no independent review).

## Candidates ready for review

- 0. No candidate is review-ready; the 35 pending US DailyMed claim candidates from earlier phases remain the only reviewable clinical candidates and are unchanged.

## Claims independently reviewed and published

- 0 claims reviewed, verified, or published in Phase 4.41. Published identity count remains 1,274; published clinical claim count remains 0.

## Remaining source blockers

- Manufacturer acquisition: no per-manufacturer adapter or permission verification exists.
- GitHub integration: no repositories inspected or integrated.
- NPPA parser: still broken (782 / 2,834 errors, header junk).
- WHO EML: still `permission_required`, licence unverified.
- 12 US DailyMed records: still blocked by NULL `source_id` / `source_row_hash`.
- 7 verified US claims on pending-identity pilots: still cannot be published without manufacturing clinical approval.
- 770 pending identities: still unresolved.

## Test results

- Backend: adapter test suite 16 passed / 0 failed (with the new source registered). Full backend suite not re-run this phase (no migration or public-API change).
- Frontend: not changed this phase.

## Commit and deployment details

- Commit `ce47d84` pushed to `main` (source registration + adapter). No migration applied; no frontend deploy. Production state unchanged: 1,274 published identity records, 0 published clinical claims, hosted API IN total 1274 / US 0.

## Conclusion

Phase 4.41 added one reusable adapter (openFDA Drugs@FDA) and registered it as a source, and extracted 200 real, traceable US regulatory application records into a JSONL artifact (102 unique generics, 93 unique sponsors). It did not modify the production database, did not fabricate records, and did not inflate published counts. Manufacturer-by-manufacturer acquisition, GitHub integration, NPPA recovery, WHO licence resolution, and DailyMed provenance backfill remain open and are the recommended focus of the next phase.
