"""Live RxNorm smoke test (Phase 2.6) — opt-in only.

Skipped unless MEDIMIND_LIVE_RXNORM=1. Hits the public NLM RxNorm API
(version + one well-known ingredient concept) to prove the default
transport/parsers work against real responses. This is terminology
metadata only; the default test suite never depends on the network.
RxCUI 161 is the RxNorm concept for acetaminophen (IN).
"""

import os

import pytest

from app.ingestion.adapters.rxnorm import RxNormAdapter

pytestmark = pytest.mark.skipif(
    os.environ.get("MEDIMIND_LIVE_RXNORM") != "1",
    reason="live RxNorm test disabled (set MEDIMIND_LIVE_RXNORM=1)",
)


def test_live_version_and_known_concept():
    adapter = RxNormAdapter()
    version = adapter.get_version()
    assert isinstance(version, str) and version.strip()

    concept = adapter.get_properties("161")
    assert concept.tty == "IN"
    assert "acetaminophen" in concept.name.lower()

    assert adapter.get_history_status("161").deprecated is False
    assert adapter.find_by_exact_name("acetaminophen") == ["161"]
