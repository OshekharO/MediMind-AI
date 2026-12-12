"""In-memory Supabase client fake for medicine persistence tests.

Implements just the query-builder surface the repository uses
(select/insert/update with eq/ilike/in_/limit/range/order filters and
exact-count responses) over plain dict tables, so repository and
pipeline tests exercise real filtering and lifecycle logic without a
database. Set fail=True to simulate an unavailable database.
"""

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


class InMemorySupabaseClient:
    def __init__(self, fail: bool = False):
        self.tables: dict[str, list[dict]] = {}
        self.fail = fail

    def table(self, name):
        return _FakeQuery(self, name)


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
