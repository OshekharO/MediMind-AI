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


def test_rxnorm_identity_mapping_schema_intent():
    sql = _sql().lower()
    for fragment in (
        "create table public.medicine_identity_mappings",
        "medicine_identity_mappings_unique_proposal",
        "medicine_identity_mappings_review_sync",
        "proposed_rxcui ~ '^[0-9]+$'",
        "alter table public.medicine_identity_mappings enable row level security",
        "grant select on public.medicine_identity_mappings to anon, authenticated",
        "identity_enrichment_proposed",
        "identity_mapping_reviewed",
    ):
        assert fragment in sql, fragment
    # Terminology only: the mapping table carries no clinical/dosage fields.
    start = sql.index("create table public.medicine_identity_mappings")
    segment = sql[start : sql.index("create index medicine_identity_mappings_medicine_idx", start)]
    for forbidden in ("dosage", "indication", "claim_text", "contraindication"):
        assert forbidden not in segment, forbidden


def test_identity_mapping_grants_are_read_only_for_clients():
    sql = _sql().lower()
    assert "grant select on public.medicine_identity_mappings to anon, authenticated" in sql
    assert "grant all on public.medicine_identity_mappings to service_role" in sql
    for forbidden in (
        "grant insert on public.medicine_identity_mappings",
        "grant update on public.medicine_identity_mappings",
        "grant delete on public.medicine_identity_mappings",
        "grant all on public.medicine_identity_mappings to anon",
        "grant all on public.medicine_identity_mappings to authenticated",
    ):
        assert forbidden not in sql, forbidden


def test_no_user_metadata_trust_in_backend_code():
    # JWT user_metadata is client-writable; no backend code may read it
    # (identity/roles come only from server-side sources). This is the
    # code-level half of the hosted authenticated-user tests.
    app_dir = REPO_ROOT / "backend" / "app"
    offenders = [
        str(p.relative_to(REPO_ROOT))
        for p in app_dir.rglob("*.py")
        if "user_metadata" in p.read_text(encoding="utf-8", errors="ignore")
    ]
    assert offenders == []


def test_identity_lookup_columns_and_partial_indexes():
    sql = _sql().lower()
    for fragment in (
        "add column proposed_name_normalized text",
        "add column ingredient_name_normalized text",
        "add column brand_name_normalized text",
        "medicine_identity_mappings_lookup_proposed_idx",
        "medicine_identity_mappings_lookup_ingredient_idx",
        "medicine_identity_mappings_lookup_brand_idx",
        "medicine_identity_mappings_lookup_rxcui_idx",
        "where review_status = 'accepted'",
        "match_classification in ('exact_name', 'related')",
    ):
        assert fragment in sql, fragment


def test_identity_normalization_enforced_by_database():
    # Phase 2.7.2: normalized columns are recomputed by a trigger on
    # every write, not only by the repository staging path.
    sql = _sql().lower()
    for fragment in (
        "create or replace function public.normalize_identity_name(value text)",
        "create or replace function public.medicine_identity_mappings_normalize()",
        "create trigger medicine_identity_mappings_normalize",
        "before insert or update of proposed_name, ingredient_name, mapping_kind",
        "new.proposed_name_normalized :=",
        "new.ingredient_name_normalized :=",
        "new.brand_name_normalized :=",
        "when new.mapping_kind = 'brand'",
    ):
        assert fragment in sql, fragment
    # The Phase 2.7.2 migration is additive: it must not drop or alter
    # the Phase 2.7.1 lookup columns/indexes.
    migration = (
        MIGRATIONS_DIR / "20261212180000_phase272_identity_normalization.sql"
    ).read_text(encoding="utf-8").lower()
    for forbidden in ("drop column", "drop index medicine_identity_mappings_lookup"):
        assert forbidden not in migration, forbidden


def test_identity_snapshot_rpc_schema_intent():
    # Phase 2.9: one-statement snapshot lookup, complete candidate set,
    # service-role-only execution, terminology provenance only.
    migration_path = MIGRATIONS_DIR / "20261212190000_phase29_identity_snapshot.sql"
    migration = migration_path.read_text(encoding="utf-8")
    sql = migration.lower()
    for fragment in (
        "create or replace function public.identity_candidates_for_terms(p_terms text[], p_jurisdiction text)",
        "language sql",
        "stable",
        "mp.review_status = 'accepted'",
        "mp.match_classification in ('exact_name', 'related')",
        "mp.proposed_name_normalized = any (p_terms)",
        "mp.ingredient_name_normalized = any (p_terms)",
        "mp.brand_name_normalized = any (p_terms)",
        "mp.proposed_rxcui = any (p_terms)",
        "m.is_published = true",
        "m.verification_status = 'verified'",
        "m.country_code = upper(p_jurisdiction)",
        "revoke all on function public.identity_candidates_for_terms(text[], text) from public",
        "grant execute on function public.identity_candidates_for_terms(text[], text) to service_role",
    ):
        assert fragment in sql, fragment
    # Exactly one SELECT in the function body and no row cap anywhere
    # in it: completeness is a database guarantee, not pagination.
    body = sql.split("as $$", 1)[1].split("$$;", 1)[0]
    assert body.count("select") == 1
    assert "limit" not in body
    # Terminology + medicine identity columns only: no clinical fields.
    # (dosage_form is a medicine identity dimension, not dosage content.)
    body_without_form = body.replace("dosage_form", "")
    for forbidden in ("claim_text", "dosage", "indication"):
        assert forbidden not in body_without_form, forbidden
    # Clients must never execute the snapshot function directly.
    for forbidden in (
        "grant execute on function public.identity_candidates_for_terms(text[], text) to anon",
        "grant execute on function public.identity_candidates_for_terms(text[], text) to authenticated",
        "grant execute on function public.identity_candidates_for_terms(text[], text) to public",
    ):
        assert forbidden not in sql, forbidden


def test_function_search_path_pinned_and_schema_create_revoked():
    # Phase 3.0 Stage A: every public function carries a fixed
    # search_path, and untrusted roles cannot create objects in public.
    migration = (
        MIGRATIONS_DIR / "20261212200000_phase30_function_search_path.sql"
    ).read_text(encoding="utf-8").lower()
    for fragment in (
        "alter function public.set_updated_at()",
        "alter function public.normalize_identity_name(text)",
        "alter function public.medicine_identity_mappings_normalize()",
        "alter function public.identity_candidates_for_terms(text[], text)",
        "set search_path = pg_catalog, public",
        "revoke create on schema public from public",
        "revoke create on schema public from anon, authenticated",
    ):
        assert fragment in migration, fragment
    assert migration.count("alter function public.") == 4
    assert migration.count("set search_path = pg_catalog, public") == 4
    for forbidden in (
        "security definer",
        "grant create on schema public",
        "grant all on schema public to public",
        "grant all on schema public to anon",
        "revoke usage on schema public",
    ):
        assert forbidden not in migration, forbidden


def test_identity_rpc_execute_lockdown_revokes_default_privileges():
    # Phase 3.0 Stage B (local-stack finding): Supabase default
    # privileges grant EXECUTE to anon/authenticated when the function
    # is created, so the Phase 2.9 "revoke from public" alone left the
    # RPC callable by untrusted clients via PostgREST. The lockdown
    # migration must revoke EXECUTE from public, anon, authenticated.
    migration = (
        MIGRATIONS_DIR / "20261212210000_phase30_rpc_execute_lockdown.sql"
    ).read_text(encoding="utf-8").lower()
    for fragment in (
        "revoke execute on function public.identity_candidates_for_terms(text[], text) from public, anon, authenticated",
        "grant execute on function public.identity_candidates_for_terms(text[], text) to service_role",
    ):
        assert fragment in migration, fragment
    for forbidden in (
        "grant execute on function public.identity_candidates_for_terms(text[], text) to anon",
        "grant execute on function public.identity_candidates_for_terms(text[], text) to authenticated",
        "grant execute on function public.identity_candidates_for_terms(text[], text) to public",
    ):
        assert forbidden not in migration, forbidden
