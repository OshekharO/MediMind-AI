# Phase 4.8 — Evidence viewer

## Where evidence is shown

Each review item detail has an Evidence panel (backed by
`GET /api/admin/review/items/{id}/evidence`, `evidence.view` required) and a
conflicts section. The panel shows, for every stored evidence entry:

- evidence class (`official_indian_confirmed`,
  `official_international_confirmed`, `multiple_secondary_sources`,
  `single_secondary_source`, `conflicting_sources`, `not_found`) and source
  jurisdiction — international evidence is never displayed as Indian
  approval;
- original extracted text snippet where the Phase 4.5 payload preserved it;
- exact locator (document page / section / item code);
- the original source URL as a normal outbound link (stored metadata —
  the server never fetches it);
- SHA-256 status computed server-side against the locally preserved
  document (`verified` / `mismatch` / `unavailable`).

Conflicting evidence is rendered side by side in the detail view; conflicts
are never collapsed or auto-resolved in the UI.

## Hash verification semantics

`ReviewService.evidence()` maps each evidence `source_id` to a locally
preserved file under `backend/var/source_documents/` (NLEM 2022, Gujarat
EDL, NPPA compendium) and compares the recomputed SHA-256 with the stored
hash:

- file present and equal → `verified`;
- file present and different → `mismatch` (shown with the expected short
  hash; nothing is presented as verified);
- file absent → `unavailable` with `stored_sha256: null` — never an implied
  pass.

The PIB annexure itself is not hash-recomputed in this endpoint (it is the
staged corpus, already verified at extraction: stored SHA
`f54a140d…cdf9a08`); per-record PIB provenance remains on the item payload.

## SSRF / document-access rules (implemented)

- The backend performs **no outbound fetch** for evidence: no user input
  reaches a URL fetcher. There is no "view document" proxy endpoint, so
  arbitrary URLs cannot be fetched server-side.
- Evidence locations are resolved server-side from a fixed allowlist map
  (`SHA_FILES` in `review_service.py`); request parameters cannot influence
  filesystem paths.
- The endpoint returns metadata (class, jurisdiction, locator, URL string,
  SHA status, excerpt) — never file contents, never raw filesystem paths,
  never session hashes/passwords/tokens.
- The frontend renders the stored URL as a plain external link
  (`target=_blank rel=noreferrer`); opening it is the reviewer's browser
  contacting the publisher directly.

## Tests covering this

`backend/tests/test_admin_review_api.py`:
`test_evidence_metadata_only_and_sha_status` (metadata only, no fetch, SSRF
strings inert), `test_evidence_sha_mismatch_is_reported_not_verified`
(known-good NLEM file flipped → `mismatch`), payload excerpts/locators
presence, and secret-absence assertions over all responses.
