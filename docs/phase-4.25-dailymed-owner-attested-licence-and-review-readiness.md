# Phase 4.25 — DailyMed Owner-Attested Licence Authorization and Review Readiness

Phase 4.25 records the project owner's definitive authorization covering all
seven DailyMed licence scopes, and verifies the six recovered Phase 4.24
candidates are ready for qualified clinical review. **No clinical claim was
verified and nothing was published in this phase** — the six candidates
remain `pending_review`, both US medicines remain
`pending_review`/unpublished, and published medicines remain 0.

## 1. Owner attestation and evidence handling

On 2026-12-13T23:01:22Z the project owner explicitly attested that DailyMed
has authorized all seven scopes (`identity_only`, `store`, `extract`,
`display`, `reproduce`, `publish`, `clinical_claims`) and instructed that the
scopes be recorded as permitted on that attestation, without requesting the
consent again or uploading it.

Evidence handling, recorded verbatim in every new decision's
`evidence_reference`:

- Method: `external_written_consent_not_stored`. The written consent is held
  externally by the project owner; it was **not** uploaded, reproduced,
  re-requested, or stored in MediMind AI (per DailyMed's terms prohibiting
  uploading/reproducing/storing it).
- No consent date, document identifier, or documentary verification is
  recorded or fabricated. The only timestamp recorded is the attestation
  receipt time above.
- Basis type is explicitly **owner-attested authorization, not independently
  inspected documentary evidence**: the recorder did not and must not inspect
  the consent document. These decisions therefore carry a different
  evidentiary weight from the Phase 4.23/4.24 NLM-policy-basis decisions;
  both layers remain visible in append-only history.

## 2. Licence decisions recorded

Recorded by Data Reviewer `omeepd007@gmail.com` via `SourceService`
(self-approval rules enforced), each superseding — never rewriting — the
prior latest decision, each with its own `admin_audit_logs`
`source_licence_decision` event:

| Scope | New decision | Superseded prior latest | ID |
|---|---|---|---|
| identity_only | `permitted` | *(none — first recorded)* | `f06c502d-1f90-4a9c-84c4-025bdca76ccc` |
| store | `permitted` | `permitted` (4.23) | `2eba3379-1f01-4e6b-99d4-2f4f3afff813` |
| extract | `permitted` | `permitted` (4.23) | `6dd53f00-8160-4a46-b31d-8ac23c85530b` |
| display | `permitted` | `permitted_with_restrictions` (4.24 internal-only) | `c7bd94b2-9df4-4737-8fb8-29f9bd15dd91` |
| reproduce | `permitted` | `deferred` (4.24) | `996e3022-e636-43f3-bdd7-0f980858e84d` |
| publish | `permitted` | `deferred` (4.24) | `7952a464-9dda-4f8c-a0b9-1502c28c6999` |
| clinical_claims | `permitted` | `deferred` (4.24) | `5ab0225b-42c5-43c7-ade0-2038cc2f2517` |

Counts: licence rows 165 → 172 (+7); latest plain-`permitted` scopes
156 → 161 (154 original-source scopes + 7 DailyMed); DailyMed audit events
6 → 13 (one per decision, including the Phase 4.23/4.24 decisions); all
prior deferred/restricted rows preserved. An idempotency guard in the
recording script refuses to record the same attestation basis twice.

Every decision's reason states that it does **not** constitute clinical
verification, identity verification, or publication approval.

## 3. Clinical review readiness of the six recovered candidates

Read-only check against the exact prerequisites `ClinicalReviewService`
enforces for a verify decision (locator, document SHA-256 matching the
linked source document, parser identity, non-restricted source licence),
plus version-metadata completeness and jurisdiction agreement. **No
decision was recorded on any candidate in this phase.**

| Candidate | Doc (setid · version) | Len | Verify blockers | Reviewer attention |
|---|---|---|---|---|
| ASPIRIN indication | `0c6ae05f-…e88` · v7 | 155 | none | Conflicts with verified first-doc indication |
| ASPIRIN warning | `0c6ae05f-…e88` · v7 | 917 | none | New claim type (no counterpart) |
| IBUPROFEN indication | `266c8441-…9c3` · v2 | 647 | none | Conflicts with verified first-doc indication |
| IBUPROFEN contraindication | `266c8441-…9c3` · v2 | 502 | none | Conflicts with verified first-doc contraindication |
| IBUPROFEN interaction | `266c8441-…9c3` · v2 | 475 | none | New claim type (no counterpart) |
| IBUPROFEN side_effect | `266c8441-…9c3` · v2 | 4,207 | none | Conflicts with verified corrected first-doc side_effect (4,208) |

All six carry parser `dailymed_spl 1.2.0` stamps and load correctly through
the clinical detail API (related-claims relations and licence scopes render;
`publish` now shows `permitted`, so the dashboard's publication-blocked
notice clears automatically on next load — no frontend change was needed).
One explicit reviewer consideration: the linked second-document sources are
still `pending_review` (unverified). Claim-level verification is permitted
by the service rules, but medicine publication additionally requires
verified sources, so reviewers should treat source verification as part of
their assessment. Pending count after this phase: unchanged at 6.

## 4. Gate independence (licence ≠ verification ≠ publication)

Live read-only rehearsal against production for both US medicines:

- `_assert_publish_licence`: **passes** for both (latest `publish` =
  owner-attested `permitted`).
- `_assert_publishable` / publication: **still blocked** — "medicine has no
  verified source", undecided claims awaiting review (ASPIRIN 2, IBUPROFEN
  4), and verified claims resting on unverified sources.

`publish_medicine` was not called in production. Published medicines: 0.
New synthetic tests (`backend/tests/test_phase425_owner_attestation.py`)
pin this independence in the test suite, including append-only
deferred→permitted supersession behaviour.

## 5. Tests

- `test_phase425_owner_attestation.py`: 2 passed (permitted publish licence
  passes the licence gate but not verification gates; licence gate fails
  closed on deferred latest and reopens only on superseding permitted,
  with verification gates still in force).
- Full backend suite: **492 passed, 129 skipped**.
- No schema change this phase (no migration); manifest/rehearsal state
  unchanged from Phase 4.24 (22 migrations, 118/118).

## 6. Remaining state and next steps

- All seven DailyMed scopes now read `permitted` (owner-attested basis,
  consent externally held and not stored). Anyone auditing licence state
  should read the `evidence_reference`/`reason` fields: they distinguish
  owner-attested authorization from the independently policy-based
  Phase 4.23/4.24 decisions preserved beneath them.
- Clinical verification of the six candidates remains exclusively for
  qualified Clinical Reviewers in the hosted workflow; four of the six
  conflict with already-verified first-document claims and need explicit
  resolve/reject/defer decisions, not rubber-stamping.
- Publication still requires, independently of licence: verified sources,
  all claims decided, verified medicine, and a separate publisher action.
  None of that has occurred; nothing is published.
- Unchanged debt: identity-quality queue (1,021 open), no IN claim-bearing
  corpus, EMA adapter not built, backup/PITR unverified, Super Admin
  password-file rotation pending.
