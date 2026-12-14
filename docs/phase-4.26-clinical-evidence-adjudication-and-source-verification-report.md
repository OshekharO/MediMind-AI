# Phase 4.26 — Clinical Evidence Adjudication & Source Verification Workflow

Phase 4.26 completes the hosted human-review workflow around the six
recovered DailyMed candidates: an explicit review queue separating
conflicts from new claim types, evidence-comparison presentation,
five explicit adjudication outcomes, and a hosted source-verification
workflow separate from claim verification and publisher approval.
**No clinical decision was made, no source was verified, and nothing was
published in this phase** — by design. A technically complete review
workflow is not completed clinical review: the six candidates remain
`pending_review` awaiting qualified human reviewers.

Previous phase: `4acc62a` (owner-attested DailyMed licence authorization).
This phase's code is committed locally on `main` and deliberately **not
pushed/deployed** (§7 operational boundary); production data was touched
read-only only.

## 1. Six-candidate review status

The six existing candidates are used as-is (not recreated or duplicated;
verified read-only against production before and after the change):

| Candidate | Queue bucket | Length | Status |
|---|---|---|---|
| ASPIRIN indication (2nd doc `0c6ae05f-…e88` v7) | conflicting with verified | 155 | `pending_review` |
| IBUPROFEN indication (2nd doc `266c8441-…9c3` v2) | conflicting with verified | 647 | `pending_review` |
| IBUPROFEN contraindication (2nd doc, v2) | conflicting with verified | 502 | `pending_review` |
| IBUPROFEN side_effect (2nd doc, v2) | conflicting with verified | 4,207 | `pending_review` |
| ASPIRIN warning (2nd doc, v7) | new claim type | 917 | `pending_review` |
| IBUPROFEN interaction (2nd doc, v2) | new claim type | 475 | `pending_review` |

The list API now annotates every claim with `queue_bucket`
(`conflicting_with_verified` when a verified same-type claim exists on the
same medicine, else `new_claim_type`) and accepts
`?queue=conflicting_with_verified|new_claim_type` (422 on invalid values).
The dashboard exposes queue chips ("All claims" / "Conflicting with
verified claim" / "New claim types") that set the pending filter plus the
queue bucket, and badges each row with its bucket.

## 2. Conflict handling and evidence comparison

The claim detail now presents an explicit evidence comparison: the selected
candidate's full passage; a separated section for existing verified claims
of the same type (full passages, document hashes, locators, reviewers —
labelled "preserved, never auto-replaced"); and all other claims with
supporting/conflicting/other-type relation badges and counts. Source
document identity, version, SHA-256, locator, parser version, medicine
identity/jurisdiction, licence-by-scope (all seven, latest), and audit
history were already shown and remain so.

Adjudication is explicit and preserves both sides:

- **Verify new claim** → `verify` decision on the candidate only. The UI
  states extraction correctness is not clinical correctness.
- **Confirm existing verified claim** → recorded as a rejection of the
  *candidate* whose rationale states the existing claim is confirmed;
  the verified claim is never edited, replaced, or re-decided (the
  service already rejects decisions on verified claims).
- **Reject candidate** → `reject` on the candidate only.
- **Defer for additional evidence** → `defer`; candidate stays pending.
- **Request correction** → `request_correction`; the corrected claim is
  created by the correction workflow superseding the candidate, history
  preserved (the UI must not and does not fabricate corrected text).

A rationale is mandatory in the hosted UI for **every** outcome (the submit
control stays disabled without one), stating which evidence supports the
decision. Existing-claim confirmation is only offered when a verified
same-type counterpart exists. Nothing auto-replaces or auto-rejects:
tests prove the verified counterpart's text/status/reviewer are byte-identical
after verify-new, reject-candidate, and correct-candidate operations.

## 3. Source-verification workflow

Previously source verification existed only as a CLI/repository operation
with optional notes. Phase 4.26 adds a hosted workflow in the clinical
review UI:

- `POST /api/admin/clinical/sources/{source_row_id}/verify`
  (`ClinicalReviewService.verify_source`), gated by
  `sources.licence.review` + CSRF + Origin; reviewer identity from the
  session only; rationale mandatory (422 when blank).
- The reviewer assesses identity/ownership, official provenance,
  authenticity and version, jurisdiction, acquisition provenance, licence
  decisions/restrictions, and suitability for clinical use — recorded in
  the rationale. The UI presents exactly that checklist beside the control
  and shows submission/verification provenance per document.
- Fail-closed blockers (service-enforced, unit-tested pure helper):
  restricted source licence; registered source with incomplete version
  metadata (hash/reference/version); self-submission (submitter cannot
  verify their own source). Already-verified or rejected sources conflict
  (409) rather than being silently re-recorded.
- A permitted licence or matching hash alone never verifies a source:
  verification is the reviewer's assessed, rationale-bearing decision,
  dual-audited with previous/new state. It verifies no claim, verifies no
  medicine, and is not publisher approval.

Note on deliberate non-change: the hosted claim-verify rule from Phase 4.23
(locator + document hash + parser + non-restricted source) was **not**
tightened to also require a verified source in this phase; sources for the
six candidates remain `pending_review`, and reviewers are shown that state
explicitly. Verified-source remains an independent **publication** gate
(Phase 4.23/4.24), which is where the gate hierarchy already enforces it.

## 4. Dashboard and RBAC changes

- Clinical Reviewer (`review.claims.verify`): the five adjudication
  outcomes above; cannot access source verification (403, tested).
- Data Reviewer (`sources.licence.review`): source verification with
  rationale; cannot self-verify own submissions (422, tested).
- Super Admin: all of the above under a distinct identity (tested as the
  independent verifier of a Data-Reviewer-submitted source).
- Publisher / Auditor: unchanged; no new permissions, no JWT/Supabase Auth,
  sessions remain custom opaque server-side (unchanged in this phase).
- Self-approval prevention elsewhere is preserved (licence decisions,
  source registrar/uploader blocks from Phases 4.16/4.23 unchanged).

Every decision (claim or source) records reviewer identity, timestamp,
previous state, new state, and reason — claim decisions in both audit logs
(previous behaviour), source verifications now likewise in both
(`source_verified` medicine audit with structured details +
`clinical_source_verification` admin audit).

## 5. Audit and history integrity

- Append-only history preserved everywhere: corrections supersede;
  verified claims remain immutable to the decision endpoint; licence
  history (172 rows, seven owner-attested `permitted` latest) untouched.
- Gated API tests assert audit completeness for source verification
  (2 medicine-audit rows + 2 admin-audit rows in the scenario) and that
  source verification changed no claim status and published nothing.
- Production read-only confirmation after implementation: the same six
  pending candidates with identical lengths, published medicines 0,
  licence latest scopes unchanged (all seven owner-attested `permitted`),
  no new production decisions of any kind.

## 6. Tests and results

New `backend/tests/test_phase426_adjudication.py` (7 tests):

- Pure: queue-bucket mapping; source-verification blockers (restricted,
  incomplete metadata ×2, self-approval, legacy exemption).
- Fake-client: verify-new preserves existing verified claim verbatim;
  reject-candidate and correct-candidate leave it untouched (correction
  supersession traceable); source verification independent of licence
  (claim/medicine stay pending, nothing published) with audit row;
  restricted source fails closed.
- Env-gated hosted API (disposable PostgreSQL, run locally against a fresh
  local PG16 container, stopped afterwards): queue filter separates the
  conflicting candidate from the new-type candidate and 422s invalid
  queues; source-verification RBAC (403 clinician, 422 blank rationale,
  200 Data Reviewer, 409 re-verify, 422 self-approval, 200 Super Admin)
  with dual-audit assertions; adjudication verify preserves the verified
  counterpart byte-for-byte.
- Dosage rejection and publication-blocked coverage remain from
  Phases 4.24/4.25 suites (re-run green below).

Results: backend **496 passed, 132 skipped** (non-gated run), plus the
gated 4.23+4.26 API suite **33 passed** on disposable PostgreSQL;
migration manifest PASS (22, no schema change this phase); frontend
`oxlint` no errors (pre-existing warnings only), `tsc + vite build`
pass, Playwright **18/18**.

## 7. Publication-gate status and published count

Unchanged and still closed on verification grounds:
`_assert_publish_licence` passes (owner-attested `publish=permitted` from
Phase 4.25), but both US medicines still fail `_assert_publishable`
(no verified source; undecided claims; verified claims on unverified
sources) and medicine identity verification. `publish_medicine` was not
called. **Published medicines: 0** (zero-published baseline preserved).

## 8. Outstanding human-review requirements

1. Qualified Clinical Reviewer adjudication of all six candidates
   (verify / confirm-existing / reject / defer / correct-request, each
   with a meaningful rationale). Four conflict with verified claims and
   need explicit resolution between preserved passages; two new claim
   types need independent clinical assessment.
2. Source verification of the two second-document sources by an authorized
   (non-submitter) reviewer, if/when the workflow proceeds toward
   publication — separate from claim decisions.
3. Medicine identity verification and publisher approval remain separate,
   later, explicitly authorized steps. Nothing in this phase pre-approves
   them.
4. Deployment of this phase's code is a separate operator decision: the
   commit is local to `main` and was not pushed, per this phase's
   no-deploy boundary.

## Verdict

**PASS WITH LIMITATIONS** — the review queue, evidence comparison,
adjudication outcomes, hosted source-verification workflow, RBAC,
self-approval blocks, and audit trails are implemented and tested,
including against a disposable PostgreSQL through the real HTTP API.
Limitations: (1) no human clinical or source decision has been made —
the workflow is ready, the review is not done; (2) code is committed
locally only and not deployed; (3) claim verification still does not
require a verified source (by Phase 4.23 design; verified-source remains
a publication gate), so reviewers must consciously sequence source
assessment where publication is the goal.
