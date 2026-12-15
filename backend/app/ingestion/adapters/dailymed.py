"""DailyMed (US) adapter: SPL label fetch and section mapping (Phase 2.2).

DailyMed API v2 needs no key: `GET /spls.json?drug_name=...` lists label
sets and `GET /spls/{SETID}.xml` returns the SPL document. Only selected
SPL sections become claims, via their LOINC codes:

    34067-9  Indications and Usage      -> indication
    34070-3  Contraindications          -> contraindication
    43685-7  Warnings and Precautions   -> warning
    34071-1  Warnings (legacy)          -> warning
    34073-7  Drug Interactions          -> interaction
    34084-4  Adverse Reactions          -> side_effect
    44425-7  Storage and Handling       -> storage

The Dosage and Administration section (34068-7) is deliberately NOT
mapped: this system stores no dosage claims. Every record is stamped
jurisdiction US and `regulatory_status` stays `unknown`, because having a
label on DailyMed is not by itself an approval claim. A failed download
or malformed document becomes a reported error, never a guessed record.
"""

import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from datetime import date

from app.ingestion.adapters.base import AdapterError, AdapterResult
from app.ingestion.provenance import parser_identity

DAILYMED_BASE_URL = "https://dailymed.nlm.nih.gov/dailymed/services/v2"
DAILYMED_LABEL_URL = "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid={setid}"
PUBLISHER = "US National Library of Medicine (DailyMed)"

# SPL section LOINC code -> claim type. Dosage (34068-7) intentionally absent.
# Phase 4.24: bounded section-text cap raised 2000 -> 8000 after the pilot
# ibuprofen adverse-reactions section measured 4208 chars in full; the
# bound still prevents unbounded ingestion.
_MAX_SECTION_TEXT = 8000
SECTION_CLAIM_TYPES = {
    "34067-9": "indication",
    "34070-3": "contraindication",
    "43685-7": "warning",
    "34071-1": "warning",
    "34073-7": "interaction",
    "34084-4": "side_effect",
    "44425-7": "storage",
}

_FORM_TAIL_WORDS = {
    "tablet", "tablets", "capsule", "capsules", "cream", "ointment", "gel",
    "solution", "suspension", "injection", "spray", "syrup", "drops",
    "extended-release", "delayed-release",
}

_WHITESPACE_RE = re.compile(r"\s+")

FetchFn = Callable[[str], str]


def default_fetch(url: str) -> str:
    request = urllib.request.Request(
        url, headers={"User-Agent": "MediMind-AI/0.1 (educational; DailyMed client)"}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AdapterError(f"download failed ({type(exc).__name__})") from exc


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(elem, name: str):
    for child in elem:
        if _local(child.tag) == name:
            return child
    return None


def _descendants(elem, name: str):
    return [node for node in elem.iter() if _local(node.tag) == name]


def _iso_date_or_none(value) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        return None


def _clean_text(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", value).strip()


def _generic_from_title(title: str) -> str | None:
    head = title.split(" - ")[0].strip()
    words = head.split()
    while words and words[-1].lower().strip(",") in _FORM_TAIL_WORDS:
        words.pop()
    generic = " ".join(words).strip()
    return generic or None


class DailyMedAdapter:
    """Fetch and parse US DailyMed SPL labels into raw ingestion records."""

    name = "DailyMed"
    jurisdiction = "US"

    def __init__(self, fetch: FetchFn | None = None, base_url: str = DAILYMED_BASE_URL):
        self._fetch = fetch or default_fetch
        self._base_url = base_url.rstrip("/")

    def search(self, drug_name: str) -> list[dict]:
        url = f"{self._base_url}/spls.json?drug_name={urllib.parse.quote_plus(drug_name)}"
        try:
            payload = json.loads(self._fetch(url))
        except (ValueError, AdapterError) as exc:
            raise AdapterError(f"DailyMed search failed ({type(exc).__name__})") from exc
        hits = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(hits, list):
            raise AdapterError("DailyMed search response has no data list")
        return [hit for hit in hits if isinstance(hit, dict) and hit.get("setid")]

    def fetch_spl_xml(self, setid: str) -> str:
        return self._fetch(f"{self._base_url}/spls/{urllib.parse.quote(setid)}.xml")

    def build_records(self, drug_name: str, *, limit: int = 5) -> AdapterResult:
        result = AdapterResult()
        try:
            hits = self.search(drug_name)
        except AdapterError as exc:
            result.errors.append({"stage": "search", "drug_name": drug_name, "error": str(exc)})
            return result
        for hit in hits[:limit]:
            setid = str(hit["setid"])
            try:
                xml_text = self.fetch_spl_xml(setid)
            except AdapterError as exc:
                result.errors.append({"stage": "download", "setid": setid, "error": str(exc)})
                continue
            try:
                record, missing = self.parse_spl(
                    xml_text,
                    setid=setid,
                    title=hit.get("title"),
                    spl_version=hit.get("spl_version"),
                    published_date=hit.get("published_date"),
                )
            except AdapterError as exc:
                result.errors.append({"stage": "parse", "setid": setid, "error": str(exc)})
                continue
            result.records.append(record)
            result.missing_fields.extend(missing)
        return result

    def parse_spl(
        self,
        xml_text: str,
        *,
        setid: str,
        title: str | None = None,
        spl_version=None,
        published_date: str | None = None,
        accessed_at: str | None = None,
    ) -> tuple[dict, list[dict]]:
        """Parse one SPL document into a raw record plus missing-field notes.

        The source row preserves the document identity for audit: SETID as
        `reference_identifier`, the SPL version as `data_version`, the SPL
        effective date (falling back to the API published date), and a
        SHA-256 hash of the XML bytes exactly as fetched.
        """
        raw_bytes = xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text
        source_hash = hashlib.sha256(raw_bytes).hexdigest()
        try:
            root = ET.fromstring(raw_bytes)
        except ET.ParseError as exc:
            raise AdapterError(f"malformed SPL XML for setid {setid}") from exc

        parents = {child: parent for parent in root.iter() for child in parent}

        ingredient_name, strength = self._ingredient_details(root)
        all_ingredients = self._all_ingredient_details(root, parents)
        dosage_form = self._dosage_form(root, parents)
        route = self._route(root, parents)
        manufacturer = self._manufacturer(root)
        document_title = self._document_title(root, parents)

        generic_name = ingredient_name or _generic_from_title(title or document_title or "")
        if not generic_name:
            raise AdapterError(f"could not determine generic name for setid {setid}")

        claims, found_types = self._section_claims(
            root, document_sha256=source_hash
        )
        missing = [
            {"setid": setid, "field": claim_type}
            for claim_type in sorted(set(SECTION_CLAIM_TYPES.values()) - found_types)
        ]
        for field_name, present in (
            ("manufacturer", manufacturer),
            ("strength", strength),
            ("dosage_form", dosage_form),
            ("route", route),
        ):
            if not present:
                missing.append({"setid": setid, "field": field_name})

        effective_at = self._effective_date(root) or _iso_date_or_none(published_date)
        if effective_at is None:
            missing.append({"setid": setid, "field": "effective_date"})

        try:
            data_version = int(spl_version) if spl_version is not None else None
        except (TypeError, ValueError):
            data_version = None

        record = {
            "generic_name": generic_name,
            "manufacturer": manufacturer,
            "strength": strength,
            "dosage_form": dosage_form,
            "route": route,
            "country_code": "US",
            "regulatory_status": "unknown",
            "ingredients": all_ingredients or (
                [{"name": ingredient_name, "strength": strength}] if ingredient_name else []
            ),
            "sources": [
                {
                    "title": title or document_title or f"DailyMed SPL {setid}",
                    "url": DAILYMED_LABEL_URL.format(setid=setid),
                    "source_type": "official_label",
                    "publisher": PUBLISHER,
                    "reference_identifier": setid,
                    "data_version": data_version,
                    "accessed_at": accessed_at or date.today().isoformat(),
                    "jurisdiction": "US",
                    "source_hash": source_hash,
                    "effective_at": effective_at,
                    # US federal label works are generally public domain
                    # (see docs §3); a reviewer can still restrict this.
                    "licence_status": "permitted",
                    "source_id": "dailymed_spl",
                    # SETID uniquely identifies the group of versions of
                    # this SPL (spl_version is the version); stored in
                    # meta as well as the reference column so identity
                    # verification can cite it even if the column lags.
                    "extraction_meta": {
                        key: value for key, value in (
                            ("layout", "structured"),
                            ("format", "xml"),
                            ("setid", setid),
                            ("spl_version", data_version),
                            ("ingredients", all_ingredients),
                        ) if value not in (None, "", [])
                    },
                    "extraction": None,  # filled below with the pinned document hash
                }
            ],
            "claims": claims,
        }
        # Phase 4.12 R4 provenance: stamp the pinned document hash and a
        # row hash derived from the SPL title/effective date so future
        # staged rows pass the provenance completeness gate. `original_text`
        # is the document title (lossless-ish identifier) because the full
        # SPL XML is not stored as a source row.
        from app.ingestion.provenance import build_extraction_provenance, new_extraction_run_id

        row_original = title or document_title or f"DailyMed SPL {setid}"
        record["sources"][0]["original_text"] = row_original
        record["sources"][0]["extraction"] = build_extraction_provenance(
            source_id="dailymed_spl",
            document_sha256=source_hash,
            locator=setid,
            original_text=row_original,
            jurisdiction="US",
            extraction_run_id=new_extraction_run_id(),
            extracted_at=accessed_at or date.today().isoformat(),
        )
        # Promote the provenance fields to the top-level source row keys
        # the validator reads (extraction block is the carrier).
        prov = record["sources"][0]["extraction"]
        record["sources"][0]["source_row_hash"] = prov["source_row_hash"]
        record["sources"][0]["parser_name"] = prov["parser_name"]
        record["sources"][0]["parser_version"] = prov["parser_version"]
        record["sources"][0]["extraction_run_id"] = prov["extraction_run_id"]
        record["sources"][0]["extracted_at"] = prov["extracted_at"]
        record["sources"][0]["provenance_status"] = prov["provenance_status"]
        return record, missing

    # -- SPL helpers ---------------------------------------------------------

    @staticmethod
    def _effective_date(root) -> str | None:
        """SPL effectiveTime value (YYYYMMDD...) as an ISO date, if present."""
        for elem in _descendants(root, "effectiveTime"):
            value = (elem.get("value") or "").strip()
            digits = re.sub(r"\D", "", value)[:8]
            if len(digits) == 8:
                try:
                    return date(int(digits[0:4]), int(digits[4:6]), int(digits[6:8])).isoformat()
                except ValueError:
                    return None
            return None
        return None

    @staticmethod
    def _ingredient_details(root) -> tuple[str | None, str | None]:
        for substance in _descendants(root, "ingredientSubstance"):
            name_elem = _child(substance, "name")
            name = _clean_text(name_elem.text or "") if name_elem is not None else ""
            if not name:
                continue
            strength_parts: list[str] = []
            for strength_elem in _descendants(substance, "strength"):
                numerator = _child(strength_elem, "numerator")
                if numerator is not None and numerator.get("value"):
                    unit = numerator.get("unit") or ""
                    strength_parts.append(f"{numerator.get('value')} {unit}".strip())
                    break
            return name, ("; ".join(strength_parts) if strength_parts else None)
        return None, None

    @staticmethod
    def _all_ingredient_details(root, parents) -> list[dict]:
        """Every active-ingredient ``{name, strength}`` pair in the SPL.

        Combination labels carry one ``ingredientSubstance`` per active
        ingredient (under an ``activeIngredient`` part); inactive
        ingredients are excluded by walking ancestors. Strength keeps
        the adapter's existing numerator-only rendering. Order is
        document order, de-duplicated by normalized name.
        """
        pairs: list[dict] = []
        seen: set[str] = set()
        for substance in _descendants(root, "ingredientSubstance"):
            node = substance
            is_active = False
            has_class_evidence = False
            while node is not None:
                class_code = str(node.get("classCode") or "").lower()
                if "ingredient" in class_code:
                    has_class_evidence = True
                    # "inactiveIngredient" also contains "active"; only a
                    # non-inactive ingredient part counts as active.
                    if "active" in class_code and not class_code.startswith("inactive"):
                        is_active = True
                    break
                node = parents.get(node)
            if has_class_evidence and not is_active:
                continue
            if not is_active and pairs:
                # No active-ancestor evidence: only trust the legacy
                # first-substance fallback already handled by the caller.
                continue
            name_elem = _child(substance, "name")
            name = _clean_text(name_elem.text or "") if name_elem is not None else ""
            if not name:
                continue
            key = name.casefold()
            if key in seen:
                continue
            seen.add(key)
            strength = None
            for strength_elem in _descendants(substance, "strength"):
                numerator = _child(strength_elem, "numerator")
                if numerator is not None and numerator.get("value"):
                    strength = f"{numerator.get('value')} {numerator.get('unit') or ''}".strip()
                    break
            pairs.append({"name": name, "strength": strength})
        return pairs

    @staticmethod
    def _dosage_form(root, parents) -> str | None:
        for form in _descendants(root, "dosageForm"):
            route_code = _child(form, "routeCode")
            display = route_code.get("displayName") if route_code is not None else None
            if display:
                return display.lower()
        return None

    @staticmethod
    def _route(root, parents) -> str | None:
        for route_code in _descendants(root, "routeCode"):
            parent = parents.get(route_code)
            if parent is not None and _local(parent.tag) == "dosageForm":
                continue
            display = route_code.get("displayName")
            if display:
                return display.lower()
        return None

    @staticmethod
    def _manufacturer(root) -> str | None:
        for organization in _descendants(root, "manufacturerOrganization"):
            name_elem = _child(organization, "name")
            if name_elem is not None and name_elem.text and name_elem.text.strip():
                return _clean_text(name_elem.text)
        return None

    @staticmethod
    def _document_title(root, parents) -> str | None:
        for title_elem in _descendants(root, "title"):
            parent = parents.get(title_elem)
            if parent is not None and _local(parent.tag) == "ClinicalDocument":
                return _clean_text(title_elem.text or "") or None
        return None

    @staticmethod
    def _section_claims(root, *, document_sha256: str | None = None) -> tuple[list[dict], set[str]]:
        claims: list[dict] = []
        found: set[str] = set()
        for section in _descendants(root, "section"):
            code_elem = _child(section, "code")
            code = code_elem.get("code") if code_elem is not None else None
            claim_type = SECTION_CLAIM_TYPES.get(code or "")
            if claim_type is None:
                continue  # includes Dosage and Administration (34068-7)
            text_elem = _child(section, "text")
            if text_elem is None:
                continue
            text = _clean_text(" ".join(text_elem.itertext()))[:_MAX_SECTION_TEXT]
            if not text:
                continue
            claims.append(
                {
                    "claim_type": claim_type,
                    "text": text,
                    "source_index": 0,
                    "jurisdiction": "US",
                    # Phase 4.21 traceability: exact SPL section locator.
                    # Phase 4.23: stamp the document hash + parser identity
                    # on every claim (extraction_run_id is stamped by the
                    # caller that owns the run), so a claim row alone can
                    # be traced back to its exact source document bytes.
                    "evidence_locator": f"SPL section LOINC {code}",
                    "evidence_classification": "direct_extraction",
                    "document_sha256": document_sha256,
                    "parser_name": parser_identity("dailymed_spl")[0],
                    "parser_version": parser_identity("dailymed_spl")[1],
                }
            )
            found.add(claim_type)
        return claims, found
