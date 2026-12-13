# Phase 4.23 — Clinical Review and Evidence Integrity

Phase 4.23 hardens the DailyMed pilot evidence chain before any further
acquisition: DailyMed is registered as a first-class source, staging
becomes transactionally safe, deduplication moves from record level to
evidence level, SPL salt forms get an explicit classifier, and the five
pilot claim candidates receive hosted clinical review against their
original documents. **Nothing was published in this phase** — published
medicines remain 0, and the two US medicines remain
`pending_review`/unpublished with unverified sources.

Governing prior report: `docs/phase-4.22-real-clinical-evidence-acquisition-pilot-report.md`.
Code commit for this phase: `0407c6a` (plus this report's commit).

## 1. Baseline verification (before changes, read-only)

Re-verified against production before any write; every §1 expectation
matched exactly, so no record was modified to meet a count:

| Check | Result |
|---|---|
| IN medicines pending/unpublished | 2,030 |
| US pilot medicines | 2 (IBUPROFEN, ASPIRIN), `pending_review`, unpublished, `regulatory_status='unknown'` |
| DailyMed artifacts verified | 6 (hashes unchanged from Phase 4.22) |
| Claims staged | 5 pending/unverified (indication ×2, contraindication ×1, side_effect ×1, storage ×1), all US |
| Published medicines | 0 |
| IN ingredient strengths present | 38/38 |
| Identity-quality queue open | 1,021 |
| Licence rows / latest-permitted scopes | 159 / 154 |
| Exclusions present | `cdsco_sugam_web`, `mohfw_stg` |
| Migrations applied | 21/21 |

Defects confirmed present and targeted by this phase: `dailymed_spl`
absent from the `sources` registry (`medicine_sources.source_id`
NULL on both pilot rows); `stage_record` inserted the medicine before
its sources (two orphans occurred and were cleaned in Phase 4.22);
record-level dedupe discarded second-SPL claims; the five claims
carried no claim-level `document_sha256`/`parser_name` stamps.

## 2. DailyMed source registration (§2)

- **Code registry** (`backend/app/ingestion/source_registry.py`): new
  `dailymed_spl` definition — US National Library of Medicine
  (DailyMed), `official_label`, jurisdiction `US`, formats `("xml",)`,
  usage `permission_required`. Registry now holds 23 sources.
- **Licence basis recorded honestly**: NLM Web Policies state U.S.
  government works may be freely used/reproduced without permission in
  the U.S. with NLM acknowledgement; DailyMed also states NLM does not
  review SPL content prior to publication, SPLs are
  manufacturer-submitted, and no endorsement is implied. Registration
  therefore grants nothing by itself.
- **Acquisition bypass removed** (`acquisition.py`): the Phase 4.22
  special case that allowed DailyMed acquisition with no licence
  decision is gone. `dailymed_spl` now flows through the registry: a
  missing, deferred, restricted or superseded latest decision for
  `store`/`extract` blocks acquisition, and jurisdiction mismatch
  (e.g. `IN`) blocks without rewriting.
- **Migration 22** (`20261212310000_phase423_dailymed_registration.sql`,
  applied in production, 22/22): seeds the `sources` row; assigns the
  six pilot artifacts by exact SHA-256 only (guarded on
  `source_id IS NULL`, one `source_assigned` event each, B7 tombstone
  untouched and still NULL); assigns the two historical
  `medicine_sources` rows whose `parser_name='dailymed_spl'` and
  jurisdiction `US` (immutable trigger permits NULL→value), with one
  `medicine_audit_log` `source_assigned` row per medicine; completes
  the five claims' evidence stamps deterministically from their linked
  source rows; extends the audit-action check with `claim_deferred`
  and `source_assigned`. No licence decision is recorded by the
  migration itself.
- **Licence decisions recorded**: separate `store` and `extract`
  decisions, both `permitted`, recorded append-only by the independent
  Data Reviewer (`omeepd007@gmail.com`; not the artifact uploader,
  satisfying the self-approval block), citing the NLM Web Policies and
  DailyMed About pages plus the owner assertion of 07/12/2026, scoped
  to private storage/extraction for hosted review with attribution,
  US only. `publish`/`display`/`reproduce`/`clinical_claims`/
  `identity_only` scopes were **not** granted for DailyMed. Licence
  rows 159 → 161; latest-permitted scopes 154 → 156 (the 154 owner-grant
  decisions were not inherited — only these two new decisions exist).
- **Pilot script** (`scripts/dailymed_pilot.py`) updated: reads the
  latest DB licence decisions before evaluating acquisition, stamps
  the real `source_id` (the Phase 4.22 NULL hack is removed), uploads
  artifacts with `source_id="dailymed_spl"`, stamps claim extraction
  run ids, and records the salt classification per document. With
  evidence-level dedupe (§4), re-running it now attaches second-SPL
  evidence instead of discarding it; it was **not** re-run against
  production in this phase (see §10 limitations).

## 3. Transactional staging hardening (§3)

`MedicineRepository.stage_record` was rewritten around two barriers:

1. **Pre-insert validation** (`_validate_staging_references`) runs every
   reference check before the first write: claim `source_index` bounds;
   registered-source existence; payload-vs-registry jurisdiction
   agreement; excluded sources; latest `store`+`extract` licence
   decisions exactly `permitted`; `licence_decision_id`
   existence/ownership/permitted status; evidence-artifact existence,
   verified/active status, source and jurisdiction agreement, and
   SHA-256 agreement with the source hash; claim-vs-source jurisdiction
   agreement; claim document-hash agreement with its source. Legacy
   records without a registered `source_id` keep pre-4.23 behaviour.
2. **Compensating rollback**: inserts are tracked (medicine, brands,
   ingredient links, ingredients created by this stage, sources,
   claims); any failure deletes them in reverse dependency order and
   re-raises the original error. A failed stage is now all-or-nothing
   and a corrected retry succeeds (proven by test).

`attach_evidence` (below) applies the same validation and compensates
its own inserts the same way.

## 4. Evidence-level deduplication (§4)

`MedicineRepository.attach_evidence` replaces record-level discard:
when an incoming record duplicates an existing medicine identity, the
pipeline now reports conflicts first, then attaches the new document's
evidence to that medicine.

- **Document matching** (in order): `source_row_hash`, then
  `artifact_id`, then (document hash + `reference_identifier`), then —
  for pre-hashing legacy rows only — the exact descriptive tuple
  including `data_version` (a new version can never match an old row).
- **Claim matching**: `(source row, claim type, normalized claim text,
  evidence locator)`. Identical passages from the same document dedupe;
  the same passage from a **different** document/version is retained as
  its own pending candidate under its own source row (supporting
  evidence), and conflicting texts are both retained pending. SPL
  versions are never assumed clinically equivalent — each version's
  claims stay linked to that version's document row.
- **Idempotency**: re-ingesting the same document attaches nothing and
  writes no audit row (existing Phase 4.22 idempotency test still
  passes, stronger now). Attach counts surface on `IngestionReport`
  (`sources_attached`, `claims_attached`) and in duplicate entries;
  non-zero attaches write one `source_added` medicine-audit row with
  the four counts.

## 5. Salt-form classifier (§5)

`classify_ingredient_match(spl_name, candidates)` in
`acquisition.py` returns `exact | salt_variant | no_match` with the
original SPL expression preserved verbatim and the stripped salt tokens
listed (`hydrochloride`, `calcium`, `trihydrate`, …).

- `CETIRIZINE HYDROCHLORIDE` vs `cetirizine` → `salt_variant`
- `ATORVASTATIN CALCIUM TRIHYDRATE` vs `atorvastatin` → `salt_variant`
- `IBUPROFEN` vs `ibuprofen` → `exact`

`ingredient_identity_match` (the only auto-association rule) is
unchanged: exact normalized equality only, so salt variants **never**
attach automatically. The two unresolved Phase 4.22 documents remain
exactly that — stored, unlinked, now labelled with their
`salt_classification` when the pilot script next runs. No equivalence
decision was taken for them in this phase.

## 6. Hosted clinical evidence review (§6)

Previously the repository had claim-verification methods but no hosted
surface. Phase 4.23 adds one, following the Phase 4.8 patterns
(session + permission + CSRF, session-derived identity, append-only
audit):

- **Backend**: `ClinicalReviewService` + `/api/admin/clinical` router
  (`GET /claims`, `GET /claims/{id}`, `POST /claims/{id}/decision`).
  Reads require `records.view`; decisions require
  `review.claims.verify`. The detail view exposes claim text/type/
  status, medicine and jurisdiction, full source provenance (title,
  setid/reference, version, effective date, hashes, parser, extraction
  and ingestion runs, provenance status, original text), the linked
  artifact, latest licence decision per scope, same-type and related
  claims on the medicine (supporting/conflicting evidence), and the
  medicine audit history.
- **Decisions**: `verify` (blocked unless locator + document SHA-256 +
  parser identity are present and the source licence is not
  restricted), `reject`, `defer` (status unchanged, reason recorded),
  `request_correction` (→ `needs_correction`). Reasons are mandatory
  except for `verify`. Verified claims are immutable through this API
  (409); corrections remain the supersession path. Every decision
  writes `medicine_audit_log` + `admin_audit_logs` in one transaction.
  The request schema has no reviewer fields — identity is
  session-derived server-side only.
- **Frontend**: new "Clinical Review" admin view
  (`ClinicalClaimsView.tsx`) with jurisdiction/status/search filters,
  the full evidence chain, and a decision form shown only to
  `review.claims.verify` holders.

## 7. Five-candidate verification (§7)

Each candidate was checked against its **stored** artifact bytes
(retrieved via the backend artifact service; SHA-256 re-computed;
re-parsed with the current DailyMed adapter):

| Medicine | Type | Setid (v) | Locator | Hash (artifact=claim=source) | Text vs re-parse | Verdict |
|---|---|---|---|---|---|---|
| ASPIRIN | indication | 075b103e… (v9) | 34067-9 | ✓ | identical (284 ch) | PASS |
| ASPIRIN | storage | 075b103e… (v9) | 44425-7 | ✓ | identical (70 ch) | PASS |
| IBUPROFEN | indication | 1b1e1578… (v3) | 34067-9 | ✓ | identical (647 ch) | PASS |
| IBUPROFEN | contraindication | 1b1e1578… (v3) | 34070-3 | ✓ | identical (539 ch) | PASS |
| IBUPROFEN | side_effect | 1b1e1578… (v3) | 34084-4 | ✓ | identical (2,000 ch cap*) | PASS |

All checks also confirmed: LOINC present in the XML, ingredient exact
match, US jurisdiction on claim/source/medicine, version identifiable
(setid + version + effective date 2026-12-08), parser stamped, none is
a dosage claim. *The side_effect extraction caps section text at 2,000
characters (adapter behaviour, unchanged); the stored artifact retains
the full passage, and the verify reason records this explicitly.

Decisions were then recorded under the disposable **Clinical Reviewer**
account (`omeepd001@gmail.com`, provided by the owner for this phase;
identity taken from the production admin-users row, password never
stored or logged): all five claims → **verified** with per-claim
fidelity reasons. No claim was deferred or rejected, because none
failed a check; no status was changed merely to demonstrate the
workflow. Both medicines remain `pending_review`/unpublished and both
sources remain unverified, so publication is still blocked (§8).

## 8. Publication-gate verification (§8)

- Extraction ≠ publishable, claim verification ≠ publisher bypass,
  publisher approval ≠ evidence bypass: covered by synthetic tests
  (publish before verification raises; claim-only verification still
  blocks medicine verification/publication on the unverified source;
  only the full source+claim+medicine chain reaches the separate
  publisher step) and by undecided-claim blocking (a newly attached
  pending claim blocks medicine verification).
- Foreign evidence ≠ Indian approval: US source/claim on an IN-labelled
  record still publishes-blocked on jurisdiction mismatch (test), and
  US pilot rows retained `country_code='US'`,
  `regulatory_status='unknown'` throughout.
- Production state after §7 proves the separation end-to-end: 5 claims
  verified, 0 sources verified, 0 medicines verified or published —
  `publish_medicine` would still fail (`_assert_publishable`: no
  verified source / medicine unverified). Only published+verified
  claims can enter retrieval (unchanged Phase 2/3 behaviour).

## 9. Tests

- **New**: `backend/tests/test_phase423_clinical_review.py` — 26 tests:
  registration/acquisition gates, salt classifier (exact/variant/none,
  no auto-attach), pre-insert validation (unknown source, invalid and
  hash-mismatched artifact, jurisdiction mismatch, missing licence,
  superseded licence, bogus licence-decision id, claim jurisdiction/index
  errors — each asserting zero writes), midway-failure rollback +
  clean retry, evidence-level dedupe (second document attaches,
  repeat is a no-op, conflicts retained, single audit row), publication
  gates (incl. undecided attached claim and foreign-evidence block),
  dosage unrepresentable, migration-text assertions, and disposable-
  PostgreSQL clinical API tests (401 anonymous, 403 without
  `review.claims.verify`, defer keeps pending + dual audit, verify
  traceability gate, verified-claim immutability 409, reject-reason
  422, detail evidence chain).
- **Results**: focused suites pass; full backend suite (no disposable
  DSN) **458 passed, 151 skipped**; with `MEDIMIND_ADMIN_TEST_DATABASE_URL`
  set, the Phase 4.23 + sources + review API files pass together
  (62 tests); disposable migration
  rehearsal **118/118** (incl. new `phase423-dailymed-registered`
  check); migration manifest **PASS (22)**; frontend lint exit 0
  (pre-existing warning pattern only), `npm run build` PASS; Playwright
  **18/18**. Three pre-existing tests were updated for the intentional
  §4 behaviour change (conflicting duplicates now attach pending
  evidence instead of being discarded) and for source-count 22→23.
- Deployed backend discriminator: anonymous
  `GET /api/admin/clinical/claims` returns **401** (route live, not 404).

## 10. Production changes and remaining limitations

Production changes in this phase, in order: migration 22 applied
(22/22); 2 licence decisions recorded (Data Reviewer); 6 artifact
assignments + 2 medicine-source assignments + 5 claim evidence-stamp
completions (all inside migration 22, all audited); 5 clinical
verifications (Clinical Reviewer). Post-change recount: IN 2,030
pending/unpublished (unchanged), US 2 pending/unpublished, claims 5
verified/US, published 0, queue 1,021 open, strengths 38/38, licence
rows 161 / latest-permitted 156, sources 23, exclusions intact.

Limitations, honestly stated:

- The discarded second-SPL passages from Phase 4.22 (e.g. the aspirin
  chewable warning) were **not** re-ingested into production in this
  phase: the documents are retained as assigned artifacts and the
  updated pilot script can now attach them, but doing so would expand
  the §7 candidate set beyond the five under review. Recommended as an
  explicit follow-up (re-run pilot `--execute`, then clinical review of
  the newly attached candidates).
- DailyMed `publish`/`display`/`reproduce`/`clinical_claims` licence
  scopes remain unrecorded (`pending`): private store+extract for
  hosted review is permitted, but nothing may be published from these
  documents until a reviewer records those scopes.
- Claim verification attests extraction fidelity against the stored
  document; it is not a judgement that the underlying label content is
  clinically endorsed by MediMind, and publication remains blocked on
  source verification and the separate publisher step.
- The two salt-form documents remain unresolved candidates by design;
  active-moiety equivalence is a human decision not taken here.
- Side-effect extraction still caps at 2,000 characters per section
  (full text is in the stored artifact); raising the cap is future work.
- Pre-existing limitations unchanged: legacy PIB provenance is
  `replayed_backfill` with honestly-NULL original run ids; no verified
  backup/PITR confirmation; Super Admin password-file rotation still
  pending.

## 11. Recommended next phase

**Phase 4.24**: (1) re-run the DailyMed pilot in `--execute` mode to
attach the retained second-SPL evidence (now possible without loss),
then clinical-review the newly attached candidates; (2) decide the
remaining DailyMed licence scopes (`clinical_claims`, `publish`) on
their own evidence; (3) human-review the two salt-variant candidates
and record equivalence decisions; (4) begin source-verification and
publisher-gate review for the US medicines only if/when those scopes
allow it — still publishing nothing until every gate in §8 passes on
real evidence.
