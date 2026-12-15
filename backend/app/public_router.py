"""Public medicine directory (Phase 4.36 public launch).

Serves ONLY identity-verified medicines (`verification_status='verified'`)
with their identity facts, ingredients, and source attribution. Clinical
claims are served only when the medicine is published AND the claim is
verified -- the same rule as chat retrieval -- so pending/unverified
claims are never exposed publicly. Every other verified medicine reports
an honest `clinical_status: "unavailable"` state instead of invented facts.

No authentication: this is the public read surface. Writes are impossible
here by construction (SELECT only).
"""

import os

from fastapi import APIRouter, Depends, HTTPException
from psycopg.rows import dict_row

from app.db_pool import pooled_connection

public_router = APIRouter(prefix="/api/public", tags=["public"])

JURISDICTIONS = {"IN", "US", "GB", "EU", "GLOBAL"}


class PublicDirectoryService:
    def __init__(self, database_url: str | None = None):
        self._database_url = database_url or os.environ.get("DATABASE_URL", "")

    def _connect(self):
        return pooled_connection(self._database_url)

    @staticmethod
    def _escape_like(term: str) -> str:
        return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    def list_medicines(self, *, q: str = "", jurisdiction: str | None = None,
                       limit: int = 25, offset: int = 0) -> dict:
        clauses = ["m.verification_status = 'verified'"]
        params: list = []
        if jurisdiction:
            clauses.append("m.country_code = %s")
            params.append(jurisdiction)
        if q.strip():
            pattern = f"%{self._escape_like(q.strip().casefold())}%"
            clauses.append(
                "(m.normalized_name ilike %s escape '\\'"
                " or m.generic_name ilike %s escape '\\'"
                " or exists (select 1 from public.medicine_brands b"
                " where b.medicine_id = m.id"
                " and b.normalized_brand_name ilike %s escape '\\'))")
            params += [pattern, pattern, pattern]
        where = " and ".join(clauses)
        params_tail = params
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"select count(*) n from public.medicines m where {where}",
                    params_tail,
                )
                total = cur.fetchone()["n"]
                cur.execute(
                    "select m.id, m.generic_name, m.strength_text, m.dosage_form,"
                    " m.route_of_admin, m.country_code, m.regulatory_status,"
                    " m.manufacturer, m.is_published"
                    f" from public.medicines m where {where}"
                    " order by m.generic_name asc, m.strength_text asc nulls last,"
                    " m.dosage_form asc nulls last"
                    " limit %s offset %s",
                    [*params_tail, limit, offset],
                )
                rows = cur.fetchall()
                items = [self._item(row, published_claims=0) for row in rows]
                self._attach(conn, cur, items)
                # Published-claims counts (0 unless medicine published).
                if items:
                    cur.execute(
                        "select c.medicine_id, count(*) n from public.medicine_claims c"
                        " where c.medicine_id = any(%s)"
                        " and c.verification_status = 'verified'"
                        " group by 1",
                        ([it["id"] for it in items],),
                    )
                    counts = {str(r["medicine_id"]): r["n"] for r in cur.fetchall()}
                    for it in items:
                        n = counts.get(it["id"], 0) if it.pop("_published") else 0
                        it["published_claims_count"] = n
                        it["clinical_status"] = "available" if n else "unavailable"
        return {"total": total, "limit": limit, "offset": offset, "items": items}

    def get_medicine(self, medicine_id: str) -> dict:
        try:
            import uuid

            mid = uuid.UUID(str(medicine_id))
        except (ValueError, TypeError):
            raise LookupError(medicine_id) from None
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "select m.id, m.generic_name, m.strength_text, m.dosage_form,"
                    " m.route_of_admin, m.country_code, m.regulatory_status,"
                    " m.manufacturer, m.is_published"
                    " from public.medicines m"
                    " where m.id = %s and m.verification_status = 'verified'",
                    (mid,),
                )
                row = cur.fetchone()
                if row is None:
                    raise LookupError(medicine_id)
                item = self._item(row, published_claims=0)
                published = item.pop("_published")
                self._attach(conn, cur, [item])
                claims: list[dict] = []
                if published:
                    cur.execute(
                        "select c.claim_type, c.claim_text, s.reference_identifier"
                        " from public.medicine_claims c"
                        " join public.medicine_sources s on s.id = c.source_id"
                        " where c.medicine_id = %s and c.verification_status = 'verified'"
                        " order by c.claim_type, c.created_at",
                        (mid,),
                    )
                    claims = [
                        {"claim_type": r["claim_type"], "claim_text": r["claim_text"],
                         "source_reference": r["reference_identifier"]}
                        for r in cur.fetchall()
                    ]
                item["published_claims_count"] = len(claims)
                item["clinical_status"] = "available" if claims else "unavailable"
                item["claims"] = claims
                return item

    @staticmethod
    def _item(row: dict, *, published_claims: int) -> dict:
        return {
            "id": str(row["id"]),
            "generic_name": row["generic_name"],
            "strength_text": row["strength_text"],
            "dosage_form": row["dosage_form"],
            "route_of_admin": row["route_of_admin"],
            "jurisdiction": row["country_code"],
            "regulatory_status": row["regulatory_status"],
            "manufacturer": row["manufacturer"],
            "brands": [],
            "ingredients": [],
            "source": None,
            "published_claims_count": published_claims,
            "clinical_status": "unavailable",
            "_published": bool(row["is_published"]),
        }

    def _attach(self, conn, cur, items: list[dict]) -> None:
        if not items:
            return
        ids = [it["id"] for it in items]
        cur.execute(
            "select mi.medicine_id, i.name, mi.strength_text"
            " from public.medicine_ingredients mi"
            " join public.ingredients i on i.id = mi.ingredient_id"
            " where mi.medicine_id = any(%s) order by i.name",
            (ids,),
        )
        by_med: dict[str, list[dict]] = {}
        for r in cur.fetchall():
            by_med.setdefault(str(r["medicine_id"]), []).append(
                {"name": r["name"], "strength_text": r["strength_text"]})
        cur.execute(
            "select distinct on (ms.medicine_id) ms.medicine_id, ms.source_id,"
            " ms.title, ms.reference_identifier, s.publisher"
            " from public.medicine_sources ms"
            " left join public.sources s on s.source_id = ms.source_id"
            " where ms.medicine_id = any(%s)"
            " order by ms.medicine_id, ms.created_at asc",
            (ids,),
        )
        sources = {
            str(r["medicine_id"]): {
                "source_id": r["source_id"],
                "title": r["title"],
                "publisher": r["publisher"],
                "reference_identifier": r["reference_identifier"],
            }
            for r in cur.fetchall()
        }
        cur.execute(
            "select medicine_id, brand_name from public.medicine_brands"
            " where medicine_id = any(%s) order by medicine_id, brand_name",
            (ids,),
        )
        brands_by_med: dict[str, list[str]] = {}
        for r in cur.fetchall():
            if r.get("brand_name"):
                brands_by_med.setdefault(str(r["medicine_id"]), []).append(
                    r["brand_name"])
        for it in items:
            it["ingredients"] = by_med.get(it["id"], [])
            it["source"] = sources.get(it["id"])
            it["brands"] = brands_by_med.get(it["id"], [])


def get_public_directory_service() -> PublicDirectoryService:
    return PublicDirectoryService()


def _validate(jurisdiction: str | None, limit: int, offset: int) -> None:
    if jurisdiction is not None and jurisdiction not in JURISDICTIONS:
        raise HTTPException(status_code=422, detail="unsupported jurisdiction")
    if limit < 1 or limit > 100:
        raise HTTPException(status_code=422, detail="limit must be 1..100")
    if offset < 0:
        raise HTTPException(status_code=422, detail="offset must be >= 0")


@public_router.get("/medicines")
def list_public_medicines(q: str = "", jurisdiction: str | None = None,
                          limit: int = 25, offset: int = 0,
                          service: PublicDirectoryService = Depends(
                              get_public_directory_service)) -> dict:
    _validate(jurisdiction, limit, offset)
    if len(q) > 200:
        raise HTTPException(status_code=422, detail="q is too long")
    return service.list_medicines(q=q, jurisdiction=jurisdiction,
                                  limit=limit, offset=offset)


@public_router.get("/medicines/{medicine_id}")
def get_public_medicine(medicine_id: str,
                        service: PublicDirectoryService = Depends(
                            get_public_directory_service)) -> dict:
    try:
        return service.get_medicine(medicine_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Medicine not found.") from None
