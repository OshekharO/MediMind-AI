"""RxNorm (NLM) identity adapter (Phase 2.6).

RxNorm is a US terminology vocabulary: it can say which RxCUI denotes a
drug name, ingredient, brand, or product, and what related RxCUIs exist.
It contains no label claims for our purposes and this adapter never
creates any — no indications, warnings, interactions, side effects, or
dosage information is fetched, stored, or implied. Its output feeds
`app.ingestion.identity_enrichment`, which stages identity *proposals*
for human review.

Endpoint notes (verified against the official RxNorm API docs and live
responses, Dec 2026):

- ``GET /version.json`` -> ``{"version": "07-Dec-2026", "apiVersion": ...}``
  (the dataset release date is our provenance version).
- ``GET /rxcui/{id}/properties.json`` -> concept name/TTY.
- ``GET /rxcui/{id}/historystatus.json`` -> ``metaData.status`` /
  ``isCurrent`` / ``remappedDate``: how deprecated/remapped RxCUIs show up.
- ``GET /rxcui.json?name=...&search=2`` -> exact-name RxCUI list (may be
  empty, or hold several; never proof of a *unique* match by itself).
- ``GET /drugs.json?name=...`` -> related product concepts for a name
  (the brand-name search that returns SBD/SCD groups).
- ``GET /approximateTerm.json?term=...&maxEntries=N`` -> scored
  candidates (one entry per atom; deduped by RxCUI here, highest score
  kept). Scores are RxNav relevance scores, not probabilities.
- ``GET /rxcui/{id}/related.json?tty=IN|...`` -> related concepts.
- ``GET /rxcui/{id}/generic.json`` -> unbranded/generic counterparts.
- ``GET /rxcui/{id}/ndcs.json`` -> NDC list (counted here, never stored
  as identity evidence).

Reliability: per-request timeout, bounded retries with exponential
backoff for network failures, HTTP 429 (honouring ``Retry-After`` when
present) and 5xx; malformed JSON or unexpected payload shapes raise
`AdapterError` instead of returning guessed data. Results are cached
per adapter instance so an enrichment run never refetches the same
concept; the cache is intentionally process-local (fresh runs refetch,
so release-version provenance is never stale across releases).
"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from app.ingestion.adapters.base import AdapterError

RXNORM_BASE_URL = "https://rxnav.nlm.nih.gov/REST"

# FetchFn(url, timeout_seconds) -> (http_status, headers, body_text).
# Network-level failures raise AdapterError; HTTP error statuses are
# returned so the retry policy can classify them.
FetchFn = Callable[[str, float], tuple[int, dict, str]]


def default_fetch(url: str, timeout: float = 10.0) -> tuple[int, dict, str]:
    request = urllib.request.Request(
        url, headers={"User-Agent": "MediMind-AI/0.1 (educational; RxNorm client)"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, dict(response.headers), response.read().decode(
                "utf-8", errors="replace"
            )
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        return exc.code, dict(exc.headers or {}), body
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AdapterError(f"RxNorm request failed ({type(exc).__name__})") from exc


@dataclass(frozen=True)
class RxNormConcept:
    rxcui: str
    name: str
    tty: str
    synonym: str = ""


@dataclass(frozen=True)
class RxNormCandidate:
    """One deduped approximate-match candidate (raw RxNav score kept)."""

    rxcui: str
    name: str | None
    score: float | None


@dataclass(frozen=True)
class RxCuiHistory:
    status: str | None
    is_current: bool | None
    remapped_date: str | None
    remapped_rxcui: str | None = None

    @property
    def deprecated(self) -> bool:
        """True when RxNorm no longer treats this RxCUI as current/active."""
        if self.status and self.status.strip().lower() != "active":
            return True
        if self.is_current is False:
            return True
        return bool(self.remapped_date)


def _concept(entry, where: str) -> RxNormConcept:
    if not isinstance(entry, dict):
        raise AdapterError(f"malformed RxNorm concept in {where}")
    rxcui = str(entry.get("rxcui") or "").strip()
    name = str(entry.get("name") or "").strip()
    tty = str(entry.get("tty") or "").strip()
    if not rxcui.isdigit() or not name or not tty:
        raise AdapterError(f"malformed RxNorm concept in {where}")
    return RxNormConcept(
        rxcui=rxcui, name=name, tty=tty, synonym=str(entry.get("synonym") or "")
    )


def _concepts_from_groups(groups, where: str) -> list[RxNormConcept]:
    concepts: list[RxNormConcept] = []
    seen: set[str] = set()
    for group in groups or []:
        if not isinstance(group, dict):
            continue
        for entry in group.get("conceptProperties") or []:
            concept = _concept(entry, where)
            if concept.rxcui not in seen:
                seen.add(concept.rxcui)
                concepts.append(concept)
    return concepts


class RxNormAdapter:
    """Read-only RxNorm terminology client. Never stages anything itself."""

    name = "RxNorm"

    def __init__(
        self,
        fetch: FetchFn | None = None,
        base_url: str = RXNORM_BASE_URL,
        timeout: float = 10.0,
        max_retries: int = 2,
        backoff_base: float = 0.5,
        sleep: Callable[[float], None] | None = None,
    ):
        self._fetch = fetch or default_fetch
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._max_retries = max(0, max_retries)
        self._backoff_base = backoff_base
        self._sleep = sleep or time.sleep
        self._cache: dict = {}
        self._version: str | None = None

    # -- transport -----------------------------------------------------------

    def _get_json(self, path: str, params: dict | None = None) -> dict:
        url = f"{self._base_url}{path}"
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"
        last_error = "request failed"
        for attempt in range(self._max_retries + 1):
            try:
                status, headers, body = self._fetch(url, self._timeout)
            except AdapterError as exc:
                last_error = str(exc)
                if attempt < self._max_retries:
                    self._sleep(self._backoff_base * (2**attempt))
                    continue
                raise
            if status == 429 or 500 <= status < 600:
                last_error = f"HTTP {status}"
                if attempt < self._max_retries:
                    self._sleep(self._retry_delay(headers, attempt))
                    continue
                raise AdapterError(f"RxNorm request failed ({last_error}): {path}")
            if status == 404:
                return {}  # no-match semantics for lookups; parsers validate
            if status != 200:
                raise AdapterError(f"RxNorm request failed (HTTP {status}): {path}")
            try:
                payload = json.loads(body)
            except (TypeError, ValueError) as exc:
                raise AdapterError(f"malformed JSON from RxNorm: {path}") from exc
            if not isinstance(payload, dict):
                raise AdapterError(f"unexpected RxNorm payload shape: {path}")
            return payload
        raise AdapterError(f"RxNorm request failed ({last_error}): {path}")

    def _retry_delay(self, headers: dict, attempt: int) -> float:
        for key, value in (headers or {}).items():
            if key.lower() == "retry-after":
                try:
                    return max(0.0, float(value))
                except (TypeError, ValueError):
                    break
        return self._backoff_base * (2**attempt)

    def _cached(self, key, producer):
        if key not in self._cache:
            self._cache[key] = producer()
        return self._cache[key]

    # -- endpoints -------------------------------------------------------------

    def get_version(self) -> str:
        """RxNorm dataset release identifier, e.g. ``07-Dec-2026``."""
        if self._version is None:
            payload = self._get_json("/version.json")
            version = str(payload.get("version") or "").strip()
            if not version:
                raise AdapterError("RxNorm version response has no version")
            self._version = version
        return self._version

    def get_properties(self, rxcui: str) -> RxNormConcept:
        return self._cached(
            ("properties", rxcui),
            lambda: self._parse_properties(self._get_json(f"/rxcui/{rxcui}/properties.json")),
        )

    @staticmethod
    def _parse_properties(payload: dict) -> RxNormConcept:
        props = payload.get("properties")
        if not isinstance(props, dict):
            raise AdapterError("malformed RxNorm properties payload")
        return _concept(props, "properties")

    def get_history_status(self, rxcui: str) -> RxCuiHistory:
        return self._cached(
            ("historystatus", rxcui),
            lambda: self._parse_history(self._get_json(f"/rxcui/{rxcui}/historystatus.json")),
        )

    @staticmethod
    def _parse_history(payload: dict) -> RxCuiHistory:
        history = payload.get("rxcuiStatusHistory")
        if not isinstance(history, dict):
            raise AdapterError("malformed RxNorm historystatus payload")
        meta = history.get("metaData") or {}
        if not isinstance(meta, dict):
            raise AdapterError("malformed RxNorm historystatus metadata")
        remapped = None
        for key in ("remappedRxCui", "remappedToRxCui", "remappedRxcui"):
            if meta.get(key):
                remapped = str(meta[key])
                break
        is_current = meta.get("isCurrent")
        return RxCuiHistory(
            status=str(meta["status"]) if meta.get("status") else None,
            is_current=(str(is_current).strip().upper() == "YES") if is_current is not None else None,
            remapped_date=str(meta["remappedDate"]) if meta.get("remappedDate") else None,
            remapped_rxcui=remapped,
        )

    def find_by_exact_name(self, name: str) -> list[str]:
        """RxCUIs whose name exactly matches (search=2); may be 0..many."""
        payload = self._get_json("/rxcui.json", {"name": name, "search": 2})
        group = payload.get("idGroup") or {}
        ids = group.get("rxnormId") if isinstance(group, dict) else None
        if ids is None:
            return []
        if isinstance(ids, (str, int)):
            ids = [ids]
        if not isinstance(ids, list):
            raise AdapterError("malformed RxNorm exact-name payload")
        return [str(i) for i in ids if str(i).strip().isdigit()]

    def drugs_by_name(self, name: str) -> list[RxNormConcept]:
        """Product concepts related to a name (brand search returns SBDs)."""
        payload = self._get_json("/drugs.json", {"name": name})
        group = payload.get("drugGroup") or {}
        groups = group.get("conceptGroup") if isinstance(group, dict) else None
        return _concepts_from_groups(groups, "drugs")

    def approximate(self, term: str, max_entries: int = 5) -> list[RxNormCandidate]:
        """Scored approximate matches, deduped by RxCUI (best score kept)."""
        payload = self._get_json(
            "/approximateTerm.json", {"term": term, "maxEntries": max_entries}
        )
        group = payload.get("approximateGroup") or {}
        candidates = group.get("candidate") if isinstance(group, dict) else None
        if candidates is None:
            return []
        if not isinstance(candidates, list):
            raise AdapterError("malformed RxNorm approximate payload")
        best: dict[str, RxNormCandidate] = {}
        for entry in candidates:
            if not isinstance(entry, dict):
                continue
            rxcui = str(entry.get("rxcui") or "").strip()
            if not rxcui.isdigit():
                continue
            try:
                score = float(entry.get("score")) if entry.get("score") is not None else None
            except (TypeError, ValueError):
                score = None
            name = str(entry["name"]).strip() if entry.get("name") else None
            current = best.get(rxcui)
            if current is None or (score or 0) > (current.score or 0):
                best[rxcui] = RxNormCandidate(
                    rxcui=rxcui, name=name or (current.name if current else None), score=score
                )
            elif current.name is None and name:
                best[rxcui] = RxNormCandidate(rxcui=rxcui, name=name, score=current.score)
        return sorted(best.values(), key=lambda c: c.score or 0, reverse=True)

    def related(self, rxcui: str, ttys: list[str]) -> list[RxNormConcept]:
        return self._cached(
            ("related", rxcui, tuple(ttys)),
            lambda: _concepts_from_groups(
                (self._get_json(f"/rxcui/{rxcui}/related.json", {"tty": "+".join(ttys)}).get("relatedGroup") or {}).get(
                    "conceptGroup"
                ),
                "related",
            ),
        )

    def generic_concepts(self, rxcui: str) -> list[RxNormConcept]:
        """Unbranded counterparts of a (possibly branded) concept."""
        def produce():
            payload = self._get_json(f"/rxcui/{rxcui}/generic.json")
            group = payload.get("minConceptGroup") or {}
            entries = group.get("minConcept") if isinstance(group, dict) else None
            return [_concept(e, "generic") for e in entries or []]

        return self._cached(("generic", rxcui), produce)

    def ndc_count(self, rxcui: str) -> int:
        """Number of active NDCs for a concept (count only, never identity)."""
        def produce() -> int:
            payload = self._get_json(f"/rxcui/{rxcui}/ndcs.json")
            group = payload.get("ndcGroup") or {}
            ndc_list = group.get("ndcList") if isinstance(group, dict) else None
            entries = ndc_list.get("ndc") if isinstance(ndc_list, dict) else None
            return len(entries) if isinstance(entries, list) else 0

        return self._cached(("ndcs", rxcui), produce)
