# Phase 4.12 — Source Registry, Provenance, Licensing Workflow, Queue-Sync Safety, Staging Gate, and Dashboard Readiness Remediation

**Date:** 2026-12-13
**Baseline:** `170724ee9fbe45f1126568038f25cab63a77de8e` (`main`)
**Input audit:** `docs/phase-4.11-evidence-reconciliation-audit-report.md` (R1–R8)
**Verdict:** **PASS WITH LIMITATIONS** (local remediation complete; production untouched)

---

## 1. Executive summary

Phase 4.12 implements, **locally only**, every remediation item R1–R8 from the Phase 4.11 audit:

- **R1** — Durable artifact→source provenance: nullable `evidence_artifacts.source_id` FK to a new DB-backed `public.sources` registry, backfilled **only** by exact full-document SHA-256 match (9 corpus documents), with `source_assigned` audit events. The B7 tombstone is deliberately unmatched and stays `NULL`, byte-for-byte preserved.
- **R2** — Registry completeness: the six missing corpus sources (`gujarat_edl`, `delhi_eml`, `nhsrc_aam_shc_eml`, `nhsrc_aam_phc_uphc_eml`, `who_eml_2025`, `ema_medicines`) now exist in both the code registry and the DB seed (22 total), with real jurisdictions (`IN`×20, `GLOBAL`, `EU`) replacing the previously hard-coded `"IN"` property. The two NHSRC documents are distinct sources. Unknown stays unknown: no fabricated dates, licences, or jurisdictions.
- **R3** — Licence workflow: append-only `source_licence_decisions` per scope (`store/extract/reproduce/display/publish/identity_only/clinical_claims`), recorded by the backend from the authenticated session with mandatory evidence reference + reason. Self-approval fails closed: the source registrar and anyone who uploaded the source's artifacts get `409`. In current single-Super-Admin production this means licence decisions remain blocked until a second authorized `sources.manage` holder exists — by design.
- **R4** — Extraction provenance for future runs: deterministic source-row hashing (NFC + whitespace canonicalization; original text preserved losslessly), parser name/version per source, extraction run id, schema version, locator. Historical outputs are marked `legacy_unavailable` — nothing retroactively invented.
- **R5** — Queue-sync safety: `ensure_synced()` write-on-read is **removed from all read paths** (summary/list/detail/apply-preview). Sync is now an explicit `POST /api/admin/review/sync` (permission `review.queue.sync`, Super Admin only, CSRF+Origin), with a zero-write dry-run, expected-count and payload-conflict fail-closed checks, and insert-if-missing semantics that never touch decisions. Summary reports read-only `queue_sync` reconciliation state.
- **R6** — Dashboard: Sources view shows all 22 sources with jurisdiction, usage, identity-licence status, artifact counts, unresolved-artifact notice, a permission-gated sync panel (dry-run first), and a licence-decision form (backend-enforced). Artifact rows show their source association (`unresolved` when NULL). No storage internals or object keys are exposed anywhere new.
- **R7** — Backend identity-staging gate (`app/ingestion/staging_gate.py` + `GET /sources/{id}/staging-readiness`): all nine Phase 4.11 conditions must hold; every unmet condition is a named blocker. The gate stages nothing by itself and is separate from verification/publication.
- **R8** — Documentation: this report (§10 is the operations reference).

**Production was not touched in any way** (§9). No migration was applied, nothing was synced/uploaded/staged/decided, nothing was committed, pushed, or deployed.

---

## 2. R1–R8 status

| Item | Status | Evidence |
|---|---|---|
| R1 artifact→source FK + controlled assignment | Implemented (local) | Migration 18 `source_id` FK + exact-SHA backfill; `ArtifactService.assign_source`; `POST /api/admin/artifacts/{id}/source`; upload-time optional `source_id`; duplicate uploads never re-point |
| R2 registry completeness (22) | Implemented (local) | Code registry + DB seed parity tests; rehearsal probes (22 rows, WHO=`GLOBAL`, EMA=`EU`, 20×`IN`) |
| R3 licence workflow, per-scope, self-approval blocked | Implemented (local) | `source_licence_decisions` append-only; `SourceService.record_licence_decision`; 409 for uploader/registrar; pending-by-default in enriched reads |
| R4 extraction provenance (future runs) | Implemented (local) | `app/ingestion/provenance.py`; stamped by all adapters via `_source()`; legacy marker for historical rows |
| R5 explicit sync, GETs write-free | Implemented (local) | `ensure_synced` deleted; `POST /review/sync` + CLI `--dry-run/--expected-count`; read-only `queue_sync` in summary |
| R6 dashboard readiness | Implemented (local) | SourcesView enrichment + sync panel + licence form; artifact source badges; report `by_source`/`unresolved_source_count` |
| R7 identity-staging gate | Implemented (local) | Pure evaluator (9 conditions, 21 negative unit cases) + DB-backed readiness endpoint |
| R8 documentation | This report | §10 operations reference |

---

## 3. Migration 18

`supabase/migrations/20261212270000_phase412_source_registry_provenance.sql` — 18th migration, SHA-256 prefix `8b5fa8d54a877110` (full prefix recorded by `scripts/check_migration_manifest.py`, PASS 18).

Contents (all additive, `if not exists` / `on conflict do nothing` guarded):

1. `public.sources` (source_id PK `^[a-z0-9_]+$`, display_name, publisher, jurisdiction ∈ IN/US/GB/EU/GLOBAL, source_type, usage ∈ supported/permission_required/manual_only/excluded, licence_basis, formats[], homepage, canonical_url, publication_date NULL, notes, registered_by FK, timestamps). RLS enabled, no policies (existing model). Seeded with 22 rows mirroring the code registry exactly; the 6 new sources are `permission_required` with unresolved licence basis; NHSRC SHC/PHC are separate rows.
2. `public.source_licence_decisions` (id, source_id FK RESTRICT, scope CHECK 7 values, decision ∈ permitted/not_permitted, evidence_reference NOT NULL, reason NOT NULL, reviewer_id FK SET NULL, created_at) + append-only trigger; index `(source_id, scope, created_at desc)`. RLS enabled, no policies.
3. `evidence_artifacts.source_id` nullable FK `ON DELETE SET NULL` + index. Backfill `UPDATE … WHERE sha256 = <Phase 4.4 manifest hash> AND source_id IS NULL` for the 9 corpus hashes, each writing a `source_assigned` event (`method=migration_…_exact_sha256_backfill`, `matched_sha256`, `previous_source_id=null`). B7 hash intentionally absent (checker enforces). Event-type CHECK extended with `source_assigned`.
4. Permission `review.queue.sync` granted to Super Admin only (Super Admin permissions 11→12).

**Rollback (documented, rehearsed on disposable PG):** migration is additive; rollback = in one transaction, in dependency order: drop `source_licence_decisions`, drop `evidence_artifacts.source_id`, drop `sources` (function/trigger/index fall away; permission row may be left or removed by name). Rehearsed inside a transaction on the disposable rehearsal DB: drops succeeded, rolled back, 22 seeded sources intact afterwards. Leaving the objects dormant (no code reads them pre-gate) is also safe.

---

## 4. Backend changes

| File | Change |
|---|---|
| `backend/app/ingestion/source_registry.py` | `jurisdiction` is now a data field (default `"IN"`); 6 new `SourceDefinition`s; `DOCUMENT_SHA256_TO_SOURCE` exact-hash map (9 entries, B7 excluded by construction + test) |
| `backend/app/ingestion/provenance.py` (new) | R4: canonicalization, `source_row_hash`, `build_extraction_provenance`, `legacy_extraction_provenance`, parser identities |
| `backend/app/ingestion/staging_gate.py` (new) | R7 pure evaluator: `StagingRequest`/`StagingContext`/`evaluate_identity_staging`, named blockers |
| `backend/app/ingestion/document_adapters.py` | `_source()` stamps provenance block + real jurisdiction; `_identity_record`/structured records pass original row text; claims jurisdiction from definition; run id per build |
| `backend/app/ingestion/artifacts.py` | `upload(source_id=…)` validated against registry, persisted; duplicate branch records requested/stored source without re-pointing; `assign_source()` (reason-required, idempotent replay, removed-artifact 409, audited events); `list_artifacts(source_id=…)` filter; `report()` gains `by_source` + `unresolved_source_count` |
| `backend/app/admin/source_service.py` (new) | Enriched source listing (DB seed → code fallback pre-migration, latest decision per scope, artifact counts); licence history + recording with self-approval block + audit log; staging-readiness DB loader |
| `backend/app/admin/review_service.py` | `ensure_synced()` **deleted**; `_load_items_file` validation (missing/malformed/duplicate ids fail closed); `preview_sync()` zero-write dry-run; `sync_items_explicit()` validate-then-insert-if-missing with count/conflict guards; summary gains read-only `queue_sync` |
| `backend/app/admin/review_router.py` | `POST /review/sync` (`review.queue.sync`+CSRF); enriched `GET /sources`; `GET/POST /sources/{id}/licence-decisions`; `GET /sources/{id}/staging-readiness` |
| `backend/app/admin/artifact_router.py` | Upload accepts bounded optional `source_id`; `POST /{id}/source` (`sources.manage`+CSRF); list accepts `source_id` filter |
| `scripts/phase46_review.py` | `sync-db` uses explicit validated sync; `--dry-run` and `--expected-count` flags; explicit-env-DSN rule unchanged |
| `scripts/check_migration_manifest.py` | Expects 18 migrations; fragment checks for migration 18; asserts B7 hash absent from backfill |
| `scripts/rehearse_postgres.py` | Applies migration 18; Super Admin = 12 permissions; 18 new probes (seed counts/classifications, FK accept/reject, append-only licence decisions, scope/FK/jurisdiction CHECKs, sync-permission exclusivity, RLS anon denial) |

Key behaviours worth noting:

- **Assignment is never inferred.** FILO: upload-time `source_id` is operator-supplied and registry-validated; post-upload assignment requires `sources.manage`, a reason, and writes an event with the previous value. Replays are idempotent no-ops. Removed artifacts (incl. B7) refuse with 409 — their metadata is sealed.
- **Licence decisions:** actor from session only; payload has no reviewer field. Blocked (409) when the actor registered the source or uploaded any artifact with that `source_id` or a corpus SHA mapping to it. Every decision appends an audit-log row. Latest-per-scope wins for display; history is never rewritten.
- **Staging gate:** readiness endpoint is read-only and reports blockers; `operator_action` and `provenance_complete` are explicit inputs (defaulting to blocking values) so a bare GET can never accidentally pass conditions 7/9.
- **Pre-migration compatibility:** `SourceService` falls back to the code registry when `public.sources` does not exist yet (UndefinedTable → rollback → fallback), so deploying backend code before applying migration 18 degrades to the Phase 4.11 behaviour instead of 500s. (Upload `source_id` requires migration 18; all other paths work.)

---

## 5. Frontend changes (R6)

- `frontend/src/admin/api.ts`: `SourceEntry` enriched (canonical_url, publication_date, artifact_count, identity_licence_status, licence_by_scope), `SourcesResponse`, `ReviewSummary.queue_sync`, `ArtifactEntry.source_id/lifecycle_status`; helpers `syncReviewQueue`, `recordLicenceDecision`, `fetchStagingReadiness`, `assignArtifactSource`.
- `frontend/src/admin/Dashboard.tsx`: Sources view gains Identity-licence + Artifacts columns, unresolved-artifact notice, permission-gated sync panel (dry-run → sync, result messaging), and an inline licence-decision form shown only with `sources.manage` (backend still enforces; self-approval 409 surfaces as the error text). Artifact rows show `Source: <id|unresolved>`. Public chatbot UI and safety behaviour untouched.

No object keys, storage internals, service-role material, or public URLs are exposed by any new surface.

---

## 6. Tests (all local/disposable; counts delta vs Phase 4.10 baseline)

New tests (53):
- `backend/tests/test_source_registry.py` — 14 unit tests (22 sources, classifications preserved, new-source unresolved posture, jurisdiction-as-data, NHSRC distinctness, eligibility blocking, exact-SHA map incl. B7 exclusion).
- `backend/tests/test_extraction_provenance.py` — 6 unit tests (canonicalization incl. Unicode NFC, hash determinism/sensitivity, provenance fields, legacy marker, adapter stamping end-to-end).
- `backend/tests/test_identity_staging_gate.py` — 18 unit tests (all-pass + one negative per blocker class/condition).
- `backend/tests/test_admin_sources_api.py` — 10 env-gated tests (enriched 22/pending, anon 401, assignment flow/idempotency/audit, assignment rejections incl. B7 409 + preservation, self-approval 409 → second-admin 201, validation/permissions, duplicate-upload non-repointing, readiness blockers→eligible, report by_source/unresolved).
- `backend/tests/test_admin_review_sync.py` — 5 env-gated tests (GETs write 0 rows with file present, dry-run writes 0, sync idempotent, permission/CSRF, decisions survive re-sync, malformed/duplicate/count/conflict fail-closed).

Fixture updates: `test_admin_artifacts_api.py` and `test_admin_artifact_lifecycle_api.py` apply migration 18 and truncate the new tables; `test_admin_review_api.py` overrides `get_source_service` and expects 22 sources.

Results:
- Unit/full backend (no DB env): **382 passed, 90 skipped** (baseline 344 passed / 75 skipped; +38 unit, +15 env-gated skips).
- Env-gated admin suites on disposable PG: **75 passed** (sources 10, sync 5, review 19, artifacts+lifecycle+auth 41).
- Migration manifest: **PASS (18)**.
- Disposable rehearsal: **100/100 checks passed** (baseline 82; +18 Phase 4.12 probes), incl. RLS anon denial on `sources`/`source_licence_decisions`, FK/CHECK/append-only probes, 22-source seed, Super Admin = 12 permissions.
- Rollback simulation on disposable PG: **PASS** (transactional drops, rolled back, seed intact).
- Frontend: lint exit clean with the same 3 pre-existing warnings (line-shifted only); build PASS (`index-*.js` 281.79 kB); Playwright **11/11 passed**.

Exact commands:
```powershell
python -m pytest backend/tests/test_source_registry.py backend/tests/test_extraction_provenance.py backend/tests/test_identity_staging_gate.py -q   # 38 passed
python -m pytest backend/tests -q                                                                                                                  # 382 passed, 90 skipped
$env:MEDIMIND_ADMIN_TEST_DATABASE_URL="postgresql://postgres:<local-only>@127.0.0.1:55433/postgres"
python -m pytest backend/tests/test_admin_sources_api.py backend/tests/test_admin_review_sync.py backend/tests/test_admin_artifacts_api.py backend/tests/test_admin_artifact_lifecycle_api.py backend/tests/test_admin_review_api.py backend/tests/test_admin_auth_api.py -q  # 75 passed (run across two invocations; review fixture first needed get_source_service override)
python scripts/check_migration_manifest.py                                                                                                         # PASS (18)
python scripts/rehearse_postgres.py --url "postgresql://postgres:<local-only>@127.0.0.1:55432/postgres"                                            # 100/100
npm run build; npm run lint; npm run test:e2e   # (frontend/)                                                                                       # PASS / 3 pre-existing warnings / 11 passed
```

---

## 7. Compatibility & security checks

- Backward compatible: all new response fields are additive (`queue_sync`, enriched source fields, report `by_source`/`unresolved_source_count`, artifact `source_id`). Existing consumers (dashboard old build, CLI) unaffected. Pre-migration DB fallback keeps `/sources` working.
- GET-handler audit: summary/list/detail/evidence/history/qa/reports perform selects only; `preview_sync` is select-only; the only write paths are explicit POSTs behind permission + CSRF + Origin. `grep ensure_synced backend/app` → only a code comment remains.
- Secrets scan of the full diff for password/secret/service-role/connection-string patterns: **no hits** (LF-normalization warnings only). No credential values were read, printed, or used; all DB access in this phase pointed at `127.0.0.1` disposable containers (`postgres:16-alpine`, ports 55432/55433), stopped afterwards.
- RLS: new tables enabled with no policies; rehearsal proves anon denial on both. Service-role psycopg path unchanged.
- No change to public chatbot, safety priority, retrieval behaviour, or claim model. No dosage/clinical content introduced; no verification/publication logic added.

---

## 8. Limitations (explicit)

1. **Production untouched.** Migration 18 is *prepared*, not applied. Production still has 17 migrations, no `sources` rows, `source_id` column absent, 596 review items unsynced, zero licence decisions. Deploying this code is safe pre-migration (code-registry fallback) but `source_id` upload/assignment/licence writes require migration 18.
2. **Licence decisions cannot be recorded in current production** until a second `sources.manage` holder exists (self-approval block). This is intentional fail-closed behaviour; creating that second holder is a separate approved admin operation.
3. **Provenance persistence:** adapter/preview outputs carry the full R4 block; the `medicine_sources` staging columns persist only the pre-existing fields (incl. `source_hash`). Persisting the full block per claim row needs a future schema addition — not invented here.
4. **Historical extractions** (Phase 4.4/4.5 outputs, 2,040 PIB records) have no parser version/row hash and are marked `legacy_unavailable` when represented through the new module. No retroactive values were fabricated.
5. **Licences remain unresolved** for NLEM/Gujarat/Delhi/NHSRC×2/WHO/EMA (and per-MAH sources). PIB/NPPA keep `supported` registry posture but still need human `identity_only` decisions before any staging. Nothing in Phase 4.12 grants any right to reproduce, extract, display, or publish anything.
6. **Staging gate is a gate, not a stager.** No production staging run exists; executing one later needs operator action + all conditions + a separate approval. Clinical-claim readiness remains blocked by source availability (no licensed SmPC/label corpus), unchanged from Phase 4.11.
7. Working tree still contains the pre-existing uncommitted Phase 4.10/4.11 docs (`docs/phase-4.10-stage-d-*`, `docs/phase-4.11-*`) alongside Phase 4.12 changes. **No commit/push/deploy was performed in Phase 4.12**, per instructions.

---

## 9. Production operations explicitly NOT performed

- No production Supabase migration (18 not applied; production history stays 17/17).
- No production writes of any kind: no source rows, no licence decisions, no artifact changes, no `source_id` backfill, no links.
- No review-queue sync (596 items remain local-only; production queue stays empty).
- No Storage upload/delete/modify; no artifact retrieval sessions created for staging purposes.
- No identity staging, reviewer decisions, verification, or publication.
- No admin/permission changes in production (the second `sources.manage` holder does not yet exist).
- No commit, push, or deployment (Render/Cloudflare untouched).
- No production credentials requested, read, or printed. `.env` was never used as a target selector; every DB connection in this phase targeted disposable localhost PostgreSQL.

---

## 10. Operations reference (R8)

**Registry model.** `public.sources` is the DB-backed registry (seeded by migration 18 from the code registry in `app/ingestion/source_registry.py`, which remains the adapter-tooling source of truth and must mirror the seed). Each source: stable `source_id`, publisher, jurisdiction (data — `GLOBAL`/`EU` never imply Indian approval), usage class, licence basis text, formats, homepage/canonical URL, notes. Unknown publication dates are NULL, never fabricated.

**Artifact→source relation.** `evidence_artifacts.source_id` (nullable FK). `NULL` = explicitly unresolved. Resolution paths, in order of authority: (1) migration 18 exact-SHA-256 backfill (9 corpus docs, audited events); (2) operator-supplied `source_id` at upload (registry-validated); (3) `POST /api/admin/artifacts/{id}/source` with `sources.manage` + CSRF + mandatory reason (audited, idempotent replay, previous value preserved). Duplicate uploads never re-point. Removed artifacts refuse assignment. The B7 tombstone stays `NULL` forever unless a future approved gate says otherwise.

**Licence workflow.** `POST /api/admin/sources/{id}/licence-decisions` (`sources.manage`+CSRF): scope ∈ store/extract/reproduce/display/publish/identity_only/clinical_claims; decision ∈ permitted/not_permitted; evidence reference + reason mandatory. Append-only; superseding decisions are new rows. Self-approval (registrar or artifact uploader) → 409. `GET /sources` shows latest-per-scope (`pending` when none). **Identity-only eligibility ≠ clinical-claim eligibility**: staging needs `identity_only=permitted`; claims need `clinical_claims=permitted` plus a claim-bearing licensed source — none exists yet, by design.

**Hashing (R4).** `source_row_hash = SHA256(canonical-JSON{source_id, locator, original_text, jurisdiction})` where text fields are Unicode-NFC-normalized with whitespace runs collapsed. The hash binds parser output to its exact source row; it is **not** a medicine-name hash and proves nothing about identity correctness. Original text is preserved verbatim alongside. Parser versions live in `PARSER_VERSIONS`; bump on behaviour change, never rewrite history.

**Sync procedure.** Dry-run first: dashboard sync panel (permission `review.queue.sync`) or `python scripts/phase46_review.py sync-db --dry-run`. Then explicit sync (dashboard button or CLI without `--dry-run`; optional `--expected-count N` / `expected_count` guard). Sync validates the whole file (structure, duplicate ids, payload divergence vs stored rows, count) **before** writing; any failure = zero writes. Insert-if-missing only; decisions/history untouched. Reads never sync.

**Dashboard behaviour.** Sources view = registry + licence posture + artifact counts + unresolved notice + gated sync/licence actions. Artifact panels show source association. Backend remains authoritative for every permission/eligibility decision; the frontend only renders and submits.

**Migration/rollback.** Apply order when approved: (1) preflight (17/17, corpus hashes present), (2) apply migration 18 in one transaction (seed + FK + backfill + events + permission), (3) verify: 22 sources, 9 artifacts backfilled, B7 `source_id` NULL, events = 9, Super Admin permissions = 12, RLS anon sees 0. Rollback per §3. Deploy backend after (or before — fallback covers code-first), then frontend.

**Future approval gates (not granted here).** G1: apply migration 18 + deploy. G2: create second `sources.manage` holder; record licence decisions. G3: explicit 596-item sync decision. G4: artifact `source_id` spot-verification against dashboard. G5: first gated identity-staging run with named operator action. Clinical claims remain a separate, later phase requiring licensed product-information sources.

---

## 11. Remaining blockers (unchanged in substance from Phase 4.11)

1. Migration 18 not applied to production (needs G1 approval).
2. No second `sources.manage` holder → no licence decisions possible in production (G2).
3. Licences unresolved for NLEM, Gujarat, Delhi, NHSRC×2, WHO, EMA, all MAHs; PIB/NPPA decisions still pending human recording.
4. 596 review items unsynced (G3 decision required; now safe-by-construction because reads no longer write).
5. No licensed clinical-claim source corpus → clinical readiness remains blocked by design.
6. Credential rotation + Super Admin password-manager copy/delete of the bootstrap password file still pending operator action (carried from Phase 4.10/4.11).
7. Render deploy observability still limited (no Render API/CLI access).

**STOP.** Phase 4.12 ends here: local implementation + disposable verification only. Any production step (migration, sync, decisions, staging, deployment, commit/push) requires a separate explicit approval gate.
