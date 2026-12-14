# Phase 4.36 - Source expansion, disposable automation workers, and verified-only public launch report

Date: 2026-12-14
Deployed code commit: `fa90db2` (Phase 4.36 public directory + staging fix)
Previous commit: `272d4d6` (Phase 4.35 report)
Hosted: frontend `https://medimind-ai.pages.dev`, backend `https://medimind-ai-backend-76e2.onrender.com`
Published medicines after this phase: **0** (no publication was performed)

## Outcome in one paragraph

A public, verified-only medicine directory is live on the hosted site. It lists the 1,274 identity-verified IN medicines already in the database, with real source attribution, and it states honestly that no clinical information is published for them yet, because published medicines remain 0. Twelve new US medicines were staged from DailyMed under the existing owner-attested licence, but they remain `pending_review`: their staged provenance is incomplete (see Known gaps), the deterministic matcher found 0 batch-ready US identities, field completion refused all 14 US records, and no claim was approved. Five disposable automation worker accounts were created through the authorized invite workflow, used for the runs below, and then deactivated with sessions revoked. Machine and human counts are reported separately throughout.

## Source acquisition decisions

Production source audit (23 registered sources) was re-run before acquiring anything.

- PIB (`pib_pmbjp`) is exhausted: 2,030 medicine-source rows for 2,030 IN medicines, 0 unprocessed. No further PIB extraction was forced, in particular not for the 159 IN partial identities whose missing strength/form fields are simply absent from the PIB rows.
- NPPA (`nppa_prices`, `usage='supported'`, NPPA policy permits use with acknowledgement) was dry-run only, with no database writes. Both published files parsed badly: file 0 produced 524 records with 782 errors, file 1 produced 610 records with 2,834 errors, and header junk (`Sl No`, `Medicines`, `Dosage form and Strength`, `price`) leaked into record fields while `strength`, `dosage_form`, and `jurisdiction` came out `None`. NPPA staging was therefore deferred; acquiring it today would have manufactured dirty identities.
- DailyMed SPL (`dailymed_spl`, US) was selected under the seven owner-attested `permitted` licence decisions recorded in Phase 4.25 (attestation `2026-12-13T23:01:22Z`). No new licence decision was recorded in Phase 4.36.
- WHO EML was deferred: its CC BY-NC-SA basis/version is unverified and the registry marks it `permission_required`.
- The latest licence decisions in the database again appeared blanket-`permitted` across scopes, including for restrictive sources whose registry basis conflicts with that. As in earlier phases, no source was acquired on the blanket decisions alone; acquisition stayed source-by-source.

DailyMed remains first-ingredient-only (parser `dailymed_spl 1.2.0`), and the SPL dosage section (LOINC `34068-7`) remains deliberately unmapped. No dosage claim type exists.

## New identities staged (all still pending review)

Twelve new US medicines were uploaded as DailyMed SPL artifacts and staged:

amoxicillin/clavulanate potassium, metformin, lisinopril, atorvastatin, amlodipine, omeprazole, cetirizine, gabapentin, sertraline, losartan, prednisone, furosemide.

Staging initially failed for every record with `KeyError: 'id'`. Root cause: `medicine_ingredients` has a composite `(medicine_id, ingredient_id)` key and no surrogate `id`, while staging tried to track `inserted_link[0]["id"]`. The fix in `backend/app/repositories/medicine_repository.py` removes that tracking and makes `_compensate_staging` delete ingredient links by `medicine_id` before deleting ingredient entities. After the fix, 11 medicines staged normally and the amoxicillin/clavulanate record (artifact SHA-256 `cebc0ab7dcf463713a6264664dbc0a227dabdc904fced6feb121677d47e7e469`) staged through the verified debug path. Duplicate/rejected counts on the successful batch: duplicates 0, rejected 0.

These 12 staged medicines are **not** verified and **not** published. Production read-back confirms US totals: 14 `pending_review` (the 2 earlier pilots plus these 12), 0 verified.

Clinical-candidate extraction on the US records produced pending claims only. Production totals for US medicine claims: 35 `pending_review`, 7 `verified` (pre-existing from the pilot reviews in earlier phases), 1 `superseded`. No claim was approved, corrected, or published in Phase 4.36, and none of the 7 previously verified claims is served publicly because their medicines are unpublished.

## Disposable automation workers

Five accounts were created through the existing Super Admin invite/accept workflow (no direct database role manipulation), logged in once each to confirm role and permissions, and used for the Phase 4.36 runs:

| Worker | Role | Permissions |
| --- | --- | --- |
| automation-acquisition@medimind.local | Automation Acquisition | evidence.view, records.view, sources.manage |
| automation-extraction@medimind.local | Automation Extraction | artifacts.replace, evidence.view, records.view |
| automation-matching@medimind.local | Automation Matching | evidence.view, records.view, review.identity.decide |
| automation-evidence@medimind.local | Automation Evidence | evidence.view, records.view, review.queue.sync |
| automation-qa@medimind.local | Automation QA | audit.view, evidence.view, records.view |

Worker credentials exist only in the owner handoff file `C:\Users\dusky\Documents\medimind-worker-credentials-436.txt` (never printed or committed). Workers held no Super Admin, Publisher, or clinical-approval privilege, and no worker identity was presented as a human reviewer.

What the workers actually did:

- **Matching**: US identity candidates before completion were `partial_match: 2`, `insufficient_evidence: 12`, `ready_total: 0`. Deterministic field completion was attempted on all 14 US records and refused all 14: 12 for incomplete source provenance (`missing source_row_hash`), 2 pilots for `expected exactly one linked source row, found 2`. Because ready was 0, the machine-verification batch was not run.
- **Evidence**: review-queue sync dry-run returned 200 with `file_total: 596`, `db_total: 596`, `new_items: 0`, `existing_unchanged: 596`, `conflicts: []`. A real sync would be a no-op, so it was not run.
- **QA**: read back the IN candidate classification (`already_verified: 1274`, `conflicting_evidence: 597`, `partial_match: 159`, `ready_total: 0`). One anomaly is recorded unresolved: `GET /api/admin/audit-logs?limit=3` returned 200 with empty items at run time; the database read-back below was used instead.
- **Acquisition/Extraction**: the DailyMed artifact uploads and staging runs above.

After the workload, all five workers were deactivated through the admin API by the Super Admin (single login, no retries). Deactivation revokes sessions server-side. Verified by read-back: all 5 `is_active = False` with `deactivated_at` set, active worker sessions 0, and 5 `user_deactivated` audit events.

## Public launch: verified-only directory

Backend (`backend/app/public_router.py`, registered in `backend/app/main.py`):

- `GET /api/public/medicines` and `GET /api/public/medicines/{medicine_id}`.
- Serves only `verification_status = 'verified'` medicines, with identity facts, ingredients, and first source attribution (source id, title, publisher, reference identifier).
- Clinical claims are served only when the medicine is published **and** the claim is verified, the same rule as chat retrieval. Otherwise `claims: []` and `clinical_status: "unavailable"` with an honest explanation. Pending or unverified claims are never exposed.
- Pending medicine detail returns 404 without leaking existence. Jurisdictions are validated (`IN, US, GB, EU, GLOBAL`; invalid returns 422). Read-only SELECT access; no authentication surface and no writes.

Frontend (`frontend/src/MedicineDirectory.tsx`, wired into `App.tsx` behind a Chat / Medicine directory view switch in the header):

- Search by generic name, jurisdiction filter, result list with identity line, ingredients, source publisher, and per-medicine clinical availability line; detail view with identity facts, ingredients, source attribution, and either published verified claims or the honest unavailable state; Previous/Next pagination; loading, empty (searched-nothing vs nothing-listed variants), and error states with retry; all controls real and keyboard-operable with visible labels.
- Footer copy no longer describes a Phase 1 placeholder demo; it states what the directory does and does not show.

Hosted verification after deploy (commit `fa90db2`):

- `GET /api/public/medicines` totals by jurisdiction: IN 1274, US 0, GB 0, EU 0, GLOBAL 0; no filter 1274.
- Search `paracetamol`: 16 results, 0 with clinical information available, 16 honestly unavailable.
- Pending US pilot detail: 404. Invalid jurisdiction `XX`: 422.
- Hosted browser check: directory tab loads the real list (`Showing 1 to 25 of 1274 verified medicines`), hosted search and detail work, and the detail for a real IN medicine shows PIB attribution (`PIB PMBJP medicine-list annexure`, Press Information Bureau) with the unavailable-clinical state.

## Separated counts (production read-back, 2026-12-14)

| Count | Value | Basis |
| --- | --- | --- |
| Machine-matched batch-ready identities | 0 | US `ready_total: 0`; IN `ready_total: 0` |
| Machine-verified identities (automation workers / automation actor type) | 0 | 0 verified medicines with a worker `verified_by`; batch not run |
| Fields completed by automation | 0 | 0 `fields_completed` audits; 14 US completion attempts refused in 4.36 (159 IN refusals in 4.35 unchanged) |
| Independent human identity reviews in Phase 4.36 | 0 | No human review actions taken this phase |
| Verified medicines in DB | 1,274 IN | All 1,274 `verified_by` values are the human Data Reviewer account `omeepd007@gmail.com` from the Phase 4.33 owner-directed run; independent human reviewers in that run were also 0, as reported then |
| Published medicines | 0 | No Super Admin bypass publication was used |
| Unresolved pending identities | 770 | IN 756 (597 conflicting evidence + 159 partial match) + US 14 (2 pilots partial + 12 insufficient evidence) |
| Rejected identities in Phase 4.36 | 0 | Conflicting/partial records were left pending, not rejected |
| New identities staged in Phase 4.36 | 12 US | All `pending_review`; staged is not verified |
| Clinical claims approved in Phase 4.36 | 0 | US claims: 35 pending candidates, 7 verified earlier (unpublished), 1 superseded |

## Known gaps

1. **DailyMed staged provenance mapping (blocks the 12 new US identities).** Read-back shows the 12 new US source rows have `source_id` NULL and `source_row_hash` NULL (the 4 pilot rows are complete). The classifier therefore returns `insufficient_evidence` and deterministic completion refuses them. A fix needs the adapter/staging path to populate `source_id` and the document hash as `source_row_hash`, plus a deliberate backfill decision for the staged rows. Append-only audit history was not rewritten in this phase.
2. **Pilots have two linked source rows each**, so the exactly-one-source-row completion rule refuses them. Their identities remain `partial_match` pending adjudication.
3. **NPPA adapter quality**: header junk and 782 / 2,834 parse errors on the two files; staging deferred until the parser is fixed and re-dry-run clean.
4. **Licence-decision conflict**: blanket `permitted` decisions in the database conflict with restrictive registry bases for several sources. Acquisition must continue source-by-source; do not treat the blanket rows as acquisition permission.
5. **QA audit-logs empty-items anomaly** (200 with empty items for `limit=3` under the Automation QA role) is unresolved; database read-back was used for verification instead.
6. **159 IN partial identities** remain blocked by fields absent from the PIB evidence, and **597 IN conflicting identities** remain unresolved. No honest deterministic resolution exists from current evidence.
7. **PITR/native backup remains unverified** (no `SUPABASE_ACCESS_TOKEN`). Rollback for this deploy is redeploying the previous commit on the git-connected Render/Cloudflare deployments. PITR must not be claimed as enabled.

## Validation

- Backend (gated, disposable PostgreSQL): **720 passed, 15 skipped, 0 failed**, including 3 new public-directory tests (verified-only listing/search, claims-require-publication, pending-404/jurisdiction) and the repository tests covering the staging fix.
- Frontend: lint passes (warnings only, the pre-existing set-state-in-effect pattern), production build passes.
- Existing Playwright suite: **18 passed**.
- Manual browser click-through against the local stack with disposable data (seeded published/unpublished verified medicines including a pending claim): directory tab, list, search, jurisdiction filter empty state, clear-filter, unpublished detail unavailable state, published detail showing only the verified claim (pending warning excluded), pagination disabled correctly at one page, back to Chat with the dosage refusal intact, no console errors, all `/api/public/*` requests 200, and no horizontal overflow at 390px.
- Hosted verification listed above against commit `fa90db2`.

## Boundaries held

- Published medicines remain 0; the Phase 4.34 Super Admin bypass was not used for any publication.
- No diagnosis, prescribing, dosage advice, or invented facts were added. The public directory refuses dosage implicitly by design (identity facts and published verified claims only) and says so in its unavailable-clinical copy.
- No append-only history was rewritten; automation/human attribution stays separated (machine-verified 0, fields completed 0).
- All five disposable workers are deactivated with zero active sessions.
- No new licence decisions were recorded; DailyMed acquisition relied on the Phase 4.25 owner-attested decisions, and NPPA remained read-only.

## Outstanding owner actions

- Move the Phase 4.33 recovered passwords (`C:\Users\dusky\Documents\medimind-recovered-passwords-433.txt`) and the Phase 4.36 worker credentials (`C:\Users\dusky\Documents\medimind-worker-credentials-436.txt`) into a password manager, then delete both plaintext files. The worker accounts are already deactivated; the file is retained only as a record until transferred.
- Decide the follow-up for the DailyMed provenance mapping fix (gap 1) before expecting any of the 12 new US identities to advance; until then they correctly stay `insufficient_evidence` / `pending_review`.
