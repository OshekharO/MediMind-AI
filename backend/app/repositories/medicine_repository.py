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
from datetime import datetime, timezone

from app.ingestion.normalizer import normalize_key, normalize_name, normalize_strength_text, strength_key
from app.models import StagedMedicine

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


def _safe_term(term: str) -> str:
    # Strip LIKE wildcards so user text cannot widen the search.
    return term.replace("%", " ").replace("_", " ").strip().lower()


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
            try:
                for column in _IDENTITY_COLUMNS:
                    rows = self._published_query(jurisdiction).ilike(column, f"%{safe}%").limit(5).execute().data or []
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
                    .ilike("normalized_brand_name", f"%{safe}%")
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
                    .ilike("normalized_name", f"%{safe}%")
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

    def _published_query(self, jurisdiction: str | None = None):
        query = (
            self._client.table("medicines")
            .select(_MEDICINE_SELECT)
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
                .select("claim_type,claim_text,source_id,jurisdiction,reviewer,reviewed_at")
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
                        "claim_type": claim.get("claim_type"),
                        "claim_text": claim.get("claim_text"),
                        "jurisdiction": claim.get("jurisdiction"),
                        "reviewer": claim.get("reviewer"),
                        "reviewed_at": claim.get("reviewed_at"),
                        "is_verified": claim.get("is_verified", False),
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
        if self._client is None:
            raise RuntimeError("database not configured")
        medicine = staged.medicine
        strength_display = normalize_strength_text(medicine.strength_text)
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
            self._client.table("medicine_brands").insert(
                {
                    "medicine_id": medicine_id,
                    "brand_name": brand.strip(),
                    "normalized_brand_name": normalize_name(brand),
                    "country_code": medicine.country_code.upper(),
                }
            ).execute()

        for ingredient in medicine.ingredients:
            ingredient_id = self._get_or_create_ingredient(ingredient)
            self._client.table("medicine_ingredients").insert(
                {
                    "medicine_id": medicine_id,
                    "ingredient_id": ingredient_id,
                    "strength_text": normalize_strength_text(ingredient.strength_text),
                }
            ).execute()

        source_ids: list[str] = []
        source_jurisdictions: list[str] = []
        for source in staged.sources:
            jurisdiction = (source.jurisdiction or medicine.country_code).upper()
            source_jurisdictions.append(jurisdiction)
            inserted = (
                self._client.table("medicine_sources")
                .insert(
                    {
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
                    }
                )
                .execute()
                .data
                or []
            )
            source_ids.append(str(inserted[0]["id"]))

        for claim in staged.claims:
            self._client.table("medicine_claims").insert(
                {
                    "medicine_id": medicine_id,
                    "source_id": source_ids[claim.source_index],
                    "claim_type": claim.claim_type,
                    "claim_text": claim.claim_text,
                    "is_verified": False,
                    "verification_status": "pending_review",
                    "data_version": 1,
                    "jurisdiction": (claim.jurisdiction or source_jurisdictions[claim.source_index]).upper(),
                }
            ).execute()

        self._record_audit(
            medicine_id,
            "staged",
            actor,
            {"source_count": len(source_ids), "claim_count": len(staged.claims)},
            ingestion_run_id,
        )
        return medicine_id

    def _get_or_create_ingredient(self, ingredient) -> str:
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
            return str(existing[0]["id"])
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
        return str(inserted[0]["id"])

    # -- review / publication transitions -----------------------------------

    def verify_source(self, source_id: str, reviewer: str) -> dict:
        updated = self._update("medicine_sources", source_id, {
            "is_verified": True,
            "verified_at": _now_iso(),
            "reviewer": reviewer,
        })
        if not updated:
            raise ValueError(f"source {source_id} not found")
        return updated

    def verify_claim(self, claim_id: str, reviewer: str | None = None) -> dict:
        # Claim-level verification only: records the individual reviewer and
        # never derives verification from the parent source. Callers that
        # verify a claim should pass who reviewed it.
        payload = {
            "is_verified": True,
            "verification_status": "verified",
        }
        if reviewer:
            payload["reviewer"] = reviewer
            payload["reviewed_at"] = _now_iso()
        updated = self._update("medicine_claims", claim_id, payload)
        if not updated:
            raise ValueError(f"claim {claim_id} not found")
        return updated

    def verify_medicine(self, medicine_id: str, reviewer: str, actor: str | None = None) -> dict:
        medicine = self._fetch_one("medicines", medicine_id)
        if medicine is None:
            raise ValueError(f"medicine {medicine_id} not found")
        if medicine.get("verification_status") == "rejected":
            raise ValueError("rejected medicines cannot be verified")
        verified_sources = (
            self._client.table("medicine_sources")
            .select("id")
            .eq("medicine_id", medicine_id)
            .eq("is_verified", True)
            .limit(1)
            .execute()
            .data
            or []
        )
        if not verified_sources:
            raise ValueError("medicine has no verified source")
        verified_claims = (
            self._client.table("medicine_claims")
            .select("id")
            .eq("medicine_id", medicine_id)
            .eq("is_verified", True)
            .limit(1)
            .execute()
            .data
            or []
        )
        if not verified_claims:
            raise ValueError("medicine has no verified claim")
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
