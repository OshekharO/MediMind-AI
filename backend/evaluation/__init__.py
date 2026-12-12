"""Phase 2.8 medicine retrieval evaluation benchmark.

Deterministic, offline evaluation of exact-only vs identity-aware
medicine retrieval over a fully synthetic world. Every medicine name,
brand, ingredient, RxCUI, source, and claim in this module is an
invented fixture created for measurement only: no real medicine facts
are asserted, synthetic records are published only inside the
in-memory fake database, and nothing here is verified clinical data.

Identity fixtures (RxNorm-style terminology mappings) are built
separately from clinical claim fixtures: mappings are staged through
the same repository/review path as production enrichment, applied
only by explicit fixture decisions (accepted/rejected/pending), and
never derived from the claims. Ground truth for every case is the
manually authored expected sets below, each with a rationale.
"""
