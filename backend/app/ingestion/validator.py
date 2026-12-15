"""Validation of raw ingestion records into StagedMedicine objects.

Validation collects every problem it finds (for reviewer visibility)
instead of failing fast. A record with any error is rejected whole.
Verification flags in the payload are deliberately ignored: imported
records always enter as pending_review and unverified, and unsupported
claim types (including any dosage claim) are rejected.
"""

import re
from datetime import date, datetime

from app.ingestion.provenance import canonicalize_text
from app.models import (
    CLAIM_TYPES,
    EVIDENCE_CLASSIFICATIONS,
    JURISDICTIONS,
    LICENCE_STATUSES,
    REGULATORY_STATUSES,
    SOURCE_TYPES,
    ClaimRecord,
    IngredientRecord,
    MedicineRecord,
    SourceRecord,
    StagedMedicine,
)

_MAX_NAME = 200
# Phase 4.24: bounded claim/evidence text. Raised from 2000 so a full
# SPL section (e.g. ibuprofen adverse reactions, 4208 chars in the
# stored pilot document) can be carried without silent truncation;
# still a hard bound, never unbounded ingestion.
_MAX_TEXT = 8000
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _is_blank(value) -> bool:
    return not isinstance(value, str) or not value.strip()


def _optional_text(raw: dict, key: str, errors: list[str], label: str, max_len: int = _MAX_NAME) -> str | None:
    value = raw.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or len(value.strip()) > max_len:
        errors.append(f"{label} must be text of at most {max_len} characters")
        return None
    return value.strip() or None


def _claim_document_sha256(item: dict, errors: list[str], index: int) -> str | None:
    value = item.get("document_sha256")
    if value is None:
        return None
    if isinstance(value, str) and _SHA256_RE.match(value.strip().lower()):
        return value.strip().lower()
    errors.append(f"claims[{index}].document_sha256 must be a 64-character hex SHA-256")
    return None


def _claim_evidence_classification(item: dict, errors: list[str], index: int) -> str | None:
    value = item.get("evidence_classification")
    if value is None:
        return None
    if value in EVIDENCE_CLASSIFICATIONS:
        return value
    errors.append(
        f"claims[{index}].evidence_classification {value!r} is not supported "
        f"(allowed: {', '.join(EVIDENCE_CLASSIFICATIONS)})"
    )
    return None


def _jurisdiction(value, errors: list[str], label: str, default: str | None) -> str | None:
    """Resolve a jurisdiction code, defaulting when absent.

    Only JURISDICTIONS are storable (the Phase 2.2 schema enforces the same
    set), so an unsupported explicit value, or a default that is itself
    unsupported, is a validation error rather than a silent rewrite.
    """
    if value is None:
        resolved = default
    elif isinstance(value, str):
        resolved = value.strip().upper()
    else:
        resolved = None
    if resolved not in JURISDICTIONS:
        errors.append(f"{label} must be one of {', '.join(JURISDICTIONS)}")
        return default if default in JURISDICTIONS else None
    return resolved


def _valid_accessed_at(value: str) -> bool:
    try:
        datetime.fromisoformat(value)
        return True
    except ValueError:
        try:
            date.fromisoformat(value)
            return True
        except ValueError:
            return False


def _iso_date(value) -> str | None:
    """Normalize an ISO date/datetime string to a plain ISO date, or None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    try:
        return datetime.fromisoformat(text).date().isoformat()
    except ValueError:
        pass
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def validate_record(raw) -> tuple[StagedMedicine | None, list[str]]:
    errors: list[str] = []
    if not isinstance(raw, dict):
        return None, ["record must be an object"]

    generic_name = raw.get("generic_name")
    if _is_blank(generic_name) or len(generic_name.strip()) > _MAX_NAME:
        errors.append("generic_name is required (text, at most 200 characters)")
        generic_name = ""

    country_code = raw.get("country_code", "IN")
    # Phase 4.28: the medicine jurisdiction must be a known jurisdiction
    # (models.JURISDICTIONS, incl. GLOBAL per migration 23). Unknown codes
    # fail closed here rather than at the database check constraint;
    # jurisdiction is never silently rewritten to force a match elsewhere.
    if isinstance(country_code, str) and country_code.strip().upper() in JURISDICTIONS:
        country_code = country_code.strip().upper()
    else:
        errors.append(f"country_code must be one of {', '.join(JURISDICTIONS)}")
        country_code = "IN"

    regulatory_status = raw.get("regulatory_status", "unknown")
    if regulatory_status not in REGULATORY_STATUSES:
        errors.append(f"regulatory_status must be one of {', '.join(REGULATORY_STATUSES)}")
        regulatory_status = "unknown"

    requires_prescription = raw.get("requires_prescription")
    if requires_prescription is not None and not isinstance(requires_prescription, bool):
        errors.append("requires_prescription must be true or false")
        requires_prescription = None

    manufacturer = _optional_text(raw, "manufacturer", errors, "manufacturer")
    strength = _optional_text(raw, "strength", errors, "strength")
    dosage_form = _optional_text(raw, "dosage_form", errors, "dosage_form")
    route = _optional_text(raw, "route", errors, "route")
    description = _optional_text(raw, "description", errors, "description", _MAX_TEXT)

    brands: list[str] = []
    raw_brands = raw.get("brands", [])
    if not isinstance(raw_brands, list):
        errors.append("brands must be a list of names")
    else:
        for index, brand in enumerate(raw_brands):
            if _is_blank(brand) or len(brand.strip()) > 120:
                errors.append(f"brands[{index}] must be a non-blank name")
            else:
                brands.append(brand.strip())

    ingredients: list[IngredientRecord] = []
    raw_ingredients = raw.get("ingredients", [])
    if not isinstance(raw_ingredients, list):
        errors.append("ingredients must be a list")
    else:
        for index, item in enumerate(raw_ingredients):
            if not isinstance(item, dict) or _is_blank(item.get("name")):
                errors.append(f"ingredients[{index}].name is required")
                continue
            ingredients.append(
                IngredientRecord(
                    name=item["name"].strip(),
                    strength_text=_optional_text(item, "strength", errors, f"ingredients[{index}].strength"),
                    cas_number=_optional_text(item, "cas_number", errors, f"ingredients[{index}].cas_number", 30),
                )
            )

    sources: list[SourceRecord] = []
    raw_sources = raw.get("sources", [])
    if not isinstance(raw_sources, list) or not raw_sources:
        errors.append("at least one source is required")
    else:
        for index, item in enumerate(raw_sources):
            if not isinstance(item, dict):
                errors.append(f"sources[{index}] must be an object")
                continue
            title = item.get("title")
            if _is_blank(title):
                errors.append(f"sources[{index}].title is required")
                title = ""
            url = item.get("url")
            if not (isinstance(url, str) and url.strip().startswith("https://")):
                errors.append(f"sources[{index}].url must be an https URL")
                url = ""
            source_type = item.get("source_type", "other_verified")
            if source_type not in SOURCE_TYPES:
                errors.append(f"sources[{index}].source_type is not supported")
                source_type = "other_verified"
            data_version = item.get("data_version")
            if data_version is not None and not (isinstance(data_version, int) and data_version >= 1):
                errors.append(f"sources[{index}].data_version must be a positive integer")
                data_version = None
            accessed_at = item.get("accessed_at")
            if accessed_at is not None and not (isinstance(accessed_at, str) and _valid_accessed_at(accessed_at.strip())):
                errors.append(f"sources[{index}].accessed_at must be an ISO date or datetime")
                accessed_at = None
            jurisdiction = _jurisdiction(
                item.get("jurisdiction"), errors, f"sources[{index}].jurisdiction", country_code
            )
            source_hash = item.get("source_hash")
            if source_hash is not None:
                if isinstance(source_hash, str) and _SHA256_RE.match(source_hash.strip().lower()):
                    source_hash = source_hash.strip().lower()
                else:
                    errors.append(f"sources[{index}].source_hash must be a 64-character hex SHA-256")
                    source_hash = None
            effective_at = item.get("effective_at")
            if effective_at is not None:
                effective_at = _iso_date(effective_at)
                if effective_at is None:
                    errors.append(f"sources[{index}].effective_at must be an ISO date or datetime")
            licence_status = item.get("licence_status", "unknown")
            if licence_status not in LICENCE_STATUSES:
                errors.append(f"sources[{index}].licence_status must be one of {', '.join(LICENCE_STATUSES)}")
                licence_status = "unknown"
            # Phase 4.21: persisted extraction provenance. Adapters stamp
            # an `extraction` block (provenance.py); explicit top-level
            # item keys win when present. Absent stays absent (NULL/legacy).
            extraction = item.get("extraction") if isinstance(item.get("extraction"), dict) else {}

            def _prov(key, top_key=None):
                return item.get(top_key or key, extraction.get(key))

            prov_source_id = _prov("source_id")
            prov_hash = _prov("source_row_hash")
            if prov_hash is not None:
                if isinstance(prov_hash, str) and _SHA256_RE.match(prov_hash.strip().lower()):
                    prov_hash = prov_hash.strip().lower()
                else:
                    errors.append(f"sources[{index}].source_row_hash must be a 64-character hex SHA-256")
                    prov_hash = None
            prov_original = _prov("original_text")
            if prov_original is not None and (not isinstance(prov_original, str) or len(prov_original) > _MAX_TEXT):
                errors.append(f"sources[{index}].original_text must be text of at most {_MAX_TEXT} characters")
                prov_original = None
            elif isinstance(prov_original, str):
                prov_original = prov_original.strip() or None
            prov_extracted_at = _prov("extracted_at")
            if prov_extracted_at is not None and not (
                isinstance(prov_extracted_at, str) and _valid_accessed_at(prov_extracted_at.strip())
            ):
                errors.append(f"sources[{index}].extracted_at must be an ISO date or datetime")
                prov_extracted_at = None
            elif isinstance(prov_extracted_at, str):
                prov_extracted_at = prov_extracted_at.strip()
            prov_status = _prov("provenance_status") or (
                "current" if extraction and extraction.get("source_row_hash") else "legacy_unavailable"
            )
            if prov_status not in ("current", "legacy_unavailable", "replayed_backfill"):
                errors.append(f"sources[{index}].provenance_status is not supported")
                prov_status = "legacy_unavailable"
            prov_normalized = _prov("normalized_text")
            if prov_normalized is None and prov_original:
                prov_normalized = canonicalize_text(prov_original)
            sources.append(
                SourceRecord(
                    title=title.strip() if isinstance(title, str) else "",
                    url=url.strip() if isinstance(url, str) else "",
                    source_type=source_type,
                    publisher=_optional_text(item, "publisher", errors, f"sources[{index}].publisher"),
                    reference_identifier=_optional_text(
                        item, "reference_identifier", errors, f"sources[{index}].reference_identifier", 120
                    ),
                    data_version=data_version,
                    accessed_at=accessed_at.strip() if isinstance(accessed_at, str) else None,
                    is_verified=False,
                    jurisdiction=jurisdiction,
                    source_hash=source_hash,
                    effective_at=effective_at,
                    submitted_by=_optional_text(item, "submitted_by", errors, f"sources[{index}].submitted_by"),
                    licence_status=licence_status,
                    source_id=prov_source_id if isinstance(prov_source_id, str) and prov_source_id.strip() else None,
                    artifact_id=_optional_text(item, "artifact_id", errors, f"sources[{index}].artifact_id", 36),
                    parser_name=_prov("parser_name") if isinstance(_prov("parser_name"), str) else None,
                    parser_version=_prov("parser_version") if isinstance(_prov("parser_version"), str) else None,
                    extraction_run_id=_prov("extraction_run_id") if isinstance(_prov("extraction_run_id"), str) else None,
                    ingestion_run_id=_optional_text(item, "ingestion_run_id", errors, f"sources[{index}].ingestion_run_id", 36),
                    source_row_hash=prov_hash,
                    original_text=prov_original,
                    normalized_text=prov_normalized if isinstance(prov_normalized, str) else None,
                    extracted_at=prov_extracted_at,
                    licence_decision_id=_optional_text(item, "licence_decision_id", errors, f"sources[{index}].licence_decision_id", 36),
                    provenance_schema_version=_prov("provenance_schema_version") if isinstance(_prov("provenance_schema_version"), str) else None,
                    provenance_status=prov_status,
                    extraction_meta=item.get("extraction_meta") if isinstance(item.get("extraction_meta"), dict) else None,
                )
            )

    claims: list[ClaimRecord] = []
    raw_claims = raw.get("claims", [])
    if not isinstance(raw_claims, list):
        errors.append("claims must be a list")
    else:
        for index, item in enumerate(raw_claims):
            if not isinstance(item, dict):
                errors.append(f"claims[{index}] must be an object")
                continue
            claim_type = item.get("claim_type")
            if claim_type not in CLAIM_TYPES:
                errors.append(
                    f"claims[{index}].claim_type {claim_type!r} is not supported "
                    f"(allowed: {', '.join(CLAIM_TYPES)})"
                )
                continue
            text = item.get("text")
            if _is_blank(text) or len(text.strip()) > _MAX_TEXT:
                errors.append(f"claims[{index}].text is required (at most {_MAX_TEXT} characters)")
                continue
            source_index = item.get("source_index", 0)
            if not (isinstance(source_index, int) and 0 <= source_index < max(len(sources), 1)):
                errors.append(f"claims[{index}].source_index does not reference a source")
                continue
            source_jurisdiction = sources[source_index].jurisdiction if source_index < len(sources) else None
            claim_jurisdiction = _jurisdiction(
                item.get("jurisdiction"), errors, f"claims[{index}].jurisdiction", source_jurisdiction
            )
            claims.append(
                ClaimRecord(
                    claim_type=claim_type,
                    claim_text=text.strip(),
                    source_index=source_index,
                    is_verified=False,
                    jurisdiction=claim_jurisdiction,
                    evidence_locator=_optional_text(
                        item, "evidence_locator", errors, f"claims[{index}].evidence_locator", 500
                    ),
                    document_sha256=_claim_document_sha256(item, errors, index),
                    parser_name=_optional_text(item, "parser_name", errors, f"claims[{index}].parser_name", 120),
                    parser_version=_optional_text(item, "parser_version", errors, f"claims[{index}].parser_version", 120),
                    extraction_run_id=_optional_text(item, "extraction_run_id", errors, f"claims[{index}].extraction_run_id", 120),
                    evidence_classification=_claim_evidence_classification(item, errors, index),
                )
            )

    if errors:
        return None, errors

    return (
        StagedMedicine(
            medicine=MedicineRecord(
                generic_name=generic_name.strip(),
                manufacturer=manufacturer,
                strength_text=strength,
                dosage_form=dosage_form,
                route_of_admin=route,
                country_code=country_code,
                regulatory_status=regulatory_status,
                requires_prescription=requires_prescription,
                description=description,
                brand_names=tuple(brands),
                ingredients=tuple(ingredients),
            ),
            sources=tuple(sources),
            claims=tuple(claims),
        ),
        [],
    )
