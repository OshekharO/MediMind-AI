# Phase 4.22 — Real Clinical Evidence Acquisition Pilot

**Date:** 2026-12-13
**Verdict:** **PASS (pilot).** Six genuine DailyMed SPL documents were
acquired under licence, hash-verified, stored privately, and parsed;
four confidently matched documents staged claim candidates that remain
`pending_review`/unverified/unpublished. Two salt-form documents were
retained as unresolved candidates with no guessed association. Nothing
was approved or published. **Published clinical claims: 0.**
**Scope:** global product; this pilot is US-jurisdiction evidence only.

## 1. Baseline verification

Read-only before and after: 2,030 IN identities all `pending_review`/
unpublished; 0 claims before pilot; 38 ingredient links with strengths
(4030-baseline); 1,021 queue issues all `open`; 2,030 `replayed_backfill`
provenance rows; 159 licence rows / 154 latest-per-scope `permitted`;
exclusions `cdsco_sugam_web` + `mohfw_stg` present; 21 migrations;
audit log 2,068. All still true after the pilot for the IN corpus
(§11 lists pilot additions separately).

## 2. Documents acquired (≤10 cap; 6 acquired)

Selection rule: DailyMed search by a generic name present in the IN
corpus, then **exact normalized SPL ingredient-name equality** with a
staged IN identity (`ingredient_identity_match`). Salt forms never match
by stripping inference. All six documents were downloaded over https
with the DailyMed client identity, no auth/CAPTCHA bypass.

| Set ID | Title (labeler) | Ver / published / effective | Bytes | SHA-256 (wire = adapter) | Disposition |
|---|---|---|---|---|---|
| `1b1e1578-3ff5-47a4-a53b-c19512d0f953` | IBUPROFEN TABLET… [REMEDYREPACK] | v3 / Dec 11 2026 / 2026-12-08 | 113,028 | `d8e6907e6de2d926…beabe6` | **matched** (IBUPROFEN) |
| `266c8441-f1ac-61f8-e063-6394a90a89c3` | IBUPROFEN TABLET [COUPLER] | v2 / Dec 11 2026 / 2026-12-08 | 130,251 | `085e33f5de24e8bd…098f` | **matched** (deduped, below) |
| `075b103e-0bb4-4b7a-ac0e-5645bcbd0a07` | BAYER LOW DOSE (ASPIRIN)… | v9 / Dec 11 2026 / 2026-12-08 | 41,811 | `18c74ac08c28e92c…1653b` | **matched** (ASPIRIN) |
| `0c6ae05f-760f-34d1-e054-00144ff88e88` | BAYER ASPIRIN REGIMEN CHEWABLE… | v7 / Dec 11 2026 / 2026-12-08 | 32,266 | `eb12f2f522f2db91…5d6f9` | **matched** (deduped, below) |
| `3363bd32-cac6-e10c-e063-6294a90a2638` | CETIRIZINE HCL CAPSULE [TOP CARE] | v3 / Dec 11 2026 / 2026-11-30 | 31,346 | `e29a3c522976c9ec…762fedb` | **unresolved** (IN: cetirizine) |
| `261b6b9c-b85e-2fc1-e063-6294a90a258a` | ATORVASTATIN CALCIUM TABLET [COUPLER] | v2 / Dec 11 2026 / 2026-12-08 | 227,303 | `0bb3843a14680d13…2292` | **unresolved** (IN: atorvastatin) |

Acquisition metadata per document is preserved in the pilot summary
(`backend/var/phase422_dailymed_pilot_report.json`, gitignored) and in
`evidence_artifacts` (jurisdiction US, verified read-back, private
Supabase Storage bucket, source_id NULL because DailyMed is not one of
the 22 registry sources). Uploads ran under the Super Admin actor
(`omeepd009@gmail.com`, owner-confirmed) because artifact actor columns
FK to `admin_users`; ingestion runs carry operator
`phase422-dailymed-pilot`.

## 3. Acquisition and licence decisions

DailyMed SPLs are US federal label works: acquisition evaluation
(`dailymed_spl`, scopes `store` + `extract`) allowed before any download.
There is no per-source DB licence-decision row for DailyMed (it predates
the 22-source registry); staged US sources carry `licence_status=
'permitted'` on that basis, jurisdiction US, always `regulatory_status=
'unknown'`. IN licence decisions are untouched (154 latest-permitted
before and after).

**Format gate change (code):** `ArtifactService.sniff_mime` rejected all
XML. A narrow exception was added and tested: only well-formed HL7 v3
namespace `document`/`ClinicalDocument` XML with no DOCTYPE under a
`.xml` name is accepted; HTML, DOCTYPE, other namespaces/roots, and
wrong extensions stay blocked. Real SPLs use lowercase `<document>`
root (verified against live bytes; the synthetic test fixture’s
`ClinicalDocument` root also remains accepted).

## 4. Evidence extraction results by claim category

From the four matched documents (adapter-parsed, dosage section
34068-7 deliberately unmapped): indication ×2 documents, contraindication
×2, interaction ×1, side_effect ×2, warning ×1, storage ×2 — extraction
records honestly absent categories as `missing_fields` per document
(e.g. first ibuprofen SPL has no interaction/warning/storage sections).

Staged into production (pending, see §5): **5 claim candidates** —
IBUPROFEN: indication (647 chars), contraindication (539), side_effect
(2,000, adapter-capped); ASPIRIN: indication (284), storage (70).
The second ibuprofen (interaction present) and second aspirin (warning
present) documents deduped at **medicine-identity level** (same
normalized US identity), so their extra claims were *not* staged —
their artifacts are retained, and this identity-level dedupe limitation
is recorded here rather than silently merging documents. Unresolved
salt-form documents staged no claims.

## 5. Claim candidates staged and review statuses

Production now contains, in addition to the untouched IN corpus:
2 US medicines (`IBUPROFEN`, `ASPIRIN` — SPL ingredient names verbatim),
2 US `medicine_sources` (`provenance_status='current'`, parser
`dailymed_spl` v1.0.0 declared this phase, artifact FKs set, set IDs as
locators), 2 US ingredient links, and the 5 claim candidates above —
**all `pending_review`, `is_verified=false`, medicines unpublished,
`regulatory_status='unknown'`**.

Review workflow (§4 pattern): candidates retain exact passage + locator
for reviewer inspection; the synthetic gate-chain test proves
`publish_medicine` raises until source + claim + medicine are verified
by a reviewer, and that verifying a claim alone never publishes. No
independent clinical reviewer was engaged for the real candidates in
this pilot (pilot operator ≠ reviewer), so they remain pending by
design — documented limitation, not a silent pass.

## 6. Evidence traceability demonstrations

Each staged real claim carries: medicine identity (US), source +
jurisdiction US, set ID + SPL version (`data_version` 3 / 9), document
SHA-256 on the source row matching the stored artifact hash, locator
`SPL section LOINC 34067-9|34070-3|34084-4|44425-7`, verbatim section
text from the acquired bytes, parser `dailymed_spl 1.0.0`,
`extraction_run_id=phase422-<setid>`, classification `direct_extraction`,
status pending with full audit (`staged` events by pilot operator).
Wire-bytes SHA equals adapter SHA for all six documents (verified).

## 7. Jurisdiction-isolation results

Synthetic + real checks: US evidence stages as US (`country_code`,
source jurisdiction, claim jurisdiction all US) even when the caller
frames the record as IN; `regulatory_status` stays `unknown`; same-name
IN/US records coexist as separate identities; salt-form US documents do
not attach to IN identities; source jurisdiction is never overwritten by
medicine jurisdiction. US evidence is usable only as US-market evidence
(and, per licence, supplementary corroboration) — baseline retrieval
still requires published+verified eligible rows, so none of this is
publicly reachable.

## 8. Failure-handling and idempotency results

Real pilot: re-upload of identical bytes returned the existing verified
artifact (`duplicate_upload`, `created=false`); repeat ingestion of each
matched record returned `duplicates=1` with counts unchanged (script
ingests twice per matched document by design). One genuine failure was
hit and handled openly: the first staging attempt stamped registry
`source_id='dailymed_spl'`, which violates the `sources` FK (DailyMed is
not a registry row) — sources/claims inserts failed after the medicine
row, leaving 2 orphan US medicines with no sources/claims/audit. Those
two pilot-created incomplete rows were deleted the same day (guarded:
US + zero sources/claims/audits; IN corpus untouched, verified), the
stamp was fixed to persist `source_id=NULL` with parser identity
retained, and the re-run staged cleanly. Root limitation recorded:
`stage_record` is not atomic across PostgREST calls.

Synthetic tests (§9) additionally cover: incomplete download →
error recorded, zero records; malformed XML → parse error; tampered
content → different SHA (drift detection); SPL version change →
`data_version` change detected; identical bytes re-acquired → idempotent;
excluded sources blocked; superseding (latest) licence decision governs
acquisition.

## 9. Tests

New `backend/tests/test_phase422_pilot.py` — **18 passed**: SPL sniff
exception precision (HL7 namespace/root/DOCTYPE/extension), strict
salt-no-match rule, synthetic-SPL metadata/hash/version/drift, download
and parse failures honest, dosage section yields no claim, US metadata +
provenance persistence, reacquisition idempotency, US≠IN isolation,
separate IN/US identities, and the full synthetic publish-gate chain
(blocked → claim verify → still blocked → source+medicine verify →
publishable only in the synthetic fixture).

Regression: focused suites **109 passed**; full backend suite
**458 passed, 125 skipped** (env-gated live-DB suites), 0 failures.
Synthetic fixtures are labelled `SYNTHETIC` in test names/content and
never entered production.

## 10. Production changes and remaining limitations

Production changes (this phase only): +6 verified US `evidence_artifacts`
(private Supabase Storage); +2 US pending medicines/sources/ingredient
links; +5 pending US claim candidates; pilot ingestion runs recorded.
Deleted: the 2 incomplete orphan US medicines from the failed first
staging attempt (above). Unchanged: 2,030 IN identities, 154 licence
decisions, 1,021 queue issues, IN provenance, audit history (2,068 +
pilot `staged` events), governance exclusions. Code changes deploy with
`main` via the existing Render pipeline (sniff exception, pilot script,
tests, this report); no env/config change.

Limitations: (1) second matched SPL per ingredient dedupes at identity
level — per-document claim staging needs a source-aware dedupe path
before bulk acquisition; (2) `stage_record` non-atomicity (orphan risk
on partial failure) — pilot guard verified postconditions, bulk path
should add transactional staging or compensation; (3) DailyMed has no
registry/licence-decision rows (source_id NULL) — registering it
properly is future work; (4) claim candidates await an independent
Clinical Reviewer; (5) SPL adapter captures only the first ingredient
strength — multi-ingredient SPL decomposition is incomplete.

## 11. EMA and Indian source readiness (§7)

| Source | Actual format | Acquisition method | Licence scope needed | Jurisdiction | Versioning | Parser readiness | Known blockers |
|---|---|---|---|---|---|---|---|
| EMA SmPC / product information | HTML product-information pages + PDF SmPC/EPAR docs (not uniformly downloadable) | Manual/structured per-product download of the exact SmPC document | `store` + `extract` (registry decision permitted under owner grant; EU reuse terms uncaptured) | EU | SmPC revision date/version inside document | **None** — needs SmPC section mapper to the six claim types | No corpus, no adapter, exact-document identification required per product |
| NFI (`ipc_nfi`) | Structured formulary (manual json/csv/xlsx supply expected) | Operator-supplied structured file only | `extract` (+`store`); IPC written permission basis — evidence file missing | IN | Edition/date in supply metadata | Generic structured adapter only; no NFI field/section mapping | No supply exists; licence evidence file needed |
| Manufacturer labels (7 MAHs) | PDF/HTML Indian labels per product | Manual structured supply per MAH; no scraping (sampled terms prohibit it) | `store` + `extract` per MAH | IN | Label revision/effective date in document | PDF text exists; no label-section claim mapper | No corpus; per-MAH permission evidence |
| CDSCO manual (`cdsco_manual`) | Operator-transcribed structured submissions + source PDF proof | Manual submission with attestation (existing path) | `store` + `extract`; attestation per submission | IN (forced) | `source_hash` + `effective_at` per submission | **Ready** (`CDSCOAdapter`, manual_transcription classification since 4.21) | Manual throughput; no supply submitted yet |

None of these is claimed ready on registration alone: EMA/NFI/manufacturer
need corpus + mapping (+ licence evidence); CDSCO manual is parser-ready
but supply-empty.

## 12. Recommended next phase

Phase 4.23 (proposed): source-aware claim staging (fix identity-level
dedupe across documents + atomic/compensation staging), register
DailyMed in the source registry, then an independent Clinical Reviewer
pass over the 5 pending pilot candidates (accept/reject/defer with audit)
— still without publishing — before any EMA/IN acquisition pilot.
