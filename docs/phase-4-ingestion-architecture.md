# Phase 4 — Ingestion Architecture for Indian Medicine Data

Status: design only (2026-12-12). Nothing here is implemented; no source was
fetched into a database, no migration is proposed for the pilot, and the
existing safety/review behaviour is unchanged. Companion documents:
`phase-4-india-data-source-research.md` (licensing evidence),
`phase-4-data-quality-and-verification.md` (tests/gates),
`phase-4-pilot-dataset-plan.md` (candidate identities).

## 1. Design principles (inherited, non-negotiable)

1. **Fail closed.** Missing licence permission, missing provenance, or a
   jurisdiction mismatch stops staging/publication; it never defaults to
   "probably fine".
2. **No automatic publishing, ever.** Ingestion stages `pending_review`
   records only. Verification and publication remain separate human
   actions through the existing review service/CLI.
3. **No dosage content.** Strength *as part of identity* (e.g. the strength
   embedded in a listed generic name) is modelled; dosage recommendations,
   regimens, and dose amounts are rejected by the validator and must be
   excluded by extractors even when a source document contains them
   (STGs, labels).
4. **Jurisdiction is structural.** Every `IN` record carries
   `country_code='IN'` and `jurisdiction='IN'` on medicine, brands,
   sources and claims. Foreign terminology (RxNorm) may *describe* an
   Indian identity but never *verify* it.
5. **Provenance before content.** A record without source title, URL,
   publisher, access date, data version and licence decision is rejected
   at validation, not repaired downstream.

## 2. Existing architecture inventory (verified in repo)

| Component | Location | Reuse verdict |
|---|---|---|
| Pipeline (parse→normalize→validate→dedupe→stage; conflict reporting; never publishes) | `backend/app/ingestion/pipeline.py` (`IngestionPipeline.ingest_documents/ingest_adapter_result`) | **Reuse as-is.** `AdapterResult` already carries errors, licence-restricted items and missing-field diagnostics into `IngestionReport`; duplicates are skipped and claim conflicts are reported, never merged. |
| Adapters: `BaseSourceAdapter` (host allow-listing, `robots`-style guardrails, error model), DailyMed (automated US), RxNorm (terminology), CDSCO (manual submission) | `backend/app/ingestion/adapters/` | **Reuse base + CDSCO manual adapter.** DailyMed/RxNorm stay in their `US`/terminology lanes. |
| Parser (JSON/XML/HTML label-section parser) | `backend/app/ingestion/parser.py` | Reuse for future label HTML/XML; Indian list sources are PDF/CSV (new parsers needed, §7). |
| Normalizer (names, strength keys, claim text, dates) | `backend/app/ingestion/normalizer.py` | Reuse; needs Indian-list string parsers on top (§4), not replacement. |
| Validator (rejects incomplete records, dosage claims, bad links; forces `pending_review`) | `backend/app/ingestion/validator.py` | Reuse as-is. It already hard-refuses `medicines.org.uk` hosts for the CDSCO path and rejects dosage claim types. |
| Identity enrichment (RxNorm candidates, manual accept, accepted-mapping locks staging) | `backend/app/ingestion/identity_enrichment.py`, repository identity methods | Reuse **as terminology only**: proposals never verify/publish; accepted exact/related mappings suppress re-staging. Never evidence of Indian approval. |
| Repository: staging (`stage_record` incl. `medicine_brands`), duplicate detection (normalized identity key), run start/finish, source verify, licence decision (`set_source_licence`), claim verify, publish gates (`_assert_publishable`), rollback (`rollback_publication`, `rollback_run`), audit | `backend/app/repositories/medicine_repository.py` | Reuse as-is for the pilot. Publication requires verified source + ≥1 verified claim + no undecided claims + jurisdiction match. |
| Review CLI (queue, dossier with conflicts, verify/reject/correct/supersede/publish/rollback, actor+role enforcement) | `backend/app/review/cli.py`, `service.py` | Reuse as-is. Audit of every action already enforced. |
| Schema (12 migrations applied): medicines incl. normalized
  name/strength/form/route keys, brands, ingredients, sources
  (hash, effective/accessed dates, licence), claims (6 types, no dosage),
  identity mappings, ingestion runs, audit log | `supabase/migrations/` | **Sufficient for the pilot; no migration proposed** (§8). |
| Tests: ingestion pipeline/validator (7 tests), review workflow (14 tests), medicine retrieval/benchmark suites | `backend/tests/` | Extend, don't replace (see quality doc). |

### Is the existing CDSCO adapter sufficient?

Sufficient **for what it is**: a manual-submission adapter that forces
`IN`/`CDSCO`, requires `licence_attestation`, always stages unverified,
and refuses foreign-host URLs. It is not sufficient as an *automated*
CDSCO source, and must not become one: CDSCO's policy requires permission
for reproduction (§2.1 of research doc), the SUGAM search has no licensed
API, its fields are messy, and no corpus of licence-cleared CDSCO
documents exists yet. Correct evolution: keep the manual adapter; add a
permission gate record (written CDSCO permission on file) before any
CDSCO-derived claim can be marked licence-permitted. Any future CDSCO
bulk adapter is a separate, later phase contingent on that permission.

### Operator entry point gap

There is currently **no operator CLI for ingestion** (pipeline is invoked
programmatically/in tests). The review CLI exists and is complete. The
implementation phase should add a thin ingestion CLI mirroring the review
CLI's actor discipline (named operator, audit) with commands such as
`ingest --adapter <name> --file <path>` (local file first; network fetch
only where policy permits automation). This is new code, deliberately not
part of Phase 4.

## 3. Target pipeline

```
Source discovery        (this research; source register, §5)
  -> Source validation  (licence decision + policy evidence recorded;
                         host/URL allow-list; document hash)
  -> Data extraction    (adapter: file in -> canonical records out;
                         licence-restricted items diverted, not dropped silently)
  -> Normalization      (existing normalizer + IN list parsers; §4)
  -> Identity resolution(normalized IN key; duplicate detection;
                         RxNorm terminology proposals only, §5.2)
  -> Claim creation     (only from licence-permitted claim sources; §5.3)
  -> Duplicate/conflict detection (existing pipeline behaviour, §6)
  -> Human review       (existing CLI queue/dossier)
  -> Verification       (existing per-claim/source/medicine gates)
  -> Publishing         (existing publish gates; no auto-publish path exists)
```

Raw-source handling: the operator downloads the source file manually
(PIB/NPPA/PMBI publications), records its SHA-256, URL, publisher,
accessed-at and data-version in the run metadata, and feeds the *file* to
the adapter. Per-source-row `source_hash` (SHA-256, schema-enforced
64-hex) binds every staged source to the exact document bytes. Automated
fetching is not needed for quarterly/bounded lists and is deferred;
when/if introduced for a licence-permitted source it must honour robots,
cache with ETag/Last-Modified, back off exponentially, send an identifying
User-Agent with contact, and never exceed one concurrent request.

## 4. Source-to-schema mapping

Existing schema fields and what each Indian source can honestly populate.
"—" means the source does not reliably provide it; the field stays
null/unknown rather than inferred.

| Schema field | PIB PMBJP annexure | PMBI CSV (after permission) | NPPA lists/orders | NLEM 2022 (after clarification) | CDSCO (after permission) | Manufacturer label (per-MAH licence) |
|---|---|---|---|---|---|---|
| `medicines.generic_name` | ✔ (list entries) | ✔ | ✔ (formulation names) | ✔ | ✔ | ✔ |
| `strength_text` / `strength_normalized` | ✔ if in entry text (verify columns at pilot start) | ✔ embedded in generic string, parser-required | ✔ strength column | ✔ listed strength(s) | ✔ in composition (parse + verify) | ✔ composition |
| `dosage_form` (+ normalized) | ✔ if in entry text | ✔ embedded (tablet/capsule/injection…) | ~ (in formulation name) | ✔ listed form(s) | ~ (composition/free text) | ✔ |
| `route_of_admin` | — | — | — | ~ never infer from form | — | ✔ if stated |
| `ingredients[]` | — (combo entries stay opaque until a composition source confirms) | ~ split on `+` only as *candidate* text, reviewer-verified | ~ scheduled formulation text | — | ✔ composition | ✔ |
| `brand_names[]` (`medicine_brands`, `IN`-scoped) | — | — ("Branded-Generic" group does not name the brand) | — | — | ~ only if a label states it | ✔ |
| `manufacturer` | — | — | ~ (price orders are formulation-generic) | — | ✔ manufacturer field | ✔ MAH |
| `regulatory_status` | — | — | — | — | ~ approval list membership ≠ per-product status; default `unknown` unless reviewer records otherwise | ✔ if stated |
| `requires_prescription` | — | — | — | — | — (do not infer from schedules/articles) | ✔ if stated |
| Claims: `indication` | — | — | — | — | ✔ indication field (permission-gated; discard NA/"As Approved") | ✔ |
| Claims: `contraindication`, `warning`, `interaction`, `side_effect`, `storage` | — | — | — | — | — (not in approval lists) | ✔ label sections |
| Claims from NFI 2026 | all six types exist in NFI monographs, **only with IPC written permission** (research §2.3) | | | | | |
| `medicine_sources.*` (title, url, publisher, type, data_version, accessed_at, effective_at, source_hash, licence_status, jurisdiction) | ✔ per document | ✔ | ✔ per order/list | ✔ | ✔ per document | ✔ per label PDF/version |

**Fields that cannot reliably be obtained from licence-permitted Indian
sources today:** every clinical claim type; brand names; per-generic
manufacturer; route for most list entries; prescription-required flag;
regulatory status per marketed product. The pilot therefore produces
identity records whose clinical fields are empty by design (see §6).

DOSAGE boundary, precisely: a strength that is part of a product's listed
identity ("X 250 mg tablet" as a *name*) maps to `strength_text`. Any
statement about how much/how often to take, regimens, or dose adjustments
is dosage content: extractors must drop those sections (labels, STGs) and
the validator already rejects dosage claims. When in doubt, drop the
section and record the omission in the adapter report.

## 5. Stage designs

### 5.1 Source validation (new, small)

A source register (documented in repo docs, not code) mapping each source
document type to: canonical URL, publisher, licence evidence URL +
captured policy date, `licence_status` decision and decider, refresh
cadence. Adapters refuse to emit `permitted` records unless the register
entry says so; the reviewer CLI's existing `set_source_licence` remains
the only path to `permitted` in the database. This keeps the
authenticity ≠ licence ≠ verification separation intact.

### 5.2 Identity resolution

- IN identity key = existing normalized tuple
  (generic, strength, form, route, `country_code='IN'`) via
  `find_duplicate`; collisions skip staging and report conflicts
  (existing behaviour, §6).
- Generic+strength+form must be *transcribed or parsed-with-review* from
  the source text; never assembled by inference (e.g. do not split a
  combination entry into ingredients without a composition source).
- RxNorm enrichment may run afterwards as terminology proposals
  (`exact_name`/`related` only, human-accepted) to help future retrieval
  aliasing. It must never feed `regulatory_status`, claims, or IN
  publication evidence, and US brand names from RxNorm must not be copied
  into `medicine_brands` (that table is for IN brand names from Indian
  labels).
- Salt/hydrate and ester distinctions (e.g. different salts of one base)
  are different identities until an authoritative composition source says
  otherwise; normalization must not collapse them.

### 5.3 Claim creation policy

- Identity sources (PIB/PMBI/NPPA/NLEM) create **zero claims**.
- CDSCO indication text may create `indication` claims only after written
  CDSCO permission, with NA/blank/"As Approved" values rejected, and each
  claim bound to its document (hash + effective date).
- Label sections may create the remaining five claim types only under a
  per-manufacturer licence; extraction is section-scoped (parser reuse),
  dosage sections dropped and reported.
- NFI claims only under IPC written permission.
- Every claim starts `pending_review/unverified`; source verification
  never auto-verifies claims (existing tests pin this).

## 6. The publication blocker for identity-only records (key finding)

`_assert_publishable` requires: verified source(s), ≥1 verified claim,
no pending/needs-correction claims, verified claims on verified sources,
jurisdiction match. Identity-only PIB/NPPA records have no claims, so
they are **stageable and reviewable but not publishable** today.

Options, in recommended order:

1. **Pilot Phase A (recommended):** stage + verify identities, publish
   nothing. Validates extraction/normalization/dedupe/review/audit
   end-to-end with zero clinical surface. Chat behaviour unchanged
   (honest placeholder), which is correct while claims are unlicensed.
2. **Pilot Phase B:** once CDSCO permission (or one manufacturer licence)
   lands, attach ≥1 permitted indication claim to a subset and publish
   only that subset through the existing gates.
3. **Deferred policy decision:** "identity-only publication" (publish a
   verified identity with an explicit no-claims answer shape). Rejected
   for now: it needs generator/UI changes to avoid implying "no risks",
   and it is not required to prove the pipeline. Revisit only with a
   specific product decision.

No option involves weakening `_assert_publishable`.

## 7. New adapters needed (implementation phase, not Phase 4)

| Adapter | Input | Output | Licence gate |
|---|---|---|---|
| `PibPmbiAnnexureAdapter` | PIB annexure PDF (operator-downloaded) | Identity records (columns verified at build time from a real sample; no columns assumed) | PIB policy evidence in source register; reviewer sets `permitted` |
| `NppaPriceListAdapter` | NPPA category PDF / Gazette order PDF | Identity records (formulation, strength, pack discarded) | NPPA policy evidence |
| `PmbiCsvAdapter` | PMBI product & MRP CSV | Identity records (code→reference identifier; MRP discarded; strength/form parsed) | Blocked until PMBI mail permission documented |
| `ManufacturerLabelAdapter` (future) | Label PDF/HTML under licence | Identity + section claims (dosage sections dropped) | Per-MAH licence; host/content checks like DailyMed adapter |
| CDSCO automated adapter | — | **Not proposed.** Manual `CdscoAdapter` remains the CDSCO path (permission-gated claim creation §5.3) | Written CDSCO permission |

PDF table extraction is the main new technical risk: annexure/price-list
PDFs must be parsed deterministically (table geometry + text), with
per-row extraction confidence and a quarantine list for unparsed rows
(reported, never guessed). Column layouts must be confirmed from real
samples during implementation; this design assumes nothing about them.

## 8. Is a migration necessary?

**No, not for the pilot.** Jurisdictions, brands, ingredients, sources
with licence/hash/dates, six claim types, identity mappings, runs and
audit already exist. Known future candidates, each requiring its own
justification later:

- Run-level `content_hash` on `ingestion_runs` for whole-file idempotency
  (today: per-source `source_hash` + duplicate-identity skipping;
  re-running a file re-reports duplicates instead of short-circuiting).
- Licence-decision history table (today: current licence status on the
  source row + audit actions; history is reconstructable from audit).
- Raw-document archive reference (object storage pointer) if auditors
  later require byte-level retention beyond the hash.

None blocks Phase A/B.

## 9. Idempotency, versioning, conflicts, failures, rollback

- **Idempotency:** re-ingesting the same file yields all-duplicates
  (existing pipeline behaviour) with a conflict report; per-source
  SHA-256 detects document changes before parsing. Duplicate detection
  uses the normalized IN identity key; brand/ingredient rows are only
  created at staging, so re-runs cannot double-create them.
- **Source versioning:** `data_version` + `effective_at` + `source_hash`
  per source row; medicine `data_version` increments on rollback;
  corrections supersede claims (history preserved) rather than editing.
- **Conflicting information:** same identity + different claim text =
  conflict reported to the dossier (existing `_report_conflicts`,
  incl. jurisdiction-mismatch kind); both texts stay pending until a
  human verifies one and rejects/supersedes the other. Conflicting
  identity fields from a second source (e.g. different strength parsing)
  stage as a duplicate-skip with the incoming values in the report, not
  an overwrite.
- **Partial failures:** per-record isolation already exists (rejects and
  staging failures are counted/reported, run continues; adapter errors
  and licence-restricted items surface in `IngestionReport`). PDF
  adapters must similarly quarantine unparsed rows instead of failing
  the file or guessing.
- **Rollback:** `rollback_run(run_id)` unpublishes everything a run
  staged and published (via `staged` audit rows) and marks the run
  rolled back; single-medicine rollback exists too. Phase A publishes
  nothing, so rollback is exercised in tests/disposable DB only.
- **Reprocessing/updates:** new document version → new run → duplicates
  skipped, changed claims conflict-reported, reviewer supersedes.
  Withdrawn/banned products (CDSCO notices) need an explicit reviewer
  action (reject/rollback); no automatic takedown is proposed.
- **Rate limiting/availability:** manual download of bounded quarterly
  documents is the baseline; any future automation follows §3 rules and
  the base adapter's host guardrails. Source outages degrade to "no new
  run", never to stale-data invention.

## 10. What changes, in sum (future implementation phases)

1. Thin ingestion CLI wrapper (operator + audit discipline).
2. Three file-based adapters (PIB annexure, NPPA, PMBI-CSV-gated) + PDF
   table parser with quarantine reporting.
3. IN list-string parsers (embedded strength/form; combination handling
   without inference) on top of the existing normalizer.
4. Source register + licence-evidence workflow (docs + reviewer actions).
5. Tests per quality doc. **No migration. No safety-engine change. No
   auto-publish. No RxNorm-as-approval.**
