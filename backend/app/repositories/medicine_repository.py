"""Persistence for verified medicine records (Phase 2.1).

All queries go through the Supabase client. Reads used for chat retrieval
fail closed: no client, or a failed core query, means no results. Brand,
ingredient, and claim enrichment degrades per-section so a failed
enrichment query yields an honest names-only record rather than hiding a
verified medicine or leaking an error. Writes raise on failure; the
ingestion pipeline converts per-record failures into reported rejections.

Publication invariant: a medicine is retrievable only when
`is_published = true` AND `verification_status = 'verified'` (also
enforced by a database check constraint). Publication requires prior
verification, which requires at least one verified source and one
verified claim. Every transition writes an audit row.
"""

import logging
import re
from datetime import datetime, timezone

from app.ingestion.normalizer import (
    normalize_claim_text,
    normalize_key,
    normalize_name,
    normalize_strength_text,
    strength_key,
)
from app.models import (
    CLAIM_TYPES,
    IDENTITY_MAPPING_CLASSIFICATIONS,
    IDENTITY_MAPPING_KINDS,
    StagedMedicine,
)

logger = logging.getLogger(__name__)

_MEDICINE_SELECT = (
    "id,generic_name,normalized_name,manufacturer,strength_text,dosage_form,"
    "route_of_admin,country_code,regulatory_status,description,"
    "requires_prescription,data_version"
)

_IDENTITY_COLUMNS = (
    "normalized_name",
    "strength_normalized",
    "dosage_form_normalized",
    "route_normalized",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


_DECIMAL_POINT_RE = re.compile(r"(\d)\.(\d)")
_DECIMAL_PLACEHOLDER = "\u0001"
_NON_TERM_CHARS_RE = re.compile(r"[^a-z0-9" + _DECIMAL_PLACEHOLDER + r"]+")
_WHITESPACE_RUN_RE = re.compile(r"\s+")


def _safe_term(term: str) -> str:
    """Normalize a user search term for deterministic matching (Phase 2.9).

    Lowercases/strips, protects decimal points between digits (so
    strength expressions like ``1.5 mg`` survive intact instead of
    collapsing to ``1 5 mg`` or, worse, ``15 mg``), and collapses
    every other punctuation run — including the LIKE wildcards ``%``
    and ``_`` — to a single space. Consequences, all deliberate:
    punctuation around a term never changes identity (``zorvaxin!!``
    matches ``zorvaxin``); punctuation inside a term splits tokens
    (``zorva-xin`` -> ``zorva xin``) and therefore does not match
    ``zorvaxin``; ``%`` is never preserved (wildcard neutralization,
    as before — a bare ``5%`` reduces to ``5`` and is length-guarded
    out by callers). Identity-column values are stored through
    ``normalize_name`` (which has no decimal notion), so decimal-
    containing concept names remain unreachable by identity lookup
    exactly as before this change; strength columns use
    ``strength_key``, which is what the decimal protection serves.
    """
    text = str(term).strip().lower()
    text = _DECIMAL_POINT_RE.sub(r"\1" + _DECIMAL_PLACEHOLDER + r"\2", text)
    text = _NON_TERM_CHARS_RE.sub(" ", text)
    text = _WHITESPACE_RUN_RE.sub(" ", text).strip()
    return text.replace(_DECIMAL_PLACEHOLDER, ".")


_BRACKETED_RE = re.compile(r"\[([^\]]+)\]")


def _mapping_matches_term(safe_term: str, mapping: dict) -> bool:
    """Deterministic term->mapping match for identity-aware retrieval.

    `safe_term` is already `_safe_term`-normalized (lowercase, no LIKE
    wildcards). Accepted mappings match on: the RxCUI itself (digit
    terms), the RxNorm concept name, the ingredient name, or — for
    brand-kind mappings — the bracketed brand embedded in SBD names
    such as ``acetaminophen 500 MG Oral Tablet [Tylenol]``. No fuzzy
    or substring matching: similar names are never identity evidence.
    """
    if safe_term and safe_term == str(mapping.get("proposed_rxcui") or ""):
        return True
    if safe_term == normalize_name(str(mapping.get("proposed_name") or "")):
        return True
    if safe_term == normalize_name(str(mapping.get("ingredient_name") or "")):
        return True
    if mapping.get("mapping_kind") == "brand":
        for part in _BRACKETED_RE.findall(str(mapping.get("proposed_name") or "")):
            if safe_term == normalize_name(part):
                return True
    return False


class MedicineRepository:
    def __init__(self, supabase_client=None):
        self._client = supabase_client

    @property
    def configured(self) -> bool:
        return self._client is not None

    # -- retrieval ---------------------------------------------------------

    def search_published(self, terms: list[str], jurisdiction: str | None = None) -> list[dict]:
        if self._client is None:
            return []
        collected: dict[str, dict] = {}
        order: list[str] = []

        def add(row: dict) -> None:
            key = str(row.get("id") or id(row))
            if key not in collected:
                collected[key] = dict(row)
                order.append(key)
            if row.get("id"):
                collected[str(row["id"])] = collected[key]

        for term in terms:
            safe = _safe_term(term)
            if len(safe) < 3:
                continue
            # Core identity search. A failure here fails the whole search
            # closed rather than returning partially filtered results.
            # Phase 2.9: exact normalized equality (not substring):
            # partial terms return no exact match instead of misleading
            # candidates such as a base brand also returning its
            # qualified variant. Whole-value terms still match via
            # their own columns (e.g. '500 mg' via strength_normalized).
            try:
                for column in _IDENTITY_COLUMNS:
                    rows = self._published_query(jurisdiction).eq(column, safe).limit(5).execute().data or []
                    for row in rows:
                        add(row)
            except Exception as exc:
                logger.warning("Medicine search failed: %s", type(exc).__name__)
                return []

            # Brand and ingredient matches resolve to medicine identity.
            extra_ids: list[str] = []
            try:
                brand_rows = (
                    self._client.table("medicine_brands")
                    .select("medicine_id")
                    .eq("normalized_brand_name", safe)
                    .limit(5)
                    .execute()
                    .data
                    or []
                )
                extra_ids.extend(str(r["medicine_id"]) for r in brand_rows if r.get("medicine_id"))
            except Exception as exc:
                logger.warning("Brand search degraded: %s", type(exc).__name__)
            try:
                ingredient_rows = (
                    self._client.table("ingredients")
                    .select("id")
                    .eq("normalized_name", safe)
                    .limit(5)
                    .execute()
                    .data
                    or []
                )
                ingredient_ids = [str(r["id"]) for r in ingredient_rows if r.get("id")]
                if ingredient_ids:
                    link_rows = (
                        self._client.table("medicine_ingredients")
                        .select("medicine_id")
                        .in_("ingredient_id", ingredient_ids)
                        .limit(5)
                        .execute()
                        .data
                        or []
                    )
                    extra_ids.extend(str(r["medicine_id"]) for r in link_rows if r.get("medicine_id"))
            except Exception as exc:
                logger.warning("Ingredient search degraded: %s", type(exc).__name__)

            extra_ids = list(dict.fromkeys(extra_ids))
            if extra_ids:
                try:
                    rows = (
                        self._published_query(jurisdiction)
                        .in_("id", extra_ids)
                        .limit(5)
                        .execute()
                        .data
                        or []
                    )
                    for row in rows:
                        add(row)
                except Exception as exc:
                    logger.warning("Brand/ingredient fetch degraded: %s", type(exc).__name__)

        results = [collected[key] for key in order]
        for row in results:
            self._enrich(row)
        return results

    # Classifications allowed to act as identity evidence in retrieval.
    # An `approximate` or `ambiguous` proposal is never authoritative,
    # even if a reviewer accepted the row for bookkeeping; likewise
    # `strength_form_mismatch`/`deprecated_remapped` rows are records
    # for reviewers, not retrieval keys.
    _AUTHORITATIVE_MAPPING_CLASSIFICATIONS = ("exact_name", "related")

    def search_published_with_identity(
        self, terms: list[str], jurisdiction: str | None = None
    ) -> list[dict]:
        """Exact published search plus accepted-RxNorm-identity matches.

        The exact path (`search_published`) runs first. Identity
        resolution then adds at most one extra medicine: when
        accepted mappings resolve a term to several distinct medicines
        (e.g. two strengths sharing one RxCUI), the identity additions
        are suppressed entirely rather than guessing — the safe
        no-match outcome for that path. Added rows are tagged
        `_identity_match` (match_kind `identity`) with the mapping's
        provenance kept separate from clinical claim sources. Any
        identity-path failure (including RPC failure) degrades to the
        exact results alone; with no database configured the result
        is [] (fail closed). Candidate mapping+medicine pairs are
        read in one database snapshot via the Phase 2.9 RPC whenever
        the client supports it.
        """
        exact = self.search_published(terms, jurisdiction)
        if self._client is None:
            return exact
        try:
            candidates = self._accepted_identity_candidates(terms, jurisdiction)
        except Exception as exc:
            logger.warning("Identity search degraded: %s", type(exc).__name__)
            return exact
        if not candidates:
            return exact

        exact_ids = {str(r.get("id")) for r in exact if r.get("id")}
        additions: list[tuple[dict, dict]] = []
        seen_ids: set[str] = set()
        for row, mapping in candidates:
            row_id = str(row.get("id"))
            if row_id in exact_ids or row_id in seen_ids:
                continue
            seen_ids.add(row_id)
            additions.append((row, mapping))
        if len(seen_ids) > 1:
            logger.info(
                "Identity search ambiguous for terms %r: %d medicines suppressed",
                terms,
                len(seen_ids),
            )
            return exact

        results = list(exact)
        for row, mapping in additions:
            self._enrich(row)
            row["_identity_match"] = {
                "match_kind": "identity",
                "mapping_kind": mapping.get("mapping_kind"),
                "proposed_rxcui": mapping.get("proposed_rxcui"),
                "proposed_name": mapping.get("proposed_name"),
                "tty": mapping.get("tty"),
                "classification": mapping.get("match_classification"),
                "release_version": mapping.get("release_version"),
                "endpoint": mapping.get("endpoint"),
                "reviewer": mapping.get("reviewer"),
                "reviewed_at": mapping.get("reviewed_at"),
            }
            results.append(row)
        return results

    _IDENTITY_PAGE_SIZE = 200

    def _fetch_complete_rows(self, make_query, *, label: str) -> list[dict]:
        """Fetch every row matching a query, keyset-paginated by `id`.

        `make_query()` must return a fresh query builder for the same
        filtered select (including the `id` column and count="exact"),
        without order/limit. Pages advance with `id > last_seen` +
        limit, so concurrent inserts/deletes elsewhere in the table
        cannot shift the window the way offset pagination does.
        Completeness is re-verified at the end with a count-only query
        (`limit(0)`, exact count): any drift between the collected set
        and the database-reported total — a row inserted behind the
        cursor, a lying count, a duplicated page — raises instead of
        letting identity resolution work from a partial set (callers
        degrade to exact-search results only). Residual limitation: an
        insert plus a delete that net to zero during the fetch are
        indistinguishable from no change by count alone.
        """
        collected: list[dict] = []
        seen_ids: set[str] = set()
        last_id: str | None = None
        while True:
            query = make_query()
            if last_id is not None:
                query = query.gt("id", last_id)
            response = query.order("id").limit(self._IDENTITY_PAGE_SIZE).execute()
            rows = response.data or []
            if not rows:
                break
            for row in rows:
                row_id = str(row.get("id") or "")
                if not row_id or row_id in seen_ids:
                    raise RuntimeError(f"incomplete {label} set")
                seen_ids.add(row_id)
                collected.append(row)
            last_id = str(rows[-1].get("id") or "")
            if len(rows) < self._IDENTITY_PAGE_SIZE:
                break
        expected = getattr(make_query().limit(0).execute(), "count", None)
        if expected is None or expected != len(collected):
            raise RuntimeError(f"incomplete {label} set")
        return collected

    def _fetch_accepted_mappings_for_field(self, field: str, value: str) -> list[dict]:
        """All accepted authoritative mappings with `field == value`.

        Term-scoped equality lookup (backed by partial indexes),
        keyset-paginated with an exact-count completeness recheck:
        if the collected rows do not equal the database-reported
        total, the candidate set may be incomplete and this raises —
        identity resolution must never work from a partial set (the
        caller degrades to exact-search results only).
        """

        def make_query():
            return (
                self._client.table("medicine_identity_mappings")
                .select(self._MAPPING_SELECT, count="exact")
                .eq("review_status", "accepted")
                .in_("match_classification", list(self._AUTHORITATIVE_MAPPING_CLASSIFICATIONS))
                .eq(field, value)
            )

        return self._fetch_complete_rows(make_query, label="identity candidate")

    def _accepted_identity_candidates(
        self, terms: list[str], jurisdiction: str | None = None
    ) -> list[tuple[dict, dict]]:
        """Published+verified medicines reachable via accepted mappings.

        Primary path (Phase 2.9): one snapshot RPC —
        `identity_candidates_for_terms` reads accepted authoritative
        mappings and their published+verified medicines in a single
        SQL statement (see the migration for the precise guarantee)
        and returns the complete candidate set with no row cap, so
        ambiguity suppression always sees every candidate. Any RPC
        failure raises to the caller, which degrades to exact-only.
        Clients without an `rpc` method (legacy test doubles) use the
        Phase 2.7.2 keyset fallback below, which is fail-closed on
        drift but is NOT snapshot-consistent.
        """
        rpc = getattr(self._client, "rpc", None)
        if callable(rpc):
            return self._candidates_via_rpc(terms, jurisdiction)
        return self._candidates_via_keyset(terms, jurisdiction)

    def _candidates_via_rpc(
        self, terms: list[str], jurisdiction: str | None = None
    ) -> list[tuple[dict, dict]]:
        safe_terms: list[str] = []
        for term in terms:
            safe = _safe_term(term)
            if len(safe) >= 3 and safe not in safe_terms:
                safe_terms.append(safe)
        if not safe_terms:
            return []
        response = self._client.rpc(
            "identity_candidates_for_terms",
            {
                "p_terms": safe_terms,
                "p_jurisdiction": jurisdiction.strip().upper() if jurisdiction else None,
            },
        ).execute()
        candidates: list[tuple[dict, dict]] = []
        seen_mappings: set[str] = set()
        used_medicines: set[str] = set()
        for row in response.data or []:
            mapping = {
                "id": row.get("mapping_id"),
                "medicine_id": row.get("medicine_id"),
                "mapping_kind": row.get("mapping_kind"),
                "proposed_rxcui": row.get("proposed_rxcui"),
                "proposed_name": row.get("proposed_name"),
                "tty": row.get("tty"),
                "match_classification": row.get("match_classification"),
                "release_version": row.get("release_version"),
                "endpoint": row.get("endpoint"),
                "reviewer": row.get("reviewer"),
                "reviewed_at": row.get("reviewed_at"),
            }
            # Defense in depth: re-verify the deterministic term match
            # in Python even though the database already filtered.
            if not any(_mapping_matches_term(safe, mapping) for safe in safe_terms):
                continue
            mapping_key = str(mapping["id"] or "") or "|".join(
                str(mapping.get(k) or "")
                for k in ("medicine_id", "mapping_kind", "proposed_rxcui", "release_version")
            )
            medicine_id = str(mapping["medicine_id"] or "")
            if mapping_key in seen_mappings or not medicine_id or medicine_id in used_medicines:
                continue
            seen_mappings.add(mapping_key)
            used_medicines.add(medicine_id)
            medicine = {
                "id": mapping["medicine_id"],
                "generic_name": row.get("generic_name"),
                "strength_text": row.get("strength_text"),
                "dosage_form": row.get("dosage_form"),
                "route_of_admin": row.get("route_of_admin"),
                "country_code": row.get("country_code"),
            }
            candidates.append((medicine, mapping))
        return candidates

    def _candidates_via_keyset(
        self, terms: list[str], jurisdiction: str | None = None
    ) -> list[tuple[dict, dict]]:
        """Legacy fallback for clients without RPC (Phase 2.7.2 path).

        Fetched through `_published_query`, so the same publication,
        verification, and jurisdiction rules as exact search apply.
        Candidate mappings are located by term-scoped equality on the
        normalized lookup columns (never a global scan), then verified
        again by the deterministic term matcher. Returns (medicine_row,
        mapping) pairs, at most one per medicine. Keyset pagination +
        exact-count recount fail closed on drift, but successive
        fetches are not one snapshot — use the RPC path wherever the
        client supports it.
        """
        matched: list[tuple[str, dict]] = []
        seen_mapping_ids: set[str] = set()
        for term in terms:
            safe = _safe_term(term)
            if len(safe) < 3:
                continue
            fields = [
                "proposed_name_normalized",
                "ingredient_name_normalized",
                "brand_name_normalized",
            ]
            if safe.isdigit():
                fields.append("proposed_rxcui")
            for field in fields:
                for mapping in self._fetch_accepted_mappings_for_field(field, safe):
                    if not _mapping_matches_term(safe, mapping):
                        continue
                    mapping_id = str(mapping.get("id") or "")
                    if mapping_id in seen_mapping_ids or not mapping.get("medicine_id"):
                        continue
                    seen_mapping_ids.add(mapping_id)
                    matched.append((str(mapping["medicine_id"]), mapping))
        if not matched:
            return []
        medicine_ids = list(dict.fromkeys(mid for mid, _ in matched))

        def make_medicines_query():
            return (
                self._published_query(jurisdiction, count_exact=True)
                .in_("id", medicine_ids)
            )

        # Complete fetch (keyset-paginated, count-rechecked): ambiguity
        # must be evaluated over every candidate medicine, never a
        # first page.
        rows = self._fetch_complete_rows(
            make_medicines_query, label="identity candidate medicine"
        )
        by_id = {str(r.get("id")): r for r in rows}
        candidates: list[tuple[dict, dict]] = []
        used: set[str] = set()
        for medicine_id, mapping in matched:
            row = by_id.get(medicine_id)
            if row is not None and medicine_id not in used:
                used.add(medicine_id)
                candidates.append((dict(row), mapping))
        return candidates

    def _published_query(
        self, jurisdiction: str | None = None, *, count_exact: bool = False, columns: str | None = None
    ):
        query = (
            self._client.table("medicines")
            .select(columns or _MEDICINE_SELECT, count="exact" if count_exact else None)
            .eq("is_published", True)
            .eq("verification_status", "verified")
        )
        if jurisdiction:
            # Jurisdiction-filtered retrieval: a US label is never served as
            # an Indian record (and vice versa) when a jurisdiction is given.
            query = query.eq("country_code", jurisdiction.strip().upper())
        return query

    def _enrich(self, row: dict) -> None:
        medicine_id = row.get("id")
        if not medicine_id:
            return
        try:
            brands = (
                self._client.table("medicine_brands")
                .select("brand_name,manufacturer,country_code")
                .eq("medicine_id", medicine_id)
                .execute()
                .data
                or []
            )
            if brands:
                row["brands"] = brands
        except Exception as exc:
            logger.warning("Brand enrichment degraded: %s", type(exc).__name__)
        try:
            links = (
                self._client.table("medicine_ingredients")
                .select("ingredient_id,strength_text")
                .eq("medicine_id", medicine_id)
                .execute()
                .data
                or []
            )
            if links:
                ingredient_ids = [str(link["ingredient_id"]) for link in links if link.get("ingredient_id")]
                ingredients = []
                if ingredient_ids:
                    rows = (
                        self._client.table("ingredients")
                        .select("id,name")
                        .in_("id", ingredient_ids)
                        .execute()
                        .data
                        or []
                    )
                    by_id = {str(r.get("id")): r for r in rows}
                    for link in links:
                        ingredient = by_id.get(str(link.get("ingredient_id", "")))
                        if ingredient:
                            ingredients.append(
                                {
                                    "name": ingredient.get("name"),
                                    "strength_text": link.get("strength_text"),
                                }
                            )
                if ingredients:
                    row["ingredients"] = ingredients
        except Exception as exc:
            logger.warning("Ingredient enrichment degraded: %s", type(exc).__name__)
        try:
            claim_rows = (
                self._client.table("medicine_claims")
                .select("claim_type,claim_text,source_id")
                .eq("medicine_id", medicine_id)
                .eq("is_verified", True)
                .eq("verification_status", "verified")
                .execute()
                .data
                or []
            )
            if claim_rows:
                source_ids = list({str(c["source_id"]) for c in claim_rows if c.get("source_id")})
                sources_by_id: dict[str, dict] = {}
                if source_ids:
                    source_rows = (
                        self._client.table("medicine_sources")
                        .select("id,title,url,publisher,reference_identifier,jurisdiction")
                        .in_("id", source_ids)
                        .execute()
                        .data
                        or []
                    )
                    sources_by_id = {str(r.get("id")): r for r in source_rows}
                claims = []
                for claim in claim_rows:
                    source = sources_by_id.get(str(claim.get("source_id", "")))
                    if source is None:
                        continue  # unattributed claims are never returned
                    claim_jurisdiction = claim.get("jurisdiction")
                    medicine_country = row.get("country_code")
                    if (
                        claim_jurisdiction
                        and medicine_country
                        and str(claim_jurisdiction).upper() != str(medicine_country).upper()
                    ):
                        continue  # foreign-jurisdiction claim is not this record's evidence
                    claims.append(
                        {
                            "claim_type": claim.get("claim_type"),
                            "claim_text": claim.get("claim_text"),
                            "source": source,
                        }
                    )
                if claims:
                    row["claims"] = claims
        except Exception as exc:
            logger.warning("Claim enrichment degraded: %s", type(exc).__name__)

    # -- duplicate detection ----------------------------------------------

    def find_duplicate(self, medicine) -> dict | None:
        if self._client is None:
            return None
        try:
            rows = (
                self._client.table("medicines")
                .select("id,generic_name")
                .eq("normalized_name", normalize_name(medicine.generic_name))
                .eq("strength_normalized", strength_key(medicine.strength_text))
                .eq("dosage_form_normalized", normalize_key(medicine.dosage_form))
                .eq("route_normalized", normalize_key(medicine.route_of_admin))
                .eq("country_code", medicine.country_code.upper())
                .limit(1)
                .execute()
                .data
                or []
            )
            return rows[0] if rows else None
        except Exception as exc:
            logger.warning("Duplicate check failed: %s", type(exc).__name__)
            return None

    def claims_for_medicine(self, medicine_id: str) -> list[dict]:
        """All stored claims for a medicine, with their source attribution.

        Used by the pipeline to surface conflicts between an incoming
        duplicate and what is already stored. Unlike chat retrieval this
        returns claims in any verification state; a failed query degrades
        to an empty list (conflict detection then reports nothing, while
        duplicate detection still protects the stored record).
        """
        if self._client is None or not medicine_id:
            return []
        try:
            claim_rows = (
                self._client.table("medicine_claims")
                .select(
                    "id,claim_type,claim_text,source_id,jurisdiction,reviewer,reviewed_at,"
                    "review_notes,is_verified,verification_status,data_version,"
                    "supersedes_claim_id,superseded_by_claim_id,"
                    "evidence_locator,document_sha256,parser_name,parser_version,"
                    "extraction_run_id,evidence_classification"
                )
                .eq("medicine_id", medicine_id)
                .execute()
                .data
                or []
            )
            source_ids = list({str(c["source_id"]) for c in claim_rows if c.get("source_id")})
            sources_by_id: dict[str, dict] = {}
            if source_ids:
                source_rows = (
                    self._client.table("medicine_sources")
                    .select("id,title,url,jurisdiction")
                    .in_("id", source_ids)
                    .execute()
                    .data
                    or []
                )
                sources_by_id = {str(r.get("id")): r for r in source_rows}
            claims = []
            for claim in claim_rows:
                source = sources_by_id.get(str(claim.get("source_id", "")))
                claims.append(
                    {
                        "id": claim.get("id"),
                        "source_id": claim.get("source_id"),
                        "claim_type": claim.get("claim_type"),
                        "claim_text": claim.get("claim_text"),
                        "jurisdiction": claim.get("jurisdiction"),
                        "reviewer": claim.get("reviewer"),
                        "reviewed_at": claim.get("reviewed_at"),
                        "review_notes": claim.get("review_notes"),
                        "is_verified": claim.get("is_verified", False),
                        "verification_status": claim.get("verification_status", "pending_review"),
                        "data_version": claim.get("data_version"),
                        "supersedes_claim_id": claim.get("supersedes_claim_id"),
                        "superseded_by_claim_id": claim.get("superseded_by_claim_id"),
                        # Phase 4.23: persistent evidence traceability for
                        # hosted clinical review (locator/hash/parser/run).
                        "evidence_locator": claim.get("evidence_locator"),
                        "document_sha256": claim.get("document_sha256"),
                        "parser_name": claim.get("parser_name"),
                        "parser_version": claim.get("parser_version"),
                        "extraction_run_id": claim.get("extraction_run_id"),
                        "evidence_classification": claim.get("evidence_classification"),
                        "source": source,
                    }
                )
            return claims
        except Exception as exc:
            logger.warning("claims_for_medicine failed: %s", type(exc).__name__)
            return []

    # -- ingestion runs -----------------------------------------------------

    def start_run(self, *, source_name, source_type=None, source_url=None, data_version=None, operator=None) -> str | None:
        if self._client is None:
            return None
        rows = (
            self._client.table("ingestion_runs")
            .insert(
                {
                    "source_name": source_name,
                    "source_type": source_type,
                    "source_url": source_url,
                    "data_version": data_version,
                    "status": "running",
                    "operator": operator,
                }
            )
            .execute()
            .data
            or []
        )
        return str(rows[0]["id"]) if rows else None

    def finish_run(self, run_id, *, status, received, staged, rejected, duplicates, error_detail=None) -> None:
        if self._client is None or run_id is None:
            return
        self._client.table("ingestion_runs").update(
            {
                "status": status,
                "records_received": received,
                "records_staged": staged,
                "records_rejected": rejected,
                "records_duplicate": duplicates,
                "error_detail": error_detail,
                "finished_at": _now_iso(),
            }
        ).eq("id", run_id).execute()

    # -- staging ------------------------------------------------------------

    def stage_record(self, staged: StagedMedicine, *, ingestion_run_id=None, actor=None) -> str:
        """Stage one medicine transactionally (Phase 4.23 §3).

        Every reference, jurisdiction, licence-scope and artifact check
        runs BEFORE the first write. PostgREST offers no multi-table
        transaction, so any failure after the medicine insert triggers
        compensating deletes in reverse dependency order: a failed stage
        leaves no orphan medicine/source/claim rows, and a corrected
        retry can succeed cleanly.
        """
        if self._client is None:
            raise RuntimeError("database not configured")
        self._validate_staging_references(staged)
        medicine = staged.medicine
        strength_display = normalize_strength_text(medicine.strength_text)
        created: dict[str, list[str]] = {
            "medicine_claims": [],
            "medicine_sources": [],
            "medicine_ingredients": [],
            "medicine_brands": [],
            "ingredients": [],
        }
        medicine_id: str | None = None
        try:
            rows = (
                self._client.table("medicines")
                .insert(
                    {
                        "generic_name": medicine.generic_name.strip(),
                        "normalized_name": normalize_name(medicine.generic_name),
                        "manufacturer": medicine.manufacturer,
                        "strength_text": strength_display,
                        "strength_normalized": strength_key(medicine.strength_text),
                        "dosage_form": medicine.dosage_form,
                        "dosage_form_normalized": normalize_key(medicine.dosage_form),
                        "route_of_admin": medicine.route_of_admin,
                        "route_normalized": normalize_key(medicine.route_of_admin),
                        "country_code": medicine.country_code.upper(),
                        "regulatory_status": medicine.regulatory_status,
                        "requires_prescription": medicine.requires_prescription,
                        "description": medicine.description,
                        "verification_status": "pending_review",
                        "is_published": False,
                        "data_version": 1,
                    }
                )
                .execute()
                .data
                or []
            )
            if not rows:
                raise RuntimeError("medicine insert returned no row")
            medicine_id = str(rows[0]["id"])

            for brand in medicine.brand_names:
                if not brand.strip():
                    continue
                inserted_brand = (
                    self._client.table("medicine_brands").insert(
                        {
                            "medicine_id": medicine_id,
                            "brand_name": brand.strip(),
                            "normalized_brand_name": normalize_name(brand),
                            "country_code": medicine.country_code.upper(),
                        }
                    ).execute().data or []
                )
                if inserted_brand:
                    created["medicine_brands"].append(str(inserted_brand[0]["id"]))

            for ingredient in medicine.ingredients:
                ingredient_id, ingredient_created = self._get_or_create_ingredient_tracked(ingredient)
                if ingredient_created:
                    created["ingredients"].append(ingredient_id)
                inserted_link = (
                    self._client.table("medicine_ingredients").insert(
                        {
                            "medicine_id": medicine_id,
                            "ingredient_id": ingredient_id,
                            "strength_text": normalize_strength_text(ingredient.strength_text),
                        }
                    ).execute().data or []
                )
                if inserted_link:
                    # medicine_ingredients has a composite
                    # (medicine_id, ingredient_id) key and no surrogate id,
                    # so the returned row carries no "id" to track here.
                    # Compensation deletes this medicine's links by
                    # medicine_id (see _compensate_staging).
                    pass

            source_ids: list[str] = []
            source_jurisdictions: list[str] = []
            for source in staged.sources:
                jurisdiction = (source.jurisdiction or medicine.country_code).upper()
                source_jurisdictions.append(jurisdiction)
                inserted = (
                    self._client.table("medicine_sources")
                    .insert(
                        self._source_insert_payload(
                            medicine_id, jurisdiction, source, ingestion_run_id
                        )
                    )
                    .execute()
                    .data
                    or []
                )
                new_source_id = str(inserted[0]["id"])
                source_ids.append(new_source_id)
                created["medicine_sources"].append(new_source_id)

            for claim in staged.claims:
                inserted_claim = (
                    self._client.table("medicine_claims").insert(
                        self._claim_insert_payload(
                            medicine_id,
                            source_ids[claim.source_index],
                            (claim.jurisdiction or source_jurisdictions[claim.source_index]).upper(),
                            claim,
                        )
                    ).execute().data or []
                )
                if inserted_claim:
                    created["medicine_claims"].append(str(inserted_claim[0]["id"]))

            self._record_audit(
                medicine_id,
                "staged",
                actor,
                {"source_count": len(source_ids), "claim_count": len(staged.claims)},
                ingestion_run_id,
            )
        except Exception:
            self._compensate_staging(created, medicine_id)
            raise
        return medicine_id

    # -- Phase 4.23 staging integrity helpers --------------------------------

    @staticmethod
    def _source_insert_payload(medicine_id, jurisdiction, source, ingestion_run_id) -> dict:
        return {
            "medicine_id": medicine_id,
            "ingredient_id": None,
            "title": source.title,
            "url": source.url,
            "source_type": source.source_type,
            "publisher": source.publisher,
            "reference_identifier": source.reference_identifier,
            "data_version": source.data_version,
            "accessed_at": source.accessed_at,
            "verified_at": None,
            "reviewer": None,
            "is_verified": False,
            "jurisdiction": jurisdiction,
            "source_hash": source.source_hash,
            "effective_at": source.effective_at,
            "submitted_by": source.submitted_by,
            "licence_status": source.licence_status,
            "verification_status": "pending_review",
            # Phase 4.21 persisted provenance (NULL = legacy
            # unavailable; never fabricated here).
            "source_id": source.source_id,
            "artifact_id": source.artifact_id,
            "parser_name": source.parser_name,
            "parser_version": source.parser_version,
            "extraction_run_id": source.extraction_run_id,
            "ingestion_run_id": ingestion_run_id,
            "source_row_hash": source.source_row_hash,
            "original_text": source.original_text,
            "normalized_text": source.normalized_text,
            "extracted_at": source.extracted_at,
            "licence_decision_id": source.licence_decision_id,
            "provenance_schema_version": source.provenance_schema_version,
            "provenance_status": source.provenance_status,
            # Phase 4.46 adapter extraction metadata (layout detail);
            # NULL when the adapter did not supply any.
            "extraction_meta": source.extraction_meta,
        }

    @staticmethod
    def _claim_insert_payload(medicine_id, source_id, jurisdiction, claim) -> dict:
        return {
            "medicine_id": medicine_id,
            "source_id": source_id,
            "claim_type": claim.claim_type,
            "claim_text": claim.claim_text,
            "is_verified": False,
            "verification_status": "pending_review",
            "data_version": 1,
            "jurisdiction": jurisdiction,
            # Phase 4.21 evidence traceability (claim stays
            # pending/unverified regardless of these fields).
            "evidence_locator": claim.evidence_locator,
            "document_sha256": claim.document_sha256,
            "parser_name": claim.parser_name,
            "parser_version": claim.parser_version,
            "extraction_run_id": claim.extraction_run_id,
            "evidence_classification": claim.evidence_classification,
        }

    def _delete_row_best_effort(self, table: str, row_id: str) -> None:
        try:
            self._client.table(table).delete().eq("id", row_id).execute()
        except Exception as exc:  # compensation must never mask the cause
            logger.warning(
                "staging compensation delete failed for %s %s: %s",
                table, row_id, type(exc).__name__,
            )

    def _compensate_staging(self, created: dict, medicine_id: str | None) -> None:
        for table in ("medicine_claims", "medicine_sources"):
            for row_id in reversed(created.get(table, [])):
                self._delete_row_best_effort(table, row_id)
        if medicine_id:
            # medicine_ingredients rows have no surrogate id (composite
            # medicine_id + ingredient_id key): remove this medicine's
            # links by medicine_id before deleting ingredient entities.
            try:
                (
                    self._client.table("medicine_ingredients")
                    .delete()
                    .eq("medicine_id", medicine_id)
                    .execute()
                )
            except Exception as exc:  # compensation must never mask the cause
                logger.warning(
                    "staging compensation delete failed for medicine_ingredients %s: %s",
                    medicine_id, type(exc).__name__,
                )
        for table in ("medicine_brands", "ingredients"):
            for row_id in reversed(created.get(table, [])):
                self._delete_row_best_effort(table, row_id)
        if medicine_id:
            self._delete_row_best_effort("medicines", medicine_id)

    def _latest_licence_decisions(self, source_id: str) -> dict[str, str]:
        rows = (
            self._client.table("source_licence_decisions")
            .select("scope,decision,created_at,id")
            .eq("source_id", source_id)
            .execute()
            .data
            or []
        )
        latest: dict[str, str] = {}
        for row in sorted(
            rows, key=lambda r: (str(r.get("created_at") or ""), str(r.get("id") or ""))
        ):
            if row.get("scope"):
                latest[str(row["scope"])] = str(row.get("decision") or "")
        return latest

    def _validate_staging_references(self, staged: StagedMedicine) -> None:
        """Fail closed before any write (Phase 4.23 §3).

        Checks, for every source/claim in the record: registered-source
        existence and jurisdiction agreement with the registry, excluded
        sources, latest store+extract licence decisions being exactly
        `permitted`, licence_decision_id existence/ownership, evidence
        artifact existence/status/source/jurisdiction/hash agreement,
        claim->source jurisdiction agreement, and claim document-hash
        agreement with its source. Legacy records without a registered
        `source_id` keep the pre-4.23 behaviour (no registry checks).
        """
        medicine = staged.medicine
        errors: list[str] = []
        jurisdictions: list[str] = []
        for idx, source in enumerate(staged.sources):
            jurisdiction = (source.jurisdiction or medicine.country_code).upper()
            jurisdictions.append(jurisdiction)
            if source.source_id:
                reg_rows = (
                    self._client.table("sources")
                    .select("source_id,jurisdiction,usage")
                    .eq("source_id", source.source_id)
                    .limit(1)
                    .execute()
                    .data
                    or []
                )
                if not reg_rows:
                    errors.append(
                        f"sources[{idx}].source_id {source.source_id!r} is not a registered source"
                    )
                else:
                    registered = reg_rows[0]
                    reg_jurisdiction = str(registered.get("jurisdiction") or "").upper()
                    if jurisdiction != reg_jurisdiction:
                        errors.append(
                            f"sources[{idx}].jurisdiction {jurisdiction} does not match "
                            f"registered jurisdiction {reg_jurisdiction} for {source.source_id}"
                        )
                    if registered.get("usage") == "excluded":
                        errors.append(
                            f"sources[{idx}] source {source.source_id} is excluded from ingestion"
                        )
                    latest = self._latest_licence_decisions(source.source_id)
                    for scope in ("store", "extract"):
                        if latest.get(scope) != "permitted":
                            errors.append(
                                f"sources[{idx}] licence scope {scope} for {source.source_id} "
                                f"is not permitted (latest: {latest.get(scope) or 'missing'})"
                            )
            if source.licence_decision_id:
                dec_rows = (
                    self._client.table("source_licence_decisions")
                    .select("id,source_id,scope,decision")
                    .eq("id", source.licence_decision_id)
                    .limit(1)
                    .execute()
                    .data
                    or []
                )
                if not dec_rows:
                    errors.append(f"sources[{idx}].licence_decision_id does not exist")
                else:
                    decision_row = dec_rows[0]
                    if source.source_id and decision_row.get("source_id") != source.source_id:
                        errors.append(
                            f"sources[{idx}].licence_decision_id belongs to a different source"
                        )
                    elif decision_row.get("decision") != "permitted":
                        errors.append(f"sources[{idx}].licence_decision_id is not permitted")
            if source.artifact_id:
                art_rows = (
                    self._client.table("evidence_artifacts")
                    .select("id,source_id,status,lifecycle_status,jurisdiction,sha256")
                    .eq("id", source.artifact_id)
                    .limit(1)
                    .execute()
                    .data
                    or []
                )
                if not art_rows:
                    errors.append(f"sources[{idx}].artifact_id {source.artifact_id} was not found")
                else:
                    artifact = art_rows[0]
                    if artifact.get("lifecycle_status") == "removed" or artifact.get("status") != "verified":
                        errors.append(f"sources[{idx}].artifact_id artifact is not verified/active")
                    if (
                        artifact.get("source_id") and source.source_id
                        and artifact["source_id"] != source.source_id
                    ):
                        errors.append(f"sources[{idx}].artifact_id artifact belongs to a different source")
                    if artifact.get("jurisdiction") and str(artifact["jurisdiction"]).upper() != jurisdiction:
                        errors.append(f"sources[{idx}].artifact_id artifact jurisdiction mismatch")
                    if (
                        source.source_hash and artifact.get("sha256")
                        and str(source.source_hash).lower() != str(artifact["sha256"]).lower()
                    ):
                        errors.append(f"sources[{idx}].source_hash does not match artifact sha256")
        for claim_idx, claim in enumerate(staged.claims):
            # Phase 4.24: dosage (and any unlisted type) is unrepresentable
            # even when a caller bypasses the validator and stages a
            # dataclass directly.
            if claim.claim_type not in CLAIM_TYPES:
                errors.append(
                    f"claims[{claim_idx}].claim_type {claim.claim_type!r} is not an allowed claim type"
                )
                continue
            if not (0 <= claim.source_index < len(staged.sources)):
                errors.append(
                    f"claims[{claim_idx}].source_index {claim.source_index} is out of range"
                )
                continue
            source_jurisdiction = jurisdictions[claim.source_index]
            claim_jurisdiction = (claim.jurisdiction or source_jurisdiction).upper()
            if claim_jurisdiction != source_jurisdiction:
                errors.append(
                    f"claims[{claim_idx}].jurisdiction {claim_jurisdiction} does not match "
                    f"source jurisdiction {source_jurisdiction}"
                )
            source = staged.sources[claim.source_index]
            if (
                claim.document_sha256 and source.source_hash
                and claim.document_sha256.lower() != str(source.source_hash).lower()
            ):
                errors.append(
                    f"claims[{claim_idx}].document_sha256 does not match its source hash"
                )
        if errors:
            raise ValueError("; ".join(errors))

    def attach_evidence(
        self, medicine_id: str, staged: StagedMedicine, *,
        ingestion_run_id=None, actor=None,
    ) -> dict:
        """Attach new evidence to an already-staged medicine (Phase 4.23 §4).

        Evidence-level (not record-level) idempotency: a source document
        is matched by source_row_hash, then artifact_id, then
        (document hash + reference identifier); identical claims already
        stored for the matched source are skipped, while distinct claims
        from a distinct document/version are staged as new pending-review
        candidates linked to their own source row. Nothing staged here is
        verified or published, and re-ingesting the same document adds
        nothing. Failures compensate (delete just-inserted rows) and
        re-raise. Returns counts: sources/claims added and already present.
        """
        if self._client is None:
            raise RuntimeError("database not configured")
        self._validate_staging_references(staged)
        medicine = staged.medicine
        existing_sources = (
            self._client.table("medicine_sources")
            .select("*")
            .eq("medicine_id", medicine_id)
            .execute()
            .data
            or []
        )
        existing_claim_rows = (
            self._client.table("medicine_claims")
            .select("*")
            .eq("medicine_id", medicine_id)
            .execute()
            .data
            or []
        )
        source_ids: list[str] = []
        created_sources: list[str] = []
        created_claims: list[str] = []
        created_brands: list[str] = []
        sources_added = sources_existing = 0
        claims_added = claims_existing = 0
        brands_added = 0
        try:
            for source in staged.sources:
                matched = None
                for existing in existing_sources:
                    # Phase 4.24: distinct documents/versions are evidence,
                    # never duplicates. source_row_hash is computed from
                    # (source, locator, original_text, jurisdiction) only,
                    # so the same setid/title at a new SPL version shares a
                    # row hash with the old version. A row is only the same
                    # document when every recorded document identity
                    # (hash, reference, version, artifact) agrees.
                    distinct_document = (
                        (
                            source.source_hash
                            and existing.get("source_hash")
                            and existing.get("source_hash") != source.source_hash
                        )
                        or (
                            source.reference_identifier
                            and existing.get("reference_identifier")
                            and existing.get("reference_identifier") != source.reference_identifier
                        )
                        or (
                            source.data_version is not None
                            and existing.get("data_version") is not None
                            and existing.get("data_version") != source.data_version
                        )
                        or (
                            source.artifact_id
                            and existing.get("artifact_id")
                            and existing.get("artifact_id") != source.artifact_id
                        )
                    )
                    if distinct_document:
                        continue
                    if source.source_row_hash and existing.get("source_row_hash") == source.source_row_hash:
                        matched = existing
                        break
                    if source.artifact_id and existing.get("artifact_id") == source.artifact_id:
                        matched = existing
                        break
                    if (
                        source.source_hash and source.reference_identifier
                        and existing.get("source_hash") == source.source_hash
                        and existing.get("reference_identifier") == source.reference_identifier
                    ):
                        matched = existing
                        break
                    # Legacy-source fallback: documents staged before
                    # source hashing carry only their descriptive tuple.
                    # Exact equality of the whole tuple (including data
                    # version, so a new version never matches) is the
                    # strongest identity available for such rows.
                    if (
                        existing.get("title") == source.title
                        and existing.get("url") == source.url
                        and existing.get("reference_identifier") == source.reference_identifier
                        and existing.get("data_version") == source.data_version
                        and str(existing.get("jurisdiction") or "").upper()
                        == (source.jurisdiction or medicine.country_code).upper()
                    ):
                        matched = existing
                        break
                if matched is not None:
                    source_ids.append(str(matched["id"]))
                    sources_existing += 1
                    continue
                jurisdiction = (source.jurisdiction or medicine.country_code).upper()
                inserted = (
                    self._client.table("medicine_sources")
                    .insert(
                        self._source_insert_payload(
                            medicine_id, jurisdiction, source, ingestion_run_id
                        )
                    )
                    .execute()
                    .data
                    or []
                )
                new_source_id = str(inserted[0]["id"])
                source_ids.append(new_source_id)
                created_sources.append(new_source_id)
                existing_sources.append(inserted[0])
                sources_added += 1

            # Phase 4.48: branded-product evidence attaches too. Stage-time
            # brand insertion existed, but duplicates previously discarded
            # their brands, so distinct products of an existing identity
            # lost their brand relationships (e.g. all 8,569 OpenFDA
            # medicines carried zero brands). Insert only brands not
            # already recorded for this medicine (normalized comparison).
            existing_brand_rows = (
                self._client.table("medicine_brands")
                .select("brand_name")
                .eq("medicine_id", medicine_id)
                .execute()
                .data
                or []
            )
            existing_brand_norms = {
                normalize_name(str(r.get("brand_name") or ""))
                for r in existing_brand_rows
            }
            for brand in medicine.brand_names:
                if not brand or not brand.strip():
                    continue
                normalized_brand = normalize_name(brand)
                if normalized_brand in existing_brand_norms:
                    continue
                inserted_brand = (
                    self._client.table("medicine_brands")
                    .insert(
                        {
                            "medicine_id": medicine_id,
                            "brand_name": brand.strip(),
                            "normalized_brand_name": normalized_brand,
                            "country_code": medicine.country_code.upper(),
                        }
                    )
                    .execute()
                    .data
                    or []
                )
                if inserted_brand:
                    created_brands.append(str(inserted_brand[0]["id"]))
                    existing_brand_norms.add(normalized_brand)
                    brands_added += 1

            def _claim_key(row_source_id, claim_type, text, locator):
                return (
                    str(row_source_id), claim_type,
                    normalize_claim_text(str(text or "")), locator or "",
                )

            claim_keys = {
                _claim_key(c.get("source_id"), c.get("claim_type"), c.get("claim_text"), c.get("evidence_locator"))
                for c in existing_claim_rows
            }
            for claim in staged.claims:
                sid = source_ids[claim.source_index]
                key = _claim_key(sid, claim.claim_type, claim.claim_text, claim.evidence_locator)
                if key in claim_keys:
                    claims_existing += 1
                    continue
                source_jurisdiction = (
                    staged.sources[claim.source_index].jurisdiction or medicine.country_code
                ).upper()
                inserted_claim = (
                    self._client.table("medicine_claims").insert(
                        self._claim_insert_payload(
                            medicine_id, sid,
                            (claim.jurisdiction or source_jurisdiction).upper(), claim,
                        )
                    ).execute().data or []
                )
                if inserted_claim:
                    created_claims.append(str(inserted_claim[0]["id"]))
                claim_keys.add(key)
                claims_added += 1
        except Exception:
            for claim_id in reversed(created_claims):
                self._delete_row_best_effort("medicine_claims", claim_id)
            for source_id in reversed(created_sources):
                self._delete_row_best_effort("medicine_sources", source_id)
            for brand_id in reversed(created_brands):
                self._delete_row_best_effort("medicine_brands", brand_id)
            raise
        if sources_added or claims_added or brands_added:
            self._record_audit(
                medicine_id, "source_added", actor,
                {
                    "sources_added": sources_added,
                    "sources_existing": sources_existing,
                    "claims_added": claims_added,
                    "claims_existing": claims_existing,
                    "brands_added": brands_added,
                },
                ingestion_run_id,
            )
        return {
            "sources_added": sources_added,
            "sources_existing": sources_existing,
            "claims_added": claims_added,
            "claims_existing": claims_existing,
            "brands_added": brands_added,
        }

    def _get_or_create_ingredient(self, ingredient) -> str:
        ingredient_id, _created = self._get_or_create_ingredient_tracked(ingredient)
        return ingredient_id

    def _get_or_create_ingredient_tracked(self, ingredient) -> tuple[str, bool]:
        normalized = normalize_name(ingredient.name)
        existing = (
            self._client.table("ingredients")
            .select("id")
            .eq("normalized_name", normalized)
            .limit(1)
            .execute()
            .data
            or []
        )
        if existing:
            return str(existing[0]["id"]), False
        inserted = (
            self._client.table("ingredients")
            .insert(
                {
                    "name": ingredient.name.strip(),
                    "normalized_name": normalized,
                    "cas_number": ingredient.cas_number,
                    "is_published": False,
                }
            )
            .execute()
            .data
            or []
        )
        return str(inserted[0]["id"]), True

    def sources_for_medicine(self, medicine_id: str) -> list[dict]:
        if self._client is None:
            return []
        try:
            return (
                self._client.table("medicine_sources")
                .select("*")
                .eq("medicine_id", medicine_id)
                .execute()
                .data
                or []
            )
        except Exception as exc:
            logger.warning("sources_for_medicine failed: %s", type(exc).__name__)
            return []

    def list_pending_medicines(self, jurisdiction: str | None = None, limit: int = 50) -> list[dict]:
        if self._client is None:
            return []
        try:
            query = (
                self._client.table("medicines")
                .select("*")
                .eq("verification_status", "pending_review")
                .eq("is_published", False)
            )
            if jurisdiction:
                query = query.eq("country_code", jurisdiction.strip().upper())
            return query.limit(limit).execute().data or []
        except Exception as exc:
            logger.warning("list_pending_medicines failed: %s", type(exc).__name__)
            return []

    # -- review / publication transitions -----------------------------------
    # Phase 2.3: every decision is audited with actor and reason; verified
    # claims/sources are never silently modified (corrections supersede).

    def verify_source(self, source_id: str, reviewer: str, notes: str | None = None) -> dict:
        source = self._fetch_one("medicine_sources", source_id)
        if source is None:
            raise ValueError(f"source {source_id} not found")
        if source.get("licence_status") == "restricted":
            raise ValueError("source licence is restricted; it cannot serve as claim evidence")
        payload = {
            "is_verified": True,
            "verification_status": "verified",
            "verified_at": _now_iso(),
            "reviewer": reviewer,
        }
        if notes:
            payload["review_notes"] = notes
        updated = self._update("medicine_sources", source_id, payload)
        self._record_audit(
            source.get("medicine_id"),
            "source_verified",
            reviewer,
            {"source_id": source_id, "reviewer": reviewer, "notes": notes},
        )
        return updated

    def reject_source(self, source_id: str, reviewer: str, reason: str) -> dict:
        source = self._fetch_one("medicine_sources", source_id)
        if source is None:
            raise ValueError(f"source {source_id} not found")
        updated = self._update("medicine_sources", source_id, {
            "is_verified": False,
            "verification_status": "rejected",
            "verified_at": None,
            "reviewer": reviewer,
            "review_notes": reason,
        })
        self._record_audit(
            source.get("medicine_id"),
            "source_rejected",
            reviewer,
            {"source_id": source_id, "reviewer": reviewer, "reason": reason},
        )
        return updated

    def latest_licence_decision(self, source_id: str, scope: str = "store") -> tuple[str, str | None] | None:
        """Latest recorded licence decision for (source, scope), or None.

        Decisions are append-only; the newest row wins. Used by the
        ingestion pipeline to propagate recorded permissions into
        staged source rows (Phase 4.46 Part D) instead of leaving the
        adapter default ``unknown``.
        """
        if self._client is None or not source_id:
            return None
        rows = (
            self._client.table("source_licence_decisions")
            .select("decision,restrictions")
            .eq("source_id", source_id)
            .eq("scope", scope)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
            .data
        )
        if not rows:
            return None
        return rows[0].get("decision"), rows[0].get("restrictions")

    def set_source_licence(self, source_id: str, reviewer: str, licence_status: str, notes: str | None = None) -> dict:
        """Record the licence/reuse decision, separate from authenticity."""
        if licence_status not in ("unknown", "permitted", "restricted"):
            raise ValueError("licence_status must be one of unknown, permitted, restricted")
        source = self._fetch_one("medicine_sources", source_id)
        if source is None:
            raise ValueError(f"source {source_id} not found")
        payload = {"licence_status": licence_status}
        if notes:
            payload["licence_notes"] = notes
        updated = self._update("medicine_sources", source_id, payload)
        self._record_audit(
            source.get("medicine_id"),
            "updated",
            reviewer,
            {
                "source_id": source_id,
                "reviewer": reviewer,
                "previous_licence_status": source.get("licence_status", "unknown"),
                "licence_status": licence_status,
                "notes": notes,
            },
        )
        return updated

    def verify_claim(self, claim_id: str, reviewer: str | None = None, notes: str | None = None) -> dict:
        # Claim-level verification only: records the individual reviewer and
        # never derives verification from the parent source. Callers that
        # verify a claim should pass who reviewed it.
        claim = self._fetch_one("medicine_claims", claim_id)
        if claim is None:
            raise ValueError(f"claim {claim_id} not found")
        previous_status = claim.get("verification_status", "pending_review")
        if previous_status in ("rejected", "superseded"):
            raise ValueError(f"cannot verify a {previous_status} claim")
        payload = {
            "is_verified": True,
            "verification_status": "verified",
            "reviewed_at": _now_iso(),
        }
        if reviewer:
            payload["reviewer"] = reviewer
        if notes:
            payload["review_notes"] = notes
        updated = self._update("medicine_claims", claim_id, payload)
        self._record_audit(
            claim.get("medicine_id"),
            "claim_verified",
            reviewer,
            {"claim_id": claim_id, "reviewer": reviewer, "notes": notes, "previous_status": previous_status},
        )
        return updated

    def reject_claim(self, claim_id: str, reviewer: str, reason: str) -> dict:
        claim = self._fetch_one("medicine_claims", claim_id)
        if claim is None:
            raise ValueError(f"claim {claim_id} not found")
        previous_status = claim.get("verification_status", "pending_review")
        if previous_status == "superseded":
            raise ValueError("cannot reject a superseded claim")
        updated = self._update("medicine_claims", claim_id, {
            "is_verified": False,
            "verification_status": "rejected",
            "reviewer": reviewer,
            "reviewed_at": _now_iso(),
            "review_notes": reason,
        })
        self._record_audit(
            claim.get("medicine_id"),
            "claim_rejected",
            reviewer,
            {"claim_id": claim_id, "reviewer": reviewer, "reason": reason, "previous_status": previous_status},
        )
        return updated

    def request_correction(self, claim_id: str, reviewer: str, notes: str) -> dict:
        claim = self._fetch_one("medicine_claims", claim_id)
        if claim is None:
            raise ValueError(f"claim {claim_id} not found")
        previous_status = claim.get("verification_status", "pending_review")
        if previous_status == "superseded":
            raise ValueError("cannot request correction of a superseded claim")
        updated = self._update("medicine_claims", claim_id, {
            "is_verified": False,
            "verification_status": "needs_correction",
            "reviewer": reviewer,
            "reviewed_at": _now_iso(),
            "review_notes": notes,
        })
        self._record_audit(
            claim.get("medicine_id"),
            "claim_correction_requested",
            reviewer,
            {"claim_id": claim_id, "reviewer": reviewer, "notes": notes, "previous_status": previous_status},
        )
        return updated

    def correct_claim(self, claim_id: str, reviewer: str, new_text: str, reason: str,
                      *, parser_name: str | None = None, parser_version: str | None = None,
                      extraction_run_id: str | None = None) -> dict:
        """Supersede a claim with a corrected new version; history preserved.

        The old claim's text, reviewer, and timestamps are never edited. It
        becomes `superseded` (and immediately leaves retrieval), and the new
        claim starts again as `pending_review` at the next data_version.
        Evidence traceability (locator, document hash, classification) is
        carried forward from the superseded claim — a correction of the
        same passage in the same document — while parser/run stamps default
        to the original extraction and may be overridden when the corrected
        text was genuinely re-extracted (Phase 4.24 bounded re-extraction).
        """
        old = self._fetch_one("medicine_claims", claim_id)
        if old is None:
            raise ValueError(f"claim {claim_id} not found")
        if old.get("verification_status") == "superseded":
            raise ValueError("cannot correct a superseded claim")
        cleaned = new_text.strip() if isinstance(new_text, str) else ""
        if not cleaned or len(cleaned) > 8000:
            raise ValueError("corrected claim text is required (at most 8000 characters)")
        inserted = (
            self._client.table("medicine_claims")
            .insert(
                {
                    "medicine_id": old.get("medicine_id"),
                    "source_id": old.get("source_id"),
                    "claim_type": old.get("claim_type"),
                    "claim_text": cleaned,
                    "jurisdiction": old.get("jurisdiction"),
                    "is_verified": False,
                    "verification_status": "pending_review",
                    "data_version": (old.get("data_version") or 1) + 1,
                    "review_notes": f"Correction by {reviewer}: {reason}",
                    "supersedes_claim_id": claim_id,
                    # Evidence traceability carried forward (same document
                    # and passage); parser/run overridable on re-extraction.
                    "evidence_locator": old.get("evidence_locator"),
                    "document_sha256": old.get("document_sha256"),
                    "parser_name": parser_name or old.get("parser_name"),
                    "parser_version": parser_version or old.get("parser_version"),
                    "extraction_run_id": extraction_run_id or old.get("extraction_run_id"),
                    "evidence_classification": old.get("evidence_classification"),
                }
            )
            .execute()
            .data
            or []
        )
        if not inserted:
            raise RuntimeError("corrected claim insert returned no row")
        new_claim = inserted[0]
        new_claim_id = str(new_claim["id"])
        self._update("medicine_claims", claim_id, {
            "is_verified": False,
            "verification_status": "superseded",
            "superseded_by_claim_id": new_claim_id,
        })
        self._record_audit(
            old.get("medicine_id"),
            "claim_corrected",
            reviewer,
            {
                "old_claim_id": claim_id,
                "new_claim_id": new_claim_id,
                "previous_text": old.get("claim_text"),
                "new_text": cleaned,
                "reason": reason,
                "reviewer": reviewer,
            },
        )
        return new_claim

    def _assert_publishable(self, medicine: dict) -> None:
        """Enforce medicine-level publication evidence (Phase 2.3).

        One verified claim is never enough: there must be a verified source,
        at least one verified claim, no undecided claims left, every verified
        claim must rest on a verified source, and every verified claim's
        jurisdiction must match the medicine's country.
        """
        medicine_id = str(medicine["id"])
        sources = (
            self._client.table("medicine_sources").select("*").eq("medicine_id", medicine_id).execute().data or []
        )
        claims = (
            self._client.table("medicine_claims").select("*").eq("medicine_id", medicine_id).execute().data or []
        )
        sources_by_id = {str(s.get("id")): s for s in sources}
        errors: list[str] = []
        if not any(s.get("is_verified") for s in sources):
            errors.append("medicine has no verified source")
        verified_claims = [c for c in claims if c.get("verification_status") == "verified" and c.get("is_verified")]
        if not verified_claims:
            errors.append("medicine has no verified claim")
        undecided = [
            c for c in claims if c.get("verification_status", "pending_review") in ("pending_review", "needs_correction")
        ]
        if undecided:
            errors.append(f"medicine has {len(undecided)} undecided claim(s) awaiting review")
        unverified_source_claims = [
            str(c.get("id"))
            for c in verified_claims
            if not (sources_by_id.get(str(c.get("source_id", ""))) or {}).get("is_verified")
        ]
        if unverified_source_claims:
            errors.append("verified claim(s) rely on unverified sources: " + ", ".join(unverified_source_claims))
        country = str(medicine.get("country_code") or "").upper()
        mismatched = [
            str(c.get("id"))
            for c in verified_claims
            if c.get("jurisdiction") and str(c["jurisdiction"]).upper() != country
        ]
        if mismatched:
            errors.append(
                f"verified claim(s) jurisdiction does not match medicine country {country}: " + ", ".join(mismatched)
            )
        # Phase 4.24: document-version metadata completeness for registered
        # sources. A verified claim resting on a registered source whose
        # document hash, reference identifier (e.g. SPL setid) or data
        # version is missing cannot be tied to an exact document version,
        # so the medicine cannot be verified/published on it. Legacy
        # unregistered sources (source_id NULL) are exempt.
        incomplete_version_sources: list[str] = []
        for claim in verified_claims:
            source = sources_by_id.get(str(claim.get("source_id", ""))) or {}
            if source.get("source_id") and (
                not source.get("source_hash")
                or not source.get("reference_identifier")
                or source.get("data_version") is None
            ):
                incomplete_version_sources.append(str(source.get("id")))
        if incomplete_version_sources:
            errors.append(
                "verified claim(s) rely on registered sources with incomplete "
                "document version metadata: " + ", ".join(sorted(set(incomplete_version_sources)))
            )
        if errors:
            raise ValueError("; ".join(errors))

    def _assert_publish_licence(self, medicine_id: str) -> None:
        """Phase 4.24: publication requires the `publish` licence scope.

        For every registered source relied on by a verified claim, the
        latest recorded `publish` licence decision must be exactly
        `permitted`. Private store/extract permission never implies
        publication rights. Sources without a registered source_id
        (legacy rows) are exempt, as before.
        """
        claims = (
            self._client.table("medicine_claims").select("*").eq("medicine_id", medicine_id).execute().data or []
        )
        sources = (
            self._client.table("medicine_sources").select("*").eq("medicine_id", medicine_id).execute().data or []
        )
        sources_by_id = {str(s.get("id")): s for s in sources}
        registered_ids = {
            str(sources_by_id[str(c.get("source_id", ""))].get("source_id"))
            for c in claims
            if c.get("verification_status") == "verified" and c.get("is_verified")
            and sources_by_id.get(str(c.get("source_id", "")))
            and sources_by_id[str(c.get("source_id", ""))].get("source_id")
        }
        errors: list[str] = []
        for source_id in sorted(registered_ids):
            latest = self._latest_licence_decisions(source_id)
            if latest.get("publish") != "permitted":
                errors.append(
                    f"missing required licence scope publish for source {source_id} "
                    f"(latest: {latest.get('publish') or 'missing'})"
                )
        if errors:
            raise ValueError("; ".join(errors))

    def verify_medicine(self, medicine_id: str, reviewer: str, actor: str | None = None) -> dict:
        medicine = self._fetch_one("medicines", medicine_id)
        if medicine is None:
            raise ValueError(f"medicine {medicine_id} not found")
        if medicine.get("verification_status") == "rejected":
            raise ValueError("rejected medicines cannot be verified")
        self._assert_publishable(medicine)
        updated = self._update("medicines", medicine_id, {
            "verification_status": "verified",
            "verified_by": reviewer,
            "verified_at": _now_iso(),
        })
        self._record_audit(medicine_id, "verified", actor or reviewer, {"reviewer": reviewer})
        return updated

    def publish_medicine(self, medicine_id: str, actor: str | None = None) -> dict:
        medicine = self._fetch_one("medicines", medicine_id)
        if medicine is None:
            raise ValueError(f"medicine {medicine_id} not found")
        if medicine.get("verification_status") != "verified":
            raise ValueError("only verified medicines can be published")
        # Re-check evidence at publication time: a claim corrected or a
        # source rejected after verification must stop publication.
        self._assert_publishable(medicine)
        # Phase 4.24: licence permission is a publication input, checked
        # separately from clinical/medicine verification above.
        self._assert_publish_licence(medicine_id)
        updated = self._update("medicines", medicine_id, {"is_published": True})
        self._record_audit(medicine_id, "published", actor, {"data_version": medicine.get("data_version")})
        return updated

    def reject_medicine(self, medicine_id: str, actor: str | None = None, reason: str | None = None) -> dict:
        updated = self._update("medicines", medicine_id, {
            "verification_status": "rejected",
            "is_published": False,
            "verified_at": None,
            "verified_by": None,
        })
        if not updated:
            raise ValueError(f"medicine {medicine_id} not found")
        self._record_audit(medicine_id, "rejected", actor, {"reason": reason} if reason else {})
        return updated

    def rollback_publication(self, medicine_id: str, actor: str | None = None, reason: str | None = None) -> dict:
        medicine = self._fetch_one("medicines", medicine_id)
        if medicine is None:
            raise ValueError(f"medicine {medicine_id} not found")
        previous_version = medicine.get("data_version") or 1
        updated = self._update("medicines", medicine_id, {
            "is_published": False,
            "verification_status": "pending_review",
            "verified_at": None,
            "verified_by": None,
            "data_version": previous_version + 1,
        })
        self._record_audit(
            medicine_id,
            "rolled_back",
            actor,
            {"reason": reason, "previous_data_version": previous_version},
        )
        return updated

    def rollback_run(self, run_id: str, actor: str | None = None) -> int:
        """Unpublish everything a single ingestion run staged and published.

        Finds medicines whose `staged` audit row carries this run id and
        rolls back those currently published; unpublished staged records
        are left for normal review/rejection. Marks the run `rolled_back`.
        Returns the number of publications rolled back.
        """
        if self._client is None:
            raise RuntimeError("database not configured")
        audit_rows = (
            self._client.table("medicine_audit_log")
            .select("medicine_id")
            .eq("ingestion_run_id", run_id)
            .eq("action", "staged")
            .execute()
            .data
            or []
        )
        medicine_ids = list(dict.fromkeys(str(r["medicine_id"]) for r in audit_rows if r.get("medicine_id")))
        rolled_back = 0
        for medicine_id in medicine_ids:
            medicine = self._fetch_one("medicines", medicine_id)
            if medicine is not None and medicine.get("is_published"):
                self.rollback_publication(
                    medicine_id, actor=actor, reason=f"ingestion run rollback: {run_id}"
                )
                rolled_back += 1
        self._client.table("ingestion_runs").update({"status": "rolled_back"}).eq("id", run_id).execute()
        return rolled_back

    # -- helpers --------------------------------------------------------------

    # -- RxNorm identity mappings (Phase 2.6) -------------------------------
    #
    # Terminology proposals only. Nothing here verifies a medicine or a
    # claim, publishes anything, or merges records across jurisdictions:
    # every row is scoped to one medicine_id, and an accepted (manually
    # reviewed) mapping blocks all further automated staging for that
    # medicine.

    _MAPPING_SELECT = (
        "id,medicine_id,mapping_kind,proposed_rxcui,proposed_name,tty,"
        "match_classification,match_score,ingredient_rxcui,ingredient_name,"
        "ndc_count,release_version,endpoint,retrieved_at,review_status,"
        "reviewer,reviewed_at,review_notes,created_at"
    )

    def brands_for_medicine(self, medicine_id: str) -> list[str]:
        if self._client is None or not medicine_id:
            return []
        try:
            rows = (
                self._client.table("medicine_brands")
                .select("brand_name")
                .eq("medicine_id", medicine_id)
                .execute()
                .data
                or []
            )
            return [str(r["brand_name"]) for r in rows if r.get("brand_name")]
        except Exception as exc:
            logger.warning("brands_for_medicine failed: %s", type(exc).__name__)
            return []

    def ingredients_for_medicine(self, medicine_id: str) -> list[dict]:
        """Stored ingredients of a medicine: [{id, name, strength_text}]."""
        if self._client is None or not medicine_id:
            return []
        try:
            links = (
                self._client.table("medicine_ingredients")
                .select("ingredient_id,strength_text")
                .eq("medicine_id", medicine_id)
                .execute()
                .data
                or []
            )
            if not links:
                return []
            ingredient_ids = [str(link["ingredient_id"]) for link in links if link.get("ingredient_id")]
            names_by_id: dict[str, str] = {}
            if ingredient_ids:
                rows = (
                    self._client.table("ingredients")
                    .select("id,name")
                    .in_("id", ingredient_ids)
                    .execute()
                    .data
                    or []
                )
                names_by_id = {str(r["id"]): str(r.get("name") or "") for r in rows}
            return [
                {
                    "id": str(link.get("ingredient_id")),
                    "name": names_by_id.get(str(link.get("ingredient_id")), ""),
                    "strength_text": link.get("strength_text"),
                }
                for link in links
            ]
        except Exception as exc:
            logger.warning("ingredients_for_medicine failed: %s", type(exc).__name__)
            return []

    def identity_mappings_for_medicine(self, medicine_id: str) -> list[dict]:
        if self._client is None:
            raise RuntimeError("database not configured")
        return (
            self._client.table("medicine_identity_mappings")
            .select(self._MAPPING_SELECT)
            .eq("medicine_id", medicine_id)
            .execute()
            .data
            or []
        )

    def stage_identity_mappings(self, medicine_id: str, mappings: list[dict], actor: str | None) -> dict:
        """Stage pending_review RxNorm proposals for one medicine.

        Idempotent per (kind, RxCUI, release_version): already-known
        proposals are counted as skipped, never duplicated or revived.
        If any accepted mapping exists for the medicine, nothing is
        staged (manually reviewed identity is never overwritten).
        Returns {"staged": [...], "skipped_existing": int, "protected": bool}.
        """
        if self._client is None:
            raise RuntimeError("database not configured")
        existing = self.identity_mappings_for_medicine(medicine_id)
        if any(m.get("review_status") == "accepted" for m in existing):
            return {"staged": [], "skipped_existing": 0, "protected": True}
        known = {
            (str(m.get("mapping_kind")), str(m.get("proposed_rxcui")), str(m.get("release_version")))
            for m in existing
        }
        staged: list[dict] = []
        skipped = 0
        for mapping in mappings:
            kind = mapping.get("mapping_kind")
            classification = mapping.get("match_classification")
            if kind not in IDENTITY_MAPPING_KINDS:
                raise ValueError(f"unknown mapping_kind: {kind!r}")
            if classification not in IDENTITY_MAPPING_CLASSIFICATIONS:
                raise ValueError(f"unknown match_classification: {classification!r}")
            key = (kind, str(mapping.get("proposed_rxcui")), str(mapping.get("release_version")))
            if key in known:
                skipped += 1
                continue
            bracket_match = _BRACKETED_RE.search(str(mapping.get("proposed_name") or ""))
            inserted = (
                self._client.table("medicine_identity_mappings")
                .insert(
                    {
                        "medicine_id": medicine_id,
                        "mapping_kind": kind,
                        "proposed_rxcui": str(mapping["proposed_rxcui"]),
                        "proposed_name": mapping.get("proposed_name"),
                        # Repo-maintained normalized lookup keys (Phase
                        # 2.7.1): term-scoped equality queries run on
                        # these columns instead of scanning all mappings.
                        "proposed_name_normalized": normalize_name(
                            str(mapping.get("proposed_name") or "")
                        )
                        or None,
                        "ingredient_name_normalized": normalize_name(
                            str(mapping.get("ingredient_name") or "")
                        )
                        or None,
                        "brand_name_normalized": (
                            normalize_name(bracket_match.group(1)) or None
                            if kind == "brand" and bracket_match
                            else None
                        ),
                        "tty": mapping.get("tty"),
                        "match_classification": classification,
                        "match_score": mapping.get("match_score"),
                        "ingredient_rxcui": mapping.get("ingredient_rxcui"),
                        "ingredient_name": mapping.get("ingredient_name"),
                        "ndc_count": mapping.get("ndc_count"),
                        "release_version": mapping["release_version"],
                        "endpoint": mapping["endpoint"],
                        "retrieved_at": mapping["retrieved_at"],
                        "review_status": "pending_review",
                        "reviewer": None,
                        "reviewed_at": None,
                        "review_notes": mapping.get("review_notes"),
                    }
                )
                .execute()
                .data
                or []
            )
            if inserted:
                staged.append(inserted[0])
                known.add(key)
        if staged:
            self._record_audit(
                medicine_id,
                "identity_enrichment_proposed",
                actor,
                {
                    "staged": len(staged),
                    "skipped_existing": skipped,
                    "release_version": mappings[0].get("release_version") if mappings else None,
                },
            )
        return {"staged": staged, "skipped_existing": skipped, "protected": False}

    def list_pending_identity_mappings(self, limit: int = 50) -> list[dict]:
        if self._client is None:
            raise RuntimeError("database not configured")
        return (
            self._client.table("medicine_identity_mappings")
            .select(self._MAPPING_SELECT)
            .eq("review_status", "pending_review")
            .limit(limit)
            .execute()
            .data
            or []
        )

    def review_identity_mapping(
        self, mapping_id: str, reviewer: str, decision: str, reason: str | None = None
    ) -> dict:
        """Accept or reject one pending mapping; stamps reviewer + time."""
        if decision not in ("accepted", "rejected"):
            raise ValueError("decision must be 'accepted' or 'rejected'")
        if decision == "rejected" and not (reason and reason.strip()):
            raise ValueError("a rejection reason is required")
        row = self._fetch_one("medicine_identity_mappings", mapping_id)
        if row is None:
            raise ValueError(f"identity mapping {mapping_id} not found")
        if row.get("review_status") != "pending_review":
            raise ValueError(f"cannot review a {row.get('review_status')} mapping")
        if decision == "accepted":
            # One accepted identity per (medicine, kind): a stale proposal
            # from an earlier release (or a second candidate) must never
            # become a duplicate accepted mapping alongside the reviewed
            # one. Rejecting stale rows remains allowed (cleanup only).
            existing_accepted = (
                self._client.table("medicine_identity_mappings")
                .select("id")
                .eq("medicine_id", row.get("medicine_id"))
                .eq("mapping_kind", row.get("mapping_kind"))
                .eq("review_status", "accepted")
                .limit(1)
                .execute()
                .data
                or []
            )
            if existing_accepted:
                raise ValueError(
                    "medicine already has an accepted "
                    f"{row.get('mapping_kind')} identity mapping; "
                    "refusing to create a duplicate accepted mapping"
                )
        updated = self._update(
            "medicine_identity_mappings",
            mapping_id,
            {
                "review_status": decision,
                "reviewer": reviewer,
                "reviewed_at": _now_iso(),
                "review_notes": reason,
            },
        )
        self._record_audit(
            str(row.get("medicine_id")),
            "identity_mapping_reviewed",
            reviewer,
            {"mapping_id": mapping_id, "decision": decision, "proposed_rxcui": row.get("proposed_rxcui")},
        )
        return updated

    def accepted_identity_rxcui(self, medicine_id: str, kind: str = "generic") -> str | None:
        """The manually accepted RxCUI for (medicine, kind), if any."""
        if self._client is None:
            return None
        rows = (
            self._client.table("medicine_identity_mappings")
            .select("proposed_rxcui")
            .eq("medicine_id", medicine_id)
            .eq("mapping_kind", kind)
            .eq("review_status", "accepted")
            .limit(1)
            .execute()
            .data
            or []
        )
        return str(rows[0]["proposed_rxcui"]) if rows else None

    def _fetch_one(self, table: str, row_id: str) -> dict | None:
        if self._client is None:
            raise RuntimeError("database not configured")
        rows = (
            self._client.table(table)
            .select("*")
            .eq("id", row_id)
            .limit(1)
            .execute()
            .data
            or []
        )
        return rows[0] if rows else None

    def _update(self, table: str, row_id: str, payload: dict) -> dict:
        if self._client is None:
            raise RuntimeError("database not configured")
        rows = (
            self._client.table(table)
            .update(payload)
            .eq("id", row_id)
            .execute()
            .data
            or []
        )
        if not rows:
            raise ValueError(f"{table} row {row_id} not found")
        return rows[0]

    def _record_audit(self, medicine_id, action, actor, details, ingestion_run_id=None) -> None:
        if self._client is None:
            return
        self._client.table("medicine_audit_log").insert(
            {
                "medicine_id": medicine_id,
                "ingestion_run_id": ingestion_run_id,
                "action": action,
                "actor": actor,
                "details": details or {},
            }
        ).execute()
