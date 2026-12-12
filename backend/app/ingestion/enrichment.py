"""Phase 4.5 internet-assisted enrichment over official Indian sources.

Deterministic and provenance-first. Official corpora already preserved
under ``backend/var/source_documents`` (NLEM 2022, Gujarat EDL 2025-26,
NPPA Compendium 2022) are parsed into formulation indexes; PIB-derived
identity records are then matched under conservative rules:

- proposals are made **only** on exact official-Indian matches
  (name, and strength/form where the PIB record carries them);
- salt/spelling variants, partial combination matches, and candidate
  multiplication produce conflict/unresolved evidence, never guesses;
- WHO EML evidence is supplementary only and is never applied;
- applied corrections append provenance sources and keep the record
  ``pending_review`` — nothing here verifies or publishes a medicine.

Every evidence record preserves the original value, the proposed
value, exact source URL/organisation/title/dates, page/section locator,
document SHA-256, jurisdiction, evidence class, and reason.
"""

import copy
import re

from app.ingestion.document_adapters import _STRENGTH_RE, _extract_table_form, parse_listed_name
from app.ingestion.normalizer import normalize_key, normalize_name, strength_key

EVIDENCE_CLASSES = (
    "official_indian_confirmed",
    "official_international_confirmed",
    "multiple_secondary_sources",
    "single_secondary_source",
    "conflicting_sources",
    "not_found",
)

_SALT_SUFFIXES = {
    "hydrochloride", "hydrobromide", "sodium", "sulphate", "sulfate",
    "phosphate", "mesylate", "mesilate", "fumarate", "maleate",
    "tartrate", "besilate", "besylate", "hyclate", "monohydrate",
    "dihydrate", "hydrate", "succinate", "pamoate", "tosylate",
}
_SECTION_CODE_RE = re.compile(r"(\d+\.\d+\.\d+)\s+")
_LEVELS_RE = re.compile(r"\s+[PST](?:\s*,\s*[PST])*\s+")
_FOOTNOTE_RE = re.compile(r"\s+\*[A-Z][a-z]")
_FORM_SEGMENT_PHRASES = (
    "powder for injection", "liquid for inhalation", "topical forms",
    "oral liquid", "eye drops", "ear drops", "nasal spray",
    "injection", "injections", "inhalation", "tablets", "tablet",
    "capsules", "capsule", "syrup", "suspension", "cream", "ointment",
    "powder", "gel", "lotion", "spray", "solution", "drops",
    "granules", "suppositories", "inhaler", "respules", "patch",
)
_FORM_SEGMENT_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(p) for p in _FORM_SEGMENT_PHRASES) + r")\b",
    re.IGNORECASE,
)
_GUJARAT_ROW_RE = re.compile(r"^(\d+)\s+(\d+)\s+(\d{3,})\s+(.+)$")
_GUJARAT_FLAGS_RE = re.compile(r"\s+(?:[PST]\s+){1,3}[A-Z]")
_NPPA_SECTION_RE = re.compile(r"^\s*(\d+\.\d+(?:\.\d+)?)\s+(.+)$")
_NPPA_PRICE_TAIL_RE = re.compile(r"\s+\d+(?:\.\d{1,2})?\s+\d+\(E\)\s+\d{2}\.\d{2}\.\d{4}.*$")
_NPPA_PACK_TAIL_RE = re.compile(
    r"\s+(?:\d+(?:\.\d+)?\s*(?:ml|g|gm|l|tablets?|capsules?)|each pack"
    r"|1\s+soft gelatin capsule.*|1\s+tablet|1\s+capsule)\s*$",
    re.IGNORECASE,
)
_COMBO_SPLIT_RE = re.compile(r"\s*(?:\+|\band\b|,|&)\s*")
_SLASH_SPACE_RE = re.compile(r"\s*/\s*")


def ingredient_key(name: str) -> str:
    """Normalized ingredient key: drops `(A)`/`(B)` component markers."""
    cleaned = re.sub(r"\s*\([A-Za-z]\)", " ", str(name or ""))
    return normalize_name(cleaned)


def salt_key(name: str) -> str:
    """Ingredient key with trailing salt/ester words removed (variant matching only)."""
    words = ingredient_key(name).split()
    while words and words[-1] in _SALT_SUFFIXES:
        words.pop()
    return " ".join(words)


def strength_equal(left: str | None, right: str | None) -> bool:
    if not left or not right:
        return False
    canon = lambda v: _SLASH_SPACE_RE.sub("/", strength_key(v))  # noqa: E731
    return canon(left) == canon(right)


def _form_equal(left: str | None, right: str | None) -> bool:
    return bool(left and right) and normalize_key(left) == normalize_key(right)


def split_combo_parts(text: str) -> list[dict]:
    """Split a combination string into ingredient parts with strengths."""
    parts = []
    for chunk in _COMBO_SPLIT_RE.split(str(text or "")):
        chunk = " ".join(chunk.split()).strip(" .,-()")
        if not chunk:
            continue
        strengths = [" ".join(m.group(0).split()) for m in _STRENGTH_RE.finditer(chunk)]
        _, rest = _extract_table_form(chunk)
        rest = re.sub(r"\b(?:IP|BP|USP)\b", " ", rest)
        display = " ".join(_STRENGTH_RE.sub(" ", rest).split()).strip(" .,-()")
        if display:
            parts.append({
                "display": display,
                "key": ingredient_key(display),
                "strength": strengths[0] if len(strengths) == 1 else None,
                "strengths": strengths,
            })
    return parts


# --------------------------------------------------------------------------
# Official corpus parsers (pure functions over extracted page texts)
# --------------------------------------------------------------------------

def parse_nlem_pages(pages: list[str]) -> list[dict]:
    """Parse NLEM 2022 compressed table rows into formulations."""
    formulations = []
    for page_no, page_text in enumerate(pages, start=1):
        joined = " ".join((page_text or "").split())
        matches = list(_SECTION_CODE_RE.finditer(joined))
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(joined)
            cell = joined[match.end():end].strip()
            footnote = _FOOTNOTE_RE.search(cell)
            if footnote:
                cell = cell[: footnote.start()].strip()
            levels = _LEVELS_RE.search(cell)
            if not levels:
                continue
            name = cell[: levels.start()].strip(" *")
            remainder = cell[levels.end():].strip()
            if not name:
                continue
            segments = []
            hits = list(_FORM_SEGMENT_RE.finditer(remainder))
            if hits:
                for h_index, hit in enumerate(hits):
                    seg_end = hits[h_index + 1].start() if h_index + 1 < len(hits) else len(remainder)
                    seg_text = remainder[hit.end():seg_end]
                    segments.append({
                        "form": hit.group(0).strip().title(),
                        "strengths": [" ".join(m.group(0).split()) for m in _STRENGTH_RE.finditer(seg_text)],
                    })
            else:
                segments.append({
                    "form": None,
                    "strengths": [" ".join(m.group(0).split()) for m in _STRENGTH_RE.finditer(remainder)],
                })
            parts = split_combo_parts(name) or [{"display": name, "key": ingredient_key(name), "strength": None, "strengths": []}]
            for segment in segments:
                formulations.append({
                    "name": name,
                    "ingredients": [p["key"] for p in parts],
                    "strengths": segment["strengths"],
                    "form": segment["form"],
                    "source_id": "nlem2022",
                    "locator": f"NLEM 2022 p.{page_no} {match.group(1)}",
                    "per_ingredient_strengths": None,
                })
    return formulations


def parse_gujarat_pages(pages: list[str]) -> list[dict]:
    """Parse Gujarat EDL 2025-26 item rows into formulations."""
    formulations = []
    buffer: dict | None = None

    def flush():
        nonlocal buffer
        if buffer is None:
            return
        cell = buffer["cell"]
        flags = _GUJARAT_FLAGS_RE.search(cell)
        if flags:
            cell = cell[: flags.start()].strip()
        parsed = parse_listed_name(cell)
        if "error" not in parsed:
            parts = split_combo_parts(parsed["generic_name"])
            per_ingredient = None
            if len(parts) > 1 and all(p["strength"] for p in parts):
                per_ingredient = {p["key"]: p["strength"] for p in parts}
            formulations.append({
                "name": parsed["generic_name"],
                "ingredients": [p["key"] for p in parts] or [ingredient_key(parsed["generic_name"])],
                "strengths": [s.strip() for s in (parsed.get("strength") or "").split(",")] if parsed.get("strength") else [],
                "form": parsed.get("dosage_form"),
                "source_id": "gujarat_edl",
                "locator": f"Gujarat EDL 2025-26 p.{buffer['page']} ItemCode.{buffer['code']}",
                "per_ingredient_strengths": per_ingredient,
            })
        buffer = None

    for page_no, page_text in enumerate(pages, start=1):
        for raw_line in (page_text or "").splitlines():
            line = " ".join(raw_line.split()).strip()
            if not line or line.lower().startswith("sr no"):
                continue
            match = _GUJARAT_ROW_RE.match(line)
            if match:
                flush()
                buffer = {"cell": match.group(4).strip(), "code": match.group(3), "page": page_no}
            elif buffer is not None:
                buffer["cell"] = f"{buffer['cell']} {line}"
        flush()
    return formulations


def _nppa_section_name(cell: str) -> str:
    cut = len(cell)
    for word in (" Injection", " Tablet", " Capsule", " Powder", " Inhalation",
                 " Cream", " Oral", " Syrup", " Suspension", " Topical", " Eye",
                 " Ear", " Drops", " Gel", " Ointment", " Inhaler", " Spray",
                 " Solution", " Transdermal", " Effervescent"):
        pos = cell.find(word)
        if 0 <= pos < cut:
            cut = pos
    return cell[:cut].strip(" .,-")


def parse_nppa_pages(pages: list[str]) -> list[dict]:
    """Parse the NPPA compendium's hierarchical section/dosage rows."""
    formulations = []
    section: dict | None = None
    dosage_buffer = ""

    def flush_dosage():
        nonlocal dosage_buffer
        if section is None or not dosage_buffer.strip():
            dosage_buffer = ""
            return
        text = _NPPA_PRICE_TAIL_RE.sub("", dosage_buffer).strip()
        previous = None
        while previous != text:
            previous = text
            text = _NPPA_PACK_TAIL_RE.sub("", text).strip()
        form, _rest = _extract_table_form(text)
        strengths = [" ".join(m.group(0).split()) for m in _STRENGTH_RE.finditer(text)]
        formulations.append({
            "name": section["name"],
            "ingredients": [p["key"] for p in split_combo_parts(section["name"])]
            or [ingredient_key(section["name"])],
            "strengths": strengths[:1],
            "form": form,
            "source_id": "nppa_compendium",
            "locator": f"NPPA Compendium 2022 p.{section['page']} {section['code']}",
            "per_ingredient_strengths": None,
        })
        dosage_buffer = ""

    for page_no, page_text in enumerate(pages, start=1):
        for raw_line in (page_text or "").splitlines():
            line = " ".join(raw_line.split()).strip()
            if not line or line.lower().startswith(("section of", "medicines", "(1)", "national pharmaceutical", "91333")):
                continue
            match = _NPPA_SECTION_RE.match(line)
            if match:
                flush_dosage()
                section = {
                    "code": match.group(1),
                    "name": _nppa_section_name(match.group(2)),
                    "page": page_no,
                }
                dosage_buffer = ""
                continue
            if section is None:
                continue
            dosage_buffer = f"{dosage_buffer} {line}".strip()
            if re.search(r"\d+\(E\)\s+\d{2}\.\d{2}\.\d{4}", line):
                flush_dosage()
        flush_dosage()
    return formulations


def formulation_index(formulations: list[dict]) -> dict[str, list[dict]]:
    index: dict[str, list[dict]] = {}
    for formulation in formulations:
        for key in formulation["ingredients"]:
            index.setdefault(key, []).append(formulation)
    return index


# --------------------------------------------------------------------------
# Matching / evidence
# --------------------------------------------------------------------------

def _evidence(*, field, original, proposed, evidence_class, reason, status,
              formulation=None, meta=None, reference=None):
    entry = {
        "field": field,
        "original_value": original,
        "proposed_value": proposed,
        "evidence_class": evidence_class,
        "reason": reason,
        "status": status,
        "reference_identifier": reference,
    }
    if formulation is not None and meta is not None:
        source_meta = meta.get(formulation["source_id"], {})
        entry.update({
            "source_id": formulation["source_id"],
            "source_url": source_meta.get("url"),
            "source_organisation": source_meta.get("organisation"),
            "document_title": source_meta.get("title"),
            "publication_date": source_meta.get("publication_date"),
            "retrieved_at": source_meta.get("retrieved_at"),
            "locator": formulation.get("locator"),
            "sha256": source_meta.get("sha256"),
            "jurisdiction": source_meta.get("jurisdiction", "IN"),
            "source_type": source_meta.get("source_type", "regulator"),
        })
    return entry


_ARTIFACT_TAIL_WORDS = {"per", "blister", "pack", "carton", "jar", "bottle", "m", "s"}


def _artifact_reasons(generic_name: str) -> list[str]:
    reasons = []
    if generic_name.count("(") != generic_name.count(")"):
        reasons.append("unbalanced_parentheses")
    words = generic_name.strip().lower().split()
    if words and words[-1] in _ARTIFACT_TAIL_WORDS:
        reasons.append(f"suspect_tail_word:{words[-1]}")
    if re.search(r"\(\s*[a-z]\s*$", generic_name.strip().lower()):
        reasons.append("broken_parenthetical_fragment")
    return reasons


def enrich_record(record: dict, index: dict, meta: dict, who_joined: str | None = None) -> dict:
    generic_name = record["generic_name"]
    strength = record.get("strength")
    dosage_form = record.get("dosage_form")
    reference = ((record.get("sources") or [{}])[0] or {}).get("reference_identifier")
    result = {
        "reference_identifier": reference,
        "generic_name": generic_name,
        "strength": strength,
        "dosage_form": dosage_form,
        "is_combination": False,
        "ingredient_parts": [],
        "proposals": [],
        "evidence": [],
        "conflicts": [],
        "unresolved": [],
    }
    parts = split_combo_parts(generic_name)
    # A PIB single keeps ingredient text without strengths; a PIB combo
    # retains strengths inside generic_name and lists them separately.
    is_combo = len(parts) >= 2 and bool(strength)
    result["is_combination"] = is_combo
    result["ingredient_parts"] = parts

    def add_proposal(field, original, proposed, formulation, reason, evidence_class="official_indian_confirmed"):
        entry = _evidence(field=field, original=original, proposed=proposed,
                          evidence_class=evidence_class, reason=reason, status="proposed",
                          formulation=formulation, meta=meta, reference=reference)
        result["proposals"].append(entry)
        result["evidence"].append(entry)

    def add_conflict(field, original, formulation, reason, candidates=None):
        entry = _evidence(field=field, original=original, proposed=None,
                          evidence_class="conflicting_sources", reason=reason, status="conflict",
                          formulation=formulation, meta=meta, reference=reference)
        if candidates:
            entry["candidate_values"] = candidates
        result["conflicts"].append(entry)
        result["evidence"].append(entry)

    def add_unresolved(field, original, reason, evidence_class="not_found", formulation=None, candidates=None):
        entry = _evidence(field=field, original=original, proposed=None, evidence_class=evidence_class,
                          reason=reason, status="unresolved", formulation=formulation, meta=meta,
                          reference=reference)
        if candidates:
            entry["candidate_values"] = candidates
        result["unresolved"].append(entry)
        result["evidence"].append(entry)

    def who_check(key):
        if who_joined:
            padded = f" {who_joined} "
            if f" {key} " in padded:
                entry = _evidence(
                    field="ingredient_presence", original=generic_name, proposed=None,
                    evidence_class="official_international_confirmed",
                    reason="ingredient name present in WHO EML 2025 full text (supplementary only; no Indian correction proposed)",
                    status="supplementary_only", formulation=None, meta=None, reference=reference)
                entry.update({
                    "source_id": "who_eml_2025",
                    "source_url": meta.get("who_eml_2025", {}).get("url"),
                    "source_organisation": "World Health Organization",
                    "document_title": "WHO Model List of Essential Medicines, 24th list (2025)",
                    "publication_date": "2025",
                    "retrieved_at": meta.get("who_eml_2025", {}).get("retrieved_at"),
                    "locator": "WHO EML 2025 full text",
                    "sha256": meta.get("who_eml_2025", {}).get("sha256"),
                    "jurisdiction": "GLOBAL",
                    "source_type": "clinical_guideline",
                })
                result["evidence"].append(entry)
                return True
        return False

    if is_combo:
        _enrich_combo(record, parts, index, meta, result, add_proposal, add_unresolved, add_conflict, who_check)
        return result

    key = ingredient_key(generic_name)
    artifacts = _artifact_reasons(generic_name)
    if artifacts:
        stripped_words = ingredient_key(generic_name).split()
        while stripped_words and stripped_words[-1] in _ARTIFACT_TAIL_WORDS:
            stripped_words.pop()
        cleaned_key = " ".join(stripped_words)
        candidates = index.get(cleaned_key) or index.get(key, [])
    else:
        candidates = index.get(key, [])

    if not candidates:
        # Salt/spelling variant candidates are recorded, never auto-applied.
        variant_keys = {salt_key(generic_name)}
        variant_hits = []
        for cand_key, formulations_for_key in index.items():
            if cand_key in variant_keys or salt_key(cand_key) == salt_key(key):
                variant_hits.extend(formulations_for_key)
        who_check(key)
        if variant_hits:
            add_unresolved("generic_name", generic_name, "salt_or_spelling_variant_only",
                           evidence_class="conflicting_sources", formulation=variant_hits[0],
                           candidates=sorted({f["name"] for f in variant_hits})[:5])
        else:
            add_unresolved("generic_name", generic_name, "not_found_in_official_indian_sources")
        return result

    # Candidates narrowed by PIB form when present (for strength lookup).
    form_pool = [c for c in candidates if _form_equal(c.get("form"), dosage_form)] if dosage_form else candidates
    pool = form_pool or candidates

    if artifacts:
        match = next((c for c in pool if strength and any(strength_equal(strength, s) for s in c["strengths"])), None)
        if match:
            add_proposal("generic_name", generic_name, match["name"], match,
                         "parser_artifact_cleanup:" + ",".join(artifacts))
        else:
            add_unresolved("generic_name", generic_name,
                           "parser_artifact_without_exact_official_match:" + ",".join(artifacts),
                           evidence_class="conflicting_sources", formulation=pool[0] if pool else None)

    if strength:
        strength_matches = [c for c in candidates if any(strength_equal(strength, s) for s in c["strengths"])]
        if strength_matches:
            entry_formulation = strength_matches[0]
            result["evidence"].append(_evidence(
                field="identity", original=generic_name, proposed=None,
                evidence_class="official_indian_confirmed",
                reason="exact_name_and_strength_match_in_official_indian_source",
                status="corroborated", formulation=entry_formulation, meta=meta, reference=reference))
            if not dosage_form:
                forms = sorted({c["form"] for c in strength_matches if c.get("form")})
                if len(forms) == 1:
                    add_proposal("dosage_form", None, forms[0], entry_formulation,
                                 "missing_form_filled_from_exact_name_strength_match")
                elif len(forms) > 1:
                    add_unresolved("dosage_form", None, "multiple_official_forms_for_same_name_strength",
                                   evidence_class="conflicting_sources", formulation=entry_formulation,
                                   candidates=forms)
        else:
            add_conflict("strength", strength, candidates[0],
                         "official_sources_list_name_but_no_matching_strength",
                         candidates=sorted({s for c in candidates for s in c["strengths"]})[:8])
    else:
        strengths = sorted({s for c in pool for s in c["strengths"]})
        if len(strengths) == 1 and strengths:
            only = next(c for c in pool if strengths[0] in c["strengths"])
            add_proposal("strength", None, strengths[0], only,
                         "missing_strength_filled_single_official_candidate")
        elif len(strengths) > 1:
            add_unresolved("strength", None, "multiple_official_strength_candidates",
                           evidence_class="conflicting_sources", formulation=pool[0], candidates=strengths[:8])
        else:
            add_unresolved("strength", None, "official_candidates_carry_no_strength")
        if dosage_form and not _form_equal(dosage_form, pool[0].get("form")) and pool:
            forms = sorted({c["form"] for c in candidates if c.get("form")})
            if forms and all(not _form_equal(dosage_form, f) for f in forms):
                add_conflict("dosage_form", dosage_form, candidates[0],
                             "pib_form_not_present_among_official_candidates_for_name", candidates=forms)
    return result


def _enrich_combo(record, parts, index, meta, result, add_proposal, add_unresolved, add_conflict, who_check):
    generic_name = record["generic_name"]
    wanted = [p["key"] for p in parts]
    matched_any = False
    for key in wanted:
        who_check(key)
    for source_id in ("nlem2022", "gujarat_edl", "nppa_compendium"):
        seen = set()
        for formulation in index.get(wanted[0], []) if wanted else []:
            if formulation["source_id"] != source_id or id(formulation) in seen:
                continue
            seen.add(id(formulation))
            if set(formulation["ingredients"]) != set(wanted):
                continue
            matched_any = True
            add_proposal("combination_components", generic_name,
                         [p["display"] for p in parts], formulation,
                         "official_combination_ingredient_set_confirmed")
            per_ingredient = formulation.get("per_ingredient_strengths")
            if per_ingredient and all(key in per_ingredient for key in wanted):
                for part in parts:
                    if not part["strength"]:
                        add_proposal(f"ingredient_strength:{part['key']}", None,
                                     per_ingredient[part["key"]], formulation,
                                     "interleaved_official_component_strength")
            else:
                if any(not p["strength"] for p in parts):
                    add_unresolved("combination_component_strengths", generic_name,
                                   "official_component_strengths_not_aligned_to_ingredients",
                                   evidence_class="conflicting_sources", formulation=formulation,
                                   candidates=formulation["strengths"][:8])
            break
    if not matched_any:
        # Partial-overlap evidence: recorded as conflict, never merged.
        partial = []
        for key in wanted[:1]:
            for formulation in index.get(key, []):
                if set(formulation["ingredients"]) & set(wanted):
                    partial.append(formulation)
        if partial:
            add_conflict("combination_components", generic_name, partial[0],
                         "partial_official_combination_overlap_only",
                         candidates=sorted({f["name"] for f in partial})[:5])
        else:
            add_unresolved("combination_components", generic_name, "combination_not_found_in_official_indian_sources")


def apply_proposals(record: dict, result: dict) -> dict:
    """Apply official-Indian proposals to a copy, appending provenance sources.

    Never verifies or publishes: the returned record still enters the
    pipeline as pending_review with unverified sources.
    """
    updated = copy.deepcopy(record)
    applied_sources = []
    for proposal in result.get("proposals", []):
        if proposal.get("evidence_class") != "official_indian_confirmed":
            continue
        field = proposal["field"]
        if field == "combination_components":
            updated["ingredients"] = [
                {"name": name, "strength": None} for name in proposal["proposed_value"]
            ]
        elif field.startswith("ingredient_strength:"):
            key = field.split(":", 1)[1]
            ingredients = updated.get("ingredients") or []
            for ingredient in ingredients:
                if ingredient_key(ingredient.get("name", "")) == key:
                    ingredient["strength"] = proposal["proposed_value"]
            updated["ingredients"] = ingredients
        elif field in ("generic_name", "strength", "dosage_form"):
            updated[field] = proposal["proposed_value"]
        if proposal.get("source_url"):
            applied_sources.append({
                "title": f"{proposal.get('source_organisation')} - {proposal.get('document_title')}",
                "url": proposal["source_url"],
                "source_type": proposal.get("source_type", "regulator"),
                "publisher": proposal.get("source_organisation"),
                "reference_identifier": proposal.get("locator"),
                "accessed_at": (proposal.get("retrieved_at") or "")[:10] or None,
                "jurisdiction": proposal.get("jurisdiction", "IN"),
                "source_hash": proposal.get("sha256"),
                "licence_status": "unknown",
            })
    if applied_sources:
        updated["sources"] = list(updated.get("sources") or []) + applied_sources
    return updated


_NON_MEDICINE_RULES = (
    (re.compile(r"malt based food|protein bar|glucose powder|cereal based food|food\b", re.I),
     "source_describes_food_product"),
    (re.compile(r"\binsulin pen\b", re.I), "device_not_medicine"),
    (re.compile(r"hand sanitizer", re.I), "borderline_antiseptic_review"),
)


def classify_non_medicine(generic_name: str) -> tuple[str, str] | None:
    for pattern, label in _NON_MEDICINE_RULES:
        if pattern.search(generic_name or ""):
            return label, "pib_source_cell_describes_non_medicine_product"
    return None


def enrich_dataset(records: list[dict], formulations: list[dict], meta: dict,
                   who_joined: str | None = None) -> dict:
    index = formulation_index(formulations)
    results = [enrich_record(record, index, meta, who_joined) for record in records]
    summary = {
        "records_researched": len(results),
        "records_with_proposals": sum(1 for r in results if r["proposals"]),
        "proposals_total": sum(len(r["proposals"]) for r in results),
        "proposals_by_field": {},
        "evidence_by_class": {},
        "records_with_conflicts": sum(1 for r in results if r["conflicts"]),
        "records_with_unresolved": sum(1 for r in results if r["unresolved"]),
        "indian_corroborated_records": sum(
            1 for r in results
            if any(e["evidence_class"] == "official_indian_confirmed" for e in r["evidence"])),
        "international_supplementary_records": sum(
            1 for r in results
            if any(e["evidence_class"] == "official_international_confirmed" for e in r["evidence"])),
        "combination_records": sum(1 for r in results if r["is_combination"]),
    }
    for result in results:
        for proposal in result["proposals"]:
            field = proposal["field"].split(":")[0]
            summary["proposals_by_field"][field] = summary["proposals_by_field"].get(field, 0) + 1
        for entry in result["evidence"]:
            cls = entry["evidence_class"]
            summary["evidence_by_class"][cls] = summary["evidence_by_class"].get(cls, 0) + 1
    return {"summary": summary, "results": results}
