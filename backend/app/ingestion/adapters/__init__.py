"""Trusted-source adapters (Phase 2.2).

Adapters convert external label sources into raw ingestion records that
still pass through validation and human review. DailyMed is fetched
directly; CDSCO (no public API) arrives only as an attested manual
submission. See `docs/medicine-database.md`.
"""

from app.ingestion.adapters.base import AdapterError, AdapterResult, license_restricted_reason
from app.ingestion.adapters.cdsco import CDSCOAdapter, extract_pdf_text
from app.ingestion.adapters.dailymed import DailyMedAdapter

__all__ = [
    "AdapterError",
    "AdapterResult",
    "CDSCOAdapter",
    "DailyMedAdapter",
    "extract_pdf_text",
    "license_restricted_reason",
]
