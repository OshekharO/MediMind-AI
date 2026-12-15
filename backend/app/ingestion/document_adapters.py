"""File-based document adapters for Indian sources (Phase 4.2).

These adapters consume operator-supplied files only (PDF/TXT/CSV/XLSX/JSON
and, for manufacturer catalogues since Phase 4.47, HTML
already downloaded under the source's licence terms). They never fetch
anything from the network, never publish, and never mark a source
licence-permitted: every staged source starts `licence_status='unknown'`
for a reviewer to decide through the existing review CLI.

Common contract (`DocumentAdapter.build`):

- eligibility is checked against `source_registry` first; refused sources
  land in `AdapterResult.license_restricted`, not in records;
- the file's SHA-256 is computed once and stamped on every source row;
- unparsable rows are quarantined in `AdapterResult.errors` with a
  machine-readable reason (no silent loss, no guessed values);
- duplicate identities inside one file are quarantined as duplicates;
- jurisdiction is forced to IN on medicine, sources and claims for
  Indian sources; non-IN registered sources (WHO GLOBAL, EMA EU) carry
  their real jurisdiction in provenance and are blocked from Indian
  identity staging by the Phase 4.12 staging gate;
- Phase 4.12 R4: every source row is stamped with deterministic
  extraction provenance (parser name/version, page/row locator,
  source-row hash, full document SHA-256, extraction run id);
- identity-only sources emit zero claims; claim-bearing structured
  adapters only accept the six supported claim types (dosage claim types
  are quarantined with an explicit reason).
"""

import csv
import hashlib
import io
import json
import re
from datetime import date
from html import unescape as _html_unescape
from html.parser import HTMLParser
from pathlib import Path

from app.ingestion.adapters.base import AdapterError, AdapterResult
from app.ingestion.adapters.cdsco import CDSCOAdapter, LicenseRestrictedError, extract_pdf_text
from app.ingestion.normalizer import normalize_key, normalize_name, strength_key
from app.ingestion.provenance import build_extraction_provenance, new_extraction_run_id
from app.ingestion.source_registry import MANUFACTURER_SOURCE_IDS, eligibility, get_source
from app.models import CLAIM_TYPES

_STRENGTH_RE = re.compile(
    r"(?:\d+(?:\.\d+)?(?:\s*/\s*\d+(?:\.\d+)?)+\s*(?:mg|mcg|micrograms?|gm|g|%)"
    r"|\d+(?:\.\d+)?\s*(?:mg|mcg|micrograms?|gm|g|ml|l|iu|lakh\s*iu|million\s*iu|%|units?"
    r"|million\s+spores?|billion\s+spores?)"
    r"(?:\s*/\s*\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|%|iu))?"
    r"(?:\s*per\s+(?:\d+(?:\.\d+)?\s*)?(?:mg|mcg|g|ml|l|%))?)",
    re.IGNORECASE,
)
_BARE_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
# Letter+digit tokens that are part of an ingredient name, not a bare
# strength ("Vitamin D3", "Co-enzyme Q10", "5-Fluorouracil").
_PROTECTED_NUMBER_TOKENS_RE = re.compile(
    r"\b(?:[A-Za-z]{1,2}\d{1,2}|\d+-[A-Za-z][A-Za-z-]*)\b"
)


def _has_ambiguous_number(text: str) -> bool:
    return bool(_BARE_NUMBER_RE.search(_PROTECTED_NUMBER_TOKENS_RE.sub(" ", text)))
_FORM_SUFFIXES = (
    "eye drops", "ear drops", "oral suspension", "suspension", "dispersible tablet",
    "delayed-release capsule", "extended-release tablet", "modified-release tablet",
    "tablets", "tablet", "capsules", "capsule", "syrup", "solution", "injection",
    "injections", "cream", "ointment", "gel", "lotion", "inhaler", "respules",
    "drops", "powder", "granules", "suppositories", "patch", "spray",
)
_HEADER_PREFIXES = (
    "page ", "government of india", "press information bureau", "annexure",
    "list of", "ministry", "national pharmaceutical pricing authority",
    "drug code", "generic name", "s.no", "sr. no", "sl. no",
    "section of", "(1) (2)", "medicines dosage form",
)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_generic_string(text: str) -> dict:
    """Split a listed generic string into name / strength / form.

    Deterministic and conservative: a strength is only accepted with a
    unit; leftover bare numbers make the row ambiguous (quarantine),
    never a guessed strength. Combination strings keep their `+`
    separators in the name and are never split into ingredients here.
    """
    cleaned = " ".join(str(text or "").split()).strip(" .,-")
    if not cleaned:
        return {"error": "empty generic name"}
    if "|" in cleaned:
        return {"error": f"multi-column line (pipe-delimited) requires table-aware parsing: {text!r}"}
    form = None
    lowered = cleaned.lower()
    for suffix in _FORM_SUFFIXES:
        if lowered.endswith(" " + suffix) or lowered == suffix:
            form = suffix.title() if suffix not in ("eye drops", "ear drops") else suffix.title()
            cleaned = cleaned[: len(cleaned) - len(suffix)].strip(" .,-")
            break
    strengths = [match.group(0).strip() for match in _STRENGTH_RE.finditer(cleaned)]
    name_part = _STRENGTH_RE.sub(" ", cleaned)
    # Concentration context tokens belong to the strength, not the name
    # ("Examplemycin 5% w/v Suspension" -> name "Examplemycin").
    name_part = re.sub(r"\b(?:w/v|w/w|v/v)\b", " ", name_part, flags=re.IGNORECASE)
    if _BARE_NUMBER_RE.search(name_part):
        return {"error": f"ambiguous strength (number without unit) in {text!r}"}
    name = " ".join(name_part.split()).strip(" +/,.-")
    name = re.sub(r"\s*\+\s*", " + ", name).strip(" +")
    if not name or not re.search(r"[A-Za-z]", name):
        return {"error": f"no medicine name found in {text!r}"}
    if len(name) < 3 or name.lower() in {
        "mg", "mcg", "ml", "iu", "tablet", "tablets", "capsule", "capsules",
        "syrup", "suspension", "injection", "cream", "gel", "drops",
    }:
        return {"error": f"name too short (possible wrapped-line fragment) in {text!r}"}
    return {
        "generic_name": name,
        "strength": ", ".join(strengths) if strengths else None,
        "dosage_form": form,
    }


# Dosage-form phrases recognised anywhere in a listed generic string
# (PIB annexure table rows put IP/form/strength in varying orders).
# Canonical forms are singular so "Tablet"/"Tablets"/"Tab" rows for the
# same product share one identity key.
_TABLE_FORM_PATTERNS: list[tuple[str, str | None]] = [
    (r"gastro[-\s]resistant\s+tablets?", "Gastro Resistant Tablet"),
    (r"(?:prolonged|modified|extended|delayed)[-\s]release\s+(?:tablets?|capsules?)", None),
    (r"dispersible\s+tablets?", "Dispersible Tablet"),
    (r"chewable\s+tablets?", "Chewable Tablet"),
    (r"powder\s+for\s+injection", "Powder for Injection"),
    (r"oral\s+suspension", "Oral Suspension"),
    (r"eye\s+drops", "Eye Drops"),
    (r"ear\s+drops", "Ear Drops"),
    (r"tablets?", "Tablet"),
    (r"tab\b", "Tablet"),
    (r"capsules?", "Capsule"),
    (r"injections?", "Injection"),
    (r"suspension", "Suspension"),
    (r"syrup", "Syrup"),
    (r"inhaler", "Inhaler"),
    (r"patch", "Patch"),
    (r"gel", "Gel"),
    (r"cream", "Cream"),
    (r"ointment", "Ointment"),
    (r"lotion", "Lotion"),
    (r"powder", "Powder"),
    (r"spray", "Spray"),
    (r"solution", "Solution"),
    (r"respules?", "Respules"),
    (r"drops", "Drops"),
    (r"granules", "Granules"),
]
_TABLE_FORMS = [
    (re.compile(rf"\b(?:{pattern})\b", re.IGNORECASE), canonical)
    for pattern, canonical in _TABLE_FORM_PATTERNS
]
_FRAGMENT_NAMES = {
    "mg", "mcg", "ml", "iu", "tablet", "tablets", "capsule", "capsules",
    "syrup", "suspension", "injection", "cream", "gel", "drops",
}


def _extract_table_form(text: str) -> tuple[str | None, str]:
    for pattern, canonical in _TABLE_FORMS:
        match = pattern.search(text)
        if match:
            if canonical is None:
                words = re.sub(r"[-]+", " ", match.group(0)).split()
                words = [word.title() for word in words]
                if words[-1].lower().endswith("s"):
                    words[-1] = words[-1][:-1]
                canonical = " ".join(words)
            rest = (text[: match.start()] + " " + text[match.end():]).strip()
            return canonical, " ".join(rest.split())
    return None, text


def parse_listed_name(text: str) -> dict:
    """Parse one PIB-annexure table cell (generic name incl. form/strength).

    Single-ingredient rows split into name/strength/form. Combination
    rows (2+ strengths or `+` separators) stay opaque: the full
    ingredient-and-strength text is the generic_name and every strength
    token is also listed in `strength`, so no ingredient association is
    lost and nothing is split into invented ingredient records.
    """
    cleaned = " ".join(str(text or "").split()).strip(" .,-")
    if not cleaned:
        return {"error": "empty generic name"}
    if "|" in cleaned:
        return {"error": f"multi-column line (pipe-delimited) requires table-aware parsing: {text!r}"}
    form, rest = _extract_table_form(cleaned)
    rest = re.sub(r"\b(?:IP|BP|USP)\b", " ", rest)
    rest = re.sub(r"\b(?:w/v|w/w|v/v)\b", " ", rest, flags=re.IGNORECASE)
    strengths = [" ".join(m.group(0).split()) for m in _STRENGTH_RE.finditer(rest)]
    if _has_ambiguous_number(_STRENGTH_RE.sub(" ", rest)):
        return {"error": f"ambiguous strength (number without unit) in {text!r}"}
    if len(strengths) >= 2 or "+" in rest:
        name = re.sub(r"\s*\+\s*", " + ", rest)
    else:
        name = _STRENGTH_RE.sub(" ", rest)
    name = re.sub(r"\(\s*\)", " ", name)
    name = " ".join(name.split()).strip(" +/,.-()")
    if not name or not re.search(r"[A-Za-z]", name):
        return {"error": f"no medicine name found in {text!r}"}
    if len(name) < 3 or name.lower() in _FRAGMENT_NAMES:
        return {"error": f"name too short (possible wrapped-line fragment) in {text!r}"}
    if len(name) > 200:
        return {"error": f"generic name exceeds 200 characters in {text!r}"}
    return {
        "generic_name": name,
        "strength": ", ".join(strengths) if strengths else None,
        "dosage_form": form,
    }


def extract_pdf_pages(payload: bytes) -> list[str]:
    """Extract text page by page (page references matter for provenance)."""
    try:
        import pypdf
    except ImportError as exc:
        raise AdapterError("pypdf is required for .pdf input") from exc
    try:
        reader = pypdf.PdfReader(io.BytesIO(payload))
        return [(page.extract_text() or "") for page in reader.pages]
    except Exception as exc:
        raise AdapterError(f"PDF text extraction failed ({type(exc).__name__})") from exc


_PIB_ROW_RE = re.compile(r"^(\d{1,4})\s+(\d{1,4})\s+(.+)$")
_PIB_UNIT_ONLY_RE = re.compile(
    r"^(?:\d+(?:\.\d+)?\s*(?:'s|’s|ml|g|l|mdi|tablets?|capsules?|injections?|pack|packet|bottle|vial)\b.*|vial\b.*)$",
    re.IGNORECASE,
)
_PIB_UNIT_CONT_RE = re.compile(r"^(?:packet|pack|bottle|vial\b.*)$", re.IGNORECASE)
_PIB_HEADER_LINES = {"s. no. drug", "code", "generic name of item unit size"}
_PIB_FOOTER_PREFIX = "this information was given"
_PIB_TRAILING_UNIT_RE = re.compile(
    r"\s+(\d+(?:\.\d+)?\s*(?:'s|’s|ml|g|l|mdi|md)\b.*|vial\b.*)$", re.IGNORECASE
)


def _split_trailing_unit(text: str) -> tuple[str, str | None]:
    """Split a trailing pack-size segment off a single-line table row."""
    match = _PIB_TRAILING_UNIT_RE.search(text)
    if match and match.start() > 0:
        return text[: match.start()].strip(), match.group(1).strip()
    return text, None


def assemble_pib_table_pages(pages: list[str]) -> list[dict]:
    """Assemble PIB annexure table rows from per-page extracted text.

    Rows start with `<serial> <drug code> <generic name...>`; wrapped
    continuations join the name; a unit-size-only line (pack size) is
    captured separately and never appended to the generic name.
    """
    rows: list[dict] = []
    current: dict | None = None

    def flush() -> None:
        nonlocal current
        if current is not None:
            rows.append(current)
            current = None

    for page_index, page_text in enumerate(pages, start=1):
        for raw_line in (page_text or "").splitlines():
            line = " ".join(raw_line.split()).strip()
            if not line:
                continue
            lowered = line.lower()
            if lowered.startswith(_PIB_FOOTER_PREFIX):
                flush()
                break
            if lowered in _PIB_HEADER_LINES or lowered.startswith("s. no.") or lowered.startswith("generic name of item"):
                continue
            match = _PIB_ROW_RE.match(line)
            if match:
                flush()
                generic_text, unit_size = _split_trailing_unit(match.group(3).strip())
                current = {
                    "_table_generic": generic_text,
                    "serial": int(match.group(1)),
                    "drug_code": match.group(2),
                    "unit_size": unit_size,
                    "page": page_index,
                }
                continue
            if current is None:
                continue
            if current["_table_generic"].lower().endswith(" per"):
                # Wrapped strength denominator ("... per" + "2ml ..."):
                # the next line continues the name, it is not pack size.
                current["_table_generic"] = f"{current['_table_generic']} {line}"
            elif current["unit_size"] and (_PIB_UNIT_CONT_RE.match(line) or _PIB_UNIT_ONLY_RE.match(line)):
                current["unit_size"] = f"{current['unit_size']} {line}"
            elif _PIB_UNIT_ONLY_RE.match(line):
                current["unit_size"] = line
            else:
                current["_table_generic"] = f"{current['_table_generic']} {line}"
        flush()
    return rows


def _header_key(value) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").strip().lower())


def read_table_rows(data: bytes, suffix: str) -> list[dict]:
    """Read CSV/XLSX bytes into header-keyed row dicts (first sheet for XLSX)."""
    if suffix.lower() == ".xlsx":
        try:
            import openpyxl
        except ImportError as exc:
            raise AdapterError("openpyxl is required for .xlsx input") from exc
        workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheet = workbook.active
        rows = list(sheet.iter_rows(values_only=True))
        if not rows:
            return []
        headers = [_header_key(cell) for cell in rows[0]]
        return [
            {headers[i]: row[i] for i in range(min(len(headers), len(row)))}
            for row in rows[1:]
            if any(cell is not None and str(cell).strip() for cell in row)
        ]
    text = data.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        return []
    keymap = {_header_key(field): field for field in reader.fieldnames if field}
    return [{key: row.get(original) for key, original in keymap.items()} for row in reader]


def _first(row: dict, *keys):
    normalized = {_header_key(key): value for key, value in row.items()}
    for key in keys:
        value = normalized.get(_header_key(key))
        if value not in (None, ""):
            return value
    return None


class _Context:
    def __init__(self, *, path: Path, payload: bytes, operator: str, source_url: str,
                 effective_at: str | None, data_version: int | None, accessed_at: str,
                 extraction_run_id: str | None = None) -> None:
        self.path = path
        self.payload = payload
        self.source_hash = sha256_hex(payload)
        self.operator = operator
        self.source_url = source_url
        self.effective_at = effective_at
        self.data_version = data_version
        self.accessed_at = accessed_at
        # Phase 4.12 R4: one extraction run id per build() invocation.
        self.extraction_run_id = extraction_run_id or new_extraction_run_id()


class DocumentAdapter:
    """Base for operator-supplied document adapters. Subclasses set source_id."""

    source_id: str = ""

    def build(self, path, *, operator: str, licence_evidence: str | None = None,
              source_url: str | None = None, effective_at: str | None = None,
              data_version: int | None = None, accessed_at: str | None = None) -> AdapterResult:
        definition = get_source(self.source_id)
        result = AdapterResult()
        allowed, reason = eligibility(self.source_id, licence_evidence)
        file_path = Path(path)
        if not allowed:
            result.license_restricted.append(
                {"source_id": self.source_id, "file": str(file_path), "reason": reason}
            )
            return result
        url = (source_url or definition.homepage).strip()
        if not url.startswith("https://"):
            result.errors.append(
                {"file": str(file_path), "error": "a https source_url is required (pass --source-url)"}
            )
            return result
        try:
            payload = file_path.read_bytes()
        except OSError as exc:
            result.errors.append({"file": str(file_path), "error": f"cannot read file ({type(exc).__name__})"})
            return result
        ctx = _Context(
            path=file_path, payload=payload, operator=operator, source_url=url,
            effective_at=effective_at, data_version=data_version,
            accessed_at=accessed_at or date.today().isoformat(),
        )
        try:
            rows = self._rows(ctx)
        except AdapterError as exc:
            result.errors.append({"file": str(file_path), "error": str(exc)})
            return result
        seen: set[tuple[str, str, str]] = set()
        for index, row in enumerate(rows):
            try:
                outcome = self._record(row, ctx)
            except LicenseRestrictedError as exc:
                result.license_restricted.append(
                    {"index": index, "source_id": self.source_id, "reason": str(exc)}
                )
                continue
            except AdapterError as exc:
                result.errors.append({"index": index, "kind": "quarantine", "error": str(exc)})
                continue
            if isinstance(outcome, str):
                result.errors.append({"index": index, "kind": "quarantine", "error": outcome})
                continue
            key = self._dedupe_key(outcome, row)
            if key in seen:
                result.errors.append(
                    {"index": index, "kind": "quarantine", "error": "duplicate identity within file"}
                )
                continue
            seen.add(key)
            result.records.append(outcome)
        return result

    # -- subclass hooks ----------------------------------------------------
    def _rows(self, ctx: _Context) -> list[dict]:
        raise NotImplementedError

    def _record(self, row: dict, ctx: _Context) -> dict | str:
        raise NotImplementedError

    def _dedupe_key(self, outcome: dict, row: dict):
        """Within-file duplicate key. Default: medicine identity
        (generic, strength, form). Product-level sources override so
        distinct branded products sharing an identity are emitted as
        separate observations instead of quarantined (Phase 4.48)."""
        return (
            normalize_name(outcome["generic_name"]),
            strength_key(outcome.get("strength")),
            normalize_key(outcome.get("dosage_form")),
        )

    def _source(self, ctx: _Context, reference_identifier: str | None = None,
                original_text: str | None = None) -> dict:
        definition = get_source(self.source_id)
        source = {
            "title": f"{definition.display_name} - {ctx.path.name}",
            "url": ctx.source_url,
            "source_type": definition.source_type,
            "publisher": definition.publisher,
            "reference_identifier": reference_identifier,
            "data_version": ctx.data_version,
            "accessed_at": ctx.accessed_at,
            "jurisdiction": definition.jurisdiction,
            "source_hash": ctx.source_hash,
            "effective_at": ctx.effective_at,
            "submitted_by": ctx.operator,
            "licence_status": "unknown",
        }
        # Phase 4.12 R4: stamp future extractions with deterministic
        # provenance. The original row text is preserved losslessly;
        # canonicalization feeds only the row hash.
        source["extraction"] = build_extraction_provenance(
            source_id=self.source_id,
            document_sha256=ctx.source_hash,
            locator=reference_identifier,
            original_text=original_text or "",
            jurisdiction=definition.jurisdiction,
            extraction_run_id=ctx.extraction_run_id,
        )
        return source

    def _identity_record(self, ctx: _Context, parsed: dict, reference_identifier: str | None = None,
                         original_text: str | None = None) -> dict:
        definition = get_source(self.source_id)
        return {
            "generic_name": parsed["generic_name"],
            "strength": parsed.get("strength"),
            "dosage_form": parsed.get("dosage_form"),
            # Indian identity pipeline: non-IN sources keep their real
            # jurisdiction in provenance and the staging gate blocks
            # them from Indian identity staging (Phase 4.12 R7).
            "country_code": definition.jurisdiction if definition.jurisdiction in ("IN", "US", "GB", "EU") else "IN",
            "regulatory_status": "unknown",
            "brands": [],
            "ingredients": [],
            "sources": [self._source(ctx, reference_identifier,
                                     original_text or str(parsed.get("generic_name") or ""))],
            "claims": [],
        }


class PmbiCsvAdapter(DocumentAdapter):
    source_id = "pmbi_products"

    def _rows(self, ctx):
        if ctx.path.suffix.lower() == ".json":
            return _json_rows(ctx.payload)
        if ctx.path.suffix.lower() in (".csv", ".xlsx"):
            return read_table_rows(ctx.payload, ctx.path.suffix)
        raise AdapterError("PMBI adapter requires .csv/.xlsx/.json input (the PMBI product list file)")

    def _record(self, row, ctx):
        generic = _first(row, "genericname", "generic_name", "generic", "name", "medicine")
        if generic is None or not str(generic).strip():
            return "missing generic name"
        parsed = parse_generic_string(str(generic))
        if "error" in parsed:
            return parsed["error"]
        # MRP, unit size and group columns are deliberately not read into
        # any record: MediMind stores no prices, and group is not identity.
        ref = _first(row, "drugcode", "code", "drug_code")
        return self._identity_record(ctx, parsed, str(ref) if ref is not None else None,
                                     original_text=str(generic))


class _LineAdapter(DocumentAdapter):
    """Line-oriented annexure/price-list documents (PDF/TXT), plus CSV/JSON tables."""

    def _rows(self, ctx):
        suffix = ctx.path.suffix.lower()
        if suffix in (".csv", ".xlsx"):
            return read_table_rows(ctx.payload, suffix)
        if suffix == ".json":
            return _json_rows(ctx.payload)
        if suffix == ".pdf":
            text = extract_pdf_text(ctx.payload)
        elif suffix == ".txt":
            text = ctx.payload.decode("utf-8-sig", errors="replace")
        else:
            raise AdapterError(f"unsupported file extension {suffix or '(none)'}")
        rows = []
        for line in text.splitlines():
            cleaned = clean_list_line(line)
            if cleaned is None:
                continue
            rows.append({"_line": cleaned})
        return rows


def clean_list_line(line: str) -> str | None:
    cleaned = " ".join(str(line or "").split()).strip()
    cleaned = re.sub(r"^\d+\s*[.)]\s*", "", cleaned)
    if not cleaned:
        return None
    lowered = cleaned.lower()
    if any(lowered.startswith(prefix) for prefix in _HEADER_PREFIXES):
        return None
    if len(cleaned) < 3:
        return None
    return cleaned


class PibAnnexureAdapter(_LineAdapter):
    source_id = "pib_pmbjp"

    def _rows(self, ctx):
        if ctx.path.suffix.lower() == ".pdf":
            rows = assemble_pib_table_pages(extract_pdf_pages(ctx.payload))
            if rows:
                return rows
        return super()._rows(ctx)

    def _record(self, row, ctx):
        if "_table_generic" in row:
            parsed = parse_listed_name(row["_table_generic"])
            if "error" in parsed:
                return parsed["error"]
            reference = (
                f"PIB annexure p.{row['page']} S.No.{row['serial']} "
                f"DrugCode.{row['drug_code']}"
            )
            return self._identity_record(ctx, parsed, reference,
                                         original_text=str(row["_table_generic"]))
        if "_line" in row:
            parsed = parse_generic_string(row["_line"])
            if "error" in parsed:
                return parsed["error"]
            return self._identity_record(ctx, parsed, original_text=row["_line"])
        generic = _first(row, "genericname", "generic_name", "name", "medicine")
        if generic is None or not str(generic).strip():
            return "missing generic name"
        parsed = parse_generic_string(str(generic))
        if "error" in parsed:
            return parsed["error"]
        strength = _first(row, "strength")
        if strength and not parsed.get("strength"):
            parsed["strength"] = str(strength).strip()
        form = _first(row, "dosageform", "form", "dosage_form")
        if form and not parsed.get("dosage_form"):
            parsed["dosage_form"] = str(form).strip()
        return self._identity_record(ctx, parsed)


_PRICE_TAIL_RE = re.compile(r"\s*(?:₹|Rs\.?|INR)\s*\d+(?:\.\d{1,2})?\s*$", re.IGNORECASE)
_BARE_PRICE_TAIL_RE = re.compile(r"\s+\d+\.\d{2}\s*$")

# NPPA compendium table columns (merged by PDF text extraction):
#   Section | Medicines | Dosage form and strength | Unit/Pack | Ceiling Price | S.O. No. | Date
# A complete data line looks like:
#   1.1.1 Halothane Inhalation 1 ml 6.5 1499(E) 30.03.2022
# The tail (price + SO + date) must be stripped before identity parsing;
# otherwise the bare price number triggers the ambiguous-strength guard.
_NPPA_DATE_TAIL_RE = re.compile(r"\s+\d{2}\.\d{2}\.\d{4}\s*$")
_NPPA_SO_TAIL_RE = re.compile(r"\s+\d+\([A-Z]\)\s*$")
_NPPA_PRICE_TAIL_RE = re.compile(r"\s+\d+(?:\.\d+)?\s*$")
_NPPA_SECTION_PREFIX_RE = re.compile(r"^\d+(?:\.\d+)*\s+")
_NPPA_UNIT_TAIL_RE = re.compile(r"\s+(?:\d+\s*(?:ml|g|mg|mcg|IU|units?|tablets?|capsules?|each\s*pack))\s*$", re.IGNORECASE)


def _strip_nppa_tail(line: str) -> str:
    """Strip NPPA table tail columns (date, SO no., price, unit) from a line.

    Returns the identity portion: ``Medicine DosageForm Strength``.
    The unit/pack column is only stripped when it duplicates a strength
    already present or when a distinct strength token precedes it;
    otherwise it is kept (it may BE the strength, e.g. ``1 ml``).
    """
    prev = None
    cur = line
    # Strip date, then SO number, then price — in that order.
    cur = _NPPA_DATE_TAIL_RE.sub("", cur)
    cur = _NPPA_SO_TAIL_RE.sub("", cur)
    cur = _NPPA_PRICE_TAIL_RE.sub("", cur)
    # Strip a trailing unit/pack ONLY if a strength-like token remains.
    m = _NPPA_UNIT_TAIL_RE.search(cur)
    if m:
        head = cur[: m.start()]
        if _STRENGTH_RE.search(head):
            cur = head
    # Strip leading section number (e.g. "1.1.1 ").
    cur = _NPPA_SECTION_PREFIX_RE.sub("", cur)
    # Normalize strength ranges ("2-5%") so both bounds match the
    # strength regex; the dash would otherwise leave a bare number.
    cur = re.sub(r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)(\s*(?:%|mg|mcg|gm|g|ml|iu))", r"\1\3 - \2\3", cur, flags=re.IGNORECASE)
    return cur.strip()


def _is_nppa_continuation(line: str) -> bool:
    """True if a line is a wrapped continuation of the previous row.

    A continuation line does not start with a section number and does
    not end with the full NPPA tail (date). Data rows always carry the
    date; fragments do not.
    """
    if _NPPA_SECTION_PREFIX_RE.match(line):
        return False
    if _NPPA_DATE_TAIL_RE.search(line.strip()):
        return False
    return True


class NppaListAdapter(_LineAdapter):
    source_id = "nppa_prices"

    def _rows(self, ctx):
        suffix = ctx.path.suffix.lower()
        if suffix in (".csv", ".xlsx", ".json"):
            # Structured input: no line joining needed.
            return super()._rows(ctx)
        if suffix == ".pdf":
            # Phase 4.45: coordinate-aware extraction (PyMuPDF) recovers
            # page-break orphans via medicine-name carry-forward.
            # Falls back to flattened text when unavailable.
            from app.ingestion.nppa_layout import extract_nppa_coordinate_rows

            coordinate_rows = extract_nppa_coordinate_rows(ctx.payload)
            if coordinate_rows is not None:
                return coordinate_rows
        raw_rows = super()._rows(ctx)
        # Skip NPPA header fragments that survive generic cleaning:
        # column-header lines have no section number and no date, and
        # consist solely of header vocabulary.
        _header_vocab = {"nlem", "medicines", "dosage", "form", "strength",
                         "unit/pack", "size", "ceiling", "price", "s.o.", "no.",
                         "date", "of", "notification", "rs.", "section", "s.o"}
        filtered = []
        for row in raw_rows:
            line = row.get("_line", "")
            tokens = set(re.findall(r"[a-z.]+", line.lower()))
            if tokens and tokens <= _header_vocab and not _NPPA_SECTION_PREFIX_RE.match(line):
                continue
            if line.strip() in ("(Rs.)", "S.O. No.", "Date of notification"):
                continue
            filtered.append(row)
        # Join wrapped lines using row-completion state: accumulate
        # fragments until the accumulated row carries the trailing date
        # (complete row), then start a new row. This prevents a complete
        # row from absorbing the next medicine's name fragment.
        joined: list[dict] = []
        current: str | None = None
        for row in filtered:
            line = row.get("_line", "")
            if current is None:
                current = line
            elif _NPPA_DATE_TAIL_RE.search(current):
                # Previous row is complete; this line starts a new row.
                joined.append({"_line": current})
                current = line
            elif _NPPA_SECTION_PREFIX_RE.match(line):
                # A new section-numbered row begins; flush any pending
                # fragment accumulation (e.g. cover/disclaimer text or a
                # name-only row without price) as its own row.
                joined.append({"_line": current})
                current = line
            else:
                current = (current + " " + line).strip()
        if current is not None:
            joined.append({"_line": current})
        return joined

    def _record(self, row, ctx):
        if "_line" in row:
            hint = row.get("_outcome_hint")
            if hint in ("missing_identity", "no_name_fragment", "annotation"):
                # Coordinate-layout quarantine: preserve the observation
                # with its reason instead of guessing an identity.
                return f"{hint}: {row['_line'][:120]!r}"
            if hint in ("direct", "recovered"):
                # Coordinate rows carry the identity text directly.
                parsed = parse_generic_string(row["_line"])
                if "error" in parsed:
                    return parsed["error"]
                record = self._identity_record(ctx, parsed, original_text=row.get("_raw", row["_line"]))
                # Phase 4.46: persist layout provenance (page/outcome)
                # in the reusable extraction_meta column.
                record["sources"][0]["extraction_meta"] = {
                    "layout": "coordinate",
                    "page": row.get("_page"),
                    "outcome": hint,
                    "section": row.get("_section", ""),
                }
                return record
            # Prices are stripped and discarded; only identity text is kept.
            line = _strip_nppa_tail(row["_line"])
            if not line:
                return "missing formulation name (empty after NPPA tail strip)"
            parsed = parse_generic_string(line)
            if "error" in parsed:
                return parsed["error"]
            return self._identity_record(ctx, parsed, original_text=row["_line"])
        generic = _first(row, "formulation", "formulationname", "name", "genericname", "generic_name")
        if generic is None or not str(generic).strip():
            return "missing formulation name"
        parsed = parse_generic_string(str(generic))
        if "error" in parsed:
            return parsed["error"]
        strength = _first(row, "strength")
        if strength and not parsed.get("strength"):
            parsed["strength"] = str(strength).strip()
        form = _first(row, "dosageform", "form", "dosage_form")
        if form and not parsed.get("dosage_form"):
            parsed["dosage_form"] = str(form).strip()
        return self._identity_record(ctx, parsed)


_WHO_FORM_SUFFIXES = (
    "Powder for injection",
    "Inhalation (medical gas)",
    "Oral liquid",
    "Solid oral dosage form",
    "Inhalation",
    "Injection",
    "Tablet",
    "Capsule",
    "Syrup",
    "Suspension",
    "Cream",
    "Ointment",
    "Drops",
    "Powder",
    "Gel",
    "Patch",
    "Spray",
    "Solution",
)
_WHO_RANGE_RE = re.compile(
    r"(\d+(?:\.\d+)?\s*(?:%|mg|mcg|gm|g|ml|iu|micrograms?))\s+to\s+"
    r"(\d+(?:\.\d+)?\s*(?:%|mg|mcg|gm|g|ml|iu|micrograms?))",
    re.IGNORECASE,
)
_WHO_HEADING_RE = re.compile(r"^\d+(?:\.\d+)*\s+[A-Z]")
_WHO_SKIP_PREFIXES = (
    "for use in",
    "therapeutic alternatives",
    "who model list of essential medicines",
)


def _who_clean_medicine_name(text: str) -> str:
    name = text.strip()
    name = name.removeprefix("\uf06f").strip()
    name = re.sub(r"\s*\[[^\]]*\]\s*$", "", name)
    name = re.sub(r"\*+\s*$", "", name)
    # Wrapped-name fragments can leave a stray closing paren behind
    # (e.g. "indapamide)"); strip unbalanced trailing parens only.
    while name.count(")") > name.count("(") and name.endswith(")"):
        name = name[:-1].strip()
    return " ".join(name.split()).strip()


def _who_canonical_form(form_phrase: str) -> str:
    phrase = form_phrase.strip().rstrip(":").strip()
    lowered = phrase.lower()
    # Unambiguous parenthetical qualifiers.
    if "chewable" in lowered and "tablet" in lowered:
        return "Chewable Tablet"
    if "dispersible" in lowered and "tablet" in lowered:
        return "Dispersible Tablet"
    cleaned = re.sub(r"\([^)]*\)", " ", phrase)
    return " ".join(cleaned.split()).strip()


def _who_strengths_from_segment(segment: str) -> str | None:
    segment = segment.strip().rstrip(".").strip()
    if not segment:
        return None
    range_match = _WHO_RANGE_RE.search(segment)
    if range_match:
        return f"{range_match.group(1).strip()} - {range_match.group(2).strip()}"
    match = _STRENGTH_RE.search(segment)
    return match.group(0).strip() if match else None


def _who_is_formulation_line(line: str) -> bool:
    if ":" in line:
        head = line.split(":", 1)[0].strip()
        # Formulation heads are short phrases without sentence verbs.
        return 0 < len(head.split()) <= 6 and not head[0].islower()
    stripped = line.rstrip(".").strip()
    # Formulation phrases are capitalised ("Inhalation", "Tablet"); a
    # lowercase-initial line ending in a form word is a same-line
    # medicine name + form ("examplegel Inhalation."), handled by the
    # candidate-name branch, not a formulation of the previous medicine.
    return bool(stripped) and not stripped[0].islower() and any(
        stripped.endswith(s) for s in _WHO_FORM_SUFFIXES
    )


class WhoEmlAdapter(_LineAdapter):
    """WHO Model List of Essential Medicines (24th list, 2025).

    EML layout: medicine name on its own line (often with a private-use
    bullet glyph), followed by formulation lines "Form: strength;
    strength (salt notes) in presentation." wrapped across lines.
    Footnotes start with '*'; section headings are numbered or ALL-CAPS.
    Each strength segment becomes one identity observation; segments
    without a recognisable strength token keep strength=None rather
    than guessing. Jurisdiction is GLOBAL (never rewritten to IN).
    """

    source_id = "who_eml_2025"

    def _rows(self, ctx):
        suffix = ctx.path.suffix.lower()
        if suffix in (".csv", ".xlsx", ".json"):
            return super()._rows(ctx)
        if suffix == ".pdf":
            text = extract_pdf_text(ctx.payload)
        elif suffix == ".txt":
            text = ctx.payload.decode("utf-8-sig", errors="replace")
        else:
            raise AdapterError(f"unsupported file extension {suffix or '(none)'}")
        lines = [ln.strip() for ln in text.splitlines()]
        return self._parse_eml_lines(lines)

    def _parse_eml_lines(self, lines: list[str]) -> list[dict]:
        rows: list[dict] = []
        medicine: str | None = None
        in_footnote = False
        i = 0
        n = len(lines)

        def next_meaningful(idx: int) -> int:
            while idx < n and not lines[idx]:
                idx += 1
            return idx

        while i < n:
            line = lines[i]
            i += 1
            if not line:
                continue
            lowered = line.lower()
            if lowered.startswith(_WHO_SKIP_PREFIXES):
                continue
            if "who model list of essential medicines" in lowered:
                continue
            if _WHO_HEADING_RE.match(line):
                medicine = None
                in_footnote = False
                continue
            alpha = [c for c in line if c.isalpha()]
            if alpha and sum(c.isupper() for c in alpha) / len(alpha) > 0.8 and len(line) > 3:
                medicine = None
                in_footnote = False
                continue
            if line.startswith("- "):
                continue
            if line.startswith("*"):
                in_footnote = True
                continue
            if in_footnote:
                # Footnote prose continues until a heading (handled
                # above) or a short candidate medicine name whose next
                # line is a formulation.
                j = next_meaningful(i)
                candidate = _who_clean_medicine_name(line)
                if (
                    len(candidate.split()) <= 6
                    and candidate[:1].islower()
                    and j < n
                    and _who_is_formulation_line(lines[j])
                ):
                    in_footnote = False
                    medicine = candidate
                    i -= 1
                continue

            if _who_is_formulation_line(line):
                if medicine is None:
                    # Orphan formulation lines (continuation of a
                    # medicine whose name line was missed): quarantine.
                    rows.append({"_orphan": line})
                    continue
                block = line
                # Join wrapped formulation lines until sentence end.
                while not block.rstrip().endswith("."):
                    j = next_meaningful(i)
                    if j >= n:
                        break
                    nxt = lines[j]
                    if _WHO_HEADING_RE.match(nxt) or nxt.startswith("*"):
                        break
                    block = (block + " " + nxt).strip()
                    i = j + 1
                rows.extend(self._formulation_rows(medicine, block))
                continue

            # Candidate medicine name line.
            candidate = _who_clean_medicine_name(line)
            j = next_meaningful(i)
            # Same-line name + form ("isoflurane Inhalation.").
            stripped = candidate.rstrip(".").strip()
            same_line_form = None
            for suffix in _WHO_FORM_SUFFIXES:
                if stripped.endswith(suffix) and len(stripped) > len(suffix) + 2:
                    same_line_form = suffix
                    candidate = stripped[: -len(suffix)].strip()
                    break
            if same_line_form:
                medicine = _who_clean_medicine_name(candidate)
                rows.append({
                    "_generic": medicine,
                    "_form": _who_canonical_form(same_line_form),
                    "_strength": None,
                    "_raw": line,
                })
                continue
            # Same-line name + formulation with colon separator
            # ("examplemycin Powder for injection: 1 g."): the name is
            # lowercase-initial words, then a recognised form phrase.
            same_line_block = re.match(
                r"^((?:[a-z][\w\-]*\s+){0,3}[a-z][\w\-]*)\s+("
                + "|".join(re.escape(s) for s in sorted(_WHO_FORM_SUFFIXES, key=len, reverse=True))
                + r"):\s*(.+)$",
                candidate,
            )
            if same_line_block:
                medicine = _who_clean_medicine_name(same_line_block.group(1))
                block = f"{same_line_block.group(2)}: {same_line_block.group(3)}"
                while not block.rstrip().endswith("."):
                    j = next_meaningful(i)
                    if j >= n:
                        break
                    nxt = lines[j]
                    if _WHO_HEADING_RE.match(nxt) or nxt.startswith("*"):
                        break
                    block = (block + " " + nxt).strip()
                    i = j + 1
                rows.extend(self._formulation_rows(medicine, block))
                continue
            if (
                candidate
                and candidate[:1].islower()
                and len(candidate.split()) <= 8
                and j < n
                and _who_is_formulation_line(lines[j])
            ):
                medicine = candidate
                continue
            # Unclassified prose line: reset medicine context safely.
            medicine = None
        return rows

    def _formulation_rows(self, medicine: str, block: str) -> list[dict]:
        raw_block = f"{medicine} {block}"
        if ":" in block:
            form_phrase, rest = block.split(":", 1)
            form = _who_canonical_form(form_phrase)
            strengths: list[str | None] = []
            for segment in rest.split(";"):
                strengths.append(_who_strengths_from_segment(segment))
            if not strengths:
                strengths = [None]
        else:
            form = _who_canonical_form(block.rstrip("."))
            strengths = [None]
        return [
            {
                "_generic": medicine,
                "_form": form,
                "_strength": strength,
                "_raw": raw_block,
            }
            for strength in strengths
        ]

    def _record(self, row, ctx):
        if "_orphan" in row:
            return f"orphan formulation without medicine name: {row['_orphan'][:120]!r}"
        if "_generic" in row:
            name = row["_generic"]
            if len(name) < 3 or not re.search(r"[A-Za-z]", name):
                return f"invalid medicine name: {name!r}"
            parsed = {
                "generic_name": name,
                "strength": row.get("_strength"),
                "dosage_form": row.get("_form") or None,
            }
            record = self._identity_record(ctx, parsed, original_text=row.get("_raw", name))
            # WHO EML is GLOBAL: never rewrite to IN (Phase 4.46 Part A3).
            record["country_code"] = "GLOBAL"
            return record
        return self._line_record(row, ctx)

    def _line_record(self, row, ctx):
        # Fallback for structured rows (csv/json via super()._rows).
        generic = _first(row, "genericname", "generic_name", "generic", "name", "medicine")
        if generic is None or not str(generic).strip():
            return "missing generic name"
        parsed = parse_generic_string(str(generic))
        if "error" in parsed:
            return parsed["error"]
        record = self._identity_record(ctx, parsed, original_text=str(generic))
        record["country_code"] = "GLOBAL"
        return record



# Phase 4.47: HTML support for manufacturer catalogues/pages. Tables are
# extracted with the stdlib parser (script/style content excluded);
# a table only counts when its header row carries recognised catalogue
# column names, so layout/navigation tables never become records.
_HTML_RECOGNIZED_HEADERS = {
    "brand", "brands", "brandname", "genericname", "generic", "genericdescription",
    "molecule", "moleculedescription", "strength", "strengthtext",
    "dosageform", "dosage_form", "form", "formulation", "sku",
    "name", "medicine", "productdescription",
}


class _HtmlTableExtractor(HTMLParser):
    """Collect outermost tables as rows of cell texts (script/style skipped)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._depth = 0
        self._table: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
            return
        if self._skip:
            return
        if tag == "table":
            self._depth += 1
            if self._depth == 1:
                self._table = []
        elif self._depth == 1 and tag == "tr":
            self._row = []
        elif self._depth == 1 and tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag == "table" and self._depth:
            self._depth -= 1
            if self._depth == 0 and self._table is not None:
                self.tables.append(self._table)
                self._table = None
        elif self._depth == 1 and tag == "tr" and self._row is not None:
            if self._table is not None:
                self._table.append(self._row)
            self._row = None
        elif self._depth == 1 and tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None

    def handle_data(self, data):
        if not self._skip and self._cell is not None:
            self._cell.append(data)


def _html_table_rows(html_text: str) -> list[dict]:
    extractor = _HtmlTableExtractor()
    extractor.feed(html_text)
    extractor.close()
    rows: list[dict] = []
    for table in extractor.tables:
        if not table:
            continue
        headers = [_header_key(cell) for cell in table[0]]
        if not (set(headers) & _HTML_RECOGNIZED_HEADERS):
            continue
        if len([h for h in headers if h]) < 2:
            continue
        for cells in table[1:]:
            if not any(cells):
                continue
            row = {}
            for i, key in enumerate(headers):
                if key:
                    row[key] = cells[i] if i < len(cells) else ""
            rows.append(row)
    return rows


def _html_text_lines(html_text: str) -> list[str]:
    cleaned = re.sub(r"<(script|style)\b.*?</\1>", " ", html_text, flags=re.I | re.S)
    cleaned = re.sub(r"<(br|/p|/div|/li|/tr|/h[1-6])\b[^>]*>", "\n", cleaned, flags=re.I)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = _html_unescape(cleaned)
    return [line.strip() for line in cleaned.splitlines() if line.strip()]


_MD_BLOCK_RE = re.compile(
    r"MOLECULE:\s*(.+?)\s+FORM:\s*(.+?)\s+STRENGTH:\s*(.+?)\s+BUSINESS AREAS:",
    re.I | re.S,
)
_MD_BRAND_RE = re.compile(r"Heading\s+(.+?)\s+Description\s+Business:", re.I | re.S)


def _abbott_molecule_rows(html_text: str) -> list[dict]:
    """Abbott India A-Z catalogue entries: MOLECULE/FORM/STRENGTH text blocks."""
    flat = " ".join(_html_text_lines(html_text))
    rows = []
    for match in _MD_BLOCK_RE.finditer(flat):
        brand = ""
        before = flat[max(0, match.start() - 300): match.start()]
        brand_hits = list(_MD_BRAND_RE.finditer(before))
        if brand_hits:
            brand = " ".join(brand_hits[-1].group(1).split())
        rows.append({
            "brand": brand,
            "molecule": " ".join(match.group(1).split()),
            "dosage_form": " ".join(match.group(2).split()),
            "strength": " ".join(match.group(3).split()),
        })
    return rows


def _clean_brand_name(value: str) -> str:
    cleaned = " ".join(str(value or "").split()).strip(" ®™")
    cleaned = re.sub(r"\s*\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|iu|%)\s*$", "", cleaned, flags=re.I).strip()
    return cleaned[:120]


def _strip_trailing_form_abbrev(name: str) -> str:
    return re.sub(r"\s+(?:inj|injection|tab|tabs|cap|caps|syp)\.?$", "", name, flags=re.I).strip(" +,")


class ManufacturerDocumentAdapter(_LineAdapter):
    """Identity-only MAH product documents (Phase 4.46; HTML in 4.47).

    Operator-supplied manufacturer product lists/documents only; this
    adapter never fetches anything from the network. Line-oriented
    documents (PDF/TXT) go through `parse_generic_string`; CSV/XLSX/JSON
    tables and HTML catalogue tables read the generic-name column plus
    optional strength/form columns (supplementary only: used when the
    name cell itself carries neither; a strength cell that itself parses
    as full "Name strength" text is adopted as the identity source).
    HTML pages without recognised tables fall back to MOLECULE/FORM/
    STRENGTH text blocks, then to plain text lines. A row with neither
    a strength nor a recognised dosage form is quarantined: in
    unknown-layout documents a bare name is as likely a heading or
    company line as a medicine, and identity is never guessed. Brand
    names are captured only from explicit brand columns/headings.
    Emits zero claims. The medicine `manufacturer` is stamped from the
    registered publisher - the document's own MAH - never from row text.
    """

    def __init__(self, source_id: str):
        self.source_id = source_id

    def _rows(self, ctx):
        if ctx.path.suffix.lower() in (".html", ".htm"):
            text = ctx.payload.decode("utf-8-sig", errors="replace")
            rows = _html_table_rows(text)
            if rows:
                return rows
            # Phase 4.47: no prose-line fallback for HTML. Free-text page
            # lines (navigation, copyright, marketing prose) parse into
            # junk identities; only recognised tables and explicit
            # MOLECULE/FIELD blocks are identity evidence.
            return _abbott_molecule_rows(text)
        return super()._rows(ctx)

    def _record(self, row, ctx):
        definition = get_source(self.source_id)
        brand_clean = ""
        if "_line" in row:
            parsed = parse_generic_string(row["_line"])
            if "error" in parsed:
                return parsed["error"]
            layout = "line"
            original = row["_line"]
        else:
            # Identity-only: a claim-bearing row quarantines explicitly
            # rather than silently dropping its claims column.
            if _as_list(_first(row, "claims")):
                return ("manufacturer adapter is identity-only; "
                        "claim-bearing rows are not ingested")
            generic = _first(
                row, "genericname", "generic_name", "genericdescription",
                "generic", "molecule", "moleculedescription", "name", "medicine",
            )
            strength_cell = _first(row, "strength", "strengthtext")
            parsed = None
            if generic is not None and str(generic).strip():
                parsed = parse_generic_string(str(generic))
                if "error" in parsed:
                    return parsed["error"]
                if not parsed.get("strength") and strength_cell and str(strength_cell).strip():
                    # A strength cell carrying full "Name strength" text
                    # (Abbott THERAPY/dose lines) is the identity source;
                    # a bare strength value ("10 mg") stays a fallback.
                    alt = parse_generic_string(str(strength_cell))
                    if "error" not in alt and alt.get("strength"):
                        parsed = alt
                    elif len(str(strength_cell).strip()) > 60:
                        return ("overlong strength cell (composition paragraph, "
                                f"not a strength): {str(strength_cell)[:80]!r}")
                    else:
                        parsed["strength"] = str(strength_cell).strip()
            elif strength_cell is not None and str(strength_cell).strip():
                # No generic column: the strength cell itself carries the
                # identity (e.g. "Cefoperazone 250mg + Sulbactam 125mg Inj").
                # It must carry an actual strength; bare text cells in a
                # strength column are not medicine identities.
                parsed = parse_generic_string(str(strength_cell))
                if "error" in parsed:
                    return parsed["error"]
                if not parsed.get("strength"):
                    return ("strength cell carries no strength "
                            f"(not an identity source): {str(strength_cell)[:80]!r}")
            else:
                return "missing generic name"
            if not parsed.get("dosage_form"):
                form = _first(row, "dosageform", "dosage_form", "form", "formulation")
                if form and str(form).strip():
                    parsed["dosage_form"] = str(form).strip()
            if not parsed.get("dosage_form"):
                sku = _first(row, "sku")
                if sku:
                    sku_form, _rest = _extract_table_form(str(sku))
                    if sku_form:
                        parsed["dosage_form"] = sku_form
                        parsed["generic_name"] = _strip_trailing_form_abbrev(parsed["generic_name"])
            layout = "structured"
            original = str(generic) if generic is not None and str(generic).strip() else str(strength_cell)
            brand_raw = _first(row, "brand", "brandname", "brands")
            if brand_raw and str(brand_raw).strip():
                candidate = _clean_brand_name(str(brand_raw))
                # Brand captures spanning page junk (URLs, long headings
                # from neighbouring entries) are discarded, not staged.
                if candidate and "http" not in candidate.lower() and len(candidate) <= 60 \
                        and candidate.strip("()").lower() not in {"blank", "-", "na", "n/a", "none"}:
                    brand_clean = candidate
        # Placeholder cells in source tables ("(blank)" strengths etc.)
        # are missing data, never a medicine name. Parenthesised
        # descriptors ("(Device - insulin pen)") are not identities.
        generic_clean = parsed["generic_name"].strip().strip("()").lower()
        if generic_clean in {"", "blank", "-", "--", "na", "n/a", "none", "null", "nil"}:
            return f"placeholder generic name in source row: {original[:120]!r}"
        if parsed["generic_name"].strip().startswith("("):
            return f"non-identity descriptor as generic name: {original[:120]!r}"
        # Overlong cells (composition paragraphs parsed as names/forms)
        # quarantine explicitly instead of failing record validation.
        if len(parsed["generic_name"].strip()) > 200:
            return (f"generic name exceeds 200 characters "
                    f"(composition text, not a name): {original[:120]!r}")
        if parsed.get("dosage_form") and len(str(parsed["dosage_form"])) > 200:
            return (f"dosage form exceeds 200 characters "
                    f"in source row: {original[:120]!r}")
        if not parsed.get("strength") and not parsed.get("dosage_form"):
            # Bare observations stage only from structured rows carrying
            # an explicit brand column (official catalogue Brand|Molecule
            # tables whose source omits strengths): the brand+g molecule
            # pair is product evidence, recorded incomplete for review.
            # Bare names in any other layout remain quarantined.
            if not (layout == "structured" and brand_clean):
                return (
                    "manufacturer list row has neither strength nor dosage form "
                    f"(possible heading/company line): {original[:120]!r}"
                )
        record = self._identity_record(ctx, parsed, original_text=original)
        record["manufacturer"] = definition.publisher
        if brand_clean:
            record["brands"] = [brand_clean]
        record["sources"][0]["extraction_meta"] = {
            "layout": layout,
            "format": ctx.path.suffix.lower().lstrip("."),
            "manufacturer_source": self.source_id,
        }
        return record


class StructuredRecordAdapter(DocumentAdapter):
    """Operator-transcribed structured records for gated sources.

    Used for NLEM transcriptions, IPC/manufacturer documents supplied
    under licence, and other manually supplied datasets. Claims are
    transcribed values only; unsupported claim types (including any
    dosage type) quarantine the row with an explicit reason.
    """

    def __init__(self, source_id: str):
        self.source_id = source_id

    def _rows(self, ctx):
        if ctx.path.suffix.lower() == ".json":
            return _json_rows(ctx.payload)
        if ctx.path.suffix.lower() in (".csv", ".xlsx"):
            return read_table_rows(ctx.payload, ctx.path.suffix)
        raise AdapterError(
            "structured adapter requires .json/.csv/.xlsx input; "
            "PDF label text must be transcribed by the operator, never auto-extracted into claims"
        )

    def _record(self, row, ctx):
        definition = get_source(self.source_id)
        generic = _first(row, "genericname", "generic_name", "generic", "name", "medicine", "medicinename")
        if generic is None or not str(generic).strip():
            return "missing generic_name"
        claims = []
        for claim in _as_list(_first(row, "claims")):
            if not isinstance(claim, dict):
                return "claims must be objects with claim_type and text"
            claim_type = str(claim.get("claim_type") or "").strip().lower()
            if claim_type not in CLAIM_TYPES:
                return f"unsupported claim_type {claim_type!r} (dosage claims are never ingested)"
            if not str(claim.get("text") or "").strip():
                return "claim text is required"
            claims.append(
                {"claim_type": claim_type, "text": str(claim["text"]).strip(),
                 "source_index": 0, "jurisdiction": definition.jurisdiction}
            )
        brands_raw = _as_list(_first(row, "brands", "brandnames", "brand_names", "brand_name"))
        brands = [str(b).strip() for b in brands_raw if str(b).strip()] if isinstance(brands_raw, list) else []
        ingredients = []
        for item in _as_list(_first(row, "ingredients")):
            if isinstance(item, dict) and str(item.get("name") or "").strip():
                ingredients.append(
                    {"name": str(item["name"]).strip(),
                     "strength": _opt(item.get("strength"))}
                )
            elif isinstance(item, str) and item.strip():
                name, _, strength = item.partition("=")
                ingredients.append({"name": name.strip(), "strength": _opt(strength)})
        record = {
            "generic_name": str(generic).strip(),
            "manufacturer": _opt(_first(row, "manufacturer")),
            "strength": _opt(_first(row, "strength", "strengths", "strengthtext")),
            "dosage_form": _opt(_first(row, "dosageform", "dosage_form", "form", "forms")),
            "route": _opt(_first(row, "route", "routeofadministration", "route_of_admin")),
            "country_code": definition.jurisdiction if definition.jurisdiction in ("IN", "US", "GB", "EU") else "IN",
            "regulatory_status": _opt(_first(row, "regulatory_status")) or "unknown",
            "requires_prescription": _as_bool(_first(row, "requires_prescription")),
            "brands": brands,
            "ingredients": ingredients,
            "sources": [self._source(ctx, _opt(_first(row, "reference_identifier", "ref")),
                                     original_text=str(generic))],
            "claims": claims,
        }
        if self.source_id == "openfda_drugsfda":
            self._enrich_openfda(record, row, ctx)
        return record

    def _dedupe_key(self, outcome: dict, row: dict):
        # Phase 4.48: Drugs@FDA rows are product observations. Hundreds of
        # branded products share one (generic, strength, form) identity;
        # collapsing them at parse time (Phase 4.41) discarded the product
        # distinctions. Key on the artifact's per-observation row hash
        # when present; pipeline identity dedup still governs staging.
        if self.source_id == "openfda_drugsfda":
            artifact = row.get("source") if isinstance(row.get("source"), dict) else {}
            row_hash = artifact.get("source_row_hash")
            if row_hash:
                return ("openfda_row", row_hash)
            return (
                normalize_name(outcome["generic_name"]),
                strength_key(outcome.get("strength")),
                normalize_key(outcome.get("dosage_form")),
                normalize_key(_first(row, "brand_name", "brandname", "brands")),
                normalize_key(_opt(_first(row, "manufacturer"))),
                _opt(row.get("application_number")),
            )
        return super()._dedupe_key(outcome, row)

    def _enrich_openfda(self, record: dict, row: dict, ctx) -> None:
        """Preserve Drugs@FDA product-level distinctions (Phase 4.48).

        The 4.41 extraction artifact carries per-observation provenance
        (unique source_row_hash, document hash, extraction run, original
        brand|sponsor|strength|form|route text) plus application number,
        marketing status and the full ingredient list. Thread-local
        adapter defaults would otherwise collapse all of that to the
        generic name; instead the artifact values win (validator prefers
        explicit top-level provenance keys), the reference becomes a
        product-scoped application|brand locator, and the remaining
        product fields are stamped into extraction_meta.
        """
        artifact = row.get("source") if isinstance(row.get("source"), dict) else {}
        source = record["sources"][0]
        brand_text = str(row.get("brand_name") or "").strip()
        application = _opt(row.get("application_number"))
        # FDA assigns a product_number to each product under an
        # application (multiple strengths => multiple product numbers),
        # so application|product_number is the most precise stored
        # locator when the artifact carries it; the legacy
        # application|brand format is kept otherwise.
        product_number = _opt(row.get("product_number"))
        if application and product_number:
            reference = f"{application}|{product_number}"
        elif application and brand_text:
            reference = f"{application}|{brand_text[:90]}"
        elif application:
            reference = application
        else:
            reference = source.get("reference_identifier")
        if reference:
            source["reference_identifier"] = reference[:120]
        original_text = artifact.get("original_text") or (
            f"{brand_text or record['generic_name']} | {record.get('manufacturer') or ''} "
            f"| {record.get('strength') or ''} | {record.get('dosage_form') or ''} "
            f"| {record.get('route') or ''}"
        )
        source["original_text"] = str(original_text)[:8000]
        if artifact.get("title"):
            source["title"] = str(artifact["title"])
        if isinstance(artifact.get("url"), str) and artifact["url"].startswith("https://"):
            source["url"] = artifact["url"]
        for key in ("source_hash", "source_row_hash", "parser_name",
                    "parser_version", "extraction_run_id", "extracted_at",
                    "provenance_status"):
            if artifact.get(key):
                source[key] = artifact[key]
        meta = {
            "layout": "structured",
            "format": ctx.path.suffix.lower().lstrip("."),
        }
        for key, value in (
            ("application_number", application),
            ("product_number", product_number),
            ("brand_name", _opt(row.get("brand_name"))),
            ("manufacturer", record.get("manufacturer")),
            ("marketing_status", _opt(row.get("marketing_status"))),
            ("route", record.get("route")),
            ("ingredients", record.get("ingredients") or []),
        ):
            if value not in (None, "", []):
                meta[key] = value
        source["extraction_meta"] = meta


class CdscoManualFileAdapter(DocumentAdapter):
    """File wrapper around the existing manual CDSCO submission adapter."""

    source_id = "cdsco_manual"

    def _rows(self, ctx):
        return _json_rows(ctx.payload)

    def _record(self, row, ctx):
        result = CDSCOAdapter().build_record(row)
        # Stamp the supplied file's hash so provenance binds to exact bytes.
        if not result["sources"][0].get("source_hash"):
            result["sources"][0]["source_hash"] = ctx.source_hash
        return result


def _json_rows(payload: bytes) -> list[dict]:
    try:
        data = json.loads(payload.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise AdapterError("invalid JSON document") from exc
    if isinstance(data, dict) and isinstance(data.get("records"), list):
        data = data["records"]
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise AdapterError("JSON input must be a list of objects (or an object with a records list)")
    return data


def _as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        return [part for part in value.split(";") if part.strip()]
    return [value]


def _opt(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "1", "yes"):
        return True
    if isinstance(value, str) and value.strip().lower() in ("false", "0", "no"):
        return False
    return None


def build_adapter(source_id: str) -> DocumentAdapter:
    get_source(source_id)  # raises KeyError with known ids
    if source_id == "pib_pmbjp":
        return PibAnnexureAdapter()
    if source_id == "nppa_prices":
        return NppaListAdapter()
    if source_id == "pmbi_products":
        return PmbiCsvAdapter()
    if source_id == "cdsco_manual":
        return CdscoManualFileAdapter()
    if source_id == "who_eml_2025":
        return WhoEmlAdapter()
    if source_id in MANUFACTURER_SOURCE_IDS:
        return ManufacturerDocumentAdapter(source_id)
    return StructuredRecordAdapter(source_id)
