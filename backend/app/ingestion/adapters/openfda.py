"""Phase 4.41: openFDA Drugs@FDA adapter (US regulatory applications).

Identity/terminology source only. Produces medicine identity records from
sponsor/brand/active-ingredient/strength/dosage-form/route fields.
No clinical claims are extracted: Drugs@FDA is FDA's application
database (application_number + per-product product_number locator,
per-ingredient active_ingredients name+strength), not label text, so
every record carries ``claims=[]`` explicitly. All records are
experimental/unverified and must not be published as verified
medicine information.
"""
from __future__ import annotations

import hashlib
import json
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Optional

from app.ingestion.provenance import build_extraction_provenance, new_extraction_run_id

OPENFDA_BASE = "https://api.fda.gov/drug/drugsfda.json"


@dataclass
class OpenFdaRecord:
    generic_name: str
    brand_name: Optional[str]
    manufacturer: Optional[str]
    strength: Optional[str]
    dosage_form: Optional[str]
    route: Optional[str]
    country_code: str = "US"
    regulatory_status: str = "unknown"
    ingredients: list = field(default_factory=list)
    application_number: Optional[str] = None
    product_number: Optional[str] = None
    marketing_status: Optional[str] = None
    sources: list = field(default_factory=list)
    # Drugs@FDA carries no label claims; kept explicit so consumers
    # never mistake an application listing for clinical evidence.
    claims: list = field(default_factory=list)


class OpenFdaAdapter:
    def __init__(self, fetch: Optional[Callable[[str], str]] = None):
        self._fetch = fetch or (lambda url: urllib.request.urlopen(url, timeout=30).read().decode("utf-8"))

    def fetch_page(self, *, limit: int = 100, skip: int = 0) -> dict:
        url = f"{OPENFDA_BASE}?limit={limit}&skip={skip}"
        return json.loads(self._fetch(url))

    def build_records(self, *, limit: int = 100, skip: int = 0) -> tuple[list[OpenFdaRecord], list[dict]]:
        payload = self.fetch_page(limit=limit, skip=skip)
        records: list[OpenFdaRecord] = []
        errors: list[dict] = []
        run_id = new_extraction_run_id()
        for app in payload.get("results", []):
            app_number = app.get("application_number")
            sponsor = app.get("sponsor_name")
            for product in app.get("products", []) or []:
                active = product.get("active_ingredients") or []
                if not active:
                    continue
                first = active[0]
                name = (first.get("name") or "").strip()
                if not name:
                    continue
                strength = (first.get("strength") or "").strip() or None
                dosage_form = (product.get("dosage_form") or "").strip() or None
                route = (product.get("route") or "").strip() or None
                brand = (product.get("brand_name") or "").strip() or None
                marketing = (product.get("marketing_status") or "").strip() or None
                ingredients = [{"name": (a.get("name") or "").strip(), "strength": (a.get("strength") or "").strip() or None}
                               for a in active if (a.get("name") or "").strip()]
                locator = f"application_number={app_number}; product_number={product.get('product_number')}"
                original_text = f"{brand or name} | {sponsor or ''} | {strength or ''} | {dosage_form or ''} | {route or ''}"
                doc_hash = hashlib.sha256(original_text.encode("utf-8")).hexdigest()
                prov = build_extraction_provenance(
                    source_id="openfda_drugsfda",
                    document_sha256=doc_hash,
                    locator=locator,
                    original_text=original_text,
                    jurisdiction="US",
                    extraction_run_id=run_id,
                    extracted_at=date.today().isoformat(),
                )
                record = OpenFdaRecord(
                    generic_name=name,
                    brand_name=brand,
                    manufacturer=sponsor,
                    strength=strength,
                    dosage_form=dosage_form,
                    route=route,
                    ingredients=ingredients,
                    application_number=app_number,
                    product_number=(str(product.get("product_number")).strip() or None)
                    if product.get("product_number") else None,
                    marketing_status=marketing,
                    claims=[],
                    sources=[{
                        "title": f"openFDA Drugs@FDA {app_number}",
                        "url": f"https://api.fda.gov/drug/drugsfda.json?search=application_number:{urllib.parse.quote(str(app_number))}",
                        "source_type": "regulator",
                        "publisher": "US Food and Drug Administration",
                        # FDA: a product_number is assigned to each product
                        # under an application, so application|product_number
                        # pinpoints the exact product observation.
                        "reference_identifier": (
                            f"{app_number}|{product.get('product_number')}"
                            if app_number and product.get("product_number")
                            else app_number),
                        "jurisdiction": "US",
                        "source_hash": doc_hash,
                        "licence_status": "permitted",
                        "source_id": "openfda_drugsfda",
                        "source_row_hash": prov["source_row_hash"],
                        "original_text": prov["original_text"],
                        "parser_name": prov["parser_name"],
                        "parser_version": prov["parser_version"],
                        "extraction_run_id": prov["extraction_run_id"],
                        "extracted_at": prov["extracted_at"],
                        "provenance_status": prov["provenance_status"],
                        "extraction_meta": {
                            key: value for key, value in (
                                ("layout", "structured"),
                                ("format", "json"),
                                ("application_number", app_number),
                                ("product_number",
                                 str(product.get("product_number")).strip() or None
                                 if product.get("product_number") else None),
                                ("brand_name", brand),
                                ("manufacturer", sponsor),
                                ("marketing_status", marketing),
                                ("route", route),
                                ("ingredients", ingredients),
                            ) if value not in (None, "", [])
                        },
                    }],
                )
                records.append(record)
        return records, errors