"""Deterministic identity corroboration matcher (Phase 4.32).

Classifies a medicine identity record against its own authorized source
row(s) (for IN records: the PIB PMBJP annexure row pinned by
``medicine_sources.original_text`` + ``source_hash`` + ``source_row_hash``)
and its linked human review items. Pure functions over plain dicts so the
same classification runs identically in tests, the hosted candidate
queue, and batch verification (which always re-classifies server-side;
client-supplied classifications are never trusted).

Classes (exact strings surfaced to the dashboard):
  exact_corroboration      record fields match the source row exactly
  normalization_equivalent match only after case/whitespace/punctuation
                           normalization (values agree, formatting differs)
  unit_equivalent          match only via mathematically exact unit
                           conversion (g<->mg<->mcg, ml<->l), denominators
                           preserved exactly
  salt_variant             generic matches except for salt-form tokens
  partial_match            strength and/or dosage form missing on record
  conflicting_evidence     linked conflict/proposal evidence disagrees,
                           or record strength absent from the source row
  insufficient_evidence    provenance incomplete, jurisdiction mismatch,
                           or identity tied to an unresolved duplicate
                           group

Only exact/normalization/unit-equivalent classes are batch-ready, and
only together with pending_review status, complete provenance, IN/own-
jurisdiction source agreement, and no blocking linked review item.
Missing fields are never treated as matching fields; concentration
denominators (``/5 mL``, ``per mL``) are never dropped; combinations are
compared component-wise as a whole.
"""

import re
from fractions import Fraction

ALGORITHM_VERSION = "identity_match 1.0.0"

CLASS_EXACT = "exact_corroboration"
CLASS_NORMALIZATION = "normalization_equivalent"
CLASS_UNIT = "unit_equivalent"
CLASS_SALT = "salt_variant"
CLASS_PARTIAL = "partial_match"
CLASS_CONFLICT = "conflicting_evidence"
CLASS_INSUFFICIENT = "insufficient_evidence"
CLASS_ALREADY_VERIFIED = "already_verified"

READY_CLASSES = {CLASS_EXACT, CLASS_NORMALIZATION, CLASS_UNIT}

SALT_TOKENS = {
    "hydrochloride", "hcl", "sulfate", "sulphate", "sodium", "potassium",
    "calcium", "hydrate", "monohydrate", "dihydrate", "trihydrate",
    "mesylate", "mesilate", "tosylate", "fumarate", "maleate", "tartrate",
    "phosphate", "nitrate", "acetate", "bromide", "chloride", "oxide",
    "besylate", "besilate", "pamoate", "succinate", "benzoate", "citrate",
    "gluconate", "lactate", "malate", "sulfite", "bisulfite", "hydrobromide",
    "dihydrochloride", "hemihydrate", "sesquihydrate",
}

FORM_TOKENS = {
    "tablet", "capsule", "injection", "syrup", "suspension", "solution",
    "cream", "ointment", "gel", "drop", "spray", "powder", "inhaler",
    "suppository", "lozenge", "liquid", "emulsion", "lotion", "patch",
    "granule", "sachet", "vial", "ampoule", "film", "chewable", "dispersible",
    "gastro", "resistant", "retard", "extended", "modified", "release",
    "controlled", "sustained", "enteric", "coated", "effervescent",
    "ophthalmic", "otic", "nasal", "topical", "rectal", "vaginal",
    "sublingual", "buccal", "powder", "concentrate",
}

_UNIT_ALIASES = {"gm": "g", "µg": "mcg", "μg": "mcg", "ug": "mcg"}
# Exact rational conversion to base units: grams for mass, litres for volume.
_MASS_TO_G = {"g": Fraction(1), "mg": Fraction(1, 1000), "mcg": Fraction(1, 1_000_000)}
_VOLUME_TO_L = {"l": Fraction(1), "ml": Fraction(1, 1000)}

_COMPONENT_RE = re.compile(
    r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>mcg|µg|μg|ug|mg|gm|g|iu|mmol|ml|l|%)"
    r"(?:\s*(?:/|\bper\b)\s*(?:(?P<denom_value>\d+(?:\.\d+)?)\s*)?(?P<denom_unit>ml|l))?"
    r"(?![a-z])",
    re.IGNORECASE,
)


def normalize_key(value) -> str:
    """Case/whitespace/punctuation-insensitive comparison key."""
    text = str(value or "").casefold().replace("µg", "mcg").replace("μg", "mcg")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def tokens(value) -> list[str]:
    return normalize_key(value).split() if normalize_key(value) else []


def _singular(token: str) -> str:
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def parse_components(text) -> list[dict]:
    """Parse strength components with exact rational values.

    Returns dicts: value (Fraction), unit (normalized), denom_value
    (Fraction|None), denom_unit (str|None), raw (matched substring).
    """
    out = []
    for m in _COMPONENT_RE.finditer(str(text or "")):
        unit = _UNIT_ALIASES.get(m.group("unit").casefold(), m.group("unit").casefold())
        denom = m.group("denom_unit")
        denom_value = Fraction(m.group("denom_value")) if m.group("denom_value") else (
            Fraction(1) if denom else None)
        out.append({
            "value": Fraction(m.group("value")),
            "unit": unit,
            "denom_value": denom_value,
            "denom_unit": denom.casefold() if denom else None,
            "raw": m.group(0),
        })
    return out


def _component_exact(a: dict, b: dict) -> bool:
    return (
        a["value"] == b["value"] and a["unit"] == b["unit"]
        and a["denom_value"] == b["denom_value"] and a["denom_unit"] == b["denom_unit"]
    )


def _component_base(a: dict) -> tuple[Fraction, str, Fraction | None, str | None] | None:
    """(base_value, base_unit_family, base_denom, base_denom_family) or None."""
    if a["unit"] in _MASS_TO_G:
        base_value, family = a["value"] * _MASS_TO_G[a["unit"]], "mass"
    elif a["unit"] in _VOLUME_TO_L:
        base_value, family = a["value"] * _VOLUME_TO_L[a["unit"]], "volume"
    else:
        return None
    if a["denom_value"] is None:
        return base_value, family, None, None
    if a["denom_unit"] not in _VOLUME_TO_L:
        return None
    return base_value, family, a["denom_value"] * _VOLUME_TO_L[a["denom_unit"]], "volume"


def _component_unit_equivalent(a: dict, b: dict) -> bool:
    base_a, base_b = _component_base(a), _component_base(b)
    return base_a is not None and base_a == base_b


def match_components(record_comps: list[dict], source_comps: list[dict]) -> dict:
    """Multiset-match record strength components against source components.

    Exact matches are consumed first, then exact unit conversions.
    Returns {matched, needs_conversion, unmatched: [raw,...]}.
    """
    remaining = list(source_comps)
    needs_conversion = False
    unmatched = []
    for comp in record_comps:
        hit = next((s for s in remaining if _component_exact(comp, s)), None)
        if hit is not None:
            remaining.remove(hit)
            continue
        hit = next((s for s in remaining if _component_unit_equivalent(comp, s)), None)
        if hit is not None:
            remaining.remove(hit)
            needs_conversion = True
            continue
        unmatched.append(comp["raw"])
    return {"matched": not unmatched, "needs_conversion": needs_conversion,
            "unmatched": unmatched}


def _present(value) -> bool:
    return bool(value and str(value).strip())


def _proposal_field_value(medicine: dict, field: str | None):
    return {
        "generic_name": medicine.get("generic_name"),
        "strength": medicine.get("strength_text"),
        "dosage_form": medicine.get("dosage_form"),
    }.get(field or "")


def classify_medicine(medicine: dict, sources: list[dict], linked_items: list[dict]) -> dict:
    """Classify one medicine identity. See module docstring for classes.

    ``linked_items`` entries: {item_id, item_type, payload, latest_decision}.
    """
    reasons: list[str] = []
    comparison: dict = {}
    evidence: dict = {"algorithm": ALGORITHM_VERSION}

    status = medicine.get("verification_status")
    if status != "pending_review":
        return _result(CLASS_ALREADY_VERIFIED, False, medicine,
                       [f"verification_status is {status!r}; not a pending candidate"],
                       comparison, evidence)

    if not sources:
        return _result(CLASS_INSUFFICIENT, False, medicine,
                       ["no source row linked to this medicine"], comparison, evidence)

    source = sources[0]
    evidence.update({
        "source_id": source.get("source_id"),
        "reference_identifier": source.get("reference_identifier"),
        "source_hash": source.get("source_hash"),
        "source_row_hash": source.get("source_row_hash"),
        "artifact_id": str(source["artifact_id"]) if source.get("artifact_id") else None,
        "parser": (f"{source.get('parser_name')} {source.get('parser_version')}"
                   if source.get("parser_name") else None),
        "original_text": (str(source.get("original_text") or "")[:300] or None),
        "licence_status": source.get("licence_status"),
        "jurisdiction": source.get("jurisdiction"),
    })

    # --- provenance / jurisdiction completeness ------------------------------
    if source.get("jurisdiction") != medicine.get("country_code"):
        reasons.append(
            f"source jurisdiction {source.get('jurisdiction')!r} does not match "
            f"medicine jurisdiction {medicine.get('country_code')!r}")
    for field in ("source_hash", "reference_identifier", "source_row_hash", "original_text"):
        if not _present(source.get(field)):
            reasons.append(f"source provenance incomplete: missing {field}")
    if source.get("licence_status") != "permitted":
        reasons.append(f"source licence_status is {source.get('licence_status')!r}, not 'permitted'")
    if reasons:
        return _result(CLASS_INSUFFICIENT, False, medicine, reasons, comparison, evidence)

    original_text = str(source.get("original_text") or "")
    original_tokens = tokens(original_text)
    original_token_set = set(original_tokens)

    # --- linked review items --------------------------------------------------
    for item in linked_items:
        itype, latest = item.get("item_type"), item.get("latest_decision")
        display = ((item.get("payload") or {}).get("display") or {})
        if itype == "conflict":
            tiers = display.get("tier_label") or (item.get("payload") or {}).get("tier_label")
            reasons.append(f"linked conflict item {item.get('item_id')} ({tiers or 'conflict'})"
                           f" latest decision={latest!r}")
        elif itype == "non_medicine" and latest == "exclude":
            reasons.append(f"linked non-medicine item {item.get('item_id')} decided 'exclude'")
        elif itype == "proposal":
            proposed = display.get("proposed_value")
            field = display.get("field")
            record_value = _proposal_field_value(medicine, field)
            if latest == "defer":
                reasons.append(f"linked proposal {item.get('item_id')} deferred by a reviewer")
            elif latest == "approve":
                if record_value is None or normalize_key(record_value) != normalize_key(proposed):
                    reasons.append(
                        f"approved proposal {item.get('item_id')} not reflected in record "
                        f"field {field!r} (record={record_value!r}, proposed={proposed!r})")
                else:
                    reasons.append(f"approved proposal {item.get('item_id')} already reflected in record")
            elif latest is None and proposed:
                reasons.append(f"linked proposal {item.get('item_id')} has no recorded decision")
        elif itype in ("duplicate_group", "unresolved_group"):
            return _result(CLASS_INSUFFICIENT, False, medicine, reasons + [
                f"identity is tied to {itype} {item.get('item_id')}"
                f" (latest decision={latest!r}); merge adjudication required first"],
                comparison, evidence)
    blocking = [r for r in reasons if not r.startswith("approved proposal") or "not reflected" in r]
    if any("linked conflict" in r or "exclude" in r or "deferred" in r
           or "not reflected" in r or "no recorded decision" in r for r in blocking):
        return _result(CLASS_CONFLICT, False, medicine, reasons, comparison, evidence)

    # --- field completeness ----------------------------------------------------
    missing = [name for name, key in (("strength", "strength_text"), ("dosage_form", "dosage_form"))
               if not _present(medicine.get(key))]
    if missing:
        return _result(CLASS_PARTIAL, False, medicine,
                       reasons + [f"record missing field(s): {', '.join(missing)}"
                                  " (missing fields never count as matching)"],
                       comparison, evidence)

    # --- generic name containment ---------------------------------------------
    generic_tokens = tokens(medicine.get("generic_name"))
    missing_tokens = [t for t in generic_tokens if t not in original_token_set]
    comparison["generic_name"] = {
        "record": medicine.get("generic_name"), "in_source_row": not missing_tokens,
        "missing_tokens": missing_tokens,
    }
    if missing_tokens:
        if set(missing_tokens) <= SALT_TOKENS:
            return _result(CLASS_SALT, False, medicine,
                           reasons + [f"generic differs from source row only by salt token(s):"
                                      f" {', '.join(sorted(set(missing_tokens)))}"],
                           comparison, evidence)
        return _result(CLASS_CONFLICT, False, medicine,
                       reasons + [f"generic token(s) absent from source row: {', '.join(missing_tokens)}"],
                       comparison, evidence)

    # --- strength components ----------------------------------------------------
    record_comps = parse_components(medicine.get("strength_text"))
    source_comps = parse_components(original_text)
    if record_comps:
        outcome = match_components(record_comps, source_comps)
        comparison["strength"] = {
            "record": medicine.get("strength_text"), "matched": outcome["matched"],
            "via_unit_conversion": outcome["needs_conversion"],
            "unmatched_components": outcome["unmatched"],
        }
        if not outcome["matched"]:
            return _result(CLASS_CONFLICT, False, medicine,
                           reasons + ["record strength component(s) absent from source row"
                                      f" (denominators preserved): {', '.join(outcome['unmatched'])}"],
                           comparison, evidence)
        strength_via_conversion = outcome["needs_conversion"]
    else:
        # Unparsable strength (free text): require token containment.
        strength_tokens = tokens(medicine.get("strength_text"))
        contained = all(t in original_token_set for t in strength_tokens)
        comparison["strength"] = {"record": medicine.get("strength_text"),
                                  "matched": contained, "via_unit_conversion": False,
                                  "unmatched_components": [] if contained else strength_tokens}
        if not contained:
            return _result(CLASS_CONFLICT, False, medicine,
                           reasons + ["record strength tokens absent from source row"],
                           comparison, evidence)
        strength_via_conversion = False

    # --- dosage form containment -------------------------------------------------
    form_tokens = [_singular(t) for t in tokens(medicine.get("dosage_form"))]
    original_singular = {_singular(t) for t in original_tokens}
    missing_form = [t for t in form_tokens if t not in original_singular]
    comparison["dosage_form"] = {
        "record": medicine.get("dosage_form"), "in_source_row": not missing_form,
        "missing_tokens": missing_form,
    }
    if missing_form:
        return _result(CLASS_CONFLICT, False, medicine,
                       reasons + [f"dosage form token(s) absent from source row:"
                                  f" {', '.join(missing_form)}"],
                       comparison, evidence)

    # --- ready classes -------------------------------------------------------------
    if strength_via_conversion:
        return _result(CLASS_UNIT, True, medicine,
                       reasons + ["all components match the source row via mathematically"
                                  " exact unit conversion (denominators preserved)"],
                       comparison, evidence)

    def _verbatim(raw) -> bool:
        return bool(raw and str(raw).strip() and str(raw).strip() in original_text)

    if record_comps:
        strength_verbatim = all(c["raw"].strip() in original_text for c in record_comps)
    else:
        strength_verbatim = _verbatim(medicine.get("strength_text"))
    if (_verbatim(medicine.get("generic_name")) and strength_verbatim
            and _verbatim(medicine.get("dosage_form"))):
        return _result(CLASS_EXACT, True, medicine,
                       reasons + ["record fields appear verbatim in the authorized source row"],
                       comparison, evidence)
    return _result(CLASS_NORMALIZATION, True, medicine,
                   reasons + ["record matches source row after case/whitespace/"
                              "punctuation normalization"],
                   comparison, evidence)


def _result(classification, ready, medicine, reasons, comparison, evidence) -> dict:
    return {
        "medicine_id": str(medicine.get("id")),
        "generic_name": medicine.get("generic_name"),
        "strength_text": medicine.get("strength_text"),
        "dosage_form": medicine.get("dosage_form"),
        "jurisdiction": medicine.get("country_code"),
        "verification_status": medicine.get("verification_status"),
        "classification": classification,
        "ready_for_batch": bool(ready and classification in READY_CLASSES),
        # Phase 4.33 §2: matching is against the record's OWN authorized
        # PIB source row. That is source correspondence (extraction
        # fidelity), not independent corroboration by a second source.
        "evidence_basis": "source_correspondence",
        "evidence_basis_note": (
            "Matched against the record's own authorized PIB source row; "
            "this is source correspondence, not independent corroboration."
        ),
        "reasons": reasons,
        "comparison": comparison,
        "evidence": evidence,
        "algorithm": ALGORITHM_VERSION,
    }


def distinct_dosage_forms(text) -> list[str]:
    """Distinct canonical dosage forms recognised in ``text``.

    Uses the ingestion dosage-form lexicon (``_TABLE_FORMS``) in priority
    order and mirrors its canonicalisation, but collects every distinct
    canonical form instead of choosing the first match, so callers can
    refuse ambiguous rows.
    """
    from app.ingestion.document_adapters import _TABLE_FORMS

    found: list[str] = []
    for pattern, canonical in _TABLE_FORMS:
        match = pattern.search(str(text or ""))
        if not match:
            continue
        if canonical is None:
            words = [w.title() for w in re.sub(r"[-]+", " ", match.group(0)).split()]
            if words and words[-1].lower().endswith("s"):
                words[-1] = words[-1][:-1]
            canonical = " ".join(words)
        if canonical and canonical not in found:
            found.append(canonical)
    return found


def complete_fields_from_source(medicine: dict, sources: list[dict]) -> dict:
    """Phase 4.35: deterministic completion of MISSING identity fields only.

    Fills empty ``strength_text`` / ``dosage_form`` from the record's own
    single linked source row: strength via the ingestion extractor
    (``parse_listed_name``), dosage form via the ingestion lexicon when
    exactly one distinct canonical form is present in the row. Never
    overwrites a present field, never invents a value, and never completes
    an identity by itself -- the completed record must still pass
    ``classify_medicine`` before any verification decision. Returns
    {completable, updates, reasons, evidence}.
    """
    from app.ingestion.document_adapters import parse_listed_name

    reasons: list[str] = []
    updates: dict = {}
    evidence: dict = {"algorithm": ALGORITHM_VERSION}
    if medicine.get("verification_status") != "pending_review":
        reasons.append("only pending_review medicines can be field-completed")
    if len(sources) != 1:
        reasons.append(f"expected exactly one linked source row, found {len(sources)}")
    if reasons:
        return {"completable": False, "updates": updates, "reasons": reasons,
                "evidence": evidence}
    source = sources[0]
    evidence.update({
        "source_id": source.get("source_id"),
        "reference_identifier": source.get("reference_identifier"),
        "source_hash": source.get("source_hash"),
        "source_row_hash": source.get("source_row_hash"),
        "artifact_id": str(source["artifact_id"]) if source.get("artifact_id") else None,
        "parser": (f"{source.get('parser_name')} {source.get('parser_version')}"
                   if source.get("parser_name") else None),
        "original_text": (str(source.get("original_text") or "")[:300] or None),
        "licence_status": source.get("licence_status"),
        "jurisdiction": source.get("jurisdiction"),
    })
    if source.get("jurisdiction") != medicine.get("country_code"):
        reasons.append(
            f"source jurisdiction {source.get('jurisdiction')!r} does not match "
            f"medicine jurisdiction {medicine.get('country_code')!r}")
    for field in ("source_hash", "reference_identifier", "source_row_hash", "original_text"):
        if not _present(source.get(field)):
            reasons.append(f"source provenance incomplete: missing {field}")
    if source.get("licence_status") != "permitted":
        reasons.append(f"source licence_status is {source.get('licence_status')!r}, not 'permitted'")
    if reasons:
        return {"completable": False, "updates": updates, "reasons": reasons,
                "evidence": evidence}

    text = str(source.get("original_text") or "")
    if not _present(medicine.get("strength_text")):
        parsed = parse_listed_name(text)
        if parsed.get("strength"):
            updates["strength_text"] = parsed["strength"]
        else:
            reasons.append("no deterministic strength extractable from the source row")
    if not _present(medicine.get("dosage_form")):
        forms = distinct_dosage_forms(text)
        if len(forms) == 1:
            updates["dosage_form"] = forms[0]
        elif not forms:
            reasons.append("no deterministic dosage form in the source row")
        else:
            reasons.append(f"ambiguous dosage forms in the source row: {', '.join(forms)}")
    return {"completable": bool(updates), "updates": updates,
            "reasons": reasons, "evidence": evidence}
