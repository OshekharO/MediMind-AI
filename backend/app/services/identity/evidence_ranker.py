"""Evidence hierarchy + source eligibility (Phase 4.54).

Eligibility for automated identity verification requires a permitted
licence stamp in the DB and a non-excluded registry usage. Excluded
sources (``cdsco_sugam_web``, ``mohfw_stg``) and restricted/unknown
licences can never support an automated verification decision;
they are reported as deferred evidence instead.

Ranking (primary evidence first): jurisdiction-matching regulator
records, then official labels, then other authoritative structured
sources, then clinical-guideline lists (e.g. WHO EML — identity
evidence only, never national authorization), then anything else.
Within a tier, completeness decides: a row carrying an authoritative
reference identifier (stored column, structured-meta identifier such
as a Drugs@FDA application number or DailyMed SETID, or a document
locator — see ``normalizer.reference_identifier_for_source``) whose
synthesized text actually contains this record's generic tokens,
strength components and dosage-form tokens outranks a bare name-only
row every time. Bare rows (name text, no reference, no structured
ingredients) are the weakest eligible evidence and can only become
primary when no complete row exists for the record.
"""

from app.admin.identity_matching import (
    _singular,
    match_components,
    normalize_key,
    parse_components,
    tokens,
)
from app.ingestion.source_registry import SOURCES, USAGE_EXCLUDED
from app.services.identity.normalizer import (
    ingredient_pairs,
    reference_identifier_for_source,
    synthesize_source_text,
)

_TYPE_RANK = {
    "regulator": 0,
    "official_label": 1,
    "structured_database": 2,
    "clinical_guideline": 3,
}


def _registry(source_id: str | None):
    return SOURCES.get(str(source_id or ""))


def is_eligible_source(source: dict) -> bool:
    if (source.get("licence_status") or "") != "permitted":
        return False
    definition = _registry(source.get("source_id"))
    if definition is not None and definition.usage == USAGE_EXCLUDED:
        return False
    return True


def ineligibility_reason(source: dict) -> str:
    definition = _registry(source.get("source_id"))
    if definition is not None and definition.usage == USAGE_EXCLUDED:
        return "excluded_source"
    licence = source.get("licence_status") or "unknown"
    return f"licence_{licence}"


def _type_rank(source: dict) -> int:
    definition = _registry(source.get("source_id"))
    if definition is None:
        return 4
    return _TYPE_RANK.get(definition.source_type, 4)


def _field_contained(medicine: dict, text: str) -> tuple[int, int, int]:
    """(generic_missing, strength_missing, form_missing) for ranking.

    0 = the record's field is contained in this row's synthesized
    evidence (or the record field is absent/neutral); 1 = present on
    the record but absent from this row.
    """
    text_tokens = set(tokens(text))
    text_singular = {_singular(t) for t in text_tokens}
    generic_tokens = tokens(medicine.get("generic_name"))
    generic_missing = 0
    if generic_tokens and not all(
            t in text_tokens or _singular(t) in text_singular
            for t in generic_tokens):
        generic_missing = 1
    strength_missing = 0
    record_comps = parse_components(medicine.get("strength_text"))
    if record_comps and not match_components(
            record_comps, parse_components(text))["matched"]:
        strength_missing = 1
    form_tokens = [_singular(t) for t in tokens(medicine.get("dosage_form"))]
    form_missing = 0
    if form_tokens and not all(t in text_singular for t in form_tokens):
        form_missing = 1
    return generic_missing, strength_missing, form_missing


def _manufacturer_match(medicine: dict, source: dict) -> int:
    """0 when the row's stored manufacturer matches the record's."""
    record_mfr = normalize_key(medicine.get("manufacturer"))
    if not record_mfr:
        return 1
    meta = source.get("extraction_meta")
    candidates = []
    if isinstance(meta, dict):
        candidates.append(str(meta.get("manufacturer") or ""))
        candidates.append(str(meta.get("manufacturer_source") or ""))
    candidates.append(str(source.get("publisher") or ""))
    return 0 if any(normalize_key(c) == record_mfr for c in candidates if c.strip()) else 1


def _sort_key(medicine: dict, source: dict):
    jurisdiction = str(source.get("jurisdiction") or "").upper()
    country = str(medicine.get("country_code") or "").upper()
    mismatch = 1 if (jurisdiction and country and jurisdiction != country) else 0
    reference, _derivation = reference_identifier_for_source(source)
    has_text = 0 if str(source.get("original_text") or "").strip() else 1
    text = synthesize_source_text(source)
    generic_missing, strength_missing, form_missing = _field_contained(medicine, text)
    return (
        mismatch,
        _type_rank(source),
        0 if reference else 1,
        strength_missing,
        generic_missing,
        form_missing,
        0 if ingredient_pairs(source) else 1,
        _manufacturer_match(medicine, source),
        has_text,
        str(source.get("created_at") or ""),
        str(source.get("id") or ""),
    )


def rank_sources(medicine: dict, sources: list[dict]) -> tuple[list[dict], list[dict]]:
    """Return (eligible ranked sources, ineligible sources)."""
    eligible = [s for s in sources if is_eligible_source(s)]
    ineligible = [s for s in sources if not is_eligible_source(s)]
    eligible.sort(key=lambda s: _sort_key(medicine, s))
    return eligible, ineligible
