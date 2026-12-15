"""Phase 4.2 ingestion CLI tests (preview/run/status/report/rollback).

Uses the existing in-memory fake Supabase client; no network, no real
database, invented structural fixture names only.
"""

import json

from app.ingestion import cli
from app.repositories.medicine_repository import MedicineRepository

from fake_supabase import InMemorySupabaseClient

PMBI_CSV = (
    "Drug Code,Generic Name,Unit Size,MRP,Group\n"
    "EX001,Examplecin 250 mg Tablet,10,999.00,Generic\n"
    "EX002,Examplemycin 5 ml Syrup,60,50.00,Generic\n"
)


def _env(tmp_path, **extra):
    env = {
        "MEDIMIND_INGESTION_STATE_DIR": str(tmp_path / "state"),
        "MEDIMIND_OPERATOR_NAME": "Test Operator",
        "MEDIMIND_REVIEWER_NAME": "Test Reviewer",
        "MEDIMIND_REVIEWER_ROLE": "reviewer",
    }
    env.update(extra)
    return env


def _write(tmp_path, text=PMBI_CSV):
    path = tmp_path / "products.csv"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_source_list_and_inspect(tmp_path, capsys):
    env = _env(tmp_path)
    assert cli.main(["source", "list"], environ=env) == 0
    listed = json.loads(capsys.readouterr().out)
    ids = {entry["source_id"] for entry in listed}
    assert "pmbi_products" in ids and "mohfw_stg" in ids
    pmbi = next(entry for entry in listed if entry["source_id"] == "pmbi_products")
    assert pmbi["usage"] == "permission_required"
    assert pmbi["licence_evidence_registered"] is False

    assert cli.main(["source", "inspect", "pib_pmbjp"], environ=env) == 0
    assert json.loads(capsys.readouterr().out)["jurisdiction"] == "IN"
    assert cli.main(["source", "inspect", "nope"], environ=env) == 2


def test_register_then_preview_pmbi(tmp_path, capsys):
    env = _env(tmp_path)
    path = _write(tmp_path)
    assert cli.main(
        ["source", "register", "pmbi_products", "--evidence", "PMBI mail permission ref"],
        environ=env,
    ) == 0
    capsys.readouterr()
    assert cli.main(
        ["ingest", "preview", "--source", "pmbi_products", "--file", path],
        environ=env,
    ) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["summary"]["adapter_valid"] == 2
    assert report["summary"]["validation_valid"] == 2
    assert report["summary"]["gate_pass_5pct"] is True
    assert report["licence_evidence"] == "PMBI mail permission ref"
    assert report["file_sha256"]

    assert cli.main(["ingest", "status"], environ=env) == 0
    status = json.loads(capsys.readouterr().out)
    assert len(status) == 1 and status[0]["mode"] == "preview"
    assert cli.main(["ingest", "report", report["report_id"]], environ=env) == 0
    assert json.loads(capsys.readouterr().out)["report_id"] == report["report_id"]


def test_preview_without_evidence_is_restricted_and_strict_gate(tmp_path, capsys):
    env = _env(tmp_path)
    path = _write(tmp_path)
    assert cli.main(
        ["ingest", "preview", "--source", "pmbi_products", "--file", path],
        environ=env,
    ) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["summary"]["license_restricted"] == 1
    assert report["summary"]["adapter_valid"] == 0
    assert report["summary"]["gate_pass_5pct"] is False

    bad = _write(
        tmp_path,
        "Drug Code,Generic Name,Unit Size,MRP,Group\nEX001,,10,1.00,Generic\n",
    )
    assert cli.main(
        ["ingest", "preview", "--source", "pmbi_products", "--file", bad,
         "--licence-evidence", "evidence", "--strict"],
        environ=env,
    ) == 1
    strict_report = json.loads(capsys.readouterr().out)
    assert strict_report["summary"]["adapter_quarantined"] == 1


def test_ingest_run_stages_pending_and_is_idempotent(tmp_path, capsys):
    env = _env(tmp_path)
    path = _write(tmp_path)
    client = InMemorySupabaseClient()
    repository = MedicineRepository(client)
    factory = lambda: repository  # noqa: E731

    args = ["ingest", "run", "--source", "pmbi_products", "--file", path,
            "--licence-evidence", "evidence"]
    assert cli.main(args, environ=env, repository_factory=factory) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["summary"]["staged"] == 2
    assert len(client.tables["medicines"]) == 2
    for row in client.tables["medicines"]:
        assert row["verification_status"] == "pending_review"
        assert row["is_published"] is False
        assert row["country_code"] == "IN"
    assert client.tables["medicine_sources"][0]["submitted_by"] == "Test Operator"
    # Phase 4.46 Part D: the pipeline propagates the recorded store
    # decision (fake-seeded permitted) into the staged row; adapters
    # still stamp `unknown` and never self-permit.
    assert client.tables["medicine_sources"][0]["licence_status"] == "permitted"

    assert cli.main(args, environ=env, repository_factory=factory) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["summary"]["staged"] == 0
    assert second["summary"]["duplicates"] == 2
    assert len(client.tables["medicines"]) == 2


def test_ingest_run_requires_operator_and_rollback(tmp_path, capsys):
    env = _env(tmp_path)
    path = _write(tmp_path)
    client = InMemorySupabaseClient()
    repository = MedicineRepository(client)
    factory = lambda: repository  # noqa: E731

    no_operator = _env(tmp_path, MEDIMIND_OPERATOR_NAME="")
    assert cli.main(
        ["ingest", "run", "--source", "pmbi_products", "--file", path,
         "--licence-evidence", "evidence"],
        environ=no_operator, repository_factory=factory,
    ) == 2
    assert cli.main(
        ["ingest", "run", "--source", "pmbi_products", "--file", path,
         "--licence-evidence", "evidence"],
        environ=env, repository_factory=factory,
    ) == 0
    capsys.readouterr()
    run_id = client.tables["ingestion_runs"][-1]["id"]
    assert cli.main(["ingest", "rollback", run_id], environ=env, repository_factory=factory) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["rolled_back_publications"] == 0  # nothing was published
    assert client.tables["ingestion_runs"][-1]["status"] == "rolled_back"


def test_review_list_delegates_to_queue(tmp_path, capsys):
    env = _env(tmp_path)
    repository = MedicineRepository(InMemorySupabaseClient())
    assert cli.main(
        ["review", "list"], environ=env, repository_factory=lambda: repository
    ) == 0
    assert json.loads(capsys.readouterr().out) == []
