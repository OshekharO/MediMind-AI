# MediMind AI — Verified Medicine Database (Phases 2.1–2.3)

Status: **architecture implemented, database empty.** Phase 2.1 adds the
schema, models, repository, ingestion pipeline, and retrieval integration;
Phase 2.2 (§10) adds jurisdiction separation and the DailyMed/CDSCO source
adapters. No medicine records are populated, and no record may be described
as verified until it passes the review workflow below against a real source.

## 1. Architecture overview

MediMind AI uses **Supabase (PostgreSQL)** — the Phase 1 choice, retained.
`backend/app/config.py` reads server-side credentials only; the service
role key bypasses Row Level Security and must never reach the frontend.
Writes happen through the FastAPI backend (`app/db.py` for chat,
`app/repositories/` for medicines); the browser can only read published,
verified rows through RLS.

Layers added in Phase 2.1:

| Layer | Location | Role |
| --- | --- | --- |
| Schema | `supabase/migrations/20261212120000_phase2_medicine_schema.sql` | Extends Phase 1 tables; adds claims, ingestion runs, audit log |
| Models | `backend/app/models.py` | Typed records for medicines, sources, claims, ingestion payloads |
| Repository | `backend/app/repositories/medicine_repository.py` | Search (generic/brand/ingredient/strength/form/route), staging, verification transitions, publication, rollback, audit — fail-closed on any database error |
| Ingestion | `backend/app/ingestion/` | Parse (JSON/CSV) → normalize → validate → duplicate-check → stage as `pending_review` |
| Source adapters (2.2) | `backend/app/ingestion/adapters/` | DailyMed SPL fetch/parse; CDSCO manual submission; licence guard; diagnostics into the ingestion report |
| Retrieval | `backend/app/ai/medicine_retriever.py` | Delegates to the repository; only when safety allows and intent is `medicine_info` |
| Generation | `backend/app/ai/response_generator.py` | Renders retrieved claims **with source attribution**; never invents facts; output guard still applies |

Data flow for a chat answer:

```
user text → safety_engine (shared patterns) → intent + entities
  → retriever.search(terms) → repository (published + verified only)
  → generator (claims rendered with source title/URL)
  → safety_engine output guard → reply
```

Database records can never bypass the safety engine: retrieval runs only
after an `allow` safety decision, and generated text is re-checked.

## 2. Entity relationships

```mermaid
erDiagram
    medicines ||--o{ medicine_brands : "marketed as"
    medicines ||--o{ medicine_ingredients : "contains"
    ingredients ||--o{ medicine_ingredients : "used in"
    medicines ||--o{ medicine_sources : "evidenced by"
    ingredients ||--o{ medicine_sources : "evidenced by"
    medicines ||--o{ medicine_claims : "described by"
    medicine_sources ||--o{ medicine_claims : "supports"
    ingestion_runs ||--o{ medicine_audit_log : "records"
    medicines ||--o{ medicine_audit_log : "tracked by"

    medicines {
        uuid id PK
        text generic_name
        text normalized_name
        text manufacturer
        text strength_text
        text dosage_form
        text route_of_admin
        char country_code
        text regulatory_status
        text verification_status
        boolean is_published
        int data_version
        text verified_by
        timestamptz verified_at
    }
    medicine_claims {
        uuid id PK
        uuid medicine_id FK
        uuid source_id FK
        text claim_type "indication|contraindication|warning|interaction|storage|side_effect"
        text claim_text
        boolean is_verified
        text verification_status
        int data_version
    }
    medicine_sources {
        uuid id PK
        uuid medicine_id FK
        uuid ingredient_id FK
        text title
        text url
        text source_type
        text reference_identifier
        int data_version
        text reviewer
        timestamptz accessed_at
        timestamptz verified_at
        boolean is_verified
    }
    ingestion_runs {
        uuid id PK
        text source_name
        text status "running|completed|failed|rolled_back"
        int records_received
        int records_staged
        int records_rejected
        int records_duplicate
    }
    medicine_audit_log {
        uuid id PK
        uuid medicine_id FK
        uuid ingestion_run_id FK
        text action "staged|verified|published|rejected|rolled_back|updated|source_added"
        text actor
        jsonb details
    }
```

Identity and lifecycle rules:

- **Identity** is the composite of `normalized_name + strength_normalized +
  dosage_form_normalized + route_normalized + country_code` (unique index
  `medicines_identity_unique`; `country_code` joined the key in Phase 2.2).
  The same generic at a different strength/form/route — or in a different
  jurisdiction — is a distinct product record. Manufacturer is an attribute,
  not part of the key, because the same product can have multiple marketing
  companies.
- **Jurisdiction is per source and per claim** (Phase 2.2,
  `20261212130000_phase22_jurisdiction.sql`): `medicine_sources.jurisdiction`
  and `medicine_claims.jurisdiction` ∈ `IN|US|GB|EU`. A US DailyMed claim is
  stored as US and can never be read as Indian approval; retrieval can be
  filtered by jurisdiction (`search_published(..., jurisdiction=...)`).
- **Lifecycle:** `pending_review → verified → published`, with `rejected`
  as a terminal review outcome. `verification_status` is the lifecycle
  column; the pre-existing `is_published` flag is kept for RLS/backward
  compatibility and constrained so `is_published = true` requires
  `verification_status = 'verified'`. Retrieval requires **both**.
- **Claims carry their own evidence:** every factual statement is a
  `medicine_claims` row pointing at one `medicine_sources` row. There is
  deliberately **no dosage claim type** — the schema cannot store dosage
  recommendations, dose calculations, or prescription-change advice.
  Multiple claims of the same type from different sources coexist
  (conflicts are preserved and attributed, never silently merged).
- **Brands and ingredients** keep their Phase 1 tables; ingredient
  strength lives on the `medicine_ingredients` link (`strength_text`),
  medicine-level strength is the marketed product strength from the label.
- **Audit:** every staging/verification/publication/rejection/rollback
  writes a `medicine_audit_log` row. Ingestion runs are recorded in
  `ingestion_runs` with received/staged/rejected/duplicate counts.

RLS: anonymous/authenticated clients may read only published+verified
medicines and their verified claims/sources (existing policies plus the
Phase 2 claims policy). `ingestion_runs` and `medicine_audit_log` have
RLS enabled with no client policies — service-role (backend) access only.

## 3. Data-source strategy (researched)

| Source | Authority / jurisdiction | Information available | Access | Licensing / reuse | Update cadence | Completeness notes |
| --- | --- | --- | --- | --- | --- | --- |
| **CDSCO** (`cdsco.gov.in`, SUGAM `cdscoonline.gov.in`) | Central Drugs Standard Control Organisation, Govt. of India | India approvals: new drugs, FDCs, clinical trials; firm/category lists; summary PDFs per approval | Web search + PDF downloads; no public API or bulk feed found | Government publications; no explicit reuse licence found — treat as **link-and-cite** until terms are confirmed; do not bulk-redistribute PDFs | Approval lists updated irregularly (weekly/monthly batches) | India-authoritative for *approval status* (name, firm, category); limited structured label content (no indications/warnings in structured form) |
| **DailyMed / FDA SPL** (`dailymed.nlm.nih.gov`) | U.S. National Library of Medicine / FDA, USA | Full structured product labels: indications, contraindications, warnings, interactions, adverse reactions, storage | REST API + bulk SPL XML zip downloads (monthly updates), NDC/name lookup | U.S. federal government works — generally public domain; label content is manufacturer-submitted SPL, attribute NLM/FDA | Monthly SPL releases | Most complete label corpus; **US jurisdiction** — label facts must be stored with jurisdiction and not presented as Indian approval |
| **RxNorm / RxNav API** (`lhncbc.nlm.nih.gov/RxNav`) | U.S. National Library of Medicine (Lister Hill), USA | Normalized drug terminology: RxCUI concepts, generic↔brand relations, ingredients, dose forms, NDC links, approximate match / spelling suggestions | REST API (`/rxcui`, `/drugs`, `/approximateTerm`, …); full dataset monthly | Non-proprietary NLM vocabulary — **no licence needed**, free ≤20 requests/sec/IP (100/sec with a free UMLS key); attribution statement required; avoid the RxClass (SNOMED CT) and proprietary-atom endpoints | Monthly RxNorm releases | **Terminology only — no label claims** (no indications/warnings text); US-centric, Indian-market products largely absent; useful as an identity/enrichment layer over DailyMed records (§10) |
| **UK emc / MHRA** (`medicines.org.uk/emc`) | Datapharm (emc) / MHRA + EMA as licensing authorities, UK/EU | SmPC (professional) and PIL (patient) for UK-licensed medicines: indications, contraindications, warnings, interactions, side effects, storage | Web search; updated within 10 days of authority-approved changes | SmPC/PIL text is manufacturer copyright under MHRA/EMA approval; emc terms restrict reuse — **link and paraphrase with attribution only after licence review**; OGL applies to GOV.UK public-sector pages, not automatically to SmPC text | Continuous (per-change) | High-quality structured sections; UK/EU jurisdiction, brands differ from India market |
| **Indian Pharmacopoeia (IPC)** | Indian Pharmacopoeia Commission, MoHFW | Monographs: identity/quality standards per substance | Subscription/print | Copyrighted reference — **reference only**, no bulk redistribution | Periodic editions/supplements | Authoritative for substance identity/quality, not a consumer label source |
| **NLEM / Jan Aushadhi lists** | MoHFW / PMBI, Govt. of India | Essential-medicines and Jan Aushadhi generic lists (name, strength, form) | Public PDF/Excel lists | Government publications — confirm terms before bulk reuse | Periodic revisions | Good for India-market generic identity (name/strength/form); no clinical claims |
| **WHO** (EML, ATC/DDD) | World Health Organization | Essential medicines list, ATC classification | Public web/PDF | WHO publications under WHO terms/CC where stated — verify per document | Biennial EML | Classification/essentiality reference, not label text |
| **Manufacturer-approved PIL/SmPC** | Marketing-authorisation holder (per product) | The legally approved product information for that exact product/brand | Product pages/pack leaflets, per product | Copyrighted; reuse needs permission — store source URL + paraphrase only with rights checked | Per revision | Highest per-product fidelity (incl. India brands) but slowest to collect legally |

Priority order for ingestion adapters: **(1)** CDSCO approval data for
India regulatory status (link/cite; structured fields only), **(2)**
DailyMed SPL for label claims with explicit US jurisdiction tagging,
**(3)** emc/MHRA or manufacturer PILs for India-market brands once reuse
terms are confirmed per source. Every record stores jurisdiction so a US
label claim is never presented as Indian approval.

## 4. Ingestion pipeline

```
source file (JSON/CSV)
  → app/ingestion/parser.py      (format → raw dicts; malformed input raises)
  → app/ingestion/normalizer.py  (names, strength, form/route keys)
  → app/ingestion/validator.py   (required fields, https URLs, whitelists;
                                  dosage claim types rejected; all errors collected)
  → duplicate check              (repository identity lookup; duplicates are
                                  reported, never overwritten)
  → repository.stage_record()    (pending_review + audit row; ingestion run counts)
```

Guarantees:

- **Never auto-verified:** staged records are always `pending_review`,
  `is_published = false`, sources/claims unverified.
- **No silent overwrite:** an identity collision is reported as a
  duplicate and skipped; updates to published records require the
  review workflow below and a new `data_version`.
- **Provenance preserved:** original source title/URL/reference/accessed
  date are stored verbatim alongside normalized fields.
- **Audit trail:** one `ingestion_runs` row per import plus per-record
  audit entries; rejected records are listed with reasons in the report.
- **Rollback:** `rollback_publication()` unpublishes, returns the record
  to `pending_review` (re-verification required), bumps `data_version`,
  and writes an audit entry with the reason.

Payload format (JSON; CSV mirrors it with `brands`/`ingredients`
semicolon-separated and claims as a JSON string in `claims_json`):

```json
{
  "generic_name": "ExampleTablet",
  "manufacturer": "Example Laboratories",
  "strength": "500 mg",
  "dosage_form": "tablet",
  "route": "oral",
  "country_code": "IN",
  "regulatory_status": "approved",
  "brands": ["ExampleBrand"],
  "ingredients": [{"name": "example ingredient", "strength": "500 mg"}],
  "sources": [{
    "title": "Example regulator label page",
    "url": "https://example.invalid/label",
    "source_type": "official_label",
    "publisher": "Example Regulator",
    "reference_identifier": "EX-001",
    "data_version": 1,
    "accessed_at": "2026-12-12"
  }],
  "claims": [{
    "claim_type": "indication",
    "text": "Example verified indication statement.",
    "source_index": 0
  }]
}
```

`ExampleTablet` is a placeholder used in tests only — not a real medicine
or fact. Allowed `claim_type` values: `indication`, `contraindication`,
`warning`, `interaction`, `storage`, `side_effect`. Anything else
(including any dosage claim) is rejected.

## 5. Validation and verification workflow

State machine per medicine: `pending_review → verified → published`;
any review can end in `rejected`. Claims and sources are verified
individually first (reviewer + timestamp recorded on the source row).

1. **Stage** — ingestion inserts medicine/brands/ingredients/sources/claims
   as `pending_review` / unverified. Retrieval cannot see them.
2. **Source review** — a reviewer checks the source URL/title/reference
   against the original publication, then `verify_source()` stamps
   `is_verified`, `verified_at`, `reviewer`.
3. **Claim review** — each claim is checked against its source text and
   `verify_claim()` marks it verified. Conflicting claims from different
   sources both remain, each attributed.
4. **Medicine verification** — `verify_medicine()` requires at least one
   verified source and at least one verified claim; records reviewer and
   timestamp. Failures raise `ValueError` (no partial transitions).
5. **Publication** — `publish()` requires `verified` status; sets
   `is_published` and writes an audit entry. Only now do RLS and
   retrieval expose the record.
6. **Rejection / rollback** — `reject()` (with reason) or
   `rollback_publication()` (unpublish + back to `pending_review` +
   version bump), both audited. Re-verification re-runs steps 2–5.

## 6. Retrieval and generation contract

- Search matches **generic name, brand names, ingredient names, strength,
  dosage form, and route** (normalized `ilike` terms, wildcards stripped,
  minimum term length 3), filtered to `is_published = true` **and**
  `verification_status = 'verified'`.
- Claims are returned only when individually verified, each with its
  source (title, URL, publisher, reference identifier). Claims without a
  usable source are dropped before generation. Unknown claim types
  (including any hypothetical dosage type) are never rendered.
- The generator lists present claim groups (uses, contraindications,
  warnings, interactions, side effects, storage) with per-claim source
  attribution, states that absence of information is absence from
  verified sources — never proof of safety — and keeps the
  no-dosage-advice footer. Missing sections are omitted, not filled.
- Empty results keep the Phase 1 honest fallback. Any database error
  fails closed to no results. Safety gating and the output guard are
  unchanged; database content cannot bypass them.

## 7. Adding a new medicine source

1. **Pick and document the source** in §3's table first: authority,
   jurisdiction, licence/reuse terms, update cadence. If reuse terms are
   unclear, link-and-cite only — do not bulk-copy text.
2. **Write/extend a parser** in `app/ingestion/parser.py` only if the
   source's format differs from the JSON/CSV payload in §4; map fields to
   the payload names exactly (including `source_type` whitelist values).
3. **Run ingestion staging** via `IngestionPipeline` (tests show the
   pattern; production use should be a reviewed operator script):
   validate → duplicate-check → stage. Review the `IngestionReport`
   (staged / rejected-with-reasons / duplicates) before proceeding.
4. **Review sources and claims** against the originals (workflow §5),
   then verify and publish. Never edit a published record in place —
   stage a new version, re-verify, publish, and roll back if needed.
5. **Add tests**: parser fixtures for the new format and one end-to-end
   staging test with the in-memory fake client
   (`backend/tests/fake_supabase.py`). Use placeholder names
   (`ExampleTablet`) in fixtures — never real medicine facts in tests.
6. **Record provenance**: source title/URL/reference identifier/accessed
   date must reach `medicine_sources`; claims must cite the exact source
   row they came from.

## 8. Applying the migrations (runbook — currently UNAPPLIED)

Migration order: `20261211170000_phase1_schema.sql` (applied),
`20261211170100_seed_safety_rules.sql` (applied), then the unapplied
Phase 2 set in timestamp order: `20261212120000_phase2_medicine_schema.sql`,
`20261212130000_phase22_jurisdiction.sql`,
`20261212140000_phase22_provenance.sql`,
`20261212150000_phase23_review_workflow.sql` (Phase 2.3 claim states,
correction chain, source licence/review status, expanded audit actions;
its constraint replacements are documented in the migration header). All are additive and seed nothing.

**Preflight evidence (2026-12-12, read-only inspection via the backend's
service-role client):** `medicines`, `medicine_sources`, `ingredients`, and
`medicine_brands` exist and contain **0 rows**; `medicine_claims`,
`ingestion_runs`, and `medicine_audit_log` do not exist yet. Because the
tables are empty, the composite identity unique index cannot collide with
existing rows and the `IN`/`''` column defaults affect no data.

Before applying, repeat/extend that check and complete these steps:

1. **Back up the live database.** Use the Supabase dashboard backup/PITR
   for the project, or `pg_dump` with the project's connection string from
   a trusted machine (never paste the DB password into chat — rotate it
   first if it was ever shared). Verify the backup is restorable.
2. **Inspect rows and constraints (read-only SQL):**
   ```sql
   select count(*) from public.medicines;
   select normalized_name, count(*) from public.medicines
     group by normalized_name having count(*) > 1;  -- must be empty
   select conname, pg_get_constraintdef(oid) from pg_constraint
     where conrelid in ('public.medicines'::regclass,
                       'public.medicine_sources'::regclass);
   ```
   Re-run the row-count inspection if anything was staged by hand since.
3. **Test on a disposable Supabase project first:** create a throwaway
   project, apply every migration in `supabase/migrations/` in timestamp
   order (SQL editor or `supabase db push` against the disposable ref),
   point the backend env at it, and smoke-test staging → source/claim
   verification → publish → retrieval with placeholder fixtures only.
   Discard the disposable project afterwards.
4. **Apply to live** in timestamp order, then verify: `\d public.medicines`
   shows `medicines_identity_unique` (with `country_code`) and the
   published-requires-verified check; `medicine_claims` has `reviewer`/
   `reviewed_at`; row counts are unchanged (still 0).
5. **Rollback:** schema rollback is manual (drop the new columns/index/
   tables in reverse order, using the backup if anything went wrong).
   Record-level rollback preferring application code:
   `rollback_publication()` / `rollback_run()` (§5, §10).

## 9. Limitations (Phase 2.1, updated Phase 2.2)

- No records are populated. DailyMed fetching is automated (Phase 2.2, §10)
  and CDSCO ingestion is manual-submission only; **no live ingestion against
  the real database has been run**, and bulk fetching remains an operator
  decision gated on licence confirmation per source.
- Search is normalized substring (`ilike`) matching, not relevance
  ranking or typo tolerance beyond the chat safety patterns.
- Verification is a manual reviewer workflow in code; there is no admin
  UI yet.
- The migrations have been contract-tested statically and against an
  in-memory fake client, not applied to the live Supabase project from
  this environment. A read-only preflight on 2026-12-12 confirmed the
  Phase 1 tables are empty and the Phase 2 tables do not yet exist; §8 is
  the required backup/disposable-project procedure before applying.

## 10. Phase 2.2 — jurisdiction and source adapters

Adapters live in `backend/app/ingestion/adapters/` and convert one trusted
source into raw records in the §4 payload shape. They never verify or
publish: output still passes the validator and is staged as
`pending_review`. Every adapter returns an `AdapterResult` —
`records`, `errors` (download/parse failures), `license_restricted`
(licence refusals), `missing_fields` (optional data the document lacked) —
and `IngestionPipeline.ingest_documents()` / `ingest_adapter_result()`
carry those diagnostics into the `IngestionReport` alongside staged /
rejected / duplicate counts. See `docs/sample-ingestion-report.json`
(generated from the synthetic test fixtures; no real facts).

### DailyMed adapter (`adapters/dailymed.py`)

- API v2, no key: `GET /spls.json?drug_name=...` →
  `GET /spls/{SETID}.xml` (SPL). The HTTP fetch is injectable for tests.
- SPL sections map to claims by LOINC code: `34067-9` indication,
  `34070-3` contraindication, `43685-7`/`34071-1` warning, `34073-7`
  interaction, `34084-4` side_effect, `44425-7` storage. The Dosage and
  Administration section (`34068-7`) is deliberately **not** mapped — the
  system stores no dosage claims.
- Generic name/strength/form/route/manufacturer are read from the SPL
  product/ingredient elements (title fallback for the generic name).
  Records are stamped `country_code=US`, jurisdiction `US` on source and
  claims, and `regulatory_status` stays `unknown`: presence on DailyMed is
  not an approval claim. Missing sections are reported in
  `missing_fields`, not invented; download and malformed-XML failures are
  reported per setid and never abort the run.
- Document identity is preserved for audit (§10 provenance): SETID as the
  source `reference_identifier`, SPL version as `data_version`, the SPL
  `effectiveTime` date (API published-date fallback) as `effective_at`,
  and a SHA-256 `source_hash` of the XML bytes as fetched. Claims carry
  their own `reviewer`/`reviewed_at`, set only when that claim is verified
  — verifying the source never verifies its claims.

### CDSCO adapter (`adapters/cdsco.py`) — manual submission only

CDSCO has no public API, so there is no fetcher. An operator submits a
document (title, https URL, submitter, and a licence attestation) plus
verbatim-transcribed claims; the adapter forces jurisdiction `IN`,
`source_type=regulator`, publisher `CDSCO`. Optional PDF attachments are
checked for readability via `pypdf`/`PyPDF2` (whichever is installed) for
the reviewer — claims are **never** auto-extracted from PDF text.
Missing required fields/attestation are reported, not defaulted. The
attestation is recorded as the source's `submitted_by` — evidence of
submission authority only, structurally separate from any reviewer or
verification state; transcribed claims remain unverified until reviewed.

### Licence guard and deferrals

`license_restricted_reason()` refuses hosts whose text is not licensed for
bulk reuse — currently `medicines.org.uk` (UK emc SmPC/PILs are
manufacturer copyright under MHRA/EMA approval). Refusals are reported in
`license_restricted` and produce no record; emc ingestion stays deferred
pending a licence review. WHO resources (EML/ATC lists) carry no
structured label claims and remain deferred as classification references.

### Conflicts, retries, rollback

- **Conflicting sources:** when an incoming record duplicates a stored
  identity, its claims are compared (`claims_for_medicine()`) with the
  stored claims. Texts not already stored under the same claim type are
  reported in `report.conflicts` with both texts and the incoming source;
  the stored record is never overwritten and both versions remain visible
  to the reviewer.
- **Retry idempotence:** re-running the same ingestion (adapter output,
  JSON/CSV, or CDSCO submissions) stages nothing new — every record
  resolves to its existing identity as a duplicate, with no conflicts when
  the content is unchanged.
- **Run rollback:** `MedicineRepository.rollback_run(run_id)` unpublishes
  everything that run staged and later published (audit `staged` rows
  carrying the run id), marks the run `rolled_back`, and returns the count.

### RxNorm assessment (evaluated; Phase 2.3 candidate)

The NLM RxNav **RxNorm API** was evaluated as an additional source. It is
a normalized drug-terminology service (RxCUI concepts), not a label
source: `findRxcuiByString`/`getDrugs` resolve names, `getAllRelatedInfo`
returns generic/brand/ingredient/dose-form relations, `getNDCs` /
`findRelatedNDCs` link concepts to NDCs (bridging to DailyMed products),
and `getApproximateMatch` / `getSpellingSuggestions` support search-side
fuzzy matching. Terms (verified at `lhncbc.nlm.nih.gov/RxNav`): free, no
licence or key needed up to 20 requests/sec/IP (100/sec with a free UMLS
UTS key), results should be cached 12–24h, monthly dataset releases
(version via `getRxNormVersion`), and apps must carry NLM's attribution
statement without implying endorsement.

Fit for MediMind: **identity enrichment only**. A future adapter could
canonicalize DailyMed ingredient names to RxCUIs, populate brand↔generic
links for US records, and store the RxCUI/version as provenance — but it
must never create `medicine_claims` (RxNorm carries no indications,
warnings, or other label text), must stay US-jurisdiction, and must avoid
the RxClass/SNOMED CT and proprietary-source-atom endpoints (licence
exceptions). Indian-market identity still comes from CDSCO/manual
submission. Implementation is deferred to a Phase 2.3 terminology task;
no RxNorm data is ingested today.

## 11. Phase 2.3 — curation, verification & publishing workflow

Central rule: **no medicine or clinical claim becomes available to users
merely because it came from an official source or passed ingestion
validation.** Staged records are invisible until a human reviewer verifies
the evidence claim by claim and an admin publishes.

```mermaid
flowchart TD
    A[Staged: pending_review, unverified] --> B{Source review}
    B -->|licence restricted| X[Source rejected / restricted]
    B -->|authenticity verified| C[Per-claim review]
    C -->|verified| D{All claims decided?}
    C -->|rejected| D
    C -->|needs_correction| E[Corrected claim: new pending version,<br/>old superseded, history kept]
    E --> C
    X --> A
    D -->|yes: no pending/needs_correction,<br/>verified sources + jurisdiction match| F[Medicine verified]
    D -->|no| C
    F -->|admin publishes; evidence re-checked| G[Published: retrieval may serve<br/>verified, attributed claims only]
    G -->|rollback / reject| A
```

### Review states

- **Claims**: `pending_review → verified | rejected | needs_correction`;
  corrected claims become `superseded`. Each claim row retains text, type,
  medicine + jurisdiction, source (via FK: title, URL, identifier, version,
  effective date, hash), reviewer + timestamp, decision notes/reason, and
  its correction link (`supersedes_claim_id` / `superseded_by_claim_id`,
  `data_version`).
- **Sources** are reviewed on three separate axes that must never be
  conflated: **licence** (`licence_status`: unknown/permitted/restricted — a
  restricted source cannot be verified as evidence), **authenticity**
  (`verification_status`/`is_verified` + reviewer), and the submitter's
  **attestation** (`submitted_by`, CDSCO — authority to submit, never proof
  of accuracy). Verifying a source never verifies its claims.
- **Medicines**: `pending_review → verified → published` (or `rejected`).

### Publication requirements (enforced in the repository, Phase 2.3)

`verify_medicine()` and `publish_medicine()` both re-run the same evidence
check (`_assert_publishable`), so publication cannot ride on stale state:

1. at least one **verified source**;
2. at least one **verified claim**;
3. **zero undecided claims** (`pending_review`/`needs_correction` block —
   one verified claim is never enough);
4. every verified claim rests on a **verified source**;
5. every verified claim's **jurisdiction matches** the medicine's country.

Retrieval additionally serves only claims that are verified *and*
attributed to a source *and* jurisdiction-matched to the medicine.
Pending, rejected, superseded, and needs-correction claims never appear.
Corrections to a verified claim supersede it immediately (it leaves
retrieval at once) and the replacement must be verified on its own —
verified text is never edited in place.

### Permissions and interface

There is **no HTTP review surface**. Review happens through
`ReviewService` (`backend/app/review/service.py`) via the operator CLI
(`python -m app.review.cli`, server-side only, service-role client never
exposed to a browser). Every command requires an identified actor from
`MEDIMIND_REVIEWER_NAME` + `MEDIMIND_REVIEWER_ROLE`:

| Action | reviewer | admin |
| --- | --- | --- |
| Queue/dossier inspection, source & claim decisions, corrections, licence decisions, medicine verify/reject | ✓ | ✓ |
| Publish, rollback publication/run | — | ✓ |

Unauthorized roles (or a missing name) are refused before any write.
The CLI prints JSON dossiers including associated sources, per-claim
states, conflicting claims (same type, differing texts/jurisdictions), and
missing metadata (e.g. undecided licence, absent reference/access dates).

### Audit model

Every decision writes a `medicine_audit_log` row with actor, timestamp
(row `created_at`), related medicine/claim/source/run ids, previous and
new values where applicable, and the reason: `staged`, `source_verified`,
`source_rejected`, `updated` (licence), `claim_verified`, `claim_rejected`,
`claim_correction_requested`, `claim_corrected` (old/new claim ids and
texts), `verified`, `published`, `rejected`, `rolled_back`.

### Corrections and supersession

`correct_claim` inserts a new claim (next `data_version`, `pending_review`,
same source/type/jurisdiction, `supersedes_claim_id` set, reviewer reason
in notes) and marks the old claim `superseded` with `superseded_by_claim_id`
set. The old row's text, reviewer, and timestamps are preserved untouched.
Superseded claims cannot be verified, rejected, corrected, or served.

## 12. Phase 2.4 — migration rehearsal, security validation, deployment readiness

### Rehearsal executed (vanilla PostgreSQL) / Supabase project NOT EXECUTED

On 2026-12-12 all six migrations were applied **in documented order** to a
disposable local PostgreSQL 16 container (Docker, `postgres:16-alpine`),
with the stubs Supabase itself provides pre-created (`anon`/
`authenticated`/`service_role` roles with `service_role BYPASSRLS`,
`pg_trgm` extension, `auth.users` + `auth.uid()`). Repeatable artifacts:
`scripts/rehearse_postgres.py` (39 checks), plus env-gated pytest suites
`backend/tests/test_postgres_integration.py` (direct PG) and
`backend/tests/test_supabase_integration.py` (PostgREST/repository level).

- **Migrations**: all applied with no errors (Phase 1, seed, 2.1, 2.2
  jurisdiction, 2.2 provenance, 2.3 review). Actual schema compared
  against intent: 11 public tables; identity unique index =
  `(normalized_name, strength_normalized, dosage_form_normalized,
  route_normalized, country_code)`; all named constraints present
  (published-requires-verified, flag/review sync, jurisdiction, hash
  format, licence values, audit-action whitelist); RLS enabled on all 11
  tables; 13 policies as intended.
- **Constraints (real PG enforcement)**: dosage claim type rejected; FK
  claim→source enforced; duplicate identity in same country rejected,
  different country allowed; publish-unverified, flag/status desync,
  verified-without-review, bad audit action, bad jurisdiction, bad
  licence value, and malformed SHA-256 all rejected.
- **RLS by role**: `anon` sees only published medicines and only verified
  claims of published medicines; `authenticated` cannot update medicines
  or insert claims (no grant — permission denied, not merely row-hidden);
  `anon` has no access to `ingestion_runs`/`medicine_audit_log`;
  `service_role` (BYPASSRLS) sees everything including pending rows.
  Frontend code contains no service-role reference (static test).
- **End-to-end (SQL level, synthetic fixtures)**: staged → source verified
  (claims stayed pending) → one claim verified + undecided blocks →
  second claim rejected → medicine verified → published → correction
  superseded old claim (disappeared from anon-visible verified claims) →
  run-scoped rollback unpublished only the run's record while a
  pre-existing published record stayed published.
- **NOT EXECUTED**: the repository-level E2E against a hosted disposable
  **Supabase** project (`test_supabase_integration.py` skips without
  `MEDIMIND_DISPOSABLE_SUPABASE_URL` + service-role key + `CONFIRMED=1`;
  no disposable project was configured in this environment), and any
  application to the production project (nothing was applied there).

Differences found vs. the in-memory fake: none that change conclusions —
the fake had hidden that constraint names for inline checks are
auto-generated by PostgreSQL (static tests updated accordingly), and
that vanilla PG needs the Supabase stubs above (documented divergence,
not a schema defect).

### Authorization hardening assessment (§5 of Phase 2.4 brief)

The CLI identity (`MEDIMIND_REVIEWER_NAME`/`MEDIMIND_REVIEWER_ROLE` env
vars) is **operator assertion, not authentication**: anyone who can run
the command and read the server env can claim any name/role, and the
audit actor is only as trustworthy as that assertion. It is acceptable
only as a local/ops-shell control on a trusted host. Production path:
(1) move review actions behind the FastAPI backend authenticated with
Supabase Auth JWTs verified server-side (signature/JWKS), (2) derive the
actor from the verified `sub` claim — never from client-supplied
headers — and roles from server-controlled `app_metadata`/a reviewer
table, (3) enforce the same reviewer/admin split in the service layer,
(4) keep the CLI as an emergency/batch tool whose env identity maps to a
named operator account on a locked-down host, (5) rotate/revoke via
Supabase Auth. RLS already prevents anon/authenticated writes to
medicine tables at the database level; application auth would protect
the review *actions*, which today have no network surface at all.

### Licensing and provenance audit

Public availability is **not** treated as redistribution permission;
`licence_status` defaults to `unknown` and only DailyMed is stamped
`permitted`, on the documented basis below. A reviewer can restrict any
source; a restricted source cannot be verified as evidence.

| Source | licence_status stamped | Basis / assumption |
| --- | --- | --- |
| DailyMed SPL (US) | `permitted` | US federal government label repository; SPL label text is manufacturer-submitted to FDA and generally reusable with attribution. Assumption recorded here; reviewer may restrict per-document. |
| CDSCO (manual submission) | `unknown` | Government publication with **no explicit reuse licence found** (§3). Operator attestation proves submission authority only — never licence permission or accuracy. Reviewer must record a basis (e.g. link-and-cite/internal use) before permitting. |
| Manufacturer PIL/SmPC, UK emc | `unknown`/`restricted` | Copyrighted label text; emc hosts are refused by the licence guard. Written permission required before `permitted`. |
| IPC monographs / NLEM lists | `unknown` | Copyrighted (IPC) or terms unconfirmed (NLEM); reference/link only until confirmed. |

### Production blockers (before live migration/ingestion)

1. Disposable **Supabase** project rehearsal of the repository-level E2E
   suite (skipped here) — vanilla-PG rehearsal passed 39/39 + 4/4
   integration tests, hosted-PostgREST behaviour is unproven.
2. Live backup + constraint/row inspection (§8), then operator-approved
   application of the four Phase 2 migrations in order.
3. Production reviewer authentication replacing env-var identity (§12
   above) before any network-exposed review action exists.
4. Per-source licence decisions recorded for the first real ingestions
   (CDSCO/manufacturer sources start `unknown` by design).
5. Rotate the Supabase DB password previously shared in chat (carried
   follow-up).

## 13. Phase 2.5 — hosted Supabase rehearsal (EXECUTED — 4/4 passed)

Status: **executed 2026-12-12** against the operator-confirmed disposable
project then configured in `backend/.env` (credentials loaded in-process,
never printed or committed). Execution record: §13.7. **Operator
clarification (2026-12-12): `backend/.env` now points at the production
project, which is currently bare — verified read-only: zero public
tables, no migrations applied. Treat `backend/.env` as production from
now on; no writes to it without the §8 runbook.** Production deployment
remains blocked on the items in §13.4–13.5, not on hosted evidence.

### 13.1 Prepared suite: `backend/tests/test_supabase_integration.py`

Env-gated (skips when unconfigured). Four tests, all using explicitly
fictional fixtures (`IntegrationTablet…`, `integration.invalid` emails),
each deleting everything it created:

| Test | Covers |
|---|---|
| `test_e2e_review_publish_retrieve_correct_rollback` | Service-role backend path: stage → verify source → verify claims individually → verify medicine → publish as admin → `search_published` retrieval → claim correction (old text gone from retrieval, new text withheld until verified) → run-scoped rollback leaves a pre-existing published record published. Audit `staged` row asserted. |
| `test_anon_sees_only_published_verified` | Real anon key: published medicine visible; staged-only medicine invisible; anon sees only verified claims of published medicines; unverified medicine's claims invisible. |
| `test_anon_restricted_tables_and_writes` | Real anon key: `ingestion_runs` / `medicine_audit_log` denied or empty; anon `UPDATE medicines` and `INSERT medicine_claims` rejected. |
| `test_authenticated_user_cannot_forge_role_or_write` | Real Supabase Auth: ephemeral user created server-side with client-supplied `user_metadata.role=admin`; signs in; test decodes the JWT and asserts `sub` matches the created user, `user_metadata` echoes the forged claim (proving it is client-controlled and must never be trusted), server-controlled `app_metadata` carries no admin role, and the authenticated user's write attempts are rejected. User deleted afterwards. |

Required variables: `MEDIMIND_DISPOSABLE_SUPABASE_URL`,
`MEDIMIND_DISPOSABLE_SUPABASE_SERVICE_ROLE_KEY`, and optionally
`MEDIMIND_DISPOSABLE_SUPABASE_ANON_KEY` (required for the last three tests),
plus `MEDIMIND_DISPOSABLE_CONFIRMED=1` as a deliberate-footgun guard.

### 13.2 Operator setup procedure (disposable project only)

1. Create a **new, throwaway** Supabase project in a non-production org.
   (Free-tier projects pause when idle — run the rehearsal promptly after
   creating it.) Copy the project URL and the `anon` / `service_role` keys
   from Project Settings → API. Never use the production project's keys.
2. Apply all six migrations in the §8 order. Either:
   - **SQL Editor:** paste and run each file separately, in order:
     `20261211170000_phase1_schema.sql`,
     `20261211170100_seed_safety_rules.sql`,
     `20261212120000_phase2_medicine_schema.sql`,
     `20261212130000_phase22_jurisdiction.sql`,
     `20261212140000_phase22_provenance.sql`,
     `20261212150000_phase23_review_workflow.sql`; or
   - **CLI** (requires an access token in an environment variable only,
     never committed): `npx supabase link --project-ref <REF>` then
     `npx supabase db push`.
3. Verify the hosted schema before running tests: tables/columns,
   identity unique index including `country_code`, all `CHECK`s listed in
   §12, foreign keys, RLS enabled on all 11 public tables with the §12
   policies, grants (no client grants on `ingestion_runs` /
   `medicine_audit_log`), and exactly 4 seeded safety rules.
4. Export the disposable credentials as OS environment variables
   (PowerShell example with placeholders — do not commit real values):

   ```powershell
   $env:MEDIMIND_DISPOSABLE_SUPABASE_URL = "https://<ref>.supabase.co"
   $env:MEDIMIND_DISPOSABLE_SUPABASE_ANON_KEY = "<disposable anon key>"
   $env:MEDIMIND_DISPOSABLE_SUPABASE_SERVICE_ROLE_KEY = "<disposable service-role key>"
   $env:MEDIMIND_DISPOSABLE_CONFIRMED = "1"
   ```

5. Run: `python -m pytest backend/tests/test_supabase_integration.py -v`
   from the repo root. Expected: **4 passed**. Then delete the disposable
   project.

### 13.3 Expected platform differences vs the vanilla-PG rehearsal

Not yet observed (hosted run pending); the following are the known
mechanism differences the hosted run will confirm or refute:

- Anon/authenticated access goes through PostgREST with real API roles
  instead of the rehearsal's `SET ROLE` simulation; denials surface as
  PostgREST errors (HTTP 401/403) rather than raw PostgreSQL errors.
- `auth.users` / `auth.uid()` are Supabase-managed (the rehearsal script
  stubs them and must not be pointed at a hosted project).
- `pg_trgm` is preinstalled on hosted projects; the rehearsal script
  creates it.
- `service_role` bypasses RLS on hosted projects exactly as simulated.
- Seeded safety rules and default privileges come from the migrations
  themselves, identical in intent to the rehearsal.

### 13.4 Production authentication assessment (requirements, not implemented)

No review/publishing HTTP endpoints exist, and none should be added until
this mechanism is implemented and tested:

- Verify Supabase Auth JWTs **server-side** on every privileged request
  (JWKS from `https://<ref>.supabase.co/auth/v1/.well-known/jwks.json` for
  asymmetric signing, or the project JWT secret env var), validating
  signature, `iss`, `aud`, and `exp`.
- Derive identity **only** from the verified token's `sub`; never from
  request parameters, headers supplied by the caller, or env vars.
- Assign roles **server-side only**: `app_metadata` set via the
  service-role admin API, or a server-side role table keyed by `sub`.
  `user_metadata` is client-writable (the Phase 2.5 test demonstrates a
  forged `role=admin` surviving into the token) and must never be trusted.
- Enforce role checks (reviewer/admin split from §12) on every privileged
  action, and write audit rows with the authenticated identity as actor.
- The existing local CLI with `MEDIMIND_REVIEWER_NAME` / `_ROLE` env
  assertion remains operator-local tooling only; it is authentication by
  assertion and must never be network-exposed as-is.
- The service-role key stays backend-held and is never exposed to the
  frontend (verified by `test_schema_intent.py`).

### 13.5 Backup and recovery readiness (review of §8)

§8 already provides: pre-migration backup with **restore verification**,
pre-migration row/constraint inspection (step 3), migration ordering,
post-migration schema + RLS verification, and explicit "no down migrations"
rollback limitations (step 5: restore from backup if wrong). Gaps closed
here:

- **Logical backup/restore commands** (add to migration-day runbook):
  `pg_dump "<DATABASE_URL>" -f backup_pre_phase2.sql` before applying;
  restore into a fresh database with
  `psql "<target-url>" -f backup_pre_phase2.sql`.
- **Recovery procedure:** restore the backup into a **new** project/database,
  repoint the backend env (`SUPABASE_URL`, keys, `DATABASE_URL`) at it,
  smoke-test (`/health`, one chat round-trip), then cut over. Never restore
  over the only copy.
- **PITR caveat:** point-in-time recovery requires a paid Supabase plan.
  Confirm the production plan before migration day; on free tier the
  verified logical backup above is the recovery path.
- Rollback remains limited by design: migrations are additive, there are no
  down scripts, and application-level rollback (`rollback_run`) only
  unpublishes records attributable to a specific ingestion run.

### 13.6 Phase 2.5 regression actually executed here

- `python scripts/rehearse_postgres.py` — **39/39 checks passed**
  (fresh disposable PostgreSQL 16 container, removed afterwards).
- `test_postgres_integration.py` — **4 passed** (env-gated, against the
  container).
- `test_supabase_integration.py` — **4 passed** against the hosted
  disposable project (§13.7); skipped in credential-free runs.
- Full backend suite — **113 passed, 8 skipped** (skips are the 4 hosted
  Supabase + 4 env-gated PostgreSQL integration tests).
- Frontend `npm run build` — passed; `npm run lint` — passed;
  Playwright `npm run test:e2e` — **9 passed**.

Remaining blockers before production: operator-run hosted rehearsal (§13.2),
JWT-based reviewer authentication (§13.4), live backup + inspection (§8),
per-source licence decisions, and DB-password rotation.

### 13.7 Execution record (2026-12-12)

- Preflight (read-only): Phase 1 schema already present (8 public tables,
  4 seeded safety rules, 0 medicines); all Phase 2 markers absent.
- Applied the four Phase 2 migrations in documented order over the direct
  DB connection (per-file commits, all succeeded). With Phase 1 already in
  place, the project now has all six migrations applied in order.
- Post-apply verification matched the PostgreSQL rehearsal exactly:
  11 public tables; identity unique = (normalized_name,
  strength_normalized, dosage_form_normalized, route_normalized,
  country_code); RLS enabled on 11/11 tables; 13 policies; 67
  check/FK/unique constraints; 4 safety rules.
- Hosted suite: first run 3 passed / 1 failed — the failure was a test bug
  (asserted a nonexistent `medicines.status` column; fixed to
  `is_published` + `verification_status`). Rerun: **4 passed** (~30 s),
  covering the full stage→verify→publish→retrieve→correct→rollback E2E,
  anon visibility limits, anon write/table restrictions, and the
  authenticated-user JWT/metadata-forgery checks.
- Cleanup verified afterwards: medicines back to 0 rows (fixtures deleted
  by the tests; audit rows retained by design).
- Platform differences observed: none material vs the vanilla-PG
  rehearsal. Denials surfaced as PostgREST errors as expected; only
  cosmetic supabase-py deprecation warnings (`timeout`/`verify` params).
- The disposable rehearsal project (the one configured in `backend/.env`
  at execution time) is deleted by the operator in the Supabase dashboard
  (Project Settings → General → Delete project); the agent has no account
  access to delete projects. `backend/.env` has since been repointed at
  the new bare production project (see status above), so its credentials
  no longer refer to the rehearsal project.
- Production project state (2026-12-12): bare/empty (0 public tables,
  verified read-only). Putting the schema there means applying all six
  migrations in §8 order after the §8 backup/inspection steps — not yet
  done, and not part of this rehearsal.
- Credential locations (operator-confirmed 2026-12-12): both the
  repo-root `.env` and `backend/.env` hold credentials for this same
  production project. Both are gitignored and untracked (verified).
  Treat either file as production credentials: no writes via either
  without the §8 runbook and operator approval. Note `app.config`
  loads `.env` before `backend/.env`, so keep the two files consistent
  (or delete the root copy) to avoid silent divergence.

## 14. Phase 2.6 — RxNorm identity enrichment

RxNorm (US National Library of Medicine) is used strictly as a
**terminology/identity** source: which RxCUI denotes a generic name,
brand, ingredient, or product. It contributes no clinical content.

### 14.1 Architecture

- `backend/app/ingestion/adapters/rxnorm.py` — `RxNormAdapter`, a
  read-only client mirroring the DailyMed adapter pattern (injectable
  transport, `AdapterError`, strict payload-shape validation).
- `backend/app/ingestion/identity_enrichment.py` —
  `IdentityEnrichmentService`: discovers candidates for one stored
  medicine, classifies them, and stages `pending_review` proposals.
- `MedicineRepository` gains mapping staging/review/lookup methods;
  `ReviewService` gains mapping decisions (reviewer role);
  `app.review.cli` gains `enrich`, `pending-mappings`,
  `accept-mapping`, `reject-mapping` (operator-run, service-role client,
  server-side only — still no HTTP review endpoints).
- Migration `20261212160000_phase26_rxnorm_identity.sql` creates
  `public.medicine_identity_mappings` and adds the audit actions
  `identity_enrichment_proposed` / `identity_mapping_reviewed`.
  **Not applied to production** (the production project in `backend/.env`
  is bare; its first schema application must run all seven migrations in
  order under §8 when the operator approves).

### 14.2 Endpoints used (base `https://rxnav.nlm.nih.gov/REST`)

| Endpoint | Used for |
|---|---|
| `/version.json` | Dataset release (e.g. `07-Dec-2026`) stored on every proposal |
| `/rxcui.json?name=&search=2` | Exact-name RxCUI lookup (0..many) |
| `/approximateTerm.json?term=&maxEntries=` | Scored fallback when exact lookup is empty (deduped by RxCUI, best score kept) |
| `/rxcui/{id}/properties.json` | Concept name + TTY confirmation |
| `/rxcui/{id}/historystatus.json` | Deprecated/remapped detection (`status`, `isCurrent`, `remappedDate`, remapped target when present) |
| `/drugs.json?name=` | Brand-name → SBD product concepts |
| `/rxcui/{id}/generic.json` | Brand/product → unbranded generic concept |
| `/rxcui/{id}/related.json?tty=IN` | Product → ingredient concepts |
| `/rxcui/{id}/ndcs.json` | NDC count for product concepts (metadata only) |

### 14.3 Identity matching rules

Discovery order per medicine: generic exact-name → (fallback)
approximate → stored ingredients (exact, then related-from-generic) →
stored brands (drugs → SBD, then generic counterpart). Proposals are
capped (5 generic candidates, 3 brand products) and deduped by
(kind, RxCUI). Deterministic classifications:

- `exact_name` — exact-name lookup hit confirmed by properties/TTY.
- `approximate` — approximateTerm-only hit; the raw RxNav relevance
  score is stored in `match_score` (a relevance score, **not** a
  probability).
- `ambiguous` — more than one candidate shares the exact-name result.
- `deprecated_remapped` — historystatus shows the RxCUI is not
  current/active (takes precedence; remap details go to review notes).
- `strength_form_mismatch` — product-level candidate (SCD/SBD/…) whose
  name does not contain the stored strength and/or dosage-form tokens.
  Comparison is token/substring based on normalized names; a `%`
  strength (e.g. `5%`) will not substring-match (normalization strips
  `%`), yielding a conservative mismatch for human review.
- `related` — derived via a relationship (brand→generic, or
  product→ingredient) rather than a name lookup.

Identity dimensions are never weakened: proposals attach to one
`medicine_id` (generic + strength + form + route + country already
fixed by the medicine row). Enrichment never merges medicines, never
treats similar names as identity, and never crosses jurisdictions —
an IN medicine and a US medicine with the same generic name receive
separate, independent mappings; RxCUI on an IN record is a US
terminology reference for reviewers only.

### 14.4 Provenance and review workflow

Every proposal stores: medicine id, kind
(`generic|brand|ingredient`), proposed RxCUI + name + TTY,
classification + raw score, ingredient RxCUI/name for ingredient rows,
NDC count (products), RxNorm **release version**, **endpoint** used,
**retrieved_at**, and review state
(`pending_review → accepted|rejected` with reviewer, reviewed_at,
notes; database-enforced sync check). Staging is idempotent per
(medicine, kind, RxCUI, release): re-running enrichment skips known
proposals, including rejected ones (no silent resurrection). **If any
accepted mapping exists, enrichment is a no-op — no API calls, no
writes** (checked in the service and again in the repository), so
manually reviewed identity is never overwritten by automation.
Likewise, accepting a second mapping for the same (medicine, kind) is
refused at the repository (stale or cross-release pending rows may be
rejected as cleanup, never accepted alongside an existing accepted
mapping), and rejected proposals cannot be accepted or revived by
re-enrichment. A new
RxNorm release may add fresh proposals alongside older pending ones;
reviewers see the release on every row. Enrichment proposals and
mapping reviews write audit rows (`identity_enrichment_proposed`,
`identity_mapping_reviewed`).

RLS mirrors claims: clients may read only `accepted` mappings of
published, verified medicines; writes are service-role only.

### 14.5 Reliability

10 s per-request timeout; up to 2 retries with exponential backoff
(0.5 s, 1.0 s) for network failures, HTTP 429 (honouring
`Retry-After`), and 5xx; other 4xx fail fast (404 on lookups = no
match). Malformed JSON/shapes raise `AdapterError` without retry.
Per-stage failures (e.g. brand search down) are collected in the
`EnrichmentReport` and do not block cleanly resolved proposals;
version failure aborts (no provenance, no proposals). Per-instance
caching prevents refetching the same concept repeatedly within a run;
there is no cross-process cache, so a new process always revalidates
against the current release.

### 14.6 Hard boundary and limitations

RxNorm enrichment **cannot**: create clinical claims of any type;
verify indications/contraindications/warnings/interactions/side
effects; supply dosage information (no dosage endpoint is called and
no dosage field exists); change any medicine's verification or
publication status; affect chat retrieval (accepted mappings are
identity bookkeeping, not rendered answers). There is no scheduler —
enrichment is operator-triggered via the CLI. Known limits: RxNorm is
US-centric (many IN brands will no-match; that is reported, never
guessed); approximate scores are relevance rankings; strength/form
comparison is lexical; NDC counts are package metadata, not identity
evidence; deprecated RxCUI remap targets are surfaced only when
RxNorm returns them.

## 15. Phase 2.7 — identity-aware retrieval

Accepted RxNorm mappings now participate in medicine lookup
(`MedicineRepository.search_published_with_identity`, used by
`MedicineRetriever` and therefore the chat path). Retrieval order is
unchanged in spirit: safety first (emergency → dosage refusal →
diagnosis refusal happens before any lookup), then exact-name search,
then identity resolution.

### 15.1 Matching rules

- **Accepted + authoritative classifications only.** Identity
  candidates come solely from `medicine_identity_mappings` rows with
  `review_status = 'accepted'` **and** classification `exact_name` or
  `related`. Pending/rejected rows never participate. Rows classified
  `approximate`, `ambiguous`, `strength_form_mismatch`, or
  `deprecated_remapped` are never identity evidence in retrieval,
  even if a reviewer accepted them for bookkeeping; nothing is ever
  auto-accepted or promoted by retrieval.
- **Deterministic term matching.** A search term matches an accepted
  mapping only by normalized equality with the RxNorm concept name,
  the ingredient name, the bracketed brand in SBD names
  (`… [Tylenol]`), or the RxCUI itself for digit terms. No fuzzy or
  substring identity matching: similar names are not identity.
- **Same publication rules.** Candidate medicines are fetched through
  the same published + verified + jurisdiction-filtered query as
  exact search and enriched with the same verified-claims-only,
  jurisdiction-checked enrichment. Identity never overrides a
  medicine's stored identity dimensions (generic, strength, form,
  route, country); two strengths sharing one RxCUI remain two
  medicines.
- **Ambiguity suppression.** If accepted mappings resolve a term to
  more than one distinct medicine (e.g. two strengths under one
  RxCUI) and none is already an exact match, no identity result is
  returned — a safe no-match for that path rather than a guess. A
  single unambiguous identity candidate is appended after exact
  results.

### 15.2 Jurisdiction isolation

The `jurisdiction` argument flows through both paths: identity
candidates are filtered by the medicine's `country_code` exactly like
exact results, and claim enrichment keeps its existing rule (a
claim whose jurisdiction differs from the medicine's country is not
served). There is no cross-jurisdiction fallback: with
`jurisdiction='US'`, an accepted mapping on an IN medicine yields
nothing; with `'IN'`, a US medicine is never returned through an IN
mapping. (Chat currently passes no jurisdiction, matching existing
behaviour; the parameter is honoured whenever supplied.)

### 15.3 Provenance separation

Identity-only results carry `_identity_match` metadata (match_kind,
mapping kind, RxCUI, RxNorm name, TTY, classification, release,
endpoint, accepting reviewer/timestamp). The response generator
renders this in its own section — *"Matched through accepted RxNorm
identity (terminology only — RxNorm is not a clinical source…)"* —
separately from claim attributions, which remain exclusively the
verified label sources. RxNorm text/scores never appear as claim
evidence, and no dosage information is involved anywhere in the path.

### 15.4 Failure behaviour and limitations

Fail-closed preserved: no database → no results; core search failure
→ `[]`; identity-path failure (e.g. mappings table absent on a
not-yet-migrated project) degrades to exact results only, never to
guessed identities. Identity candidates are located by term-scoped
equality on repo-maintained normalized columns
(`proposed_name_normalized`, `ingredient_name_normalized`,
`brand_name_normalized`, `proposed_rxcui`) with accepted/authoritative
partial indexes (Phase 2.7.1 migration), keyset-paginated by `id`
(`id > last_seen` + limit, not offset) with an end-of-fetch
exact-count recheck (`limit(0)`, exact count) and duplicate-ID
detection — any drift between the collected set and the
database-reported total raises and the identity path fails closed
rather than resolving from a partial page (the earlier global
500-row Python scan is removed; ambiguity is evaluated over the
complete term-matching set). Residual limitation: an insert plus a
delete that net to zero during the fetch are indistinguishable from
no change by count alone. The normalized columns are maintained by
`stage_identity_mappings` and, since Phase 2.7.2, enforced by the
database itself: `normalize_identity_name()` plus the
`medicine_identity_mappings_normalize` BEFORE INSERT/UPDATE trigger
recompute all three columns from their source columns on every write
(brand key only for `mapping_kind='brand'`, from the bracketed SBD
brand), whichever client wrote the row; the repository still sends
identical values as defense-in-depth for non-PostgreSQL test doubles.
Databases migrated before Phase 2.7.1 backfill via that migration's
UPDATE (before Phase 2.7.2, via its repair update) and degrade to
exact-only retrieval until migrated. Other
limitations: identity matching inherits the entity extractor's
inputs (quoted/capitalised terms; lowercase unquoted mentions are
not search terms, exactly like exact search); accepted `related`
mappings are trusted because a human accepted them (classification
records provenance, the review is the control); brand matching
relies on the bracketed-brand convention in SBD names. No migration
was required for Phase 2.7 itself (Phase 2.6 table suffices);
Phase 2.7.1 adds the normalized columns/indexes above — additive,
validated in the PostgreSQL rehearsal, **not applied to production**.
Phase 2.7.2 adds only the normalization function/trigger above
(additive; Phase 2.7.1 file unchanged) — likewise validated in the
rehearsal, **not applied to production**.

## 16. Phase 2.8 — medicine retrieval evaluation benchmark

A deterministic, offline benchmark measures retrieval correctness
without ever rewarding extra results. It lives in
`backend/evaluation/medicine_benchmark.py`, is guarded by
`backend/tests/test_medicine_evaluation.py`, and regenerates its
reports with `python scripts/run_medicine_evaluation.py` →
`docs/evaluation/phase28-medicine-benchmark.json` (machine-readable,
byte-reproducible: no timestamps/UUIDs) and
`docs/evaluation/phase28-medicine-benchmark.md`.

### 16.1 Dataset and execution

- **Synthetic only.** Fourteen invented medicines (13 published through
  the real verify/publish pipeline inside the in-memory fake, 1 staged
  only), fictional brands/ingredients/sources, claim texts explicitly
  labelled synthetic, `regulatory_status` stays `unknown`. No real
  medicine facts; nothing is seeded into any real database. The
  benchmark pins database credentials empty and disables chat storage
  before running, so it cannot touch a real project.
- **Identity fixtures are separate from clinical fixtures.** RxNorm-style
  mappings (fictional RxCUIs) are staged via the repository and decided
  explicitly through the review service: accepted aliases, a rejected
  proposal, a pending-only proposal, an accepted-row
  `deprecated_remapped` and an accepted-row `approximate` (score 9.9),
  jurisdiction-scoped aliases, an alias on an unpublished medicine, and
  one shared alias deliberately accepted on two strengths. Unreviewed
  proposals are never ground truth.
- **50 cases in 8 categories** (A exact identity 6, B brand/generic 5,
  C query variation 7, D wrong-identity traps 7, E jurisdiction 6,
  F ambiguity 4, G missing/unavailable 9, H chat safety 6). Every case
  carries an explicit rationale. Retrieval cases run on identical data
  through both `search_published` (exact-only) and
  `search_published_with_identity`; degradation variants (database
  down, identity table missing, lying exact-count) reuse the same
  tables through wrapper clients. Chat cases run the real
  `ChatService` (emergency/dosage/diagnosis refusals, identity match
  with no verified claims left, attributed identity match, honest
  fallback).

### 16.2 Results (deterministic; regenerate to reproduce)

- Retrieval cases matching ground truth: exact-only **44/44** against
  exact-path expectations, **37/44** against the final expected set;
  identity-aware **44/44**. The identity path improves exactly the 7
  alias cases (B1, C2, C4, C7, D1, D2, E6) and regresses **none**.
- Exact-match accuracy 1.0 (21/21); correct identity resolution rate
  1.0 (7/7); false-positive identity rate 0.0 (0/7 tagged results);
  wrong-strength 0.0 (0/3), wrong-formulation 0.0 (0/2) — the shared
  alias case is suppressed instead of returning a wrong strength;
  ambiguity suppression 1.0 (2/2); jurisdiction leakage 0.0 (0/6);
  fail-closed rate 1.0 (5/5 degradation cases); clinical claim
  attribution completeness 1.0 (84/84 claims in returned rows);
  safety-priority regressions **0** (6/6 chat cases pass, including
  no RxNorm leakage into claim lines and no clinical rendering for
  the identity-matched medicine whose verified claims were withdrawn).

### 16.3 Known limitations (measured, not hidden)

- Punctuation is not stripped from search terms: `zorvaxin!!` matches
  nothing (C5). Candidate fix: run the safe term through
  `normalize_name` before equality/ilike use — not changed in this
  phase, which is measurement-only.
- Exact brand/generic search is substring-based: `bravorol` also
  returns the `Bravorol Forte` record (B4). Deterministic, but not
  exact-string identity; identity mappings remain equality-based.
- No fuzzy/spelling tolerance by design (C6); chat entity extraction
  only sees quoted/capitalised terms (§15.4), which this
  retriever-level benchmark does not score.

### 16.4 Concurrency hardening assessment

Residual keyset windows (§15.4) were assessed for a transactional
snapshot requirement. Decision at Phase 2.8: **a database-side snapshot read is
recommended as follow-up, not implemented in this phase** — and the
existing fail-closed recount behavior must not be weakened meanwhile.
The full assessment (residual risks: net-zero insert+delete,
acceptance-state flips between mapping and medicine fetches, contents
edits; recommendation: one-statement/RPC snapshot fetch for the
identity path only; 5-step test plan) is recorded in the benchmark
report (`concurrency_assessment` in the JSON, rendered in the
Markdown) so it travels with the numbers it qualifies. Worst-case
impact today is bounded: a concurrent reviewer write during a single
request can at most stale one terminology resolution — medicine
fetching always re-filters published+verified+jurisdiction, and
RxNorm content can never become a clinical claim — but that is not
snapshot consistency and must not be claimed as such, especially
before reviewers operate concurrently. *(Implemented in Phase 2.9 —
see §17.1; §16.3's punctuation/substring bullets are likewise
superseded by §17.)*
- Still blocking production (unchanged): JWT reviewer authentication
  (§13.4), per-source licence decisions, password rotation if any such
  project is retained, and the §8 live-backup/migration runbook for the
  real production project.

## 17. Phase 2.9 — retrieval consistency and query normalization

Three changes, measured against the Phase 2.8 benchmark baseline
(before-state saved and diffed case-by-case; §17.4). No emergency →
dosage → diagnosis → verified-medicine → generic priority changed;
no claim can appear without its verified-source attribution; RxNorm
remains terminology-only.

### 17.1 Snapshot-consistent identity retrieval

New additive migration
`20261212190000_phase29_identity_snapshot.sql` (10th migration;
Phase 2.7.1/2.7.2 files unchanged) defines
`public.identity_candidates_for_terms(p_terms text[], p_jurisdiction text)`
as a `LANGUAGE sql STABLE` function whose body is **one SELECT**:
accepted mappings (`review_status='accepted'`, classification
`exact_name`/`related`) whose normalized lookup column or RxCUI
equals a term, joined to medicines with `is_published` and
`verification_status='verified'`, jurisdiction filtered in the same
statement, **no row cap** (complete candidate set; ambiguity is
evaluated over all of it), `ORDER BY medicine_id, mapping_id`.
Returns mapping provenance (kind, RxCUI, name, TTY, classification,
release, endpoint, reviewer, reviewed_at) plus medicine identity
fields only — no claim/dosage content. `EXECUTE` is revoked from
PUBLIC and granted to `service_role` only.

**Consistency guarantee, precisely:** a single SQL statement executes
against one snapshot — under READ COMMITTED, the committed state as
of statement start; inside REPEATABLE READ/SERIALIZABLE, that
transaction's snapshot. A concurrent accept/reject, publish/unpublish,
or verify flip is wholly visible or wholly invisible to one RPC
call, never partial. This claim rests on the one-statement shape,
not on pagination or recounting. Scope limits: PostgREST runs each
RPC in its own transaction (no cross-request consistency); subsequent
brand/ingredient/claim enrichment reads are separate queries that
re-filter to verified state (safe-direction only); exact-search
column reads are not snapshotted (§17.5).

Repository: `search_published_with_identity` candidate resolution is
RPC-first whenever the client exposes `rpc()`; returned rows are
re-verified by the deterministic Python term matcher before use, and
the existing ambiguity suppression is unchanged. **Any RPC failure
(including function-not-found on an unmigrated project) degrades
identity resolution to exact-only** — fail closed, never a partial
candidate set. The Phase 2.7.2 keyset path remains only as fallback
for clients without `rpc()` (test doubles), keeping its drift
recount; it makes no snapshot claim.

Tests: PostgreSQL integration
(`test_identity_snapshot_rpc_consistency`) drives two connections —
an uncommitted accept+verify+publish bundle is invisible, then
visible together; reject and unpublish flips behave the same;
jurisdiction is filtered in-database; and a REPEATABLE READ reader
stays on its frozen snapshot across a committed publish flip until
it commits. Unit tests cover RPC failure → exact-only, junk-row
re-verification, RPC ambiguity suppression, and fake-RPC
execute-time snapshot atomicity (`test_query_normalization.py`).
The rehearsal probes the pair, the jurisdiction filter, and anon
EXECUTE denial. Hosted PostgREST verification remains the separate
deployment-readiness task (§17.5).

### 17.2 Safe punctuation normalization

`_safe_term` now lowercases/strips, protects decimal points between
digits, and collapses every other punctuation run (including `%`/`_`
LIKE wildcards) to one space. Benchmark C5 (`zorvaxin!!`) resolves
exactly like `zorvaxin` on both paths. Deliberate negatives, all
tested: internal punctuation splits tokens (`zorva-xin` →
`zorva xin` ≠ `zorvaxin`, no match); decimals never collapse
(`1.5 mg` ≠ `15 mg`, both directions); `%` stays neutralized
(`5%` → `5`, length-guarded; `500%` → `500`, equal to no stored
strength under exact equality). Exact vs identity match distinction
is preserved: normalization only canonicalizes the term; identity
results still require an accepted authoritative mapping and carry
`_identity_match` provenance, exact results never do.

### 17.3 Substring matching assessment → exact normalized equality

Compared options: (a) existing substring (`ilike %term%`) — returns
qualified variants for base terms (`bravorol` → `Bravorol Forte`)
and every similar record for partial terms (`zorva` → all Zorvaxin):
misleading exact-match behaviour, though never a clinical claim;
(b) token-boundary matching — still returns `Bravorol Forte` for
`bravorol` (token present) and `Bravorol Forte` for generic
`bravonil` (token present): same ambiguity, slightly narrower;
(c) exact normalized equality — the term must equal the whole
normalized value: no false neighbours, consistent with the
equality-based identity path and the Phase 2.7.1 normalized columns.
Decision: **(c)** for identity columns, brands, and ingredients.
Whole-value terms keep working through their own columns (`500 mg`
via `strength_normalized`, `capsule` via `dosage_form_normalized`);
partial terms return the honest no-match/fallback instead of a
guessed neighbour. The pre-existing per-column `limit(5)` on exact
search is unchanged (§17.5). One repository test that relied on
substring ingredient matching was updated to the full term.

### 17.4 Benchmark before/after (deterministic JSON; every change listed)

Before: 50 cases (44 retrieval + 6 chat). After: 54 cases
(48 + 6) with regression cases C8 (decimal strength), C9 (internal
punctuation), C10 (partial name), D8 (15 mg counterpart) added.
Case-outcome diff is exactly:

| Case | Before (exact / identity) | After (exact / identity) | Why |
|---|---|---|---|
| B4 | bravonil5 + bravonilForte10 | bravonil5 only | §17.3 exact equality |
| C5 | ∅ / ∅ | zorva250+z500+Cap500 on both | §17.2 punctuation |

plus the 4 new cases (C8 `decimol1p5` only, C9 ∅, C10 ∅, D8
`decimol15` only), and two mechanism-only variant updates with
identical outcomes (G6/G7 now fail at the RPC; G8/G9 lying-count now
explicitly exercises the non-RPC keyset fallback). No other case
changed outcome. Metrics: exact-match accuracy 1.0 (21/21 → 24/24);
correct identity resolution 1.0 (7/7); false-positive identity 0.0
(0/7); wrong-strength 0.0 (0/3 → 0/5); wrong-formulation 0.0 (0/2);
ambiguity suppression 1.0 (2/2); jurisdiction leakage 0.0 (0/6);
fail-closed 1.0 (5/5); attribution 1.0 (84/84 → 92/92);
safety-priority regressions 0. Exact-only final-set matches
37/44 → 41/48; identity-aware 44/44 → 48/48; improvements list
unchanged (B1, C2, C4, C7, D1, D2, E6); regressions none.

### 17.5 Migration requirements and remaining limitations

- **Production:** apply `20261212190000` (after 20261212180000, §8
  runbook) before claiming snapshot identity resolution there. Until
  then, production clients (which expose `rpc()`) fail the RPC call
  and degrade identity resolution to exact-only with a logged
  warning — safe, but the terminology feature is off. Verified only
  in the vanilla PostgreSQL rehearsal; hosted Supabase rehearsal
  remains NOT EXECUTED and is a separate approval-gated task.
- Keyset fallback (non-RPC clients only) retains its Phase 2.7.2
  residual windows; do not describe it as snapshot-consistent.
- Exact search keeps its per-column `limit(5)`; snapshot scope does
  not cover exact reads or post-snapshot enrichment (§17.1).
- `%` is neutralized, not preserved (§17.2); decimal-containing
  terminology names remain unreachable by identity lookup because
  identity columns store `normalize_name` output (unchanged).
- Files: migration `20261212190000_phase29_identity_snapshot.sql`;
  `backend/app/repositories/medicine_repository.py`;
  `backend/tests/fake_supabase.py` (rpc emulation);
  `backend/evaluation/medicine_benchmark.py` + regenerated
  `docs/evaluation/*`; `backend/tests/test_query_normalization.py`
  (new), `test_medicine_evaluation.py`, `test_identity_retrieval.py`,
  `test_medicine_repository.py`, `test_postgres_integration.py`,
  `test_schema_intent.py`; `scripts/rehearse_postgres.py`;
  this section.
- Still blocking production (unchanged): JWT reviewer authentication
  (§13.4), per-source licence decisions, password rotation if any such
  project is retained, and the §8 live-backup/migration runbook for the
  real production project.
