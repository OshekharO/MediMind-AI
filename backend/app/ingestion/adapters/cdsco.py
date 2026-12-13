"""CDSCO (India) adapter: manual submission only (Phase 2.2).

CDSCO publishes no public API, so there is nothing to fetch. An operator
transcribes a CDSCO document (label/approval letter) into a submission
dict and this adapter shapes it into a raw ingestion record:

    {
      "generic_name": ...,            # required
      "document_title": ...,          # required
      "document_url": "https://...",  # required
      "submitted_by": ...,            # required (auditability)
      "licence_attestation": true,    # required: operator confirms the
                                      # document may be used as a source
      "manufacturer": ..., "strength": ..., "dosage_form": ..., "route": ...,
      "brands": [...], "ingredients": [{"name": ..., "strength": ...}],
      "claims": [{"claim_type": ..., "text": ...}],   # transcribed verbatim
      "accessed_at": "2026-12-12", "reference_identifier": ...,
      "pdf_bytes": b"...",            # optional attachment
    }

Claims are never auto-extracted from PDF text: the operator transcribes
them, and optional PDF text extraction (pypdf/PyPDF2, whichever is
installed) only proves the attachment is readable for the reviewer.
Every record is stamped jurisdiction IN and still enters the database as
pending_review for human verification.
"""

from datetime import date
from io import BytesIO

from app.ingestion.adapters.base import (
    AdapterError,
    AdapterResult,
    license_restricted_reason,
)

REQUIRED_FIELDS = (
    "generic_name",
    "document_title",
    "document_url",
    "submitted_by",
    "licence_attestation",
)

_OPTIONAL_FIELDS = ("manufacturer", "strength", "dosage_form", "route", "claims")


class LicenseRestrictedError(AdapterError):
    """The document's licence does not permit reuse as a source."""


def extract_pdf_text(data: bytes) -> str:
    """Extract text from PDF bytes with pypdf or PyPDF2, whichever exists."""
    reader_cls = None
    try:
        from pypdf import PdfReader

        reader_cls = PdfReader
    except ImportError:
        try:
            from PyPDF2 import PdfReader

            reader_cls = PdfReader
        except ImportError:
            reader_cls = None
    if reader_cls is None:
        raise AdapterError("no PDF library available (install pypdf to attach CDSCO PDFs)")
    try:
        reader = reader_cls(BytesIO(data))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception as exc:
        raise AdapterError(f"malformed PDF ({type(exc).__name__})") from exc


class CDSCOAdapter:
    """Shape operator-submitted CDSCO documents into raw ingestion records."""

    name = "CDSCO manual submission"
    jurisdiction = "IN"

    def build_records(self, submissions: list[dict]) -> AdapterResult:
        result = AdapterResult()
        for index, submission in enumerate(submissions):
            try:
                record = self.build_record(submission)
            except LicenseRestrictedError as exc:
                result.license_restricted.append(
                    {
                        "index": index,
                        "url": submission.get("document_url") if isinstance(submission, dict) else None,
                        "reason": str(exc),
                    }
                )
                continue
            except AdapterError as exc:
                result.errors.append({"index": index, "error": str(exc)})
                continue
            result.records.append(record)
            for field_name in _OPTIONAL_FIELDS:
                if not submission.get(field_name):
                    result.missing_fields.append({"index": index, "field": field_name})
        return result

    def build_record(self, submission: dict) -> dict:
        if not isinstance(submission, dict):
            raise AdapterError("submission must be an object")
        missing = [name for name in REQUIRED_FIELDS if not _present(submission.get(name))]
        if submission.get("licence_attestation") is not True and "licence_attestation" not in missing:
            missing.append("licence_attestation")
        if missing:
            raise AdapterError(f"submission missing required field(s): {', '.join(missing)}")

        document_url = str(submission["document_url"]).strip()
        reason = license_restricted_reason(document_url)
        if reason:
            raise LicenseRestrictedError(reason)

        pdf_bytes = submission.get("pdf_bytes")
        if pdf_bytes:
            # Readability proof for the reviewer only; claims below are the
            # operator's transcription, never text scraped from the PDF.
            extract_pdf_text(pdf_bytes)

        claims = []
        for claim in submission.get("claims") or []:
            if isinstance(claim, dict):
                claims.append(
                    {
                        "claim_type": claim.get("claim_type"),
                        "text": claim.get("text"),
                        "source_index": 0,
                        "jurisdiction": "IN",
                        # Operator-transcribed verbatim text (Phase 4.21
                        # classification); locator only if the operator
                        # supplied one — never invented here.
                        "evidence_classification": "manual_transcription",
                        "evidence_locator": _optional_str(claim.get("evidence_locator")),
                    }
                )

        return {
            "generic_name": str(submission["generic_name"]).strip(),
            "manufacturer": _optional_str(submission.get("manufacturer")),
            "strength": _optional_str(submission.get("strength")),
            "dosage_form": _optional_str(submission.get("dosage_form")),
            "route": _optional_str(submission.get("route")),
            "country_code": "IN",
            "regulatory_status": submission.get("regulatory_status") or "unknown",
            "requires_prescription": submission.get("requires_prescription"),
            "brands": submission.get("brands") or [],
            "ingredients": submission.get("ingredients") or [],
            "sources": [
                {
                    "title": str(submission["document_title"]).strip(),
                    "url": document_url,
                    "source_type": "regulator",
                    "publisher": "CDSCO",
                    "reference_identifier": _optional_str(submission.get("reference_identifier")),
                    "accessed_at": submission.get("accessed_at") or date.today().isoformat(),
                    "jurisdiction": "IN",
                    # Submission authority only. This is stored verbatim and
                    # is never copied to reviewer/verified fields: the
                    # attestation does not prove any transcribed claim is
                    # accurate, and claim/source verification stays separate.
                    "submitted_by": str(submission["submitted_by"]).strip(),
                    "source_hash": _optional_str(submission.get("source_hash")),
                    "effective_at": _optional_str(submission.get("effective_at")),
                }
            ],
            "claims": claims,
        }


def _present(value) -> bool:
    return value is not None and (not isinstance(value, str) or bool(value.strip()))


def _optional_str(value) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None
