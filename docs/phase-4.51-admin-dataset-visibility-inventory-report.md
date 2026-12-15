# Phase 4.51 — Administrative dataset visibility: Medicine Inventory, Source Data Explorer, unified overview

**Verdict: PASS WITH LIMITATIONS**

Phase 4.51 makes the complete administrative dataset visible and browsable
without changing any record. Concrete outcomes: (1) the Overview landing
page now shows a **Dataset** section with live identity-table totals
(15,290 medicine identities; 1,274 published; jurisdiction split IN 5,601 /
US 8,726 / GLOBAL 963) and source-observation totals (36,435), presented
separately from the **Review Operations** work queue (596 items), which is
unchanged; (2) a new read-only **Medicine Inventory** view browses every
identity (published and unpublished) over the existing server-side queue
endpoint, with a new `strength` filter and a read-only detail panel that
deep-links into the Medicine Review workspace; (3) a new read-only
**Source Data Explorer** pages through individual `medicine_sources`
observation rows (source system, publisher, licence stamp, verification
stamp, hashes, parser/run provenance, extraction metadata, artifact
presence) with secure navigation to Evidence & Storage for artifact rows
and to the linked medicine; (4) navigation is responsive from 320px
(mobile cards, 44px targets) to desktop (tables), verified by Playwright
at 320 / 768 / 1280px with no horizontal overflow. No identity, source,
licence, regulatory or clinical decision was made, and nothing was
verified, approved, published, unpublished, merged or deleted.

## 1. Executive summary

The root cause of the original complaint was presentational, not data
loss: the landing Overview rendered only the `admin_review_items` summary
(596 review-work items), while the medicine identity totals already
existed in the Phase 4.49 overview endpoint but were never showcased, the
medicine queue sat under Medicine Review with pending-oriented defaults,
and no endpoint existed to browse individual source observations (only the
registered-source registry). Phase 4.51 fixes visibility only:

- **Unified Overview** — Dataset totals (identities, published, pending,
  source observations, verified observations) are computed live from the
  `medicines` and `medicine_sources` tables via the existing
  `GET /api/admin/review/overview` endpoint and rendered in their own
  section, explicitly labelled as independent of the Review Operations
  queue.
- **Medicine Inventory** (`/admin/inventory`) — the full identity dataset
  over `GET /api/admin/review/medicines`, with search, jurisdiction,
  manufacturer, strength, dosage form, publication status, identity
  verification, regulatory status, source system, review state and sort
  filters. Rows open a read-only detail (original vs normalized fields,
  brands, ingredients, linked source observations) with an explicit
  "Open in Medicine Review" deep-link; decisions remain in the workspace.
- **Source Data Explorer** (`/admin/source-data`) — paginated
  `medicine_sources` rows via the new read-only
  `GET /api/admin/sources/observations` (`records.view`), with source
  system, jurisdiction, licence status (stored stamp vocabulary:
  `permitted` / `restricted` / `unknown`), verification status,
  extraction run, evidence availability (with/without artifact, with
  extraction metadata), manufacturer and free-text filters. Each row
  expands stored provenance exactly as recorded; artifact rows link to
  Evidence & Storage, and every row links to its medicine identity.
- **No-write guarantee** — both new endpoints are GET-only, reuse the
  existing queue/detail read paths, and are covered by a gated test
  asserting that admin and medicine audit-log counts are unchanged after
  exercising every new read surface.

## 2. Starting Git state and commits

- Branch `main` at `d6dfcf4` (Phase 4.50 report), clean tree, in sync
  with `origin/main` at Phase 4.51 preflight.
- Implementation and report are committed separately, following the
  established Phase 4.48–4.50 pattern; see `git log` on `main` for the
  Phase 4.51 commit pair.

## 3. Starting and ending live data counts

Live read-only validation (script executed against the production
database through the service layer; values identical before and after):

| Measure | Count |
| --- | --- |
| Medicine identities (`medicines`) | 15,290 |
| — IN | 5,601 (1,274 published + 4,327 pending) |
| — US | 8,726 pending |
| — GLOBAL | 963 pending |
| Published identities | 1,274 (unchanged) |
| Source observations (`medicine_sources`) | 36,435 |
| — stamped `licence_status='permitted'` | 36,435 |
| Registered review-work items (`admin_review_items`) | 596 (unchanged) |
| WHO observations (`who_eml_2025`) | 963 |

Independence checks pass: `medicines` count equals the overview total;
`medicine_sources` count equals both the explorer total and the sum of
overview `by_source.source_rows`; the 596 review-work items are a
separate queue and do not move with dataset totals. Explorer pagination
was verified disjoint across pages, and the `500 mg` strength filter
returns 460 identities live.

## 4. Surfaces delivered

| Surface | Route | Source of truth |
| --- | --- | --- |
| Overview — Review Operations | `/admin` (existing) | `GET /api/admin/review/summary` |
| Overview — Dataset | `/admin` (new section) | `GET /api/admin/review/overview` |
| Medicine Inventory | `/admin/inventory` | `GET /api/admin/review/medicines` (+ new `strength`) |
| Inventory detail (read-only) | same view | `GET /api/admin/review/medicines/{id}` |
| Source Data Explorer | `/admin/source-data` | `GET /api/admin/sources/observations` (new) |
| Medicine Review deep-link | `/admin/review` | existing workspace via `initialDetailId` |
| Evidence & Storage | `/admin/artifacts` | existing view (unchanged) |

The registered-source registry (`Sources`, `GET /api/admin/sources`) is
unchanged and remains distinct from the observation explorer.

## 5. Permission scope and restrictions applied

- Both new views and the new endpoint require `records.view`, matching
  the existing read surfaces; the backend re-checks on every request and
  the frontend treats permissions as display hints only.
- No write endpoint was added or modified. Identity/source/licence/
  regulatory/clinical decisions, publication, merges and deletions remain
  exactly where Phases 4.49–4.50 put them.
- Excluded sources (`cdsco_sugam_web`, `mohfw_stg`) remain excluded; the
  explorer displays stored stamps and grants nothing.
- Unauthenticated deep links to `/admin/inventory` and
  `/admin/source-data` fail closed to sign-in (Playwright-covered).

## 6. Backend changes

- `MedicineReviewService.list_review_medicines` gains a `strength`
  parameter (`m.strength_text ilike %term%`, trimmed, parameterized),
  wired through the queue endpoint with the existing 200-char validation.
- `MedicineReviewService.list_source_observations` (new): paginated
  `medicine_sources` joined to `medicines`, with allowlisted sorts
  (`created_desc` / `created_asc` / `medicine_asc`, stable `id` tiebreak),
  limit clamped 1–200, offset ≥ 0, SQL `count(*)` total, and filters for
  source system, jurisdiction, licence stamp, verification stamp,
  extraction run (ilike), evidence availability, manufacturer (medicine
  or publisher) and search (generic, manufacturer, brands, source title,
  reference identifier). UUIDs are stringified; provenance fields are
  returned exactly as stored.
- `GET /api/admin/sources/observations` (new, `records.view` only):
  validates licence/verification/evidence/sort vocabularies and text
  lengths (422 on unsupported values) before delegating to the service.
  Registered on `sources_router` before the licence-decision routes; no
  route conflicts.
- Licence-filter vocabulary aligned to the stored stamp vocabulary
  enforced by `medicine_sources_licence_status_check`
  (`permitted` / `restricted` / `unknown`); the pipeline stamps
  permitted-with-restrictions decisions as `permitted` and not-permitted
  as `restricted`, so the filter matches reality (verified live:
  36,435 `permitted`, 0 `restricted`).

## 7. Frontend changes

- `api.ts`: `strength` on `fetchReviewQueue`; new `SourceObservationRow`
  type and `fetchSourceObservations`.
- `Dashboard.tsx`: `inventory` and `source-data` view identifiers and nav
  entries (`records.view`); renders for both views; a `reviewDetailId`
  deep-link passed to `MedicineReviewView`; Overview gains a labelled
  "Review Operations" heading plus a separate "Dataset" section with
  live totals and buttons into both new views.
- `InventoryView.tsx` (new): totals strip from the overview endpoint;
  full filter set including strength; desktop table / mobile cards;
  pagination; read-only detail panel (original vs normalized values,
  brands, ingredients, linked observations) with "Open in Medicine
  Review".
- `SourceDataView.tsx` (new): totals strip; full filter set including
  evidence availability and extraction run; desktop table / mobile
  cards; per-row provenance expansion (hashes truncated for display,
  full values in the expansion, extraction metadata JSON as stored);
  "Medicine" deep-link and, for artifact rows, "Evidence & Storage".
- `MedicineReviewView.tsx`: optional `initialDetailId` prop that opens
  the linked medicine detail on mount.
- `AdminRoot.tsx`: `/admin/inventory` and `/admin/source-data` deep
  routes open on the matching views.
- All interactive targets are ≥ 44px; layouts reflow 320px → desktop
  (cards below `md`, tables at `md` and up, filter grids collapse to one
  column).

## 8. Migration details and rollback strategy

- `20261212390000_phase451_source_explorer_idx.sql` (applied to hosted
  PostgreSQL during the phase): additive, idempotent
  `create index if not exists medicine_sources_created_idx
  on public.medicine_sources (created_at desc, id desc)` supporting the
  explorer's default stable ordering over 36,435 rows. Verified present
  live (`pg_indexes`).
- Rollback: `drop index public.medicine_sources_created_idx` — no data
  impact. No other schema change; no backfill; no data migration.

## 9. Audit and security validation

- Gated test `test_read_endpoints_write_no_audit_rows` asserts
  `admin_audit_logs` and `medicine_audit_log` counts are identical
  before and after exercising overview, queue, detail and both
  observation reads.
- Injection safety: all filters are parameterized; gated tests submit
  `'; DROP TABLE public.medicines; --` shapes to both `strength` and
  observation `search`, receive 200 with zero matches, and verify the
  `medicines` table count is unchanged.
- Validation: unsupported sort/evidence/licence/verification values,
  `limit` outside 1–200 and negative offsets return 422; unauthenticated
  observation reads are refused (401/403).
- Explorer rows expose only admin-visible provenance already available
  to `records.view` holders on existing surfaces; no credentials, session
  data or reviewer secrets are returned, and source URLs are rendered as
  plain external links (`rel="noreferrer"`), never fetched.

## 10. Actual publication changes

None. Published identities remain 1,274 identity-only records from the
audited Phase 4.36/4.37 workflow; published clinical claims remain 0.
Phase 4.51 adds visibility only and performs no verification,
publication, merge or deletion.

## 11. Backend, frontend and Playwright test results

- Backend gated (disposable PostgreSQL 16):
  `tests/test_phase451_admin_visibility.py` — 4 passed (strength filter
  and pagination disjointness, observation filters/pagination/shape,
  validation/auth/injection, no-write audit counts). Phase 4.49 suite
  re-run alongside: 17 passed combined.
- Full backend suite (same disposable database):
  **805 passed, 15 skipped**. Skipped tests are pre-existing
  environment-gated cases unrelated to this phase; no skipped test is
  reported as passing.
- Frontend: `npm run lint` clean apart from the pre-existing
  `set-state-in-effect` warnings shared by all admin views;
  `npm run build` succeeds.
- Playwright (hermetic backend, intercepted admin API payloads):
  **28 passed**, including new coverage for the unified Overview
  (Dataset vs Review Operations), `/admin/inventory` deep route with
  detail → Medicine Review deep-link at 320px, `/admin/source-data`
  provenance expansion and medicine deep-link at 1280px, no-horizontal-
  overflow assertions at 320/768/1280px for both new views, and
  fail-closed sign-in on both new deep routes when unauthenticated.
- Live validation: service-layer read against production data —
  medicines 15,290; observations 36,435; review items 596; published
  1,274; jurisdiction split IN 5,601 / US 8,726 / GLOBAL 963; WHO
  observations 963; strength `500 mg` → 460; pages disjoint;
  `medicine_sources_created_idx` present.

## 12. Skipped tests and exact reasons

- 15 backend tests skipped in the full run: pre-existing
  environment-gated tests (external-service/disposable-resource
  conditions) unrelated to Phase 4.51 surfaces; the Phase 4.51 gated
  tests themselves ran and passed against disposable PostgreSQL.
- Playwright authenticated-shell tests use intercepted payloads because
  the hermetic backend has no admin database; authorization behaviour is
  covered server-side by the gated backend tests.

## 13. Known limitations and unresolved blockers

- Visibility only: browsing does not verify anything. 14,016 identities
  remain pending and unpublished behind the Phase 4.49/4.50 human gates;
  publication still requires a real authenticated owner/Super Admin
  session and genuine identity, source, clinical and regulatory
  decisions.
- Strength and free-text filters use `ILIKE '%…%'` (no trigram index);
  acceptable at 15k identities / 36k observations, but should be
  revisited if the dataset grows by an order of magnitude.
- LIKE wildcards in search text are treated as wildcards (consistent
  with the pre-existing queue filters); values remain parameterized, so
  this cannot alter query structure.
- The explorer shows per-observation licence *stamps*; the authoritative
  per-scope licence decisions remain on the Sources surface. A
  `restricted` stamp count of 0 live reflects that all ingested sources
  currently carry permitted store decisions.
- No deployment was performed in this phase (per standing instruction);
  the new surfaces become reachable in production only after the normal
  frontend/backend deployment of these commits.

## 14. Required owner actions

1. Deploy the Phase 4.51 commits (backend + frontend) through the normal
   hosted pipeline when ready; apply migration
   `20261212390000_phase451_source_explorer_idx.sql` if the target
   environment has not received it (idempotent).
2. Continue human review in Medicine Review — start with the 1,161 US
   identities carrying FDA approval evidence identified in Phase 4.50 —
   recording genuine identity, source, clinical and regulatory decisions
   under a real Super Admin session.
3. Keep excluded sources (`cdsco_sugam_web`, `mohfw_stg`) excluded.

## 15. Deployment recommendation

Deploy backend and frontend together; no data migration or backfill is
required. Rollback is a plain revert of the Phase 4.51 commits plus the
optional index drop. The public site is unaffected: no public-router,
chat or directory behaviour changed.
