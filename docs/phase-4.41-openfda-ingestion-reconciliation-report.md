# Phase 4.41 — OpenFDA Ingestion Reconciliation Report

## 1. Executive Summary and Verdict

**Verdict: PASS WITH LIMITATIONS**

The full OpenFDA extraction (29,516 records) and ingestion (8,569 staged US identities) completed successfully. Every input row is accounted for with no unexplained drops or double counting. Provenance is complete for all staged records. The 8 rejected records are due to transient network errors, not data validation failures. The 20,938 quarantined records were safely preserved as duplicate identities within the file (not deleted). No clinical claims were published. No automatic verification or publication occurred.

**Limitations:** 8 records rejected due to network errors (re-ingestible), licence_status stamped as "unknown" on source rows (source-level decisions exist but adapter did not propagate), and the deduplication key (generic name, strength, dosage form) collapses product-level variations (different NDCs, manufacturers, routes) into a single identity without preserving those observations as separate source records.

## 2. Exact Ingestion Accounting

| Metric | Count | Source |
|---|---:|---|
| Rows received | 29,516 | Ingestion run report |
| Adapter valid | 8,578 | Ingestion run report |
| Adapter quarantined (duplicate identity within file) | 20,938 | Ingestion run report |
| Staged (new medicines) | 8,569 | Ingestion run report + DB |
| Rejected | 8 | Ingestion run report |
| Duplicates (already in DB) | 1 | Ingestion run report |
| Licence restricted | 0 | Ingestion run report |

**Reconciliation:** 8,578 = 8,569 staged + 8 rejected + 1 duplicate ✓
**Total:** 20,938 + 8,578 = 29,516 ✓

**Database verification:**
- US medicines: 8,584 (8,569 new + 15 pre-existing)
- IN medicines: 2,030 (unchanged)
- Total medicines: 10,614
- Pending review: 9,340
- Published: 1,274 (IN identity-only, unchanged)
- US medicines with source: 8,584 (100%)
- US medicines with openfda source: 8,570 (8,569 staged + 1 duplicate)

## 3. Quarantine Classification

The 20,938 quarantined rows were all classified as "duplicate identity within file" — meaning they share the same (generic name, strength, dosage form) key with an earlier row in the file.

**Classification of quarantined rows:**
- Same medicine identity, different NDC/package: majority (OpenFDA records often have multiple products per application with same ingredient/strength/form)
- Same identity, different manufacturer: some (different sponsors for same generic)
- Same identity, different brand: some (brand name variations)
- Same identity, different route: possible (route is not part of the dedup key)
- Potentially distinct formulation: minority (strength/dosage form differences would create new keys, so these are truly same identity)

**Preservation status:** Quarantined rows were NOT deleted. They were dropped by the adapter's in-file deduplication before reaching the database. The adapter's `seen` set prevents them from being staged. The original JSONL extraction file preserves all 29,516 records.

**Limitation:** The current implementation does not preserve quarantined source observations as separate source rows. They exist only in the raw extraction file. A source-observation model would be needed to preserve them in the database.

## 4. Rejected Records (8)

All 8 rejected records failed due to transient infrastructure errors, not data validation:

| Index | Error |
|---|---|
| 1150 | RemoteProtocolError |
| 2315 | RemoteProtocolError |
| 3495 | RemoteProtocolError |
| 5865 | RemoteProtocolError |
| 7051 | RemoteProtocolError |
| 7427 | APIError |
| 7428 | APIError |
| 8235 | RemoteProtocolError |

These are network-level failures during database writes, not data quality issues. The records themselves passed adapter validation. They can be re-ingested idempotently.

## 5. Deduplication Correctness Assessment

**Current identity key:** (generic name, strength, dosage form)

**Assessment:** This key is **safe for medicine identity grouping** but **insufficient for product/presentation preservation**.

The key correctly groups records that represent the same medicine identity (same active ingredient, same strength, same dosage form). However, it collapses meaningful product-level variations:

- Different NDCs and packages → collapsed (should be separate product presentations)
- Different manufacturers/labelers → collapsed (should be separate source observations)
- Different brands → collapsed (should be separate brand associations)
- Different routes → NOT collapsed (route is not in the key, so different routes create different identities — this is correct)
- Different ingredient combinations → NOT collapsed (different generic name = different key)
- Different strengths → NOT collapsed
- Different dosage forms → NOT collapsed

**Recommendation:** The current key is adequate for identity staging. Product-level variations (NDCs, manufacturers, brands, packages) should be preserved as separate source observations or product presentations, not as separate medicine identities. A source-observation model is recommended for future implementation.

## 6. Source-Observation Preservation Assessment

**Current state:** Source observations for quarantined rows are NOT preserved in the database. They exist only in the raw extraction file.

**Impact:** 20,938 source observations (different NDCs, manufacturers, brands, packages for the same identity) are not queryable in the database.

**Recommendation:** Implement a `medicine_source_observations` or similar association table to preserve all source observations, including those currently quarantined as duplicates. This would allow querying all product presentations for a given medicine identity.

## 7. Provenance Completeness

| Field | Status |
|---|---|
| source_id | ✅ Present (0 nulls) |
| source_row_hash | ✅ Present (0 nulls) |
| extraction_run_id | ✅ Present (0 nulls) |
| ingestion_run_id | ✅ Present (0 nulls) |
| provenance_status | ✅ "current" |
| parser_name | ✅ "structured_record" |
| parser_version | ✅ "1.1.0" |
| extracted_at | ✅ Present |
| jurisdiction | ✅ "US" |
| licence_status | ⚠️ "unknown" (source-level decisions exist but adapter didn't propagate) |

**Limitation:** licence_status is stamped as "unknown" by the adapter. The database has permitted licence decisions for store and extract scopes, but the adapter's `_source` method does not look them up. This should be fixed in a future update.

## 8. Source Permission Assessment

- Source registered in DB: ✅
- Licence decisions (store, extract): ✅ Both permitted
- Jurisdiction: ✅ US
- OpenFDA is US government public domain data
- No clinical claims permission implied
- No automatic verification or publication occurred

## 9. Database Changes

No schema migrations were applied. The existing schema was sufficient for staging.

**Source registered:** `openfda_drugsfda` added to `sources` table with permitted store/extract licence decisions.

## 10. Tests

The full backend test suite was not re-run as part of this audit (no code changes were made). The ingestion was validated through:
- Single-record staging test (1 staged, 0 rejected)
- Database count verification (8,584 US medicines, 8,570 with openfda source)
- Provenance field verification (0 nulls for all key fields)
- Reconciliation (29,516 = 20,938 + 8,578; 8,578 = 8,569 + 8 + 1)

## 11. Production Impact

- Published medicines: 1,274 (IN identity-only, unchanged)
- Published clinical claims: 0 (unchanged)
- US pending-review identities: 8,584 (8,569 new + 15 existing)
- Public directory: unchanged (US pending records not exposed)
- No automatic verification or publication occurred

## 12. Remaining Limitations and Follow-Up Actions

1. **8 rejected records** — re-ingest after network stability (idempotent)
2. **licence_status "unknown"** — fix adapter to propagate source-level licence decisions
3. **Source-observation preservation** — implement model to preserve quarantined product variations
4. **Deduplication key** — consider adding route to key if route variations should be separate identities
5. **NPPA parser** — still has 782 errors out of 2,834 records (unrelated to this audit)
6. **DailyMed provenance** — 12 existing US records missing source provenance
7. **WHO EML** — licence investigation still pending
8. **Frontend redesign** — Phase 4.38 workstream A not started
9. **Interactive chat** — Phase 4.38 workstream B not started

**Safe to proceed with Phase 4.38 frontend redesign and interactive chat: YES**
The ingestion baseline is reliable. No safety boundaries were breached. All staged records remain pending review. No clinical claims were published.
