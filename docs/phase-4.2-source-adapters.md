# Phase 4.2 — Source Adapters

All adapters are file-based and operator-fed. None fetches from the network.
Eligibility is enforced by `source_registry.eligibility` before parsing;
licence evidence can be supplied per run (`--licence-evidence`) or recorded
once via `source register`.

## Supported (published policy permits reuse; reviewer still decides licence per row)

| Source id | Adapter | Formats | Extracts | Discards / never does |
|---|---|---|---|---|
| `pib_pmbjp` | `PibAnnexureAdapter` | PDF, TXT, CSV | Generic identity strings from annexure lines/tables; strength+form via `parse_generic_string` | Header/footer lines skipped; no claims (identity only) |
| `nppa_prices` | `NppaListAdapter` | PDF, TXT, CSV, JSON, XLSX | Formulation name, strength column, form | Ceiling prices and pack sizes stripped/discarded; no claims |

## Permission-required (refuses without recorded licence evidence)

| Source id | Adapter | Formats | Notes |
|---|---|---|---|
| `pmbi_products` | `PmbiCsvAdapter` | CSV, XLSX, JSON | Generic string parsed for strength/form; Drug Code → `reference_identifier`; MRP/unit/group discarded; combos opaque |
| `nlem` | `StructuredRecordAdapter` | CSV, JSON, XLSX | Operator transcription of NLEM rows (medicine, strength(s), form(s)); PDF layout deliberately not auto-parsed (quarantined with explanation) until MoHFW clarification + a proven layout parser exist |
| `ipc_nfi` | `StructuredRecordAdapter` | JSON, CSV | Only under IPC written permission; claims allowed (6 types, dosage rejected) |
| `ipc_pharmacopoeia` | `StructuredRecordAdapter` | JSON, CSV | Identity corroboration only in intent; no claim guidance supplied by the adapter beyond transcribed values |
| `sun_pharma`, `cipla`, `dr_reddy`, `lupin`, `zydus`, `torrent_pharma`, `abbott_india` | `StructuredRecordAdapter` | JSON, CSV (PDF/HTML must be operator-transcribed) | Per-MAH licence evidence required. No manufacturer website is ever fetched or scraped; Sun/Cipla sampled terms prohibit it expressly |

## Manual-only

| Source id | Adapter | Notes |
|---|---|---|
| `cdsco_manual` | `CdscoManualFileAdapter` wrapping existing `CDSCOAdapter` | JSON submissions with `licence_attestation`; jurisdiction forced IN; file hash stamped onto sources; claims are operator transcriptions only (never PDF-scraped). Automated CDSCO collection remains excluded (next row) |

## Excluded (always refuse, with reason printed)

| Source id | Why |
|---|---|
| `mohfw_stg` | Guideline statements are not label claims; documents contain dosing regimens that must not be ingested; licence/gov­ernance unresolved |
| `cdsco_sugam_web` | CDSCO prohibits reproduction without permission; search UI JSON is not a licensed API |

## Common adapter contract

- Input: local file path + operator + optional licence evidence, source
  URL, effective date, data version, accessed-at.
- Output: `AdapterResult` (records, quarantine `errors`, licence refusals,
  missing-field notes) feeding the existing pipeline unchanged.
- Every record: `country_code=IN`, source jurisdiction IN, claim
  jurisdiction IN, `licence_status=unknown`, `source_hash` = SHA-256(file).
- Quarantine reasons include: missing generic name, ambiguous strength
  (bare number), duplicate identity within file, unsupported/dosage claim
  type, malformed JSON/PDF, missing https source URL.
- `parse_generic_string`: trailing pharmaceutical-form suffixes and
  unit-bearing strength tokens are split deterministically; leftover bare
  numbers quarantine the row; `+` combinations are preserved verbatim in
  the name with `ingredients=[]`.

## Limitations (honest)

- PDF support is text-line based (pypdf). Dense multi-column annexure
  layouts may quarantine many rows; the 5% gate exists to stop and fix
  parsing rather than guess. Column layouts must be confirmed on real
  PIB/NPPA samples at pilot time — none are assumed beyond line/table
  shapes the parsers handle today.
- HTML/API ingestion is not implemented for any Indian source: no
  licence-clear API exists among the researched sources, and HTML label
  scraping is refused by manufacturer terms. The existing DailyMed
  adapter remains the only network adapter (US scope, unchanged).
- Excel: first worksheet only, header row required.
