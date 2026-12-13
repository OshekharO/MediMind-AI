"""In-memory Supabase client fake for medicine persistence tests.

Implements just the query-builder surface the repository uses
(select/insert/update with eq/ilike/in_/limit/range/order filters and
exact-count responses) over plain dict tables, so repository and
pipeline tests exercise real filtering and lifecycle logic without a
database. Set fail=True to simulate an unavailable database.
"""

import copy
import re
import uuid


class _FakeResponse:
    def __init__(self, data, count=None):
        self.data = data
        self.count = count


class _FakeQuery:
    def __init__(self, client, table):
        self._client = client
        self._table = table
        self._mode = "select"
        self._payload = None
        self._filters: list[tuple[str, str, object]] = []
        self._limit = None
        self._range: tuple[int, int] | None = None
        self._order_column = None
        self._count_exact = False

    def select(self, *args, **kwargs):
        self._mode = "select"
        self._count_exact = kwargs.get("count") == "exact"
        return self

    def insert(self, payload):
        self._mode = "insert"
        self._payload = payload
        return self

    def update(self, payload):
        self._mode = "update"
        self._payload = payload
        return self

    def delete(self):
        self._mode = "delete"
        return self

    def eq(self, column, value):
        self._filters.append(("eq", column, value))
        return self

    def gt(self, column, value):
        self._filters.append(("gt", column, value))
        return self

    def ilike(self, column, pattern):
        self._filters.append(("ilike", column, pattern))
        return self

    def in_(self, column, values):
        self._filters.append(("in", column, list(values)))
        return self

    def limit(self, count):
        self._limit = count
        return self

    def range(self, start, stop):
        # PostgREST semantics: inclusive stop.
        self._range = (start, stop)
        return self

    def order(self, column, **kwargs):
        self._order_column = column
        return self

    def _matches(self, row) -> bool:
        for op, column, value in self._filters:
            current = row.get(column)
            if op == "eq" and current != value:
                return False
            if op == "gt" and not (current is not None and str(current) > str(value)):
                return False
            if op == "in" and current not in value:
                return False
            if op == "ilike":
                needle = str(value).strip("%").lower()
                if needle not in str(current or "").lower():
                    return False
        return True

    def execute(self):
        if self._client.fail:
            raise RuntimeError("connection refused")
        rows = self._client.tables.setdefault(self._table, [])
        if self._mode == "insert":
            row = dict(self._payload)
            row.setdefault("id", str(uuid.uuid4()))
            rows.append(row)
            return _FakeResponse([dict(row)])
        filtered = [row for row in rows if self._matches(row)]
        if self._mode == "delete":
            doomed = {id(row) for row in filtered}
            rows[:] = [row for row in rows if id(row) not in doomed]
            return _FakeResponse([dict(row) for row in filtered])
        if self._mode == "update":
            for row in filtered:
                row.update(self._payload)
            return _FakeResponse([dict(row) for row in filtered])
        if self._order_column:
            filtered = sorted(
                filtered, key=lambda r: (r.get(self._order_column) is None, str(r.get(self._order_column)))
            )
        total = len(filtered)
        if self._range is not None:
            start, stop = self._range
            page = filtered[start : stop + 1]
        elif self._limit is not None:
            page = filtered[: self._limit]
        else:
            page = filtered
        return _FakeResponse([dict(r) for r in page], count=total if self._count_exact else None)


def _rpc_normalize(value) -> str:
    """Local copy of normalize_name semantics for the fake RPC matcher."""
    lowered = str(value or "").strip().lower()
    spaced = re.sub(r"[^a-z0-9]+", " ", lowered)
    return re.sub(r"\s+", " ", spaced).strip()


class _FakeRpcQuery:
    """Emulates client.rpc(...).execute() for Phase 2.9's snapshot RPC.

    identity_candidates_for_terms reads deep-copied snapshots of both
    tables at execute time (one consistent read, mirroring the SQL
    function's single statement) and returns the complete candidate
    set with no row cap. Term matching mirrors the deterministic
    matcher: RxCUI, concept name, ingredient name, or bracketed brand
    (brand kind), using stored normalized columns when present and
    computed normalization otherwise.
    """

    def __init__(self, client, fn_name, params):
        self._client = client
        self._fn_name = fn_name
        self._params = params

    def execute(self):
        if self._client.fail:
            raise RuntimeError("connection refused")
        if self._fn_name != "identity_candidates_for_terms":
            raise RuntimeError(f"function {self._fn_name} does not exist")
        terms = [str(t) for t in (self._params.get("p_terms") or [])]
        jurisdiction = self._params.get("p_jurisdiction")
        mappings = copy.deepcopy(self._client.tables.get("medicine_identity_mappings", []))
        medicines = {
            str(m.get("id")): m
            for m in copy.deepcopy(self._client.tables.get("medicines", []))
        }
        rows = []
        for mp in mappings:
            if mp.get("review_status") != "accepted":
                continue
            if mp.get("match_classification") not in ("exact_name", "related"):
                continue
            medicine = medicines.get(str(mp.get("medicine_id") or ""))
            if medicine is None:
                continue
            if not medicine.get("is_published") or medicine.get("verification_status") != "verified":
                continue
            if jurisdiction and str(medicine.get("country_code") or "").upper() != str(jurisdiction).upper():
                continue
            candidates = {
                str(mp.get("proposed_rxcui") or ""),
                str(mp.get("proposed_name_normalized") or ""),
                _rpc_normalize(mp.get("proposed_name")),
                str(mp.get("ingredient_name_normalized") or ""),
                _rpc_normalize(mp.get("ingredient_name")),
                str(mp.get("brand_name_normalized") or ""),
            }
            if mp.get("mapping_kind") == "brand":
                for part in re.findall(r"\[([^\]]+)\]", str(mp.get("proposed_name") or "")):
                    candidates.add(_rpc_normalize(part))
            if not any(term in candidates for term in terms):
                continue
            rows.append(
                {
                    "mapping_id": mp.get("id"),
                    "medicine_id": medicine.get("id"),
                    "mapping_kind": mp.get("mapping_kind"),
                    "proposed_rxcui": mp.get("proposed_rxcui"),
                    "proposed_name": mp.get("proposed_name"),
                    "tty": mp.get("tty"),
                    "match_classification": mp.get("match_classification"),
                    "release_version": mp.get("release_version"),
                    "endpoint": mp.get("endpoint"),
                    "reviewer": mp.get("reviewer"),
                    "reviewed_at": mp.get("reviewed_at"),
                    "generic_name": medicine.get("generic_name"),
                    "strength_text": medicine.get("strength_text"),
                    "dosage_form": medicine.get("dosage_form"),
                    "route_of_admin": medicine.get("route_of_admin") or medicine.get("route"),
                    "country_code": medicine.get("country_code"),
                }
            )
        rows.sort(key=lambda r: (str(r["medicine_id"]), str(r["mapping_id"])))
        return _FakeResponse(rows)


class InMemorySupabaseClient:
    def __init__(self, fail: bool = False):
        self.tables: dict[str, list[dict]] = {}
        self.fail = fail
        # Phase 4.23: seed the DB-backed source registry + a permitted
        # latest licence decision per scope, mirroring production state
        # after the owner-grant recordings. Tests for missing/superseded
        # licence behaviour delete or append rows in these tables.
        from app.ingestion.source_registry import list_sources

        scopes = ("store", "extract", "identity_only", "clinical_claims",
                  "display", "publish", "reproduce")
        decisions: list[dict] = []
        tick = 0
        for definition in list_sources():
            self.tables.setdefault("sources", []).append({
                "id": str(uuid.uuid4()),
                "source_id": definition.source_id,
                "display_name": definition.display_name,
                "publisher": definition.publisher,
                "jurisdiction": definition.jurisdiction,
                "source_type": definition.source_type,
                "usage": definition.usage,
                "licence_basis": definition.licence_basis,
                "formats": list(definition.formats),
                "homepage": definition.homepage,
                "notes": definition.notes,
            })
            for scope in scopes:
                tick += 1
                decisions.append({
                    "id": str(uuid.uuid4()),
                    "source_id": definition.source_id,
                    "scope": scope,
                    "decision": "permitted",
                    "evidence_reference": "synthetic seeded test registry",
                    "reason": "Synthetic fixture decision (tests only).",
                    "restrictions": None,
                    "reviewer_id": None,
                    "created_at": f"2026-01-01T00:{tick // 60:02d}:{tick % 60:02d}+00:00",
                })
        self.tables["source_licence_decisions"] = decisions

    def table(self, name):
        return _FakeQuery(self, name)

    def rpc(self, fn_name, params=None):
        return _FakeRpcQuery(self, fn_name, params or {})


def example_raw_record(**overrides):
    """A placeholder ingestion payload (no real medicine facts)."""
    record = {
        "generic_name": "ExampleTablet",
        "manufacturer": "Example Laboratories",
        "strength": "500 mg",
        "dosage_form": "tablet",
        "route": "oral",
        "country_code": "IN",
        "regulatory_status": "approved",
        "brands": ["ExampleBrand"],
        "ingredients": [{"name": "example ingredient", "strength": "500 mg"}],
        "sources": [
            {
                "title": "Example Regulator Label",
                "url": "https://example.invalid/label",
                "source_type": "official_label",
                "publisher": "Example Regulator",
                "reference_identifier": "EX-1",
                "data_version": 1,
                "accessed_at": "2026-12-12",
            }
        ],
        "claims": [
            {
                "claim_type": "indication",
                "text": "Used for an example verified purpose.",
                "source_index": 0,
            },
            {
                "claim_type": "warning",
                "text": "Example precaution recorded in the label.",
                "source_index": 0,
            },
        ],
    }
    record.update(overrides)
    return record


def stage_and_publish(client, raw, reviewer="Reviewer", operator="Operator"):
    """Stage a raw record and drive it through verify + publish."""
    from app.ingestion.validator import validate_record
    from app.repositories.medicine_repository import MedicineRepository

    repository = MedicineRepository(client)
    staged, errors = validate_record(raw)
    assert errors == [], errors
    medicine_id = repository.stage_record(staged)
    for source in client.tables.get("medicine_sources", []):
        if source.get("medicine_id") == medicine_id:
            repository.verify_source(source["id"], reviewer)
    for claim in client.tables.get("medicine_claims", []):
        if claim.get("medicine_id") == medicine_id:
            repository.verify_claim(claim["id"], reviewer)
    repository.verify_medicine(medicine_id, reviewer)
    repository.publish_medicine(medicine_id, operator)
    return medicine_id
