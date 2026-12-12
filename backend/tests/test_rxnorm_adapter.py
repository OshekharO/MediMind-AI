"""RxNorm adapter unit tests (Phase 2.6) — stubbed transport, no network.

Covers exact/ambiguous/no-match lookups, deprecated RxCUI detection via
historystatus, timeout/network retry, HTTP 429/5xx backoff, malformed
payloads, and per-instance caching.
"""

import json

import pytest

from app.ingestion.adapters.base import AdapterError
from app.ingestion.adapters.rxnorm import RxNormAdapter


class StubFetch:
    """Routes by URL substring to canned (status, headers, body) replies.

    A route value may be a dict (JSON body, HTTP 200), a tuple
    (status, headers, body-or-dict), an Exception instance to raise, or a
    list of those consumed in order (for retry sequences).
    """

    def __init__(self, routes):
        self.routes = routes
        self.calls: list[str] = []

    def __call__(self, url, timeout):
        self.calls.append(url)
        for marker, value in self.routes.items():
            if marker in url:
                reply = value.pop(0) if isinstance(value, list) else value
                if isinstance(reply, Exception):
                    raise reply
                if isinstance(reply, tuple):
                    status, headers, body = reply
                    return status, headers, body if isinstance(body, str) else json.dumps(body)
                return 200, {}, json.dumps(reply)
        raise AssertionError(f"unexpected URL in stub: {url}")


def make_adapter(routes, **kwargs):
    fetch = StubFetch(routes)
    sleeps: list[float] = []
    adapter = RxNormAdapter(fetch=fetch, sleep=sleeps.append, **kwargs)
    return adapter, fetch, sleeps


PROPS_161 = {
    "properties": {
        "rxcui": "161",
        "name": "acetaminophen",
        "synonym": "",
        "tty": "IN",
        "language": "ENG",
        "suppress": "N",
        "umlscui": "",
    }
}


def test_version_is_parsed_and_cached():
    adapter, fetch, _ = make_adapter(
        {"version.json": {"version": "07-Dec-2026", "apiVersion": "3.1.358"}}
    )
    assert adapter.get_version() == "07-Dec-2026"
    assert adapter.get_version() == "07-Dec-2026"
    assert len(fetch.calls) == 1


def test_properties_exact_concept_and_cache():
    adapter, fetch, _ = make_adapter({"properties.json": PROPS_161})
    concept = adapter.get_properties("161")
    assert (concept.rxcui, concept.name, concept.tty) == ("161", "acetaminophen", "IN")
    adapter.get_properties("161")
    assert len(fetch.calls) == 1


def test_exact_name_single_multiple_and_none():
    adapter, _, _ = make_adapter({"rxcui.json": {"idGroup": {"rxnormId": ["161"]}}})
    assert adapter.find_by_exact_name("acetaminophen") == ["161"]

    adapter, _, _ = make_adapter({"rxcui.json": {"idGroup": {"rxnormId": ["111", "222"]}}})
    assert adapter.find_by_exact_name("ambiguous") == ["111", "222"]

    adapter, _, _ = make_adapter({"rxcui.json": {"idGroup": {"name": "zzz"}}})
    assert adapter.find_by_exact_name("zzz-no-match") == []


def test_drugs_by_name_extracts_product_concepts_deduped():
    payload = {
        "drugGroup": {
            "conceptGroup": [
                {"tty": "BPCK"},
                {
                    "tty": "SBD",
                    "conceptProperties": [
                        {"rxcui": "209459", "name": "acetaminophen 500 MG Oral Tablet [Tylenol]", "synonym": "Tylenol 500 MG Oral Tablet", "tty": "SBD"},
                        {"rxcui": "209459", "name": "duplicate atom", "synonym": "", "tty": "SBD"},
                    ],
                },
            ]
        }
    }
    adapter, _, _ = make_adapter({"drugs.json": payload})
    concepts = adapter.drugs_by_name("Tylenol")
    assert [c.rxcui for c in concepts] == ["209459"]
    assert concepts[0].tty == "SBD"


def test_approximate_dedupes_by_rxcui_keeping_best_score():
    payload = {
        "approximateGroup": {
            "candidate": [
                {"rxcui": "161", "score": "9.65", "rank": "1", "name": "Acetaminophen"},
                {"rxcui": "161", "score": "8.0", "rank": "1"},
                {"rxcui": "999", "score": "5.5", "rank": "2", "name": "other"},
                {"rxcui": "161", "score": "9.65", "rank": "1", "source": "RXNORM"},
            ]
        }
    }
    adapter, _, _ = make_adapter({"approximateTerm.json": payload})
    candidates = adapter.approximate("acetaminophn", max_entries=3)
    assert [c.rxcui for c in candidates] == ["161", "999"]
    assert candidates[0].score == 9.65
    assert candidates[0].name == "Acetaminophen"


def test_history_status_active_vs_deprecated_variants():
    active = {
        "rxcuiStatusHistory": {
            "metaData": {"status": "Active", "isCurrent": "YES", "remappedDate": ""}
        }
    }
    adapter, _, _ = make_adapter({"historystatus.json": active})
    assert adapter.get_history_status("161").deprecated is False

    for meta in (
        {"status": "Remapped", "isCurrent": "YES", "remappedDate": "012010"},
        {"status": "Active", "isCurrent": "NO", "remappedDate": ""},
        {"status": "Active", "isCurrent": "YES", "remappedDate": "012012", "remappedRxCui": "555"},
    ):
        payload = {"rxcuiStatusHistory": {"metaData": meta}}
        adapter, _, _ = make_adapter({"historystatus.json": payload})
        history = adapter.get_history_status("161")
        assert history.deprecated is True
        if meta.get("remappedRxCui"):
            assert history.remapped_rxcui == "555"


def test_related_generic_and_ndc_count():
    related = {
        "relatedGroup": {
            "conceptGroup": [
                {
                    "tty": "IN",
                    "conceptProperties": [
                        {"rxcui": "161", "name": "acetaminophen", "tty": "IN"}
                    ],
                }
            ]
        }
    }
    adapter, _, _ = make_adapter({"related.json": related})
    assert [c.rxcui for c in adapter.related("209459", ["IN"])] == ["161"]

    generic = {"minConceptGroup": {"minConcept": [{"rxcui": "860974", "name": "metformin hydrochloride 500 MG", "tty": "SCDC"}]}}
    adapter, _, _ = make_adapter({"generic.json": generic})
    assert [c.rxcui for c in adapter.generic_concepts("123") ] == ["860974"]

    adapter, _, _ = make_adapter({"ndcs.json": {"ndcGroup": {"ndcList": {"ndc": ["00093-1", "00093-2"]}}}})
    assert adapter.ndc_count("209459") == 2
    adapter, _, _ = make_adapter({"ndcs.json": {"ndcGroup": {"ndcList": {}}}})
    assert adapter.ndc_count("161") == 0


def test_retry_on_429_honours_retry_after_then_succeeds():
    routes = {
        "version.json": [
            (429, {"Retry-After": "2"}, "rate limited"),
            (200, {}, {"version": "07-Dec-2026", "apiVersion": "3.1"}),
        ]
    }
    adapter, fetch, sleeps = make_adapter(routes)
    assert adapter.get_version() == "07-Dec-2026"
    assert sleeps == [2.0]
    assert len(fetch.calls) == 2


def test_retry_on_500_and_network_error_exhaustion():
    routes = {"version.json": (500, {}, "boom")}
    adapter, fetch, sleeps = make_adapter(routes, max_retries=2)
    with pytest.raises(AdapterError):
        adapter.get_version()
    assert len(fetch.calls) == 3
    assert len(sleeps) == 2

    routes = {"version.json": AdapterError("network down")}
    adapter, fetch, _ = make_adapter(routes, max_retries=1)
    with pytest.raises(AdapterError):
        adapter.get_version()
    assert len(fetch.calls) == 2


def test_timeout_error_from_transport_is_retried():
    routes = {
        "version.json": [
            AdapterError("download failed (TimeoutError)"),
            (200, {}, {"version": "07-Dec-2026", "apiVersion": "3.1"}),
        ]
    }
    adapter, fetch, sleeps = make_adapter(routes)
    assert adapter.get_version() == "07-Dec-2026"
    assert len(fetch.calls) == 2
    assert len(sleeps) == 1


def test_malformed_json_and_shape_raise_without_retry():
    adapter, fetch, _ = make_adapter({"version.json": (200, {}, "not json")})
    with pytest.raises(AdapterError):
        adapter.get_version()
    assert len(fetch.calls) == 1

    bad_props = {"properties": {"rxcui": "161", "name": "x"}}  # tty missing
    adapter, fetch, _ = make_adapter({"properties.json": bad_props})
    with pytest.raises(AdapterError):
        adapter.get_properties("161")
    assert len(fetch.calls) == 1


def test_404_is_no_match_not_error_for_name_lookup():
    adapter, _, _ = make_adapter({"rxcui.json": (404, {}, "not found")})
    assert adapter.find_by_exact_name("nothing") == []
