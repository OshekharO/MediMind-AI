"""Phase 2 migration contract tests (static SQL checks).

The hosted database is not touched by tests; these checks pin the schema
contract: lifecycle columns, composite identity, claim types (and the
absence of any dosage claim type), audit/ingestion tables, RLS, and the
rule that migrations never seed medicine facts.
"""

from pathlib import Path

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "supabase" / "migrations"
PHASE2 = MIGRATIONS_DIR / "20261212120000_phase2_medicine_schema.sql"


def _phase2_sql() -> str:
    return PHASE2.read_text(encoding="utf-8").lower()


def _all_migrations_sql() -> str:
    return "\n".join(
        path.read_text(encoding="utf-8").lower()
        for path in sorted(MIGRATIONS_DIR.glob("*.sql"))
    )


def test_phase2_lifecycle_and_identity_columns():
    sql = _phase2_sql()
    assert "add column verification_status" in sql
    assert "'pending_review', 'verified', 'rejected'" in sql
    assert "medicines_published_requires_verified" in sql
    assert "drop index public.medicines_normalized_name_unique" in sql
    assert "create unique index medicines_identity_unique" in sql
    for column in ("strength_text", "dosage_form", "route_of_admin", "country_code", "regulatory_status", "manufacturer"):
        assert f"add column {column}" in sql, column


def test_claim_types_exclude_dosage():
    sql = _phase2_sql()
    start = sql.index("claim_type in (")
    segment = sql[start : sql.index(")", start)]
    for claim_type in ("indication", "contraindication", "warning", "interaction", "storage", "side_effect"):
        assert f"'{claim_type}'" in segment, claim_type
    # The word appears elsewhere (dosage_form columns), so scope the check
    # to the claim_type constraint segment only.
    assert "dosage" not in segment


def test_phase2_tables_and_rls():
    sql = _phase2_sql()
    assert "create table public.medicine_claims" in sql
    assert "create table public.ingestion_runs" in sql
    assert "create table public.medicine_audit_log" in sql
    assert "alter table public.medicine_claims enable row level security" in sql
    assert "alter table public.ingestion_runs enable row level security" in sql
    assert "alter table public.medicine_audit_log enable row level security" in sql
    # Provenance fields required for source attribution.
    for column in ("reference_identifier", "add column data_version", "add column reviewer"):
        assert column in sql, column


def test_migrations_seed_no_medicine_facts():
    sql = _all_migrations_sql()
    assert "insert into public.medicines" not in sql
    assert "insert into public.medicine_claims" not in sql
