"""Deterministic identity verification rules (Phase 4.54).

Generalizes the Phase 4.32 source-correspondence classifier
(``app.admin.identity_matching.classify_medicine``) to every source
shape in the dataset: pinned ``original_text`` rows and structured
``extraction_meta`` rows alike. Same strictness where the old matcher
applies — missing fields never count as matching, concentration
denominators are preserved, combinations compare component-wise —
with provenance generalized to structured rows (reference fallback
from stored meta identifiers; hash or row-hash; text or meta).

Outcomes (exactly one per record per run):
  auto_verified          rules satisfied; execute mode may verify
  pending_manual         incomplete / conflicting / ambiguous / human-held
  rejected_quarantined   malformed records + pre-existing rejections
  deferred               no evidence, or no permitted evidence
  already_verified       pre-existing verified (runner splits published)

Identity only: this never verifies clinical claims, establishes
regulatory approval, or publishes. Name similarity alone is never
sufficient — generic tokens, strength components and dosage-form
tokens must all be contained in the primary evidence, with no
material conflict from other permitted sources.
"""

from app.admin.identity_matching import (
    ALGORITHM_VERSION,
    CLASS_EXACT,
    CLASS_NORMALIZATION,
    CLASS_UNIT,
    SALT_TOKENS,
    _singular,
    match_components,
    parse_components,
    tokens,
)
from app.services.identity.conflict_detector import (
    HUMAN_PROGRESS_STATES,
    source_strength_conflict,
)
from app.services.identity.evidence_ranker import ineligibility_reason, rank_sources
from app.services.identity.normalizer import (
    has_structured_evidence,
    reference_identifier_for_source,
    synthesize_source_text,
)

RULE_SET_VERSION = "identity-rules 1.1.0"

OUT_AUTO_VERIFIED = "auto_verified"
OUT_PENDING = "pending_manual"
OUT_REJECTED = "rejected_quarantined"
OUT_DEFERRED = "deferred"
OUT_ALREADY = "already_verified"


def _present(value) -> bool:
    return bool(value and str(value).strip())


def _result(outcome, classification, medicine, reasons, evidence, comparison,
            primary=None, completable=False):
    return {
        "medicine_id": str(medicine.get("id")),
        "outcome": outcome,
        "classification": classification,
        "ready_for_batch": outcome == OUT_AUTO_VERIFIED,
        "completable": bool(completable),
        "generic_name": medicine.get("generic_name"),
        "strength_text": medicine.get("strength_text"),
        "dosage_form": medicine.get("dosage_form"),
        "jurisdiction": medicine.get("country_code"),
        "previous_status": medicine.get("verification_status"),
        "reasons": reasons,
        "comparison": comparison,
        "evidence": evidence,
        "primary_source_row_id": str(primary["id"]) if primary and primary.get("id") else None,
        "primary_source_id": primary.get("source_id") if primary else None,
        "reference_identifier": (evidence or {}).get("reference_identifier"),
        "reference_derivation": (evidence or {}).get("reference_derivation"),
        # Claims (indication/warning/etc. label sections) are inventoried
        # by the batch service for accounting only; they are never
        # identity evidence and are never verified or published here.
        "claims_used_for_identity": False,
        "algorithm": ALGORITHM_VERSION,
        "rule_set_version": RULE_SET_VERSION,
    }


def classify_identity(medicine: dict, sources: list[dict], *,
                      duplicate_group_size: int = 1,
                      review_state: str | None = None) -> dict:
    """Classify one medicine identity against its permitted evidence."""
    reasons: list[str] = []
    comparison: dict = {}
    evidence: dict = {"algorithm": ALGORITHM_VERSION,
                      "rule_set_version": RULE_SET_VERSION}
    status = medicine.get("verification_status")

    if status == "verified":
        return _result(OUT_ALREADY, "already_verified", medicine,
                       ["verification_status is already 'verified'"],
                       comparison, evidence)
    if status == "rejected":
        return _result(OUT_REJECTED, "pre_existing_rejected", medicine,
                       ["verification_status is already 'rejected'"],
                       comparison, evidence)
    if status != "pending_review":
        return _result(OUT_DEFERRED, "unknown_status", medicine,
                       [f"verification_status is {status!r}; not evaluated"],
                       comparison, evidence)

    if not _present(medicine.get("generic_name")):
        return _result(OUT_REJECTED, "malformed_no_generic_name", medicine,
                       ["generic_name is empty after normalization; record is malformed"],
                       comparison, evidence)

    if not sources:
        return _result(OUT_DEFERRED, "no_evidence", medicine,
                       ["no source row linked to this medicine"],
                       comparison, evidence)

    eligible, ineligible = rank_sources(medicine, sources)
    if not eligible:
        breakdown: dict[str, int] = {}
        for s in ineligible:
            key = ineligibility_reason(s)
            breakdown[key] = breakdown.get(key, 0) + 1
        evidence["ineligible_sources"] = breakdown
        return _result(OUT_DEFERRED, "no_permitted_evidence", medicine,
                       ["no permitted source evidence: "
                        + ", ".join(f"{k} x{v}" for k, v in sorted(breakdown.items()))],
                       evidence, comparison)

    if int(duplicate_group_size or 1) > 1:
        return _result(OUT_PENDING, "duplicate_candidates", medicine,
                       [f"{duplicate_group_size} medicines share the exact normalized "
                        "identity (jurisdiction, name, strength, dosage form); "
                        "merge adjudication required before verification"],
                       evidence, comparison)

    if (review_state or "") in HUMAN_PROGRESS_STATES:
        return _result(OUT_PENDING, "human_review_in_progress", medicine,
                       [f"review_state is {review_state!r}; human review owns this record"],
                       evidence, comparison)

    primary = eligible[0]
    reference, reference_derivation = reference_identifier_for_source(primary)
    evidence.update({
        "primary_source_id": primary.get("source_id"),
        "primary_source_row_id": str(primary["id"]) if primary.get("id") else None,
        "reference_identifier": reference,
        "reference_derivation": reference_derivation,
        "claims_used_for_identity": False,
        "source_hash": primary.get("source_hash"),
        "source_row_hash": primary.get("source_row_hash"),
        "licence_status": primary.get("licence_status"),
        "jurisdiction": primary.get("jurisdiction"),
        "eligible_source_ids": [str(s.get("source_id")) for s in eligible],
    })

    # --- jurisdiction + provenance -------------------------------------------
    source_jurisdiction = str(primary.get("jurisdiction") or "").upper()
    country = str(medicine.get("country_code") or "").upper()
    if source_jurisdiction and country and source_jurisdiction != country:
        return _result(OUT_PENDING, "jurisdiction_conflict", medicine,
                       [f"primary source jurisdiction {source_jurisdiction!r} does not "
                        f"match medicine jurisdiction {country!r}"],
                       evidence, comparison, primary)
    text = synthesize_source_text(primary)
    # Provenance: an authoritative reference identifier is preferred —
    # stored column, structured-meta identifier (Drugs@FDA
    # application/product number, DailyMed SETID, CDSCO certificate
    # number when manually stored), or a document locator derived from
    # the stored title filename (+ NPPA serial). The derivation kind is
    # recorded in evidence so a document locator is never presented as
    # a publisher-issued registration number. A fully pinned row
    # (content hash + row hash + row text) remains an equivalent
    # internal locator for rows carrying none of the above (bare
    # name-only observations).
    has_ref = bool(reference)
    pinned_complete = bool(
        _present(primary.get("source_hash"))
        and _present(primary.get("source_row_hash"))
        and text)
    provenance_missing = []
    if not (_present(primary.get("source_hash"))
            or _present(primary.get("source_row_hash"))):
        provenance_missing.append("source_hash/source_row_hash")
    if not text:
        provenance_missing.append("original_text/extraction_meta")
    if not has_ref and not pinned_complete:
        provenance_missing.append("reference_identifier")
    evidence["provenance_pinned"] = pinned_complete
    evidence["reference_identifier_missing"] = not has_ref
    if provenance_missing:
        return _result(OUT_PENDING, "insufficient_provenance", medicine,
                       ["primary source provenance incomplete: missing "
                        + ", ".join(provenance_missing)],
                       evidence, comparison, primary)

    # --- field completeness ----------------------------------------------------
    completable = len(sources) == 1
    missing = [name for name, key in (("strength", "strength_text"),
                                      ("dosage_form", "dosage_form"))
               if not _present(medicine.get(key))]
    if missing:
        return _result(OUT_PENDING, "partial_match", medicine,
                       reasons + [f"record missing field(s): {', '.join(missing)}"
                                  " (missing fields never count as matching)"],
                       evidence, comparison, primary, completable=completable)

    # --- generic containment -----------------------------------------------------
    original_tokens = tokens(text)
    original_token_set = set(original_tokens)
    original_singular_set = {_singular(t) for t in original_tokens}
    generic_tokens = tokens(medicine.get("generic_name"))
    missing_tokens = [t for t in generic_tokens if t not in original_token_set]
    # Pure pluralization differences (e.g. brand "POTASSIUM PHOSPHATES"
    # vs generic token "phosphate") are normalization, not conflict:
    # the token is contained once singularized on both sides.
    plural_only = [t for t in missing_tokens if _singular(t) in original_singular_set]
    hard_missing = [t for t in missing_tokens if t not in plural_only]
    comparison["generic_name"] = {
        "record": medicine.get("generic_name"),
        "in_source_row": not hard_missing,
        "missing_tokens": hard_missing,
        "plural_normalized_tokens": plural_only,
    }
    missing_tokens = hard_missing
    if missing_tokens:
        if set(missing_tokens) <= SALT_TOKENS:
            return _result(OUT_PENDING, "salt_variant", medicine,
                           reasons + ["generic differs from primary source row only by "
                                      f"salt token(s): {', '.join(sorted(set(missing_tokens)))}"],
                           evidence, comparison, primary)
        return _result(OUT_PENDING, "conflicting_evidence", medicine,
                       reasons + [f"generic token(s) absent from primary source row: "
                                  f"{', '.join(missing_tokens)}"],
                       evidence, comparison, primary)

    # --- strength components -------------------------------------------------------
    record_comps = parse_components(medicine.get("strength_text"))
    if record_comps:
        outcome = match_components(record_comps, parse_components(text))
        comparison["strength"] = {
            "record": medicine.get("strength_text"),
            "matched": outcome["matched"],
            "via_unit_conversion": outcome["needs_conversion"],
            "unmatched_components": outcome["unmatched"],
        }
        if not outcome["matched"]:
            return _result(OUT_PENDING, "conflicting_evidence", medicine,
                           reasons + ["record strength component(s) absent from primary "
                                      f"source row: {', '.join(outcome['unmatched'])}"],
                           evidence, comparison, primary)
        via_conversion = outcome["needs_conversion"]
    else:
        strength_tokens = tokens(medicine.get("strength_text"))
        contained = all(t in original_token_set for t in strength_tokens)
        comparison["strength"] = {
            "record": medicine.get("strength_text"), "matched": contained,
            "via_unit_conversion": False,
            "unmatched_components": [] if contained else strength_tokens,
        }
        if not contained:
            return _result(OUT_PENDING, "conflicting_evidence", medicine,
                           reasons + ["record strength tokens absent from primary source row"],
                           evidence, comparison, primary)
        via_conversion = False

    # --- dosage form containment ------------------------------------------------------
    form_tokens = [_singular(t) for t in tokens(medicine.get("dosage_form"))]
    original_singular = {_singular(t) for t in original_tokens}
    missing_form = [t for t in form_tokens if t not in original_singular]
    comparison["dosage_form"] = {
        "record": medicine.get("dosage_form"),
        "in_source_row": not missing_form,
        "missing_tokens": missing_form,
    }
    if missing_form:
        return _result(OUT_PENDING, "conflicting_evidence", medicine,
                       reasons + [f"dosage form token(s) absent from primary source row: "
                                  f"{', '.join(missing_form)}"],
                       evidence, comparison, primary)

    # --- other permitted sources must not materially disagree --------------------------
    other_texts = [synthesize_source_text(s) for s in eligible[1:5]]
    if other_texts and source_strength_conflict(medicine.get("strength_text"), other_texts):
        return _result(OUT_PENDING, "conflicting_sources", medicine,
                       reasons + ["another permitted source row declares strength "
                                  "components that do not match the record"],
                       evidence, comparison, primary)

    # --- ready ---------------------------------------------------------------------------
    if via_conversion:
        classification = CLASS_UNIT
        ready_reasons = ["all components match the primary source row via mathematically "
                         "exact unit conversion (denominators preserved)"]
    else:
        def _verbatim(raw) -> bool:
            return bool(raw and str(raw).strip() and str(raw).strip() in text)

        if record_comps:
            strength_verbatim = all(c["raw"].strip() in text for c in record_comps)
        else:
            strength_verbatim = _verbatim(medicine.get("strength_text"))
        if (_verbatim(medicine.get("generic_name")) and strength_verbatim
                and _verbatim(medicine.get("dosage_form"))):
            classification = CLASS_EXACT
            ready_reasons = ["record fields appear verbatim in the primary source row"]
        else:
            classification = CLASS_NORMALIZATION
            ready_reasons = ["record matches primary source row after "
                             "case/whitespace/punctuation normalization"]
    return _result(OUT_AUTO_VERIFIED, classification, medicine,
                   reasons + ready_reasons, evidence, comparison, primary)
