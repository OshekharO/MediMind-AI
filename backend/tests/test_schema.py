"""Database tests that run without a live PostgreSQL instance.

They verify the migration contract: every Phase 1 table exists, Row Level
Security is enabled on each, policies are defined, and no medicine facts
are seeded. Applying the migrations to a real Supabase project is covered
in the README runbook.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = REPO_ROOT / "supabase" / "migrations"

TABLES = [
    "medicines",
    "medicine_brands",
    "ingredients",
    "medicine_ingredients",
    "medicine_sources",
    "safety_rules",
    "chat_sessions",
    "chat_messages",
]


def _migration_sql() -> str:
    parts = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        parts.append(path.read_text(encoding="utf-8"))
    return "\n".join(parts)


def test_all_tables_are_created():
    sql = _migration_sql()
    for table in TABLES:
        assert f"create table public.{table}" in sql, table


def test_rls_is_enabled_on_every_table():
    sql = _migration_sql()
    for table in TABLES:
        assert f"alter table public.{table} enable row level security" in sql, table


def test_rls_policies_exist():
    sql = _migration_sql()
    assert sql.count("create policy") >= 8
    assert "published medicines are readable" in sql
    assert "users can read their own chat sessions" in sql


def test_no_medicine_facts_are_seeded():
    sql = _migration_sql()
    assert "insert into public.medicines" not in sql
    assert "insert into public.ingredients" not in sql
    assert "insert into public.medicine_brands" not in sql


def test_env_example_has_placeholders_only():
    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "SUPABASE_SERVICE_ROLE_KEY=your-service-role-secret-key" in env_example
    assert "DATABASE_URL=postgresql://" in env_example
