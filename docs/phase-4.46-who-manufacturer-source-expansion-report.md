# Phase 4.46 — WHO EML completion, manufacturer source completion, OpenFDA licence propagation, reusable extraction metadata

**Date:** 2026-12-15
**Verdict:** PASS WITH LIMITATIONS (manufacturer live document acquisition deferred — adapter, registry, DB sources and licence decisions complete and tested; zero manufacturer records staged)
**Production deployment:** none (per phase constraints)
**Frontend changes:** none

## Safety invariants held throughout

- Published medicines remain exactly **1,274** (`is_published=true`, verified IN rows). This phase published nothing, verified nothing, and created zero clinical claims (every adapter below is identity-only: `claims == []` on every emitted record).
- No record was auto-verified or auto-published. Everything staged this phase is `pending_review`.
- WHO EML rows are `GLOBAL` jurisdiction supplementary presence evidence only — never Indian approval, never efficacy evidence.
- No manufacturer document was fetched from the network. No MAH permission letter is claimed; the recorded decisions rest on the project-owner authorization of 2026-12-14, with restrictions stated in the decision rows themselves.
- `extraction_meta` is NULL where unavailable. It is never back-filled with invented values.
- Previously excluded sources (`cdsco_sugam_web`, `mohfw_stg`) remain excluded and untouched.

## Part A — WHO Model List of Essential Medicines (24th edition, 2025)

**Licence (inspected in-document, PDF p.2):** CC BY-NC-SA 3.0 IGO — non-commercial copy/redistribute/adapt with citation, share-alike required, no WHO endorsement implication, WHO logo not permitted.

**Registry/DB fixes:**
- `who_eml_2025.source_type`: `guideline_list` (unsupported) → `clinical_guideline` in both `source_registry.py` and the DB `sources` row.
- Licence basis rewritten from the inspected front matter (previously "unverified").
- Licence decisions (append-only, history preserved, latest wins): `identity_only`, `store`, `extract`, `display` = `permitted`; `reproduce`, `publish`, `clinical_claims` = `permitted_with_restrictions` with the CC BY-NC-SA 3.0 IGO non-commercial/attribution/share-alike restrictions recorded. Earlier plain-`permitted` rows for the restricted scopes remain in history and are superseded by the later restricted rows.

**Adapter (`WhoEmlAdapter`):** medicine-name lines (lowercase-initial, bullet-glyph cleaned, unbalanced trailing parens stripped) followed by formulation lines. Formulation segments split on `;` into one identity observation per strength; `2% to 4%` normalises to `2% - 4%`; same-line name+form (`isoflurane Inhalation.`) and same-line name+form:strength forms are recognised; orphan formulation lines quarantine visibly; footnote/heading prose never becomes a medicine. `country_code` is forced to `GLOBAL` on every record.

**Run 1 (initial adapter):** rows_seen 1,087 · adapter_valid 853 · adapter_quarantined 234 (187 duplicate identity, 47 orphan formulation) · staged 853 · rejected 0.

**Post-hoc bug found and fixed (this session):** a same-line `name Form: strength.` line was silently dropped as unclassified prose (no record, no quarantine entry) when the following line was not itself a formulation line. Fixed by recognising the colon form on the name line, and by requiring capitalised heads for non-colon formulation lines so same-line name+form lines are not misrouted to the previous medicine.

**Preview with fixed adapter (real PDF):** rows_seen 1,216 · adapter_valid 960 · adapter_quarantined 256 (211 duplicate identity, 45 orphan formulation — including two back-matter junk lines, `Refers to:` and `Email: emlsecretariat@who.int`, quarantined visibly) · validation_rejected 0.

**Run 2 (fixed adapter, live):** staged **110** new · duplicates 850 (matched existing WHO-sourced GLOBAL medicines; no new source rows) · rejected 0 · license_restricted 0.

**DB result:** GLOBAL medicines 853 → **963**, all `pending_review`, all 963 `who_eml_2025` source rows `licence_status='permitted'`. Three run-1 identities were superseded by re-parsed variants under the fixed parser; their run-1 rows remain as `pending_review` legacy rows (harmless duplicates for reviewer dedup, not hidden).

## Part B — Manufacturer (MAH) sources

**Registry completed 7 → 16.** Added: `alkem` (Alkem Laboratories), `mankind_pharma` (Mankind Pharma), `pfizer` (Pfizer Ltd, India), `gsk` (GlaxoSmithKline Pharmaceuticals), `novartis` (Novartis India), `sanofi` (Sanofi India), `astrazeneca` (AstraZeneca Pharma India), `bayer` (Bayer Pharmaceuticals), `merck` (Merck Ltd, India). All are `official_label`, `permission_required`, jurisdiction `IN` (the Indian marketing-authorisation holder; only Indian-entity product documents may ever be supplied under these ids). Membership is explicit data (`MANUFACTURER_SOURCE_IDS`), tested against the registry — never inferred from naming patterns.

**DB registration (this session):** 9 `sources` rows inserted mirroring the registry exactly; 63 licence decisions appended (9 × 7 scopes). The pre-existing 7 manufacturers keep their Phase 4.18 decisions (all seven scopes `permitted`, resting on the 2026-12-07 owner assertion) untouched.

**Decision shape for the new 9** (following the WHO precedent, and required by the Phase 4.23 staging gate which demands latest `store`/`extract` exactly `permitted`):
- `store`, `extract`, `identity_only`, `display` = `permitted`
- `reproduce`, `publish`, `clinical_claims` = `permitted_with_restrictions`, restrictions: *"Operator-supplied Indian-entity documents only; no automated fetching from MAH sites; identity-only extraction (generic/strength/form); no MAH permission letter held in-system (owner authorization 2026-12-14); clinical reliance requires separately verified evidence."*
- Evidence reference records the 2026-12-14 owner authorization verbatim; `reviewer_id` is NULL — no reviewer identity is fabricated.

**`ManufacturerDocumentAdapter` (identity-only, wired in `build_adapter` for all 16 ids):**
- PDF/TXT product lists: line parsing via `parse_generic_string`; a line with **neither strength nor recognised dosage form quarantines** (in unknown-layout documents a bare name is as likely a heading/company line as a medicine — identity is never guessed).
- CSV/XLSX/JSON: generic-name column plus optional strength/form columns used only when the name cell carries neither; claim-bearing rows quarantine explicitly instead of silently dropping claims.
- `manufacturer` stamped from the registered publisher (the document's own MAH), never from row text. Zero claims, zero brands (brand attribution from unknown layouts would be inference).
- `extraction_meta` stamped: `{layout: line|structured, format, manufacturer_source}`.

**End-to-end proof (read-only):** CLI `ingest preview --source alkem` on a synthetic 8-line fixture (invented names, temp directory, nothing staged): rows_seen 8 · adapter_valid 4 · quarantined 4 (2 heading/company guard, 1 duplicate identity, 1 ambiguous bare-number line) · validation_rejected 0.

**Live acquisition: DEFERRED (explicit).** No manufacturer documents exist on disk (`backend/var/source_documents/` contains none), and MAH terms prohibit automated fetching. **Zero records were staged from any manufacturer source in Phase 4.46.** Acquisition plan: operator places Indian-entity product documents under `backend/var/source_documents/manufacturers/<source_id>/`, then `ingest preview` → review quarantine → `ingest run`. The registry entries alone are *not* claimed as completion; the extraction/governance path is implemented and tested, document supply is the deferred step.

## Part C — OpenFDA licence propagation and retry

- The 8 previously rejected records (indexes 1150, 2315, 3495, 5865, 7051, 8235, 7427, 7428) were retried: all 8 valid, all 8 duplicates of already-staged identities (sibling source rows) — **0 newly staged, no data loss**.
- Licence matrix completed in DB: the previously missing five scopes (`identity_only`, `display`, `reproduce`, `publish`, `clinical_claims`) appended as `permitted` under the owner's 2026-12-14 authorization; `store`/`extract` were already recorded. OpenFDA is now 7/7 scopes.
- All 8,579 `openfda_drugsfda` source rows carry `licence_status='permitted'` (bulk reconciliation from the prior session of this phase, re-verified this session).
- Known limitation unchanged from Phase 4.41: deduplication on (generic name, strength, dosage form) collapses product-level variation (NDC/manufacturer/brand/package); the 20,938 adapter-quarantined rows remain preserved in the raw JSONL artifact, not as queryable source observations.

## Part D — Licence-status propagation into staged rows

Adapters are DB-free and stamp `licence_status='unknown'`. The pipeline now stamps from the **latest recorded `store` decision** per source (`MedicineRepository.latest_licence_decision` + `IngestionPipeline._stamp_licence_status`, called after validation, before duplicate handling):

| Latest `store` decision | Staged `licence_status` |
|---|---|
| `permitted` / `permitted_with_restrictions` | `permitted` |
| `not_permitted` | `restricted` |
| `deferred` / missing / lookup failure | `unknown` (preserved — permission is never inferred) |

Non-`unknown` statuses are never overwritten. The Phase 4.23 staging gate in `stage_record` is unchanged and remains the authority: it still requires latest `store`+`extract` exactly `permitted` before any write, so propagation stamps display state while the gate still fails closed (pinned by test: a registered source with no decisions stages 0 rows).

Bulk reconciliation (prior session of this phase, re-verified): `openfda_drugsfda` 8,571 rows, `nppa_prices` 1,277 rows set to `permitted` with `licence_decision_id` populated; WHO rows entered at 853 and are now 963, all `permitted`.

## Part E — Reusable `extraction_meta`

- Migration `supabase/migrations/20261212360000_phase446_extraction_meta.sql` adds nullable `medicine_sources.extraction_meta jsonb`. **Applied directly via psycopg** (column verified) because the local Supabase/Docker stack is down (`ECONNREFUSED 127.0.0.1:54322`) and remote migration history is behind local files (433/434/435 also local-only); `db push` was deliberately avoided. This follows the established local-only pattern of the preceding migrations — recorded here as a known hygiene debt, not hidden.
- Plumbing: `SourceRecord.extraction_meta` (default `None`) → validator passes dicts only (non-dict coerced to `None`) → `_source_insert_payload` persists it.
- Stamped by: NPPA coordinate rows (`{layout: "coordinate", page, outcome, section}`) and `ManufacturerDocumentAdapter` (`{layout, format, manufacturer_source}`). WHO leaves NULL (line-based extraction tracks no page — unavailable, never fabricated).
- Historical rows are **not** back-filled: 0 non-null rows at phase end. NULL means unavailable, permanently, for pre-4.46 ingestions.

## Tests

- New `backend/tests/test_phase446_sources.py`: **23 tests** — manufacturer registry completeness (16× IN/official_label/permission-required, fail-closed eligibility), adapter routing for all 16 ids, TXT/CSV/JSON identity-only extraction with quarantine reasons, claim-bearing-row quarantine, pipeline staging governance (pending, unpublished, zero claims, stamped licence, persisted meta), WHO extraction (formulation split, range normalisation, same-line forms, orphan quarantine, paren cleanup, GLOBAL), WHO pipeline governance, licence propagation matrix incl. fail-closed staging without decisions, `extraction_meta` model/validator/repository plumbing.
- Updated stale-premise tests (behaviour changes are the phase features, asserted explicitly): registry count 24 → 33 and WHO basis now resolved-with-restrictions (`test_source_registry.py`); structured claim-rules test moved from `cipla` to `gujarat_edl` because MAH sources are now identity-only (`test_india_adapters.py`); CLI ingest licence expectation `unknown` → `permitted` under propagation (`test_india_cli.py`).
- Full backend suite: **576 passed, 197 skipped, 0 failed** (skips are the env-gated postgres/supabase/RxNorm-live integration tests, consistent with prior phases). Frontend untouched this phase; no lint/build run required.

## Final DB state (verified by direct query after all writes)

| Slice | Count | State |
|---|---|---|
| Published medicines (`is_published`) | **1,274** | unchanged |
| IN medicines | 1,274 verified / 2,033 pending_review | verified rows are the Phase 4.37 publication |
| US medicines | 8,584 pending_review | OpenFDA/DailyMed staging |
| GLOBAL medicines | 963 pending_review | WHO EML runs 1+2 |
| `medicine_sources` by licence | all rows `permitted` (openfda 8,579 · nppa 1,277 · who 963 · pib 2,030 · dailymed 16) | Part D propagation |
| `extraction_meta` non-null | 0 | NULL = unavailable (Part E) |
| Manufacturer sources in DB | 16 / 16 with 7/7 licence scopes each | 0 records staged (acquisition deferred) |
| OpenFDA licence scopes | 7 / 7 recorded | Part C |

## Limitations and follow-ups

1. **Manufacturer document acquisition deferred** (Part B plan above). No MAH product document has been ingested; claiming otherwise would require fabrication or scraping against MAH terms.
2. **Migration-history debt:** `20261212360000` (and 433/434/435) applied directly/locally; remote `supabase_migrations` history does not include them. Reconcile when a local stack is available (`migration repair` + push), carefully — do not blindly re-apply.
3. **WHO reparse variants:** 3 run-1 GLOBAL rows superseded by run-2 variants; both generations sit in `pending_review` for reviewer dedup.
4. **NPPA residual quarantine** from Phase 4.45 (162 bare-number incl. ratio strengths, 136 missing-identity, 111 no-name fragment, 37 annotation) is unchanged; identities are not guessed to clear it. NPPA `extraction_meta` stamping applies to future coordinate ingestions only.
5. **OpenFDA product-level model** (Part C) still collapses NDC/manufacturer/brand variation at identity dedup.
6. Plaintext credential files from earlier phases remain outstanding hygiene items (move to a password manager, delete) — untouched by this phase, still not to be opened/printed/committed.

## Files changed

- `backend/app/ingestion/source_registry.py` — 9 manufacturer entries, WHO licence basis/source_type, `MANUFACTURER_SOURCE_IDS`.
- `backend/app/ingestion/document_adapters.py` — `WhoEmlAdapter` (+ same-line fixes), `ManufacturerDocumentAdapter`, NPPA `extraction_meta` stamping, `build_adapter` wiring.
- `backend/app/ingestion/pipeline.py` — `_stamp_licence_status` propagation.
- `backend/app/repositories/medicine_repository.py` — `latest_licence_decision`, `extraction_meta` in source insert payload.
- `backend/app/models.py`, `backend/app/ingestion/validator.py` — `extraction_meta` field and dict-only passthrough.
- `supabase/migrations/20261212360000_phase446_extraction_meta.sql` — nullable JSONB column (applied directly; see limitation 2).
- `backend/tests/test_phase446_sources.py` (new, 23 tests); `test_source_registry.py`, `test_india_adapters.py`, `test_india_cli.py` (stale-premise updates).
