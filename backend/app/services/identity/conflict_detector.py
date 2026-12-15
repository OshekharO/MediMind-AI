"""Conflict detection helpers (Phase 4.54).

Duplicate-candidate detection itself is a SQL grouping done by the
batch service (exact normalized identity within a jurisdiction);
multi-source disagreement is evaluated here with the Phase 4.32
strength-component matcher so singleton-product rows that disagree
with the record cannot be auto-verified on the primary source alone.
"""

from app.admin.identity_matching import match_components, parse_components

HUMAN_PROGRESS_STATES = {"in_review", "needs_evidence", "blocked"}


def source_strength_conflict(record_strength_text, other_source_texts: list[str]) -> bool:
    """True when a record strength exists, another permitted source row
    declares strength components, and none match the record (exact or
    exact unit conversion). Sources with no parseable strength are
    neutral; extra unrelated components in a source row are fine, so
    multi-strength list rows do not false-positive."""
    record_comps = parse_components(record_strength_text)
    if not record_comps:
        return False
    for text in other_source_texts:
        other_comps = parse_components(text)
        if not other_comps:
            continue
        if not match_components(record_comps, other_comps)["matched"]:
            return True
    return False
