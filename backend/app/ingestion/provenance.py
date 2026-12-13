"""Phase 4.12 R4: deterministic extraction provenance for future runs.

Every record produced by a document adapter from this phase onward is
stamped with a provenance block binding it to the exact source
document and to the exact parser that read it:

- `source_id` / `artifact_sha256`: the registered source and the full
  document SHA-256 (content identity; never a medicine-name hash).
- `parser_name` / `parser_version`: the adapter that produced the
  record. Parser upgrades are traceable; historical outputs that
  predate this module are marked `legacy_unavailable` instead of
  having versions or hashes invented retroactively.
- `extraction_schema_version`: shape of the provenance block itself.
- `locator`: page/sheet/row/serial reference preserved from the
  adapter (free-text today, e.g. "PIB annexure p.12 S.No.34 ...").
- `source_row_hash`: deterministic SHA-256 over a canonicalized
  payload (source_id, locator, canonical original text, jurisdiction).
  Canonicalization is explicit: Unicode NFC, whitespace runs collapsed
  to single spaces, stripped ends. The ORIGINAL row text is preserved
  losslessly alongside (`original_text`); canonicalization only feeds
  the hash, never mutates the preserved value.
- `extraction_run_id` / `extracted_at`: one run id per adapter build()
  invocation, timestamped at build time by the caller.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
import uuid
from datetime import datetime, timezone

PROVENANCE_SCHEMA_VERSION = "1.0"
PROVENANCE_STATUS_CURRENT = "current"
PROVENANCE_STATUS_LEGACY = "legacy_unavailable"

# Parser identity per registered source. Bump the version whenever the
# adapter's extraction behaviour changes; never rewrite a stamped
# historical version.
PARSER_VERSIONS: dict[str, tuple[str, str]] = {
    "pib_pmbjp": ("pib_annexure", "1.1.0"),
    "nppa_prices": ("nppa_list", "1.1.0"),
    "pmbi_products": ("pmbi_csv", "1.1.0"),
    "cdsco_manual": ("cdsco_manual_file", "1.1.0"),
    # Introduced in Phase 4.22 for the DailyMed pilot; the adapter itself
    # predates parser versioning, so this was its first declared version.
    # Bumped to 1.1.0 in Phase 4.23 when claims began carrying the
    # document SHA-256 + parser identity stamps (historical 1.0.0 source
    # stamps are never rewritten). Bumped to 1.2.0 in Phase 4.24 when
    # the bounded section-text cap rose 2000 -> 8000 characters.
    "dailymed_spl": ("dailymed_spl", "1.2.0"),
}
_DEFAULT_PARSER = ("structured_record", "1.1.0")


def parser_identity(source_id: str) -> tuple[str, str]:
    return PARSER_VERSIONS.get(source_id, _DEFAULT_PARSER)


def canonicalize_text(value: str) -> str:
    """Canonical form for hashing: NFC, collapsed whitespace, trimmed."""
    normalized = unicodedata.normalize("NFC", str(value or ""))
    return " ".join(normalized.split()).strip()


def source_row_hash(*, source_id: str, locator: str | None,
                    original_text: str, jurisdiction: str) -> str:
    """Deterministic hash of one source row (NOT of a medicine name).

    Stable across runs for identical canonical content; changes when
    the original text, locator, source, or jurisdiction changes.
    """
    payload = {
        "source_id": source_id,
        "locator": canonicalize_text(locator or ""),
        "original_text": canonicalize_text(original_text),
        "jurisdiction": jurisdiction,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def new_extraction_run_id() -> str:
    return str(uuid.uuid4())


def build_extraction_provenance(*, source_id: str, document_sha256: str,
                                locator: str | None, original_text: str,
                                jurisdiction: str, extraction_run_id: str,
                                extracted_at: str | None = None) -> dict:
    parser_name, parser_version = parser_identity(source_id)
    return {
        "provenance_schema_version": PROVENANCE_SCHEMA_VERSION,
        "provenance_status": PROVENANCE_STATUS_CURRENT,
        "source_id": source_id,
        "document_sha256": document_sha256,
        "parser_name": parser_name,
        "parser_version": parser_version,
        "extraction_schema_version": PROVENANCE_SCHEMA_VERSION,
        "locator": locator or "",
        "original_text": original_text,
        "source_row_hash": source_row_hash(
            source_id=source_id, locator=locator,
            original_text=original_text, jurisdiction=jurisdiction),
        "extraction_run_id": extraction_run_id,
        "extracted_at": extracted_at or datetime.now(timezone.utc).isoformat(),
        "jurisdiction": jurisdiction,
    }


def legacy_extraction_provenance(*, source_id: str,
                                 document_sha256: str | None = None,
                                 locator: str | None = None) -> dict:
    """Honest marker for pre-Phase-4.12 outputs.

    Parser version and per-row hash were never recorded for historical
    extractions; this block says so explicitly instead of inventing
    values after the fact.
    """
    return {
        "provenance_schema_version": PROVENANCE_SCHEMA_VERSION,
        "provenance_status": PROVENANCE_STATUS_LEGACY,
        "source_id": source_id,
        "document_sha256": document_sha256,
        "parser_name": None,
        "parser_version": None,
        "extraction_schema_version": None,
        "locator": locator or "",
        "original_text": None,
        "source_row_hash": None,
        "extraction_run_id": None,
        "extracted_at": None,
    }
