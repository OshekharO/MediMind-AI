"""Static schema-intent and security-posture tests (Phase 2.4).

These run without any database: they verify that the migration files
declare the intended tables, constraints, RLS posture, and grants, that
no dosage claim type can be stored, and that no service-role credential
reference exists in frontend code. Behavioural verification against real
PostgreSQL lives in test_postgres_integration.py (env-gated).
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = REPO_ROOT / "supabase" / "migrations"


def _sql() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(MIGRATIONS_DIR.glob("*.sql")))


def test_intended_constraints_present():
    sql = _sql().lower()
    for fragment in (
        "medicines_identity_unique",
        "medicines_published_requires_verified",
        "medicine_claims_verified_requires_flag",
        "medicine_claims_verified_requires_review",
        "medicine_claims_verification_status_check",
        "medicine_sources_verified_requires_status",
        "licence_status text not null default 'unknown' check",
        "jurisdiction in ('in', 'us', 'gb', 'eu')",
        "source_hash ~ '^[0-9a-f]{64}$'",
        "medicine_audit_log_action_check",
        "claim_corrected",
        "supersedes_claim_id",
        "licence_status",
        "needs_correction",
        "superseded",
    ):
        assert fragment in sql, fragment


def test_identity_index_includes_country_code():
    sql = _sql().lower()
    segment = sql.rsplit("create unique index medicines_identity_unique", 1)[1]
    index_def = segment.split(");", 1)[0]
    assert "country_code" in index_def


def test_no_dosage_claim_type_in_schema():
    sql = _sql().lower()
    start = sql.index("create table public.medicine_claims")
    segment = sql[start : sql.index("constraint medicine_claims_text_not_blank", start)]
    assert "'dosage'" not in segment
    assert "'side_effect'" in segment


def test_rls_enabled_and_service_only_tables_not_granted_to_clients():
    sql = _sql().lower()
    for table in (
        "medicines",
        "medicine_sources",
        "medicine_claims",
        "ingestion_runs",
        "medicine_audit_log",
    ):
        assert f"alter table public.{table} enable row level security" in sql, table
    # Audit/ingestion tables are service-role only: never granted to clients.
    assert "public.ingestion_runs to anon" not in sql
    assert "public.medicine_audit_log to anon" not in sql
    assert "public.ingestion_runs to authenticated" not in sql
    assert "grant all on public.medicine_claims, public.ingestion_runs" in sql


def test_no_service_role_reference_in_frontend():
    frontend_src = REPO_ROOT / "frontend" / "src"
    offenders = []
    for path in frontend_src.rglob("*"):
        if path.is_file() and path.suffix in {".ts", ".tsx", ".js", ".jsx", ".html", ".css"}:
            text = path.read_text(encoding="utf-8", errors="ignore")
            if "SERVICE_ROLE" in text or "service_role" in text or "service-role" in text.lower():
                offenders.append(str(path.relative_to(REPO_ROOT)))
    assert offenders == []


def test_licence_defaults_match_documented_basis():
    adapters = REPO_ROOT / "backend" / "app" / "ingestion" / "adapters"
    dailymed = (adapters / "dailymed.py").read_text(encoding="utf-8")
    cdsco = (adapters / "cdsco.py").read_text(encoding="utf-8")
    # DailyMed is the only adapter that stamps a licence decision, with the
    # documented public-domain basis. CDSCO/manufacturer sources default to
    # unknown until a reviewer decides with a documented basis.
    assert '"licence_status": "permitted"' in dailymed
    assert '"permitted"' not in cdsco
    assert '"submitted_by"' in cdsco  # attestation recorded separately from licence/review
