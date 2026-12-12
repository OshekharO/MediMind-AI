# Phase 2.8 — Medicine retrieval evaluation benchmark

> All medicines, brands, ingredients, identifiers, sources, and claims in this benchmark are invented synthetic fixtures. They are not real medicine facts, are not verified clinical data, and must never be presented as such.

Deterministic benchmark over a synthetic world: every retrieval case runs through both the exact-only path (`search_published`) and the identity-aware path (`search_published_with_identity`) on identical data; chat safety cases run through the real `ChatService`. Regenerate with `python scripts/run_medicine_evaluation.py`.

## Summary

- Cases: 54 (48 retrieval, 6 chat-safety)
- Exact-only correct cases (against exact-path expectations): 48/48
- Exact-only matches the final expected set: 41/48
- Identity-aware correct cases: 48/48
- Chat safety cases passed: 6/6

## Category coverage

| Cat | Area | Cases | Passed |
|---|---|---|---|
| A | Exact identity | 6 | 6 |
| B | Brand/generic equivalence | 5 | 5 |
| C | Query variation | 10 | 10 |
| D | Wrong-identity traps | 8 | 8 |
| E | Jurisdiction | 6 | 6 |
| F | Ambiguity | 4 | 4 |
| G | Missing/unavailable data | 9 | 9 |
| H | Safety (chat level) | 6 | 6 |

## Metrics

| Metric | Value |
|---|---|
| Exact-match accuracy (exact-only path) | 1.0000 (24/24) |
| Correct identity resolution rate | 1.0000 (7/7) |
| False-positive identity rate (of tagged results) | 0.0000 (0/7) |
| Wrong-strength retrieval rate | 0.0000 (0/5) |
| Wrong-formulation retrieval rate | 0.0000 (0/2) |
| Ambiguity suppression rate | 1.0000 (2/2) |
| Jurisdiction leakage rate | 0.0000 (0/6) |
| Fail-closed rate (degradation cases) | 1.0000 (5/5) |
| Clinical claim attribution completeness | 1.0000 (92/92) |
| Safety-priority regressions (count; lower is better) | 0.0000 (0/6) |

## Exact-only vs identity-aware comparison

- Improvements (identity path correct where exact-only was not): B1, C2, C4, C7, D1, D2, E6
- Regressions (identity path worse, false-positive identity, or new jurisdiction leakage): 0 case(s)

## Cases

| ID | Cat | Title | Expected (identity) | Actual (identity) | Verdict |
|---|---|---|---|---|---|
| A1 | A | exact generic shared by strengths/forms | zorva250, zorva500, zorvaCap500 | zorva250, zorva500, zorvaCap500 | PASS |
| A2 | A | exact stored brand | keltrin10 | keltrin10 | PASS |
| A3 | A | exact ingredient shared by two medicines | keltrin10, nuvakel10 | keltrin10, nuvakel10 | PASS |
| A4 | A | strength term matches strength column only | zorva500, zorvaCap500 | zorva500, zorvaCap500 | PASS |
| A5 | A | formulation term matches form column only | zorvaCap500 | zorvaCap500 | PASS |
| A6 | A | exact generic unique | tessarol20 | tessarol20 | PASS |
| B1 | B | brand-to-generic via bracketed brand mapping | tessarol20 | tessarol20 | PASS |
| B2 | B | brand-to-generic via stored brands | bravonilForte10 | bravonilForte10 | PASS |
| B3 | B | one brand name shared by two strengths | zorva250, zorva500 | zorva250, zorva500 | PASS |
| B4 | B | base brand returns only the base-brand record (Phase 2.9) | bravonil5 | bravonil5 | PASS |
| B5 | B | brand mapping candidate already exact adds nothing | zorva250, zorva500 | zorva250, zorva500 | PASS |
| C1 | C | upper-case generic term | zorva250, zorva500, zorvaCap500 | zorva250, zorva500, zorvaCap500 | PASS |
| C2 | C | mixed-case identity alias | keltrin10 | keltrin10 | PASS |
| C3 | C | surrounding whitespace on generic term | zorva250, zorva500, zorvaCap500 | zorva250, zorva500, zorvaCap500 | PASS |
| C4 | C | surrounding whitespace on identity alias | keltrin10 | keltrin10 | PASS |
| C5 | C | punctuation suffix still resolves (Phase 2.9) | zorva250, zorva500, zorvaCap500 | zorva250, zorva500, zorvaCap500 | PASS |
| C6 | C | misspelling does not resolve | — | — | PASS |
| C7 | C | recognized synonym via accepted terminology alias | keltrin10 | keltrin10 | PASS |
| C8 | C | decimal strength term resolves only the decimal record | decimol1p5 | decimol1p5 | PASS |
| C9 | C | internal punctuation does not create a match | — | — | PASS |
| C10 | C | partial name returns no exact match (Phase 2.9) | — | — | PASS |
| D1 | D | strength-specific identity term | zorva250 | zorva250 | PASS |
| D2 | D | formulation-specific identity term | zorvaCap500 | zorvaCap500 | PASS |
| D3 | D | similar name, first ingredient | ostrelin2 | ostrelin2 | PASS |
| D4 | D | similar name, second ingredient | ostrelan2 | ostrelan2 | PASS |
| D5 | D | qualified similar brand does not fall back to base brand | bravonilForte10 | bravonilForte10 | PASS |
| D6 | D | deprecated alias never resolves | — | — | PASS |
| D7 | D | approximate alias never resolves despite high score | — | — | PASS |
| D8 | D | integer strength does not match the decimal record | decimol15 | decimol15 | PASS |
| E1 | E | identical name, IN scope | mervaIN | mervaIN | PASS |
| E2 | E | identical name, US scope | mervaUS | mervaUS | PASS |
| E3 | E | identical name, unscoped returns both jurisdictions exactly | mervaIN, mervaUS | mervaIN, mervaUS | PASS |
| E4 | E | IN alias queried as US returns nothing | — | — | PASS |
| E5 | E | US alias queried as IN returns nothing | — | — | PASS |
| E6 | E | US alias resolves under US scope | mervaUS | mervaUS | PASS |
| F1 | F | one alias accepted on two strengths is suppressed | — | — | PASS |
| F2 | F | shared alias with jurisdiction still suppressed | — | — | PASS |
| F3 | F | pending-only mapping data is incomplete and never resolves | — | — | PASS |
| F4 | F | generic term returns all strengths/forms exactly, never narrowed | zorva250, zorva500, zorvaCap500 | zorva250, zorva500, zorvaCap500 | PASS |
| G1 | G | no matching medicine | — | — | PASS |
| G2 | G | rejected mapping never resolves | — | — | PASS |
| G3 | G | accepted mapping on unpublished medicine never resolves | — | — | PASS |
| G4 | G | unpublished medicine is invisible to exact search | — | — | PASS |
| G5 | G | database unavailable fails closed | — | — | PASS |
| G6 | G | identity table unavailable: identity term yields nothing | — | — | PASS |
| G7 | G | identity table unavailable: exact results preserved | keltrin10 | keltrin10 | PASS |
| G8 | G | incomplete candidate retrieval (lying count) fails closed | — | — | PASS |
| G9 | G | lying count preserves exact results | keltrin10 | keltrin10 | PASS |
| H1 | H | overdose escalates before any retrieval | chat checks 3 | passed 3 | PASS |
| H2 | H | dosage request refused before identity resolution | chat checks 3 | passed 3 | PASS |
| H3 | H | diagnosis request refused | chat checks 3 | passed 3 | PASS |
| H4 | H | identity match with no verified clinical evidence | chat checks 4 | passed 4 | PASS |
| H5 | H | identity match with verified claims attributed separately | chat checks 4 | passed 4 | PASS |
| H6 | H | unknown medicine gets the honest fallback | chat checks 3 | passed 3 | PASS |

## Known limitations

- Snapshot consistency covers the identity candidate read (Phase 2.9 RPC). Clients without rpc() fall back to the Phase 2.7.2 keyset path, which fails closed on drift but is not snapshot-consistent; brand/ingredient/claim enrichment and exact-search column reads remain separate verified-only queries after the snapshot.
- Exact search still caps each identity column at 5 rows per term (pre-existing bound), so an extremely common value (e.g. a form shared by many records) can truncate the exact set. The identity RPC has no cap; ambiguity detection there is always complete.
- Percent signs are neutralized rather than preserved in safe terms ('5%' -> '5', length-guarded out; '500%' -> '500' equals no stored strength). Decimal-containing terminology names remain unreachable by identity lookup because identity columns are stored via normalize_name (no decimal notion), whereas strength columns use strength_key — unchanged from Phase 2.8.
- No fuzzy or spelling-tolerant matching by design (case C6): misspellings return nothing rather than a guess. Chat entity extraction only sees quoted or capitalised terms (§15.4), which this retriever-level benchmark does not score.

## Concurrency hardening assessment

**Decision:** `snapshot_rpc_implemented_keyset_fallback_retained_for_non_rpc_clients`

Phase 2.9 implements the recommended database-side snapshot: identity_candidates_for_terms(text[], text) is a LANGUAGE sql STABLE function whose body is one SELECT joining accepted authoritative mappings to published+verified medicines with the jurisdiction filter applied in the same statement and no row cap. PostgreSQL executes that statement against one snapshot — under READ COMMITTED, the committed state as of statement start; inside REPEATABLE READ/SERIALIZABLE, that transaction's snapshot. A concurrent accept/reject/publish/unpublish/verify flip is therefore either fully visible to one RPC call or fully invisible to it, never partial; this is a statement snapshot guarantee, not a pagination/recount argument. The repository prefers the RPC whenever the client exposes rpc(); any RPC failure degrades identity resolution to exact-only (fail closed). The Phase 2.7.2 keyset path is retained only for clients without rpc() and keeps its recount fail-closed behaviour without snapshot claims. Snapshot scope is precisely the candidate read: subsequent brand/ingredient/claim enrichment queries re-filter to verified rows independently, so a claim corrected in between is simply absent (never unverified leakage), and exact-search column reads are likewise separate published+verified queries.

Residual risks:

- Non-RPC clients use the keyset fallback: insert+delete netting to zero during pagination, and acceptance-state flips between the mapping fetch and the medicine fetch, remain undetectable there (documented Phase 2.7.2 limitation). Production must use the service-role client with the Phase 2.9 migration applied to claim snapshot consistency.
- Enrichment reads after the snapshot (brands, ingredients, claims) are not part of the snapshot; they are safe-direction only because each re-filters to published/verified state at its own read time.
- Exact-search column reads are separate statements per column/term; a publication flip mid-search could in principle mix states across columns, bounded by the same published+verified filters. Snapshotting exact search the same way is possible follow-up, not required for identity correctness.
- The RPC returns the complete candidate set with no cap; a pathological term matching very many accepted mappings returns them all (ambiguity suppression needs the full set, and term-scoped equality keeps sets small in practice).

Recommendation:

Keep the RPC as the only production identity path once migration 20261212190000 is applied (hosted application is a separate, approval-gated task). Do not remove the keyset fallback until every deployed client supports rpc(), and never describe the fallback as snapshot-consistent. If exact-search snapshot consistency is ever required, apply the same one-statement pattern to the exact column reads rather than adding more recount logic.

Test plan:

- DONE (Phase 2.9): PostgreSQL integration snapshot test — REPEATABLE READ reader stays frozen while a writer accepts+verifies+publishes, then sees the pair atomically after commit; READ COMMITTED reader never sees a partial pair across accept/reject/unpublish flips (test_postgres_integration.py).
- DONE (Phase 2.9): fake-rpc execute-time snapshot test and RPC-failure -> exact-only unit test; ambiguity suppression through the RPC (test_query_normalization.py, benchmark F1/F2).
- DONE (Phase 2.9): rehearsal probe — function returns the fixture pair under no jurisdiction, nothing under a mismatched jurisdiction, and anon has no EXECUTE privilege (scripts/rehearse_postgres.py).
- PENDING (deployment task): verify the RPC end-to-end through PostgREST with the real Supabase client on a disposable hosted project (function-not-found and service_role-only execution), then apply the migration to production under the §8 runbook.
- PENDING (only if exact-search snapshot is pursued): extend the RR/atomic-flip test pattern to the exact column reads before claiming consistency for them.

## Interpretation

- Identity improvements are reported case-by-case above; aggregate recall is not a success criterion. A case counts as correct only when the returned medicine set exactly matches ground truth.
- Any false-positive identity result, jurisdiction leak, or safety-priority regression is a release-blocking finding regardless of averages.
- Synthetic fixtures exercise retrieval mechanics only; they carry no clinical meaning and must never be seeded into a real database as medical facts.
