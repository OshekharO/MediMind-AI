# Phase 4.50 — Review execution, regulatory evidence enrichment & publication expansion

**Verdict: PASS WITH LIMITATIONS**

Phase 4.50 executed the evidence-driven review workflow built in Phase 4.49
— without fabricating a single decision. Concrete outcomes: (1) the eight
Phase 4.49 DB-gated tests were run for the first time against disposable
PostgreSQL, which immediately exposed a real defect (new audit action names
violated a CHECK constraint — fixed by an additive migration); (2) a
deterministic regulatory-evidence classifier now maps stored authoritative
evidence (FDA application numbers + marketing statuses, CDSCO-manual rows)
into explicit evidence states per jurisdiction, surfaced in the existing
workspace overview, queue filter, row chips and detail panel; (3) live
analysis finds **1,161 US identities with official FDA approval evidence**
ready for human regulatory recording, 1,938 with conflicting signals, and
0 currently publication-eligible — every sampled candidate is blocked only
by the human-decision gates (identity, source, clinical, regulatory
recording, repository). No regulatory decision, identity verification,
source verification or publication was performed by the agent: those
require the owner's authenticated session and were neither impersonated
nor simulated. Indian and GLOBAL records honestly classify as
`no_authoritative_evidence` until jurisdiction-appropriate evidence exists.

## 1. Executive summary

- Disposable-PostgreSQL rehearsal completed (Docker `postgres:16-alpine`,
  destroyed afterwards): Phase 4.49 gated tests 8/8 pass after the audit
  vocabulary fix; full backend suite **801 passed, 15 skipped, 0 failed**
  (Phase 4.49 local baseline 600/206 — 191 previously-skipped gated tests
  now execute; remaining skips require other environments, §17).
- Found and fixed two latent defects from earlier phases, both caught only
  by actually running gated suites:
  1. `medicine_audit_log.action` CHECK constraint rejected the Phase 4.49
     audit actions (`identity_rejected`, `review_state_changed`,
     `regulatory_verified`, `source_evidence_requested`) — every such
     write would have failed in production. Fixed by migration
     `20261212380000_phase450_audit_actions.sql` (strict-superset
     constraint), applied to the hosted DB.
  2. Four older gated tests hardcoded a 23-source registry (grown to 33 in
     Phase 4.46); expectations now derive from `list_sources()`.
- Regulatory evidence enrichment: new `regulatory_evidence` classifier
  (pure Python + mirrored SQL) wired into overview coverage, queue filter
  and per-row state, and detail classification with reasons. Live coverage:
  US — 1,161 approval-evidence, 1,938 conflicting, 1,034 incomplete, 4,593
  none; IN — 5,601 none (no CDSCO approval rows ingested; `cdsco_sugam_web`
  remains excluded, `cdsco_manual` manual_only with zero rows); GLOBAL —
  963 none (WHO listing correctly never counts as authorization).
- Publication: **0 eligible, 0 newly published** (correct). Deterministic
  200-record sample of approval-evidence candidates evaluated as Publisher:
  all blocked by `medicine_identity`, `source_verification`,
  `clinical_verification`, `regulatory_status`, `repository_gates` — the
  exact human-decision chain the owner must now execute (§19).
- Clinical pipeline: provenance audited live (43/43 claims carry SHA-256,
  locator and parser; 12 carry extraction-run ids; 0 on published
  medicines); no claims extracted/verified/published this phase.

## 2. Starting Git state and commits

`main` clean at `be6d474` (Phase 4.49 report) on top of `2d005c9`
(Phase 4.49 implementation), synchronized with `origin/main`
(`## main...origin/main`, nothing ahead/behind) at preflight.

## 3. Starting and ending live data counts

Identical before/after (this phase made no production data writes except
the additive audit-constraint migration, which alters no rows):

| Slice | Count |
|---|---|
| Total identities | 15,290 (IN 5,601 / US 8,726 / GLOBAL 963) |
| IN published (verified) | 1,274 |
| Pending identity | 14,016 |
| Regulatory status `approved` | 0 (all `unknown`) |
| Recorded regulatory verifications | 0 |
| Review-state rows | 0 |
| Verified source rows | 0 / 36,435 |
| Claims | 43 (7 verified, 35 pending, 1 superseded), 0 published |
| Source rows with hash / parser / meta | 36,435 / 36,423 / 23,570 |

## 4. Sources inspected and their jurisdiction

Registry (33 sources) and latest licence decisions re-queried live.
Regulatory-relevant: `openfda_drugsfda` (US, supported, all scopes
permitted — 29,511 rows, 20,932 with application/marketing meta),
`dailymed_spl` (US, permission_required, all permitted per recorded
decisions incl. owner's stated authorization — not independently inspected
by the agent, per instructions), `who_eml_2025` (GLOBAL, clinical/publish
`permitted_with_restrictions`, 963 rows), `cdsco_manual` (IN, manual_only,
0 rows), `cdsco_sugam_web` + `mohfw_stg` (IN, **excluded** — untouched),
IN manufacturers/PIB/NPPA (identity evidence only; new-9 publish/clinical
scopes remain `permitted_with_restrictions`). No new source was acquired:
no accessible, permitted, authoritative IN approval dataset exists in the
current registry posture (`cdsco_manual` is manual_only by design), and
US evidence already stored via OpenFDA was classified rather than
re-fetched.

## 5. Permission scope and restrictions applied

Unchanged. Excluded sources were not used; licence restrictions were not
broadened by review (classifier reads only); DailyMed document was not
requested or claimed as inspected; no source row was treated as proof of
identity beyond its provenance.

## 6. Regulatory evidence acquisition results

No external acquisition (see §4). Enrichment instead mined **already
permitted, stored** evidence: FDA application numbers + marketing statuses
in `extraction_meta` (Prescription 10,920 rows, Over-the-counter 381,
Discontinued 9,233, Tentative Approval 398, legacy no-meta 8,579). The
classifier (`backend/app/admin/regulatory_evidence.py`) maps these to
explicit states with per-source reasons; cross-jurisdiction rows are
ignored with an explanatory reason; absence of evidence classifies as
`no_authoritative_evidence` — never as `not_approved`/`restricted`.
`official_restriction_evidence`, `official_nonapproval_evidence` and
`source_unavailable` remain in the vocabulary but are never produced from
stored rows (they require decision/acquisition records that do not exist).

## 7. Evidence completeness and conflict statistics

US (8,726): approval-evidence 1,161; conflicting 1,938 (active application
coexisting with discontinued products on the same identity — reviewer
adjudication required); incomplete 1,034 (discontinued-only, tentative, or
DailyMed-only); none 4,593 (incl. 8,579 legacy rows without meta).
IN (5,601): none 5,601. GLOBAL (963): none 963.
Source provenance completeness: hash 100%, parser 99.97%, reference 63%,
extraction meta 64.7% of rows. Claims provenance: §13.

## 8. Identity review outcomes

No identity decisions recorded (agent has no reviewer session; none was
fabricated). Identity-verified count unchanged at 1,274 (all published).
The queue now lets the owner filter approval-evidence US candidates and
work them in priority order (§19 sequence).

## 9. Source review outcomes

No source decisions recorded (same session boundary). Verified source rows
remain 0/36,435. The Phase 4.49 source-decision endpoint was exercised
only in disposable-DB tests.

## 10. Regulatory decision outcomes

None recorded (0 rows before and after). Evidence candidates staged for
the owner: 1,161 US identities with `official_approval_evidence`
(filter: Regulatory evidence = Official approval evidence found), each
requiring authority + reference + evidence reference + rationale in the
existing regulatory form — the form now also displays the stored-evidence
classification and its reasons so the reviewer sees the FDA application
number/status behind the candidate.

## 11. Publication eligibility results

Overview: gate-prefilter candidates 0, eligible 0 (unchanged — regulatory
decisions and identity/source/clinical verifications do not yet exist).
Sample analysis (deterministic first 200 candidates by generic order,
evaluated with Publisher permissions): 0 eligible; blocker counts —
medicine_identity 200, source_verification 200, clinical_verification 200,
regulatory_status 200, repository_gates 200; licence_scopes,
jurisdiction_consistency, provenance_metadata, conflict_resolution and
publisher_authorization blocked **none** of the sample. I.e., once human
decisions land, no further data defects block the Publisher path for this
cohort (clinical gate still applies unless the owner uses the audited
Super Admin identity-only bypass).

## 12. Actual publication changes

None. Published count unchanged (1,274 IN). No bulk approval/publication
was attempted; no owner session was impersonated.

## 13. Clinical claim pipeline results

Live audit (read-only): 43 claims — eval provenance complete (SHA-256,
evidence locator, parser on 43/43; extraction_run_id on the 12 DailyMed
rows; legacy rows null where unavailable — never fabricated). 7 verified
(all on unpublished US medicines), 35 pending, 1 superseded; claims on
published medicines: 0. No extraction ran; marketing/manufacturer content
was not transformed into claims; nothing auto-verified. Reviewer path:
Clinical Review workspace (unchanged) once a clinical reviewer session is
available.

## 14. Audit and security validation

- Defect found by gated rehearsal and fixed (§1): audit-action constraint.
  Post-fix, all Phase 4.49 decision paths write both audit logs under real
  PostgreSQL (gated tests assert row-level audit contents).
- No gate weakened; no auth changes; no public exposure changes (public
  directory still returns only the 1,274 published IN identities — verified
  unchanged in Phase 4.49; overview/queue remain session+permission gated).
- Classification is read-only derivation; it cannot write decisions,
  verify sources, or satisfy any gate (pinned by gated test asserting
  `regulatory_status`/`verification_status` and zero decision rows after
  classification reads).

## 15. Migration details and rollback strategy

`20261212380000_phase450_audit_actions.sql`: drops and re-adds
`medicine_audit_log_action_check` as a strict superset (17 original + 4
Phase 4.49 values). Applied to hosted DB (verified widened); idempotent
(`drop ... if exists`). Rollback: restore the original 17-value CHECK —
safe only while no rows use the new values; with new-value rows present,
map them to `updated` first. Disposable-DB fixtures apply it through the
standard migration chain. No other schema change; no production rows
modified by the migration.

## 16. Backend, frontend and Playwright test results

- Disposable PostgreSQL (Docker postgres:16, ephemeral, removed after):
  - Phase 4.49 suite: **13 passed** (5 pure + 8 gated) — the 8 gated tests
    finally executed; 4 initially failed on the audit constraint (§15 fix).
  - Phase 4.50 suite: **10 passed** (8 pure classifier incl. jurisdiction
    isolation: foreign FDA evidence cannot classify IN; WHO cannot
    classify national authorization; 2 gated API: evidence filter/overview/
    detail + decision-absence invariant, unknown-state 422).
  - Fixed stale registry counts in `test_admin_review_api.py` /
    `test_admin_sources_api.py` (23 → registry-derived 33).
  - Full backend: **801 passed, 15 skipped, 0 failed** (5m33s).
- Without DB env (normal local mode) the new pure tests also pass; gated
  tests skip by design (see §17).
- Frontend: lint passes (pre-existing warning class only); production
  build passes.
- Playwright: **23 passed / 0 failed** (22 baseline + 1 new: tablet 768px
  and desktop 1280px show the table layout and the Regulatory evidence
  filter; mobile 390px card test retained from Phase 4.49).

## 17. Skipped tests and exact reasons

15 skips in the disposable-PostgreSQL run, none from the Phase 4.49/4.50
suites: suites gated on other environments — disposable Supabase anon-key
integration (`MEDIMIND_DISPOSABLE_SUPABASE_*` unset), live RxNorm network
test, B7 synthetic-PDF fixture absence, and SET ROLE capability differences
on pooled connections. No DB-gated (MEDIMIND_ADMIN_TEST_DATABASE_URL)
suite skipped in that run; without the env var they skip by design and are
never reported as passing.

## 18. Known limitations and unresolved blockers

1. **Owner session is the binding constraint**: identity verification
   (14,016 pending), source verification (36,435 rows unverified),
   regulatory recording (1,161 candidates ready), clinical review (35
   pending claims) and any publication all await real reviewer sessions.
2. IN regulatory evidence: no ingested CDSCO approval evidence exists;
   `cdsco_manual` (manual_only) entry by an operator is the only in-policy
   path today (`cdsco_sugam_web` stays excluded).
3. Legacy OpenFDA rows (8,579) lack `extraction_meta`/application numbers
   → classify `no_authoritative_evidence`; recovering their application
   numbers would require re-extraction from the (preserved, gitignored)
   artifact under owner direction.
4. Conflicting-evidence cohort (1,938 US) needs adjudication between
   active and discontinued products on shared identities before recording.
5. GLOBAL identities have no national-authorization evidence by design;
   WHO inclusion must never be recorded as approval.

## 19. Required owner actions

In order, using existing workspaces under the owner's real session(s):
1. (Data Reviewer/Super Admin) Filter Regulatory evidence = Official
   approval evidence found (US, 1,161). For each: verify identity
   (evidence panel), verify the OpenFDA source row(s), then record the
   regulatory decision (authority FDA, reference = application number from
   the evidence panel, evidence reference = OpenFDA row) approving only
   where you confirm it.
2. (Clinical Reviewer) Review the 35 pending US claims in Clinical Review;
   identity-only publication does not need them, Publisher-path
   publication does (verified claim per medicine).
3. (Publisher/Super Admin) Publish per record or via Bulk publish with
   rationale; Super Admin bypass, if used, is recorded per record.
   Adjudicate the 1,938 conflicting-evidence identities before recording
   regulatory decisions for them.
4. (Operator) If IN regulatory recording is desired, enter CDSCO evidence
   through the manual-only path — never via excluded sources.
No agent action can substitute for these sessions.

## 20. Deployment recommendation

Deploy when ready — **no production migration remains unapplied** (the
audit-action migration is already live and additive). Sequence: push
backend, then frontend (evidence filter/card/chips are additive UI;
backend endpoints are additive with one new optional query parameter).
Rollback: redeploy prior artifacts; the classifier/filter can be ignored
by older frontends safely, and the constraint widening is backward
compatible with prior code. Risk is low: no gate, auth, or public-API
behavior changed; published set unchanged.
