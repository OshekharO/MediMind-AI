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
