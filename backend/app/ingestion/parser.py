"""Parsing of ingestion payloads (JSON and CSV) into raw record dicts.

Both formats map onto the payload shape documented in
docs/medicine-database.md section 4. Parsers only reshape containers
(CSV semicolon lists, a JSON claims cell); all field validation happens
in `app.ingestion.validator`. Malformed input raises ValueError.
"""

import csv
import io
import json


def _require_dicts(records: list, fmt: str) -> list[dict]:
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise ValueError(f"{fmt} record {index} is not an object")
    return records


def parse_json(text: str) -> list[dict]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"malformed JSON ({exc.__class__.__name__})") from exc
    if isinstance(data, dict) and isinstance(data.get("records"), list):
        records = data["records"]
    elif isinstance(data, list):
        records = data
    elif isinstance(data, dict):
        records = [data]
    else:
        raise ValueError("JSON payload must be a list of records or an object with a 'records' list")
    return _require_dicts(records, "JSON")


def _split_list(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(";") if part.strip()]


def _parse_bool(value: str | None) -> bool | None:
    if value is None or value.strip() == "":
        return None
    lowered = value.strip().lower()
    if lowered in ("true", "1", "yes"):
        return True
    if lowered in ("false", "0", "no"):
        return False
    return None


def _row_to_record(row: dict) -> dict:
    record: dict = {}
    for key, value in row.items():
        if key is None or value is None:
            continue
        value = value.strip() if isinstance(value, str) else value
        if value == "":
            continue
        record[key] = value

    record["brands"] = _split_list(record.pop("brands", ""))
    ingredients = []
    for part in _split_list(record.pop("ingredients", "")):
        if "=" in part:
            name, strength = part.split("=", 1)
            ingredients.append({"name": name.strip(), "strength": strength.strip()})
        else:
            ingredients.append({"name": part})
    record["ingredients"] = ingredients

    claims_json = record.pop("claims_json", None)
    if claims_json:
        try:
            claims = json.loads(claims_json)
        except json.JSONDecodeError as exc:
            raise ValueError(f"malformed claims_json ({exc.__class__.__name__})") from exc
        if not isinstance(claims, list):
            raise ValueError("claims_json must decode to a list")
        record["claims"] = claims
    else:
        record.setdefault("claims", [])

    if "requires_prescription" in record:
        record["requires_prescription"] = _parse_bool(str(record["requires_prescription"]))

    source: dict = {}
    for column, field in (
        ("source_title", "title"),
        ("source_url", "url"),
        ("source_type", "source_type"),
        ("source_publisher", "publisher"),
        ("source_reference_identifier", "reference_identifier"),
        ("source_data_version", "data_version"),
        ("source_accessed_at", "accessed_at"),
    ):
        if column in record:
            source[field] = record.pop(column)
    if source.get("data_version") is not None:
        try:
            source["data_version"] = int(source["data_version"])
        except (TypeError, ValueError):
            pass  # validator will report it
    record["sources"] = [source] if source else []
    return record


def parse_csv(text: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None or "generic_name" not in reader.fieldnames:
        raise ValueError("CSV payload must have a generic_name column")
    return [_row_to_record(row) for row in reader]


def parse_payload(text: str, fmt: str) -> list[dict]:
    if fmt == "json":
        return parse_json(text)
    if fmt == "csv":
        return parse_csv(text)
    raise ValueError(f"unsupported ingestion format: {fmt}")
