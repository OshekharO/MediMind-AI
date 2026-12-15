# Phase 4.47 — Manufacturer acquisition, ingestion, and publication preparation

**Verdict: PASS WITH LIMITATIONS**

Phase 4.46 registered 16 manufacturer sources but deferred live acquisition.
Phase 4.47 executes that deferred work end to end under the owner
authorization already recorded in 2026-12-14 (no reconfirmation was requested
or needed): official public catalogue discovery and fetch for all 16
registered manufacturers, content-addressed preservation with manifests,
HTML extraction through `ManufacturerDocumentAdapter`, identity-only
ingestion into `pending_review`, reconciliation against the database, and a
publication-eligibility package evaluated through the existing pure gates.

No medicine was published in this phase. No clinical claim was extracted or
published. The published baseline is byte-for-byte unchanged: 1,274 published
IN medicines, 0 published claims on published medicines.

## 1. Acquisition (official public documents only)

Fetching was sequential, rate-limited (0.7–0.8 s), with an honest user agent.
No bot wall, CAPTCHA, login, or access control was bypassed anywhere. Each
fetched document is stored content-addressed under
`backend/var/source_documents/manufacturers/<source_id>/<sha256[:12]>_<slug>`
(gitignored, reproducible from the manifests) with a per-run
`manifest_<ts>.json` recording URL, final URL, HTTP status, SHA-256, size,
content type, fetch timestamp, source id, and `acquisition_status=stored`.

| Manufacturer | Official source fetched | Outcome |
|---|---|---|
| Sun Pharma | `sunpharma.com/india-products/` HTML table (~1,312 rows) | Stored; ingestion primary. Two legacy PDF lists preserved as superseded duplicates. |
| Mankind Pharma | `mankindpharma.com/products/all-products/` table (~405 rows) | Stored; ingestion primary. Official Dec-2024 PDF list preserved as superseded duplicate. |
| Alkem | `alkemlabs.com/our-offerings/rx-products` table (~831 rows) | Stored after one connect-timeout retry. |
| Sanofi India | Three official India pages (pharmaceutical, vaccine, specialty care) | Stored (81 candidate rows). |
| Abbott India | `abbott.in/products/a.html`–`z.html` A–Z listing (26 pages) | Stored. The therapy-areas anti-infectives page was also preserved but not separately ingested (overlaps the letter pages). |
| Cipla | Individual public `ciplamed.com` Foracort page | Stored; **0 ingested** (see §4). Product index is JS/login-rendered; no public structured endpoint identified within the time box. |
| Lupin | India therapy prose pages + JS product finder | Stored; **0 ingested**. Finder is Next.js/Strapi-driven; no public structured endpoint identified. |
| Torrent Pharma | DPCO matters page + Jan-2026 ONCO PDF | Stored; **0 ingested**. PDF is a scanned image with no text layer (OCR out of scope). |
| Zydus | `zyduslife.com/products` (48 tables) | Stored; **ingestion deliberately withheld** (see §4). |
| Dr Reddy's | Official domains probed | **Inaccessible**: Cloudflare 403. No bypass attempted. |
| Pfizer | `pfizer.in` / `pfizer.com/in` | **Inaccessible**: DNS failure; Cloudflare 403. |
| GSK | `in.gsk.com` / `gsk.com/en-in` | **Inaccessible/wrong jurisdiction**: DNS failure; 404. GB pages were excluded rather than relabelled Indian. |
| Bayer | `bayer.in` | **Inaccessible**: WAF 403 (twice). |
| Merck | `merckgroup.com/in-en`, `merck.in` | **Inaccessible**: Akamai 403. |
| Novartis (IN) | Official India site probed | Corporate pages only; no public India catalogue found. |
| AstraZeneca India | Official India site probed | Corporate pages only; no public India catalogue found. |

16 of 16 manufacturers were probed; 9 yielded preserved documents (5 ingested,
4 fetched-not-ingested with reasons above); 7 are documented inaccessible or
catalogue-less. Previously excluded sources (`cdsco_sugam_web`, `mohfw_stg`)
remain excluded.

## 2. Extraction (`ManufacturerDocumentAdapter`, HTML support)

`backend/app/ingestion/document_adapters.py` gains HTML handling in the
manufacturer adapter only (no other adapter changed behaviour):

- `_HtmlTableExtractor` collects outermost tables (script/style skipped);
  `_html_table_rows` keeps tables whose first row carries ≥2 recognised
  identity headers (brand/generic/molecule/strength/form/sku…) and maps cells
  by normalised header key.
- Abbott India pages have no tables: MOLECULE/FORM/STRENGTH/BUSINESS-AREAS
  text blocks are parsed, with the preceding brand heading captured.
- **No prose fallback for HTML.** A table-less page without explicit
  MOLECULE blocks yields zero rows — navigation/marketing prose can never
  become a medicine identity (this is what keeps CiplaMed/Lupin prose at 0).
- Strength-cell identity adoption: where the generic cell is bare but the
  strength cell itself parses as "Name strength" (Alkem), that identity is
  adopted; a bare strength value stays a fallback; a strength cell with no
  strength at all quarantines the row.
- Dosage-form fallbacks in order: parsed form → form column → SKU-derived
  form (with trailing `Inj`/`Tab`/… stripped from the generic name).
- Brand capture from explicit brand columns only, with sanity discards
  (URLs, >60 chars, placeholders). Brands never come from prose.
- Guards: placeholder generics (`(blank)`, `-`, `NA`, …), parenthesised
  descriptors (`(Device - …)`), overlong (>60) composition-paragraph strength
  cells, and — added after live-run reconciliation — generic names or dosage
  forms over 200 characters quarantine explicitly instead of failing record
  validation. Bare strength-less/form-less rows stage only from structured
  rows carrying an explicit brand (official Brand|Molecule catalogues).
- Claim-bearing rows quarantine with an explicit identity-only reason. The
  adapter emits **zero claims** in all paths; `manufacturer` is stamped from
  the registered publisher, never from row text; every source row is stamped
  `extraction_meta = {layout, format, manufacturer_source}`.

## 3. Ingestion reconciliation (identity-only, `pending_review`)

Runs executed via the ingestion CLI (`MEDIMIND_OPERATOR_NAME=super-admin`,
Phase 4.47 licence evidence recorded per run). Staging is identity-only into
`pending_review`; duplicates attach their source row (with provenance and
brand) to the existing medicine without altering its publication state.

| Source | Rows seen | Adapter valid | Staged (new) | Duplicates attached | Rejected |
|---|---|---|---|---|---|
| `sun_pharma` | 1,311 | 1,071 | 837 | 234 | 0 |
| `mankind_pharma` | 404 | 349 | 348 | 0 | 1 |
| `alkem` | 830 | 610 | 528 | 82 | 0 |
| `sanofi` (3 runs) | 81 | 70 | 70 | 0 | 0 |
| `abbott_india` (26 runs) | 613 | 549 | 511 | 28 | 10 |
| **Total** | **3,239** | **2,649** | **2,294** | **344** | **11** |

Accounting closes exactly for every source (`valid = staged + duplicates +
rejected`; `valid + quarantined = rows seen`). The 11 rejections are
validator length limits (generic name / dosage form > 200 chars on 9 Abbott
and 1 Mankind long-cell rows, plus one >200-char dosage form) — the new
adapter guards above convert this class to explicit quarantine for future
runs; staged results are unaffected either way. Junk classes quarantined
during extraction include duplicate identities, ambiguous strengths,
strength-less strength cells (e.g. "Multivitamin, Multiminerals" in a strength
column), `no medicine name` fragments, placeholder/descriptor cells, and
overlong composition paragraphs. Letter pages `j`/`y` contributed 0 valid rows
(genuinely empty/small listings) — recorded as observed, not assumed.

Database after ingestion (verified by direct query):

- IN `pending_review`: 2,033 → **4,327** (+2,294 — exactly the staged total).
- IN verified/published: **1,274 (unchanged)**; `is_published=true` = 1,274.
- US pending 8,584; GLOBAL pending 963 (both unchanged).
- Verified claims on published medicines: **0** (7 pre-existing verified
  claims sit on unpublished medicines and remain non-retrievable).
- New `medicine_sources` rows: Sun 1,071, Alkem 610, Mankind 348, Sanofi 70,
  Abbott 539 — every row `licence_status=permitted` (propagated from recorded
  decisions) and **100% carry non-null `extraction_meta`** (the first
  non-null values in the table; historical rows remain honestly NULL).
- 253 duplicate source rows attached to already-published medicines (Sun 191,
  Alkem 46, Abbott 16) as additional evidence only; no published record was
  modified in status, identity, or claims.
- 2,231 brand rows (`medicine_brands`) captured across the evaluated
  manufacturer medicines.

Some staged names are messy (salt/excipient strings from long molecule cells,
e.g. Abbott entries). They sit in `pending_review` precisely so a human
identity reviewer dedups/cleans them; nothing messy is public (see §5).

## 4. Fetched but not ingested (deliberate withholdings)

- **Zydus (withheld):** the products page has 48 BRAND|Therapy|SKU|STRENGTH
  tables mixing jurisdictions in one HTML document without machine-readable
  section scoping, and no generic-name column. Ingesting it risks presenting
  non-Indian products as Indian — jurisdiction falsification. Documents are
  preserved; ingestion awaits a jurisdiction-scoped official source.
- **Cipla (0):** the one public product page is unstructured prose; the
  adapter's no-prose-fallback rule correctly yields zero records rather than
  guessing identities from marketing text.
- **Lupin (0):** therapy pages are prose (brand+generic, mostly no strength);
  the product finder is a JS/Strapi application with no discoverable public
  structured endpoint.
- **Torrent (0):** the only structured candidate is a scanned-image PDF with
  no text layer.

## 5. Publication preparation (no publication executed)

`verify_medicine`/`publish_medicine` (`_assert_publishable`) require a verified
medicine identity, a verified source, ≥1 verified clinical claim, recorded
approved regulatory status for the medicine's own jurisdiction, and an
authenticated publisher holding `review.publish` (or an audited Super Admin
bypass). Identity-only manufacturer records satisfy none of the clinical gates
— by design.

Every distinct `pending_review` medicine carrying a manufacturer source
(2,338) was evaluated through the pure `evaluate_eligibility`
(`app/admin/publication_service.py`) with its real sources, claims, and latest
`publish`-scope licence decisions (Sun/Abbott `permitted`; Mankind/Alkem/
Sanofi `permitted_with_restrictions`):

- **Eligible: 0** — both with no permissions and with `review.publish`.
- Uniformly blocked gates: `medicine_identity`, `source_verification`,
  `clinical_verification`, `regulatory_status`, `repository_gates`
  (+`publisher_authorization` without the permission). Passed where
  applicable: `conflict_resolution`, `jurisdiction_consistency`.
- Medicines with any claims: **0** (the identity-only adapter emits none, and
  no clinical text was extracted from any fetched catalogue — the single
  clinical-text page fetched, CiplaMed Foracort, is unstructured prose).

Publication was **not executed**, for two independent reasons: (1) no
candidate passes the gates, so there is nothing legitimate to publish through
the normal path; (2) the only bypass is an owner Super Admin session (the
Phase 4.37 precedent: `verified_by=omeepd007@gmail.com`, audit actor
`omeepd009@gmail.com`) — an agent must never impersonate a Super Admin or
fabricate reviewer identity, approval, or timestamps. Identity publication of
any subset therefore needs an explicit owner Super Admin session acting on
this eligibility package. Clinical claims remain unpublished: no human
clinical reviewer exists in-system, and none was invented.

Public-API isolation was verified against a local backend (real database):
IN directory `total` = **1,274** after ingestion; searching a
pending-only Abbott generic returns 0 items; directly fetching a pending
medicine id returns 404; every published IN item reports
`published_claims_count = 0`. Pending manufacturer data is invisible publicly.

## 6. Tests and frontend verification

- New `backend/tests/test_phase447_manufacturers.py` (12 tests): Sun-style
  HTML tables (generic/strength/form/brand + duplicate quarantine), Mankind
  Brand|Molecule bare-row staging, Alkem strength-cell adoption + SKU form
  fallback + strength-less quarantine, Zydus-style no-strength quarantine,
  Abbott MOLECULE blocks + overlong-strength quarantine, prose-page zero
  records, placeholder/descriptor/brand sanity guards, >200-char form guard,
  claim-bearing row quarantine, licence-evidence requirement, and
  identity-only eligibility (never eligible, with/without permission; verified
  claim on unverified source still blocks).
- Phase 4.46 + 4.47 suites: **35 passed**. Full backend:
  **588 passed, 197 skipped, 0 failed** (1 pre-existing warning).
- Frontend: `npm run lint` passes (pre-existing warnings only), `npm run
  build` passes with an unchanged bundle hash (no frontend changes in this
  phase). Playwright: **9 passed, 9 failed** — all 9 failures are
  `chat.spec.ts` typing-indicator timeouts against the hermetic (credential-
  blanked) test backend. This is **pre-existing and unrelated**: the identical
  9/9 split was recorded in Phase 4.42, and the failing chat test was re-run
  with every Phase 4.47 change stashed (HEAD `3e61413`) and failed
  identically. The hermetic chat path needs its own follow-up phase; it is
  not a regression from manufacturer ingestion (the 4.47 diff touches only
  `document_adapters.py` ingestion code plus tests).

## 7. Limitations and follow-ups

1. **Publication pending owner action.** The eligibility package (§5) is the
   preparation deliverable. Any identity publication requires the owner's
   Super Admin session and identity review of the pending queue (including
   messy long names noted in §3). Clinical publication additionally requires
   a human clinical reviewer — none exists; do not lower the gate.
2. **7 manufacturers unacquired** (Dr Reddy's, Pfizer, GSK, Bayer, Merck,
   Novartis IN, AstraZeneca India): bot-walled, DNS-dead, wrong-jurisdiction,
   or catalogue-less. Re-probe when official public catalogues appear; never
   bypass access controls.
3. **Cipla/Lupin/Torrent/Zydus** need structured, jurisdiction-scoped official
   sources (or, for Torrent's scanned PDF, an OCR decision — out of scope
   here). Zydus ingestion must not proceed from the mixed-jurisdiction page.
4. **Chat E2E hermetic failure** (pre-existing since ≤4.42): the credential-
   blanked test backend lets chat requests hang past the spec's visibility
   timeout. Separate follow-up.
5. Historical `extraction_meta` remains NULL where extraction detail was
   never recorded — honestly unavailable, never backfilled by invention.

## 8. Deployment recommendation

**No deployment.** Phase 4.47 changes offline ingestion code and tests only;
serving paths (public API, chat retrieval, admin publication) are untouched,
and no published record changed. The production frontend/backend continue to
serve the 1,274-medicine published baseline exactly as before.

## 9. Safety invariants reaffirmed

No diagnosis, prescribing, dosage content, or dose calculation was added
anywhere. No approval, reviewer, timestamp, hash, or provenance value was
fabricated; licence restrictions recorded in Phase 4.46 were respected (new-9
manufacturers remain identity-only). No foreign record was promoted to Indian
approval, no jurisdiction was relabelled, and retrieval still requires
published + verified medicine + verified claim + valid provenance +
jurisdiction match — failing closed. Credential files were never opened,
printed, committed, or copied; preserved documents remain in gitignored
`backend/var/`, uncommitted.
