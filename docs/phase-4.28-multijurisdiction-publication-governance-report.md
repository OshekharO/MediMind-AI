# Phase 4.28 — Multi-jurisdiction publication governance

Secure hosted publication governance for MediMind AI: a publisher
(Super Admin / Publisher with `review.publish`) may publish a medicine
only after ten independently-evaluated server-side gates pass for that
medicine's own jurisdiction. No real medicine was published in this
phase; production published count remains **0**. Includes two
owner-requested accompaniments: migration 23 making `GLOBAL` records
representable (prepared and rehearsed locally, **not applied to
production**), and a hosted QA / apply-preview database fallback fixing
the "file not present on this server" dashboard errors.

## Ten-gate eligibility design

`backend/app/admin/publication_service.py` — pure evaluator
`evaluate_eligibility(medicine, sources, claims, licence_map, actor_permissions)`
(no I/O, no mutation; identical inputs → identical gates). Each gate
reports `passed | blocked | not_applicable` with explanation,
machine-readable outstanding items, and record references. Jurisdiction
is always derived from the medicine record (`country_code`); callers
cannot supply it as authority (an optional assertion must match).

| Gate | Pass rule | Mirrors |
|---|---|---|
| `medicine_identity` | `verification_status = verified` with a generic name; rejected blocks | identity review lifecycle |
| `source_verification` | ≥1 verified source and every source relied on by a verified claim is verified | `_assert_publishable` |
| `clinical_verification` | ≥1 claim with status `verified` **and** `is_verified` | repository predicate |
| `conflict_resolution` | zero undecided claims (`pending_review` / `needs_correction`); rejected/superseded do not block | repository predicate |
| `provenance_metadata` | every registered source relied on has hash + reference + data version; `not_applicable` for legacy-only reliance | `_version_metadata_complete` |
| `jurisdiction_consistency` | medicine jurisdiction ∈ known set (IN/US/GB/EU/GLOBAL) and every verified claim's jurisdiction equals it | repository jurisdiction check |
| `licence_scopes` | latest `publish` decision exactly `permitted` for every registered source relied on; `not_applicable` for legacy-only | `_assert_publish_licence` |
| `regulatory_status` | recorded `approved`; `unknown` blocks with distinct wording, `withdrawn`/`restricted` block | honesty rule: unknown ≠ approved |
| `publisher_authorization` | actor permissions contain `review.publish` | RBAC |
| `repository_gates` | strict re-derivation of all repository sub-checks (`is_verified` flag semantics) — hosted path never looser than `MedicineRepository.publish_medicine` | `_assert_publishable` + `_assert_publish_licence` |

Endpoints (`publication_router.py`, prefix `/api/admin/publication`):
`GET /medicines` and `GET /medicines/{id}/eligibility` require
`records.view`; `POST /medicines/{id}/publish` requires
`review.publish` + CSRF/Origin. The publish schema carries only
`rationale` (required, ≤2000) and optional `jurisdiction` assertion —
physically no gate/eligibility/actor fields, so forged client fields
have no effect (tested). Blocked gates → `422`; already published →
`409`; duplicate/concurrent races resolve to exactly one winner.

## Permission matrix

Seeded in migration 20261212220000; verified live in tests via
`/api/admin/auth/me` (no new grants created by this phase):

| Role | `records.view` | `review.publish` | Publish effect |
|---|---|---|---|
| Super Admin | yes (all permissions) | **yes** | may publish, gates still apply |
| Publisher | yes | **yes** | may publish, gates still apply |
| Clinical Reviewer | yes | no | `403`, record untouched |
| Data Reviewer | yes | no | `403`, record untouched |
| Auditor | yes | no | `403`, record untouched |

Super Admin authority does not bypass any gate: root publishing a
blocked medicine returns the same `422` with gate detail (tested).
Publisher identity always derives from the validated session `Actor`;
request-body identity fields are ignored (tested).

## Jurisdiction isolation design

- Exact-match semantics everywhere: a US claim never satisfies an IN
  medicine, IN never satisfies US, EU never satisfies GB, and `GLOBAL`
  guidance never satisfies any country record. Proven in the pure
  separation matrix (all cross pairs blocked) and gated tests.
- Publishing is per-record: publishing the GB row leaves IN/EU/GLOBAL
  sibling rows unpublished and independently eligible (tested). There
  is no global publish switch.
- Retrieval unchanged: identity lookup matches
  `m.country_code = upper(p_jurisdiction)` exactly, so a published
  GLOBAL record surfaces only for GLOBAL-jurisdiction queries and can
  never leak into country-specific answers.
- Unknown jurisdictions fail closed at every layer: validator
  (known-set), evaluator (unsupported → blocked), database (check
  constraint, migration 23).

### Migration 23 — GLOBAL support, done safely

`supabase/migrations/20261212320000_phase428_global_jurisdiction.sql`
(prepared locally, rehearsed on disposable PostgreSQL, **not applied
to production**): widens `medicines.country_code`,
`medicine_brands.country_code`, `medicine_sources.jurisdiction`, and
`medicine_claims.jurisdiction` from `char(2)` to `text` with checks
over `(IN, US, GB, EU, GLOBAL)` — the same set `sources` and
`evidence_artifacts` already used. Additive only: existing values are
set members, no rows rewritten/added/removed. `models.JURISDICTIONS`
gains `GLOBAL`; the validator now requires the known set for
`country_code` (unknown codes error instead of silently passing).
One defect was caught by rehearsal and fixed before commit: the
constraint-drop lookup now matches PostgreSQL's normalized
`jurisdiction = ANY (ARRAY[...])` definition. Manifest updated to 23;
`check_migration_manifest.py` PASS with no destructive statements.

**Deployment order (mandatory):** apply migration 23 to production
first (after verifying backup/PITR — still unverified, pre-existing
blocker), then deploy this code. Code deployed against the old schema
fails closed for GLOBAL writes only; IN/US/GB/EU flows are unaffected
either way.

## Transaction and concurrency safeguards

`PublicationService.publish()` re-derives every gate from stored rows
inside one transaction immediately before writing:

1. `SELECT ... FOR UPDATE` on the medicine row (serializes publishers;
   duplicate → `409`).
2. `FOR UPDATE` on its source and claim rows (a concurrent clinical
   decision either commits first and is seen by the gates, or waits —
   no stale-snapshot publication; clinical flows lock only claim rows,
   so lock ordering cannot deadlock).
3. Conditional `UPDATE ... WHERE verification_status='verified' AND
   is_published=false`; zero rows → `409` conflict.
4. Both audit inserts (below) in the same transaction; any raised
   validation/conflict rolls everything back — blocked publishes leave
   `is_published=false` with **zero** publication audit rows (tested).

## Audit implementation

Every successful publication appends, atomically with the flag flip:

- `medicine_audit_log`: action `published`, actor = session email,
  details `{jurisdiction, rationale, publisher, gates_passed,
  gates_not_applicable}`.
- `admin_audit_logs`: event `medicine_publication`, actor id from the
  session, target medicine, reason `jurisdiction=<J>;<rationale>`
  (truncated 1000), correlation id from the request.

History is append-only; nothing rewrites prior decisions or licences.

## Dashboard workflow

New **Publication** nav section (visible only with `review.publish`):
jurisdiction / verification / published filters + search; per-record
badges distinguishing *Identity verified / Not verified* from
*Regulatory: approved / approval unknown / withdrawn|restricted* and
*Eligible / Blocked (n gates) / Published*. Detail view lists all ten
gates with explanations and outstanding items, evidence summary
(sources, claim counts by type/status, latest publish licence per
registered source), and a publish form requiring a rationale
(minimum length enforced client- and server-side) plus an explicit
confirmation checkbox. Submit is disabled unless the server reports
eligible — backend `422`/`409` remains authoritative regardless.

## QA & apply-preview hosted fix (accompanying commit)

`ReviewService.qa()` / `apply_preview()` previously required the
gitignored Phase 4.5 queue JSON and PIB annexure PDF, absent on Render.
Fallback (files still preferred when present): records reconstructed
read-only from hosted PIB medicines/sources/ingredients/brands;
QA queue rebuilt from hosted proposal items grouped by reference;
response gains additive `queue_source` / `records_source` /
`expected_sha_source` fields. With neither files nor rows, the honest
unavailable response is preserved. No migration required — the data
already lives in PostgreSQL.

## Test commands and exact results

Disposable PostgreSQL: `postgres:16-alpine` container
`medimind-rehearsal-428` on `127.0.0.1:55432`,
`MEDIMIND_ADMIN_TEST_DATABASE_URL=postgresql://postgres:rehearsal-local-only@127.0.0.1:55432/postgres`
(stopped after the run).

| Suite | Command (backend/) | Result |
|---|---|---|
| Phase 4.28 new tests, gated | `pytest tests/test_phase423_clinical_review.py tests/test_phase426_adjudication.py tests/test_phase428_publication.py tests/test_review_qa_database_fallback.py tests/test_admin_review_api.py -q` (env set) | **97 passed**, 1 warning (starlette deprecation) |
| └ of which `test_phase428_publication.py` | 17 pure gate-matrix tests + 21 gated API/transaction/RBAC/concurrency tests | all pass (in the 97) |
| Full backend regression | `pytest tests -q` (no env; DB-gated suites skip) | **513 passed, 157 skipped**, 1 warning |
| Validator-adjacent pure batch | `pytest tests/test_phase428_publication.py tests/test_identity_staging_gate.py tests/test_phase420_identity_audit.py tests/test_adapters.py tests/test_schema_intent.py -q` | 85 passed, 21 skipped (during development; Phase 4.20 GLOBAL test updated to the layered staging assertion) |
| Migration manifest | `python scripts/check_migration_manifest.py` | **PASS (23 migrations)** |
| Frontend lint | `npm run lint` | exit 0 (warnings only, pre-existing pattern) |
| Frontend build | `npm run build` | PASS (`index-DGcfPGU8.js`, 390.57 kB) |
| Playwright | `npm run test:e2e` | **18/18 passed** (incl. dosage-refusal and emergency-escalation safety specs) |

Coverage highlights: all ten gates independently blocked (pure +
gated); Super Admin/Publisher publish success; Clinical/Data/Auditor
`403` with records untouched; Super Admin cannot bypass gates;
mandatory rationale (missing + blank); CSRF and Origin enforcement;
session-derived actor vs forged body identity; forged eligibility
fields rejected; fresh re-evaluation after post-read mutation
(pending claim inserted; source verification revoked); transactional
rollback (no flag, no audits); duplicate `409` with single audit
pair; barrier-synchronized concurrent publish → exactly one `200`,
one `409`, one audit pair; jurisdiction assertion mismatch `422`;
GB/IN/EU/GLOBAL record isolation; unknown jurisdiction blocked at
validator, evaluator, and DB check; DailyMed licence rows byte-identical
before/after publication (7-scope preservation test); dosage claim
type unrepresentable (validator + `CLAIM_TYPES`).

Defects found by verification and fixed (none suppressed): missing
row locks on publish reads (added `FOR UPDATE`); migration
constraint-drop matcher (normalized definition); two fixture bugs in
new tests (DB check on seeded `XX` source; untruncated `ingredients`).

## Production safety verification (read-only)

`gate428_prod_safety.py` (temp dir, SELECT-only + OpenAPI listing; the
production publication endpoint was never called):

```
published_count 0
medicines_total 2032
pilot_published_count 0
dailymed_latest_by_scope {all 7 scopes: permitted}
dailymed_licence_rows 13
applied_migrations 22
deployed_publication_paths []
```

Production remains on migration 22 with Phase 4.26 code; no push, no
deploy, no production migration, no licence/evidence modification.

## Known limitations and deployment requirements

1. **Deploy order:** apply migration 23 (operator action, after
   backup/PITR verification — still outstanding from earlier phases),
   then deploy backend + frontend. Until then GLOBAL writes fail
   closed; everything else is unaffected.
2. GLOBAL published records are retrievable only under the GLOBAL
   jurisdiction label; chat flows for specific countries will not
   surface them (by design, exact-match isolation).
3. Hosted QA fallback: `records_loaded` reflects DB PIB medicines
   (identity-merged count) rather than the raw 2,040-row PDF parse,
   and the preserved-file SHA cross-check reports
   `unavailable_on_server` on hosted deploys.
4. Carried limitations unchanged: identity queue (1,021 open),
   second-document `submitted_by` provenance gap, no IN claim-bearing
   corpus, ASPIRIN/IBUPROFEN pilots still not publishable (undecided
   claims / unverified sources remain for human clinical review).

## Verdicts

- **Engineering correctness: PASS.** Ten gates mirror repository rules
  exactly; transactional publish with row locks, conditional update,
  and rollback proven under sequential, duplicate, and concurrent
  tests; full regression (513) + gated suites (97) + Playwright (18)
  green; manifest PASS over 23 migrations.
- **Security / governance: PASS.** RBAC matrix enforced and falsified
  per role; CSRF/Origin, session-derived identity, forged-field
  rejection, no-bypass for Super Admin, and dual append-only audit all
  tested. Production untouched (read-only probe).
- **Multi-jurisdiction correctness: PASS.** Separation matrix
  (US≠IN, IN≠US, EU≠GB, GLOBAL≠any country) proven pure and gated;
  GLOBAL representable via rehearsed migration 23; exact-match
  retrieval prevents leakage.
- **Publication readiness (real medicines): NOT READY — by design.**
  The governance system is ready; no real medicine yet satisfies the
  evidence gates, and production published count remains 0. Publishing
  ASPIRIN/IBUPROFEN awaits human clinical adjudication and source
  verification, then this publisher path.
