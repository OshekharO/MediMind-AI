"""Shared adapter plumbing for trusted medicine sources (Phase 2.2).

An adapter turns one external source into raw record dicts in the same
shape `app.ingestion.parser` produces, plus structured reports of what it
could not do: download failures (`errors`), sources refused on licence
grounds (`license_restricted`), and optional fields a document lacked
(`missing_fields`). Adapters never verify or publish anything; every
record they emit still goes through the validator and enters the database
as pending_review.
"""

from dataclasses import dataclass, field
from urllib.parse import urlparse


class AdapterError(Exception):
    """A document could not be fetched or parsed. Never fatal to a run."""


# Hosts whose label text is manufacturer copyright and must not be bulk
# reused without a licence (UK emc SmPC/PILs are the Phase 2.2 example).
LICENSE_RESTRICTED_HOSTS = ("medicines.org.uk",)


@dataclass
class AdapterResult:
    records: list[dict] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    license_restricted: list[dict] = field(default_factory=list)
    missing_fields: list[dict] = field(default_factory=list)


def license_restricted_reason(url: str) -> str | None:
    """Return why a URL's host may not be reused, or None when it may."""
    host = (urlparse(url or "").hostname or "").lower()
    for restricted in LICENSE_RESTRICTED_HOSTS:
        if host == restricted or host.endswith("." + restricted):
            return (
                f"{host} label text is manufacturer copyright under MHRA/EMA "
                "approval and is not licensed for bulk reuse; licence review required"
            )
    return None
