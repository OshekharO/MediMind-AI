"""Operator CLI for Indian medicine ingestion (Phase 4.2).

    python -m app.ingestion.cli source list
    python -m app.ingestion.cli source inspect pmbi_products
    python -m app.ingestion.cli source register pmbi_products --evidence "..."
    python -m app.ingestion.cli ingest preview --source pib_pmbjp --file annexure.pdf
    python -m app.ingestion.cli ingest run --source pmbi_products --file products.csv
    python -m app.ingestion.cli ingest status
    python -m app.ingestion.cli ingest report <report_id>
    python -m app.ingestion.cli ingest rollback <run_id>
    python -m app.ingestion.cli review list

Operator identity comes from MEDIMIND_OPERATOR_NAME (required for
register/run/rollback; recorded on staged sources as submitted_by).
`preview` never touches the database. `run` stages through the existing
pipeline only: nothing is verified or published automatically. There are
deliberately no HTTP endpoints for any of this.

Exit codes: 0 success, 2 usage/configuration, 1 run completed with
failures (or strict quality gate failed). Output is JSON on stdout.
Local run reports and the licence-evidence registry live under
MEDIMIND_INGESTION_STATE_DIR (default: backend/var/ingestion, gitignored
operator state, never source code).
"""

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.ingestion.document_adapters import build_adapter, sha256_hex
from app.ingestion.pipeline import IngestionPipeline
from app.ingestion.source_registry import get_source, list_sources
from app.ingestion.validator import validate_record
from app.repositories.medicine_repository import MedicineRepository

QUARANTINE_GATE = 0.05


def load_operator(environ=None, required=True) -> str | None:
    env = os.environ if environ is None else environ
    name = (env.get("MEDIMIND_OPERATOR_NAME") or "").strip()
    if required and not name:
        raise ValueError("MEDIMIND_OPERATOR_NAME is required for this command")
    return name or None


def state_dir(environ=None) -> Path:
    env = os.environ if environ is None else environ
    override = (env.get("MEDIMIND_INGESTION_STATE_DIR") or "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "var" / "ingestion"


def _registry_path(state: Path) -> Path:
    return state / "source-registry.json"


def load_registered_evidence(state: Path) -> dict:
    path = _registry_path(state)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def register_source(state: Path, source_id: str, evidence: str, operator: str) -> dict:
    definition = get_source(source_id)
    registry = load_registered_evidence(state)
    entry = {
        "evidence": evidence.strip(),
        "operator": operator,
        "registered_at": datetime.now(timezone.utc).isoformat(),
        "usage_at_registration": definition.usage,
    }
    registry[source_id] = entry
    state.mkdir(parents=True, exist_ok=True)
    _registry_path(state).write_text(json.dumps(registry, indent=2), encoding="utf-8")
    return {"source_id": source_id, "registered": entry, "usage": definition.usage}


def resolve_evidence(state: Path, source_id: str, explicit: str | None) -> str | None:
    if explicit and explicit.strip():
        return explicit.strip()
    entry = load_registered_evidence(state).get(source_id) or {}
    evidence = entry.get("evidence") if isinstance(entry, dict) else None
    return evidence.strip() if isinstance(evidence, str) and evidence.strip() else None


def _write_report(state: Path, report: dict) -> Path:
    state.mkdir(parents=True, exist_ok=True)
    path = state / "reports" / f"{report['report_id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    return path


def _preview(source_id: str, file_path: str, *, operator, evidence, source_url,
             effective_at, data_version, accessed_at) -> dict:
    adapter = build_adapter(source_id)
    result = adapter.build(
        file_path, operator=operator or "preview",
        licence_evidence=evidence, source_url=source_url,
        effective_at=effective_at, data_version=data_version, accessed_at=accessed_at,
    )
    rejections = []
    valid = 0
    for index, record in enumerate(result.records):
        staged, errors = validate_record(record)
        if errors:
            rejections.append({"index": index, "generic_name": record.get("generic_name"), "errors": errors})
        else:
            valid += 1
            assert staged is not None
    quarantined = len(result.errors) + len(rejections)
    total = len(result.records) + len(result.errors)
    payload = Path(file_path).read_bytes() if Path(file_path).exists() else b""
    return {
        "adapter_result": result,
        "summary": {
            "rows_seen": total,
            "adapter_valid": len(result.records),
            "adapter_quarantined": len(result.errors),
            "validation_rejected": len(rejections),
            "validation_valid": valid,
            "license_restricted": len(result.license_restricted),
            "quarantine_rate": (quarantined / total) if total else 0.0,
            "gate_pass_5pct": bool(total) and (quarantined / total) <= QUARANTINE_GATE,
        },
        "rejections": rejections,
        "file_sha256": sha256_hex(payload) if payload else None,
    }


def _run_ingest(source_id: str, file_path: str, *, operator, evidence, source_url,
                effective_at, data_version, accessed_at, repository) -> dict:
    adapter = build_adapter(source_id)
    result = adapter.build(
        file_path, operator=operator, licence_evidence=evidence,
        source_url=source_url, effective_at=effective_at,
        data_version=data_version, accessed_at=accessed_at,
    )
    definition = get_source(source_id)
    pipeline = IngestionPipeline(repository)
    report = pipeline.ingest_adapter_result(
        result,
        source_name=definition.display_name,
        operator=operator,
    )
    payload = Path(file_path).read_bytes() if Path(file_path).exists() else b""
    return {
        "adapter_result": result,
        "summary": {
            "rows_seen": report.received,
            "adapter_valid": len(result.records),
            "adapter_quarantined": len(result.errors),
            "staged": report.staged,
            "rejected": report.rejected,
            "duplicates": report.duplicates,
            "license_restricted": len(result.license_restricted),
        },
        "pipeline": {
            "staged_ids": report.staged_ids,
            "rejections": report.rejections,
            "duplicate_of": report.duplicate_of,
            "conflicts": report.conflicts,
            "adapter_errors": report.adapter_errors,
            "missing_fields": report.missing_fields,
        },
        "file_sha256": sha256_hex(payload) if payload else None,
    }


def _finalise_report(state: Path, *, source_id, file_path, operator, evidence, mode, outcome) -> dict:
    report_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:8]
    result = outcome["adapter_result"]
    report = {
        "report_id": report_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "operator": operator,
        "source_id": source_id,
        "file": str(file_path),
        "file_sha256": outcome["file_sha256"],
        "licence_evidence": evidence,
        "summary": outcome["summary"],
        "quarantine": result.errors,
        "license_restricted": result.license_restricted,
        "missing_fields": result.missing_fields,
        "validation_rejections": outcome.get("rejections", []),
        "pipeline": outcome.get("pipeline"),
    }
    _write_report(state, report)
    return report


def _default_repository(environ=None):
    from app.db import get_supabase_client

    client = get_supabase_client()
    if client is None:
        return None
    return MedicineRepository(client)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.ingestion.cli", description="Indian medicine ingestion operator CLI"
    )
    sub = parser.add_subparsers(dest="group", required=True)

    source = sub.add_parser("source")
    source_sub = source.add_subparsers(dest="source_command", required=True)
    source_sub.add_parser("list")
    inspect = source_sub.add_parser("inspect")
    inspect.add_argument("source_id")
    register = source_sub.add_parser("register")
    register.add_argument("source_id")
    register.add_argument("--evidence", required=True, help="licence evidence note (policy text ref / permission letter ref)")

    ingest = sub.add_parser("ingest")
    ingest_sub = ingest.add_subparsers(dest="ingest_command", required=True)
    for name in ("preview", "run"):
        command = ingest_sub.add_parser(name)
        command.add_argument("--source", required=True, dest="source_id")
        command.add_argument("--file", required=True, dest="file")
        command.add_argument("--licence-evidence", default=None)
        command.add_argument("--source-url", default=None)
        command.add_argument("--effective-at", default=None)
        command.add_argument("--data-version", type=int, default=None)
        command.add_argument("--accessed-at", default=None)
        command.add_argument("--strict", action="store_true", help="exit 1 when the 5%% quarantine gate fails")
    ingest_sub.add_parser("status")
    report = ingest_sub.add_parser("report")
    report.add_argument("report_id")
    rollback = ingest_sub.add_parser("rollback")
    rollback.add_argument("run_id")

    review = sub.add_parser("review")
    review_sub = review.add_subparsers(dest="review_command", required=True)
    review_list = review_sub.add_parser("list")
    review_list.add_argument("--jurisdiction", default=None)
    review_list.add_argument("--limit", type=int, default=50)
    return parser


def main(argv=None, environ=None, repository_factory=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    env = os.environ if environ is None else environ
    factory = repository_factory or (lambda: _default_repository(env))
    state = state_dir(env)
    try:
        if args.group == "source":
            if args.source_command == "list":
                registered = load_registered_evidence(state)
                print(json.dumps([
                    {**definition.to_dict(), "licence_evidence_registered": bool((registered.get(definition.source_id) or {}).get("evidence"))}
                    for definition in list_sources()
                ], indent=2))
                return 0
            if args.source_command == "inspect":
                print(json.dumps(get_source(args.source_id).to_dict(), indent=2))
                return 0
            operator = load_operator(env)
            evidence = args.evidence
            if not evidence.strip():
                print("error: --evidence must be non-empty", file=sys.stderr)
                return 2
            print(json.dumps(register_source(state, args.source_id, evidence, operator), indent=2))
            return 0

        if args.group == "review":
            from app.review.cli import load_actor
            from app.review.service import ReviewService

            actor = load_actor(env)
            repository = factory()
            if repository is None:
                print("error: database not configured", file=sys.stderr)
                return 2
            queue = ReviewService(repository).list_pending_queue(
                actor, jurisdiction=args.jurisdiction, limit=args.limit
            )
            print(json.dumps(queue, indent=2, default=str))
            return 0

        # ingest group
        if args.ingest_command == "status":
            reports_dir = state / "reports"
            entries = []
            if reports_dir.exists():
                for path in sorted(reports_dir.glob("*.json")):
                    try:
                        data = json.loads(path.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        continue
                    entries.append({
                        "report_id": data.get("report_id"), "created_at": data.get("created_at"),
                        "mode": data.get("mode"), "source_id": data.get("source_id"),
                        "operator": data.get("operator"), "summary": data.get("summary"),
                    })
            print(json.dumps(entries, indent=2, default=str))
            return 0
        if args.ingest_command == "report":
            path = state / "reports" / f"{args.report_id}.json"
            if not path.exists():
                print(f"error: no such report {args.report_id}", file=sys.stderr)
                return 2
            print(path.read_text(encoding="utf-8"))
            return 0
        if args.ingest_command == "rollback":
            operator = load_operator(env)
            repository = factory()
            if repository is None:
                print("error: database not configured", file=sys.stderr)
                return 2
            rolled = repository.rollback_run(args.run_id, actor=operator)
            print(json.dumps({"run_id": args.run_id, "rolled_back_publications": rolled, "operator": operator}, indent=2))
            return 0

        evidence = resolve_evidence(state, args.source_id, args.licence_evidence)
        if args.ingest_command == "preview":
            operator = load_operator(env, required=False)
            outcome = _preview(
                args.source_id, args.file, operator=operator, evidence=evidence,
                source_url=args.source_url, effective_at=args.effective_at,
                data_version=args.data_version, accessed_at=args.accessed_at,
            )
            report = _finalise_report(
                state, source_id=args.source_id, file_path=args.file, operator=operator,
                evidence=evidence, mode="preview", outcome=outcome,
            )
            print(json.dumps(report, indent=2, default=str))
            if args.strict and not report["summary"]["gate_pass_5pct"]:
                return 1
            return 0

        # ingest run
        operator = load_operator(env)
        repository = factory()
        if repository is None:
            print("error: database not configured (SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY)", file=sys.stderr)
            return 2
        outcome = _run_ingest(
            args.source_id, args.file, operator=operator, evidence=evidence,
            source_url=args.source_url, effective_at=args.effective_at,
            data_version=args.data_version, accessed_at=args.accessed_at,
            repository=repository,
        )
        report = _finalise_report(
            state, source_id=args.source_id, file_path=args.file, operator=operator,
            evidence=evidence, mode="run", outcome=outcome,
        )
        print(json.dumps(report, indent=2, default=str))
        pipeline = report["pipeline"] or {}
        if report["summary"].get("license_restricted") and not pipeline.get("staged_ids"):
            return 1
        return 0
    except KeyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
