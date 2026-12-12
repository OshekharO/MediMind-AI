# Phase 4 — Data Quality and Verification Requirements

Status: requirements only (2026-12-12). No test code was written in Phase 4
and no ingestion was run. "Existing" below refers to tests verified present
in the repo on 2026-12-12. The governing rule throughout: **missing or
unverifiable data stays missing** — completeness is never achieved by
invention, inference, or borrowing foreign-jurisdiction facts.

## 1. Verification model (already implemented; restated as requirements)

Three independent human decisions, none of which implies another
(pinned by `test_review_workflow.py`):

1. **Source authenticity** — this document is the genuine publication of
   the claimed publisher (official domain, document hash recorded).
2. **Source licence** — reuse of the document's content in MediMind AI is
   permitted, evidenced by the publisher's policy text or a written
   permission (`licence_status='permitted'` set by a reviewer via the CLI;
   adapters may stage with `unknown` but publication requires `permitted`
   on every relied-upon source).
3. **Clinical verification** — each claim's text is correct *and* faithful
   to its cited source; a verified source never auto-verifies its claims,
   and verifying one claim verifies no other.

Publication additionally requires (`_assert_publishable`): verified
medicine, ≥1 verified claim on a verified licence-permitted source, zero
pending/needs-correction claims, and jurisdiction match on every verified
claim. Retrieval then serves only published + verified evidence; all
other paths produce the honest no-verified-record answer.

## 2. Test requirements by area

### 2.1 Source authenticity

- Existing: adapter host allow-listing and URL validation
  (`adapters/base.py`, validator link checks); CDSCO adapter hard-refuses
  non-CDSCO hosts (incl. `medicines.org.uk`); per-source SHA-256 enforced
  by schema.
- New: PIB/NPPA/PMBI adapters must (a) accept only operator-supplied local
  files whose recorded provenance matches the source register (publisher
  domain, document title, URL); (b) compute and store the file hash before
  parsing; (c) reject files whose hash matches a *different* registered
  document (mislabelled input). Test with renamed/wrong-source fixtures.
- Acceptance: a staged record's source row always resolves to the exact
  bytes parsed (hash re-computation in test).

### 2.2 Licence gates

- Existing: validator forces licence attestation semantics on the manual
  CDSCO path; review tests prove publication fails with undecided
  licence and that licence/host verification are separate decisions
  (`test_source_verification_and_licence_are_separate_decisions`,
  `test_publication_fails_when_evidence_missing_or_undecided`).
- New: adapter-level tests proving PIB/NPPA adapters tag every source
  `licence_status='unknown'` at staging (never self-permit), PMBI adapter
  refuses to emit records at all until the permission flag/document is
  supplied, and manufacturer adapter (future) refuses without a recorded
  per-MAH licence. Reviewer flow test: identity-only record with
  `permitted` licence but no claims still cannot publish (§6 of
  architecture doc) — pin this explicitly so Phase B cannot regress it
  accidentally.
- Acceptance: no code path from ingestion to `permitted` except the
  reviewer CLI action; audit log shows actor for every licence change.

### 2.3 Extraction accuracy

- Existing: parser/validator tests (`test_ingestion.py`:
  normalizers, JSON/CSV payload parsing, validator accept/reject,
  dosage-claim rejection); DailyMed adapter tests against fixtures.
- New per adapter: golden-file tests from **minimal real samples**
  (a few rows/pages sufficient to pin table geometry), with the sample's
  licence basis recorded (PIB/NPPA-permitted excerpts only; CDSCO/label
  samples only post-permission — until then use structurally identical
  synthetic fixtures clearly labelled synthetic, containing no medicine
  facts). Field-level assertions: every output field equals the sample's
  printed value; pack/MRP/price columns are provably discarded; dosage
  sections in label-like samples are provably dropped and reported.
- Pilot acceptance (small-n advantage): 100% human field verification of
  staged pilot identities against the source documents in the dossier,
  plus the quarantine rule: if >5% of rows land in the unparsed-row
  quarantine, stop and fix the parser before review proceeds.

### 2.4 Normalization

- Existing: `test_normalizers` and retrieval suites pin name/strength/
  form/route keys, claim-text normalization, IN-key identity behaviour.
- New: Indian list-string cases — strength embedded in generic names
  (mg/mcg/ml/%/IU variants, lakh-unit strings), salt suffixes preserved
  (not collapsed), combination entries kept opaque, form synonyms
  (tab/caps/inj/syp) normalized only via the reviewed mapping table —
  each case asserted to produce the expected normalized key and, for
  ambiguous strings, a quarantine entry rather than a guess.
- Acceptance: normalization never invents a strength/form that was not in
  the source string; ambiguous ⇒ quarantined for human transcription via
  the manual path.

### 2.5 Identity matching

- Existing: duplicate detection on normalized key (`find_duplicate`),
  identity-enrichment tests (exact/related only, mismatch never resolves,
  accepted mapping locks re-staging).
- New: IN-specific cases — same generic different strength = distinct
  identities; same generic+strength different form/route = distinct;
  diclofenac oral vs topical split; brand name must never become the
  generic key; RxNorm proposal on an IN record changes nothing about
  verifiability (test asserts publish still blocked without IN claim
  evidence after accepting a terminology mapping).
- Acceptance: zero cross-strength/form merges in tests; RxNorm acceptance
  alone never satisfies any publication gate.

### 2.6 Duplicate detection and re-ingestion

- Existing: pipeline test `test_pipeline_stages_rejects_and_detects_duplicates`;
  pipeline docstring behaviour (re-run ⇒ duplicates, no overwrites).
- New: file-level re-ingestion test (same PIB/NPPA file twice ⇒ second run
  stages 0, duplicates = n, conflicts = 0); changed-file test (one row's
  strength altered ⇒ duplicate-skip + conflict report entry, stored record
  untouched); run rollback test on the disposable-DB review harness
  (`rollback_run` unpublishes exactly the run's staged-and-published set).

### 2.7 Conflicting claims

- Existing: pipeline `_report_conflicts` (text mismatch per claim type,
  jurisdiction-mismatch kind), dossier conflict exposure test, correction/
  supersession history tests.
- New: two-source IN conflict fixture (same identity, different indication
  texts from two permitted documents ⇒ both pending, publish blocked by
  undecided-claims rule until human resolves via verify/reject/supersede;
  losing claim remains visible in history, never served).
- Acceptance: publish remains impossible while any conflict is undecided.

### 2.8 Jurisdiction leakage

- Existing: benchmark checklist (leakage must be 0), review test
  `test_jurisdiction_mismatched_verified_claim_excluded_from_retrieval`,
  identity key includes `country_code`.
- New: PIB/NPPA/PMBI adapters hard-force `country_code='IN'` and
  `jurisdiction='IN'` on medicine/brands/sources/claims (mirror the CDSCO
  adapter's forcing); a fixture record claiming `US` jurisdiction is
  rejected/overridden-to-IN only via the adapter's explicit forcing with
  a report note — never silently trusted. Cross-jurisdiction duplicate
  test: a `US` DailyMed medicine and an `IN` PIB identity with the same
  normalized name must coexist without merging or serving each other's
  claims.
- Acceptance: leakage 0 in benchmark rerun (Phase 2.8 suite) after pilot
  staging on the disposable DB.

### 2.9 Claim attribution

- Existing: claims bound to `source_id`; source rows carry
  title/URL/publisher/version/accessed/effective/hash; dossier exposes
  conflicts and missing metadata.
- New: every staged pilot claim (Phase B; none in Phase A) must render in
  the dossier with its document hash and effective date; a claim whose
  source document hash changes between runs must surface as a conflict,
  not a silent update.
- Acceptance: no claim is verifiable (CLI refuses) when its source lacks
  URL/hash/dates — add explicit test if not already covered by the
  dossier missing-metadata test.

### 2.10 Review and publishing permissions

- Existing (14-test review suite): unauthorized actors cannot verify or
  publish; CLI actor requires name + valid role; verify-claim jurisdiction
  refusal; publish re-checks evidence after verification; rejected/
  superseded claims never served; every action audited.
- New: ingestion CLI (when built) requires named operator like the review
  CLI; pilot runbook test: operator who staged a record still needs the
  reviewer role actions to verify/publish (separation of duties preserved
  by actor field, even if same human in a solo project).
- Acceptance: audit trail complete for stage→licence→verify→publish and
  for rollback; no endpoint or CLI verb publishes without the gates in §1.

### 2.11 Rollback and re-ingestion

- Existing: `rollback_publication` (unpublish + back to pending_review +
  data_version bump + audit), `rollback_run` (bulk by staged-audit run id).
- New: end-to-end disposable-DB test — stage pilot file → (Phase B)
  verify+publish subset → rollback run → retrieval returns honest
  placeholder again → re-ingest same file → duplicates-only, still
  unpublished. Also: rollback of a run that staged-but-never-published
  records leaves them pending (documented behaviour), pinned by test.

### 2.12 Fail-closed retrieval

- Existing: Phase 2.8 benchmark (48 medicine cases, 6 chat-safety,
  false-positive 0/7, leakage 0/6, regressions 0) and retrieval suites.
- New: after pilot staging, rerun benchmark against disposable DB with
  pilot data present: unpublished pilot identities must behave exactly
  like empty DB (honest placeholder, zero claim text served); published
  US records (if any fixtures) must not answer IN queries and vice versa.
- Acceptance: benchmark green with pilot data staged; any IN identity
  surfacing claim-like text before Phase B publication is a release
  blocker.

## 3. Fixture and evidence policy

- Fixtures from PIB/NPPA-permitted documents: minimal excerpts allowed,
  with source URL + hash + licence basis recorded beside the fixture.
- Fixtures from CDSCO/manufacturer/IPC documents: **none until written
  permission**; use labelled synthetic structural fixtures (fake names
  like "Examplecin" with invented strengths) solely to pin parsing
  geometry/logic. Synthetic fixtures must never enter a database used for
  review/publication demos.
- No fixture may contain dosage recommendations as *data to be staged*;
  dosage-containing samples exist only to prove exclusion.

## 4. Quality gates for the pilot (go/no-go)

1. Licence: PIB/NPPA policy evidence recorded in source register; reviewer
   confirms PIB annexure applicability (research Q1). PMBI CSV excluded
   until mail permission documented.
2. Extraction: quarantine rate ≤5% on the sample file; 100% field
   verification of staged pilot rows in dossier.
3. Identity: zero merges across strength/form/route/jurisdiction in tests;
   ambiguous strings quarantined, not guessed.
4. Safety: dosage-leakage tests pass (no regimens anywhere in staged
   output); benchmark rerun green with pilot data staged-but-unpublished.
5. Review: full stage→licence→(Phase B) verify→publish→rollback cycle
   demonstrated on disposable DB with complete audit.
6. Publication (Phase B only): every published IN medicine has ≥1 verified
   claim on a licence-permitted IN source; identity-only records remain
   unpublished.

## 5. Explicit non-goals for testing

No test asserts completeness of clinical coverage; no metric rewards
claim count. A pilot that stages 15 identities and publishes 0 (Phase A)
is a **pass** if gates 1–5 hold. Inventing a claim to satisfy a coverage
target is a test-suite failure condition by design (validator rejects
unattributed/undated claims).
