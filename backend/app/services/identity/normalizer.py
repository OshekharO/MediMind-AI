"""Identity normalization + authoritative reference identifiers (Phase 4.54).

Reuse the Phase 4.32 comparison primitives in
``app.admin.identity_matching`` (single source of truth for token and
strength-component semantics) and add:

- deterministic comparable-text synthesis for structured source rows
  whose evidence lives in ``extraction_meta`` instead of
  ``original_text`` (per-ingredient ``name strength`` pairs are the
  authoritative identity evidence for structured rows); and
- source-scoped ``reference_identifier`` derivation from STORED fields
  only — never inferred from a medicine name.

Reference-identifier semantics follow the authoritative publisher
documentation for each source family (researched 2026-12-15):

- ``openfda_drugsfda`` (US FDA, Drugs@FDA): ``application_number``
  (NDA/ANDA/BLA number reported by the labeler; OTC-monograph products
  carry the CFR citation instead) plus ``product_number``, which FDA
  assigns to each product under an application — multiple strengths
  under one application therefore have multiple product numbers.
  ``products[].active_ingredients[]`` carry per-ingredient
  ``name`` + ``strength``; ``sponsor_name`` is the applicant.
  https://open.fda.gov/apis/drug/drugsfda/ and the field reference
  https://open.fda.gov/fields/drugsfda.yaml
- ``dailymed_spl`` (US NLM DailyMed): the SPL SETID "uniquely
  identifies a group of versions of an SPL file" (version =
  ``spl_version``; the version-specific document id is ``spl_id``).
  https://dailymed.nlm.nih.gov/dailymed/app-support-mapping-files.cfm
  An NDC (labeler/product/package segments) identifies a listed
  product for a labeler; FDA states assignment of an NDC "does not in
  any way denote FDA approval of the product" — an NDC is a locator,
  never an approval claim.
  https://www.fda.gov/drugs/drug-approvals-and-databases/national-drug-code-directory
- ``cdsco_manual`` (IN, CDSCO): the Registration Certificate (Form 41,
  issued under Rule 27A) / import-licence number exists only when a
  manual submission stored it. https://cdsco.gov.in/opencms/opencms/en/Import-Registration
  This system never scrapes the SUGAM search UI for it.
- ``who_eml_2025`` (GLOBAL/WHO): the 24th Model List (2025) lists
  medicine + dosage form + strengths by section; inclusion is a
  model-list locator, never a national authorization.
  https://www.who.int/publications/i/item/B09474
- Document sources (PIB/NPPA/WHO/manufacturer catalogues): the stored
  title carries ``"{display name} - {filename}"`` and the stored
  original text carries the pinned row. A document locator derived
  from those stored fields (filename, plus the NPPA serial token when
  present) pinpoints the exact source document/row the evidence came
  from — the same locator style the PIB adapter already stores
  (``PIB annexure p.1 S.No.1 DrugCode.1``).

Every derived reference records HOW it was derived
(``reference_derivation``) so audit evidence never presents a derived
document locator as a publisher-issued registration number. Claims
are never identity evidence: SPL label sections map to claims by
LOINC in the DailyMed adapter (dosage section 34068-7 deliberately
unmapped); Drugs@FDA, EML, NPPA/PIB and manufacturer identity rows
carry no claims at all.
"""

import re

from app.admin.identity_matching import normalize_key, tokens  # noqa: F401

# extraction_meta keys that carry identity-bearing values, in fixed order.
_META_TEXT_KEYS = (
    "generic_name", "brand_name", "ingredients", "manufacturer",
    "format", "dosage_format", "dosage_form", "route", "route_of_admin",
    "strength", "strength_text", "layout", "application_number",
    "product_name", "name",
)

# Stored meta keys that act as the authoritative locator, per source
# family, in priority order. Values are only ever used when already
# stored on the row by its ingestion adapter.
_META_REFERENCE_KEYS: dict[str, tuple[str, ...]] = {
    "openfda_drugsfda": ("application_number", "product_number", "spl_set_id", "spl_id"),
    "dailymed_spl": ("setid", "spl_set_id", "spl_id", "setId"),
    "cdsco_manual": (
        "registration_certificate_no", "registration_certificate_number",
        "import_licence_no", "import_license_no", "licence_number",
        "license_number", "reference_identifier",
    ),
}

# Generic fallbacks for any other source family (stored values only).
_GENERIC_REFERENCE_KEYS = (
    "application_number", "setid", "spl_set_id",
    "registration_certificate_no", "registration_certificate_number",
    "drug_code", "reference_identifier", "rxcui",
)

_FILENAME_RE = re.compile(r"[^\s/\\]+\.(?:pdf|html?|csv|xlsx?|json|xml|txt)$", re.IGNORECASE)
_SERIAL_RE = re.compile(r"^(\d+(?:\.\d+)*)\s+\S")


def _meta_value_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict):
                name = item.get("name") or item.get("generic_name") or ""
                strength = item.get("strength") or ""
                parts.append(_meta_value_text(
                    " ".join(str(p) for p in (name, strength) if p)))
            else:
                parts.append(str(item))
        return " ".join(p for p in parts if p)
    if isinstance(value, dict):
        return " ".join(str(v) for v in value.values() if v is not None)
    return str(value)


def ingredient_pairs(source: dict) -> list[tuple[str, str | None]]:
    """Stored per-ingredient ``(name, strength)`` pairs from meta.

    For Drugs@FDA rows these are FDA's ``active_ingredients`` entries —
    the authoritative identity evidence for combination products,
    where the flattened ``original_text`` carries only the first
    ingredient's strength. Returns ``[]`` when no structured
    ingredient list is stored.
    """
    meta = source.get("extraction_meta")
    if not isinstance(meta, dict):
        return []
    raw = meta.get("ingredients")
    pairs: list[tuple[str, str | None]] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                name = str(item.get("name") or item.get("generic_name") or "").strip()
                strength = str(item.get("strength") or "").strip() or None
            else:
                name, _, strength = str(item).partition("=")
                name, strength = name.strip(), (strength.strip() or None)
            if name:
                pairs.append((name, strength))
    return pairs


def synthesize_source_text(source: dict) -> str:
    """Deterministic comparable text for one source row.

    The pinned ``original_text`` comes first. Structured ingredient
    pairs from ``extraction_meta`` are appended (``"NAME strength"``
    per ingredient) unless the pair is already contiguously present in
    the original text — flattened pipe-format rows (brand | sponsor |
    first-ingredient strength | form | route) therefore still gain
    the generic ingredient names and the remaining combination
    strengths that ``original_text`` alone drops. Rows without pinned
    text render their identity-bearing meta values in fixed key order.
    Never invents values: only stored fields are rendered.
    """
    original = str(source.get("original_text") or "").strip()
    parts: list[str] = []
    if original:
        parts.append(original)
        original_key = normalize_key(original)
        for name, strength in ingredient_pairs(source):
            chunk = f"{name} {strength}".strip() if strength else name
            if chunk and normalize_key(chunk) not in original_key:
                parts.append(chunk)
        return " | ".join(parts)
    meta = source.get("extraction_meta")
    if isinstance(meta, dict) and meta:
        for key in _META_TEXT_KEYS:
            text = _meta_value_text(meta.get(key))
            if text.strip():
                parts.append(text.strip())
        for key in sorted(meta):
            if key in _META_TEXT_KEYS:
                continue
            value = meta.get(key)
            if isinstance(value, (str, int, float)) and str(value).strip():
                parts.append(str(value).strip())
    for field in ("title", "publisher"):
        text = str(source.get(field) or "").strip()
        if text:
            parts.append(text)
    return " | ".join(parts)


def _meta_identifier(source: dict) -> tuple[str | None, str | None]:
    """Authoritative locator from stored structured meta, if any."""
    meta = source.get("extraction_meta")
    if not isinstance(meta, dict) or not meta:
        return None, None
    source_id = str(source.get("source_id") or "")
    keys = _META_REFERENCE_KEYS.get(source_id, _GENERIC_REFERENCE_KEYS)
    application = str(meta.get("application_number") or "").strip() or None
    if source_id == "openfda_drugsfda" and application:
        product_number = str(meta.get("product_number") or "").strip() or None
        if product_number:
            return (f"{application}|{product_number}",
                    "extraction_meta:application_number+product_number")
        return application, "extraction_meta:application_number"
    for key in keys:
        value = str(meta.get(key) or "").strip()
        if value:
            return value, f"extraction_meta:{key}"
    return None, None


def _document_locator(source: dict) -> tuple[str | None, str | None]:
    """Document-level locator from the stored title filename.

    Stored titles follow ``"{display name} - {filename}"`` (stamped by
    the document adapters). The NPPA serial token leading the pinned
    row text (e.g. ``"4.1 Benzoyl peroxide ..."``) is appended when
    present, mirroring the PIB ``S.No.`` locator style. Returns
    ``(None, None)`` when the stored title carries no filename — a
    locator is never composed from a medicine name.
    """
    title = str(source.get("title") or "").strip()
    filename = None
    if " - " in title:
        tail = title.rsplit(" - ", 1)[-1].strip()
        if _FILENAME_RE.search(tail):
            filename = tail
    if filename is None:
        return None, None
    if str(source.get("source_id") or "") == "nppa_prices":
        serial = _SERIAL_RE.match(str(source.get("original_text") or "").strip())
        if serial:
            return f"{filename} S.No. {serial.group(1)}", "document_locator:title_filename+serial"
    return filename, "document_locator:title_filename"


def reference_identifier_for_source(source: dict) -> tuple[str | None, str | None]:
    """Authoritative reference identifier + how it was obtained.

    Priority: (1) the stored ``reference_identifier`` column;
    (2) a source-scoped structured-meta identifier (Drugs@FDA
    application/product number, DailyMed SETID, CDSCO certificate
    number when manually stored); (3) a document locator derived from
    the stored title filename (plus NPPA serial when stored).
    Returns ``(None, None)`` when the row carries none of these —
    bare name-only rows stay without a reference and are never
    assigned an invented one.
    """
    stored = str(source.get("reference_identifier") or "").strip()
    if stored:
        return stored, "stored_reference_identifier"
    reference, derivation = _meta_identifier(source)
    if reference:
        return reference, derivation
    return _document_locator(source)


def reference_fallback(source: dict) -> str | None:
    """Stored reference identifier, else structured-meta identifier."""
    reference, _derivation = reference_identifier_for_source(source)
    return reference


def has_structured_evidence(source: dict) -> bool:
    meta = source.get("extraction_meta")
    return isinstance(meta, dict) and bool(meta)
