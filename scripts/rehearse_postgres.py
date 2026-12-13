"""Phase 2.4 migration rehearsal against disposable PostgreSQL 16.

Operator runbook (see docs/medicine-database.md §12):
  docker run -d --name medimind-rehearsal \
    -e POSTGRES_PASSWORD=rehearsal-local-only \
    -p 127.0.0.1:55432:5432 postgres:16-alpine
  python scripts/rehearse_postgres.py

Set MEDIMIND_REHEARSAL_DATABASE_URL for a different disposable target.
NEVER point this at production: it applies migrations in order (with
Supabase-environment stubs that Supabase itself provides:
anon/authenticated/service_role roles, pg_trgm, auth.users/auth.uid()),
captures the actual schema, probes constraints, RLS by role, and runs
the synthetic end-to-end review flow at SQL level. Prints RESULT lines;
exits non-zero if any expectation fails.
"""

import os
import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = [
    "20261211170000_phase1_schema.sql",
    "20261211170100_seed_safety_rules.sql",
    "20261212120000_phase2_medicine_schema.sql",
    "20261212130000_phase22_jurisdiction.sql",
    "20261212140000_phase22_provenance.sql",
    "20261212150000_phase23_review_workflow.sql",
    "20261212160000_phase26_rxnorm_identity.sql",
    "20261212170000_phase271_identity_lookup.sql",
    "20261212180000_phase272_identity_normalization.sql",
    "20261212190000_phase29_identity_snapshot.sql",
    "20261212200000_phase30_function_search_path.sql",
    "20261212210000_phase30_rpc_execute_lockdown.sql",
    "20261212220000_phase47_admin_auth.sql",
    "20261212230000_phase48_review_workflow.sql",
    "20261212240000_phase49_evidence_artifacts.sql",
    "20261212250000_phase491_supabase_storage_provider.sql",
    "20261212260000_phase410_artifact_lifecycle.sql",
    "20261212270000_phase412_source_registry_provenance.sql",
    "20261212280000_phase413_artifact_replacement.sql",
    "20261212290000_phase416_independent_source_licence_review.sql",
    "20261212300000_phase421_provenance_hardening.sql",
    "20261212310000_phase423_dailymed_registration.sql",
]
DSN = os.environ.get(
    "MEDIMIND_REHEARSAL_DATABASE_URL",
    "postgresql://postgres:rehearsal-local-only@127.0.0.1:55432/postgres",
)

results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(f"RESULT {name}: {'PASS' if ok else 'FAIL'} {detail}")


def expect_error(cur, name, sql, params=None):
    cur.execute("begin")
    cur.execute("savepoint probe_sp")
    try:
        cur.execute(sql, params or ())
    except Exception as exc:
        cur.execute("rollback to savepoint probe_sp")
        cur.execute("rollback")
        check(name, True, f"({type(exc).__name__})")
        return
    cur.execute("rollback")
    check(name, False, "(statement unexpectedly succeeded)")


def main():
    conn = psycopg.connect(DSN, autocommit=True)
    cur = conn.cursor()

    # --- Supabase environment stubs (provided by Supabase itself in prod) ---
    cur.execute("create role anon nologin")
    cur.execute("create role authenticated nologin")
    cur.execute("create role service_role nologin bypassrls")
    cur.execute("create extension if not exists pg_trgm")
    cur.execute("create schema if not exists auth")
    cur.execute("create table if not exists auth.users (id uuid primary key)")
    cur.execute(
        "create or replace function auth.uid() returns uuid language sql immutable as $$ select null::uuid $$"
    )
    check("supabase-stubs", True)

    # --- apply migrations in documented order ---
    for filename in MIGRATIONS:
        sql = (ROOT / "supabase" / "migrations" / filename).read_text(encoding="utf-8")
        try:
            cur.execute(sql)
            check(f"apply-{filename}", True)
        except Exception as exc:
            check(f"apply-{filename}", False, f"({type(exc).__name__}: {exc})")
            print("ABORTING rehearsal: migration failed")
            return 1

    # --- actual schema capture vs intended architecture ---
    cur.execute(
        "select table_name from information_schema.tables where table_schema='public' order by 1"
    )
    tables = [r[0] for r in cur.fetchall()]
    expected_tables = {
        "medicines", "ingredients", "medicine_ingredients", "medicine_brands",
        "medicine_sources", "medicine_claims", "ingestion_runs",
        "medicine_audit_log", "safety_rules", "chat_sessions", "chat_messages",
    }
    check("schema-tables", expected_tables <= set(tables), f"({sorted(set(tables))})")

    def columns(table):
        cur.execute(
            "select column_name, is_nullable, column_default from information_schema.columns "
            "where table_schema='public' and table_name=%s order by ordinal_position",
            (table,),
        )
        return {r[0]: r for r in cur.fetchall()}

    med_cols = columns("medicines")
    check(
        "schema-medicines-columns",
        {"country_code", "verification_status", "verified_by", "data_version"} <= set(med_cols),
    )
    claim_cols = columns("medicine_claims")
    check(
        "schema-claims-columns",
        {"jurisdiction", "reviewer", "reviewed_at", "review_notes",
         "supersedes_claim_id", "superseded_by_claim_id", "data_version"} <= set(claim_cols),
        f"(nullable reviewer={claim_cols['reviewer'][1]})",
    )
    source_cols = columns("medicine_sources")
    check(
        "schema-sources-columns",
        {"jurisdiction", "source_hash", "effective_at", "submitted_by",
         "licence_status", "verification_status", "review_notes"} <= set(source_cols),
    )

    cur.execute("select indexname, indexdef from pg_indexes where schemaname='public'")
    indexes = dict(cur.fetchall())
    ident = indexes.get("medicines_identity_unique", "")
    check(
        "schema-identity-index",
        "country_code" in ident and "normalized_name" in ident,
        f"({ident})",
    )

    cur.execute(
        "select conname from pg_constraint where connamespace='public'::regnamespace order by 1"
    )
    constraints = {r[0] for r in cur.fetchall()}
    needed = {
        "medicines_published_requires_verified",
        "medicine_claims_verified_requires_review",
        "medicine_claims_verified_requires_flag",
        "medicine_claims_verification_status_check",
        "medicine_sources_verified_requires_status",
        "medicine_sources_licence_status_check",
        "medicine_claims_jurisdiction_check",
        "medicine_sources_source_hash_check",
    }
    check("schema-constraints", needed <= constraints, f"(missing={sorted(needed - constraints)})")

    cur.execute(
        "select relname, relrowsecurity from pg_class where relnamespace='public'::regnamespace and relkind='r'"
    )
    rls = dict(cur.fetchall())
    check(
        "schema-rls-enabled",
        all(rls.get(t) for t in ("medicines", "medicine_claims", "ingestion_runs", "medicine_audit_log", "medicine_sources")),
        f"({rls})",
    )

    cur.execute("select policyname, tablename from pg_policies where schemaname='public' order by 2,1")
    policies = cur.fetchall()
    check("schema-policies", len(policies) >= 11, f"(count={len(policies)}: {policies})")

    cur.execute("select count(*) from public.safety_rules")
    check("seed-safety-rules", cur.fetchone()[0] == 4)

    # --- synthetic fixtures (explicitly fictional, never medical facts) ---
    cur.execute(
        """
        insert into public.medicines (generic_name, normalized_name, strength_text,
          strength_normalized, dosage_form, dosage_form_normalized, route_of_admin,
          route_normalized, country_code, manufacturer)
        values ('RehearsalTablet', 'rehearsaltablet', '5 %', '5 %', 'tablet', 'tablet',
          'oral', 'oral', 'IN', 'Example Laboratories')
        returning id
        """
    )
    med_id = cur.fetchone()[0]
    cur.execute(
        """
        insert into public.medicines (generic_name, normalized_name, country_code,
          verification_status, verified_by, verified_at, is_published)
        values ('PreexistingTablet', 'preexistingtablet', 'IN', 'verified', 'Reviewer', now(), true)
        returning id
        """
    )
    pre_id = cur.fetchone()[0]
    cur.execute(
        """
        insert into public.medicine_sources (medicine_id, title, url, source_type,
          publisher, reference_identifier, data_version, jurisdiction, submitted_by)
        values (%s, 'Rehearsal Source Document', 'https://example.invalid/rehearsal',
          'regulator', 'CDSCO', 'REH-1', 1, 'IN', 'Operator')
        returning id
        """,
        (med_id,),
    )
    source_id = cur.fetchone()[0]
    cur.execute(
        """
        insert into public.medicine_sources (medicine_id, title, url, source_type,
          is_verified, verified_at, reviewer, verification_status, jurisdiction)
        values (%s, 'Preexisting Source', 'https://example.invalid/pre',
          'regulator', true, now(), 'Reviewer', 'verified', 'IN')
        returning id
        """,
        (pre_id,),
    )
    pre_source_id = cur.fetchone()[0]
    cur.execute(
        """
        insert into public.ingestion_runs (source_name, status, operator)
        values ('Rehearsal ingest', 'completed', 'Operator') returning id
        """
    )
    run_id = cur.fetchone()[0]
    cur.execute(
        "insert into public.medicine_audit_log (medicine_id, ingestion_run_id, action, actor, details) "
        "values (%s, %s, 'staged', 'Operator', '{\"source_count\":1}'::jsonb)",
        (med_id, run_id),
    )
    claim_ids = []
    for claim_type, text in (("indication", "Rehearsal indication statement."), ("warning", "Rehearsal precaution statement.")):
        cur.execute(
            """
            insert into public.medicine_claims (medicine_id, source_id, claim_type, claim_text, jurisdiction)
            values (%s, %s, %s, %s, 'IN') returning id
            """,
            (med_id, source_id, claim_type, text),
        )
        claim_ids.append(cur.fetchone()[0])
    cur.execute(
        """
        insert into public.medicine_claims (medicine_id, source_id, claim_type, claim_text,
          jurisdiction, is_verified, verification_status, reviewer, reviewed_at)
        values (%s, %s, 'indication', 'Preexisting rehearsal claim.', 'IN', true, 'verified', 'Reviewer', now())
        """,
        (pre_id, pre_source_id),
    )
    check("fixtures-staged", True)

    # Phase 2.7.2: normalization trigger recomputes lookup columns on write.
    cur.execute(
        """
        insert into public.medicine_identity_mappings (medicine_id, mapping_kind,
          proposed_rxcui, proposed_name, tty, match_classification, ingredient_name,
          release_version, endpoint, retrieved_at,
          proposed_name_normalized, ingredient_name_normalized, brand_name_normalized)
        values (%s, 'brand', '161', 'Acetaminophen 500 MG Oral Tablet [Tylenol]',
          'SBD', 'exact_name', 'Acetaminophen!!',
          '07-Dec-2026', '/REST/rxcui/161/properties', now(), 'WRONG', 'WRONG', 'WRONG')
        returning proposed_name_normalized, ingredient_name_normalized, brand_name_normalized
        """,
        (med_id,),
    )
    trigger_row = cur.fetchone()
    check(
        "identity-normalization-trigger-insert",
        trigger_row == ("acetaminophen 500 mg oral tablet tylenol", "acetaminophen", "tylenol"),
        f"({trigger_row})",
    )
    cur.execute(
        "update public.medicine_identity_mappings set proposed_name='New  Name--Test' "
        "where medicine_id=%s returning proposed_name_normalized",
        (med_id,),
    )
    check(
        "identity-normalization-trigger-update",
        cur.fetchone()[0] == "new name test",
    )
    cur.execute("delete from public.medicine_identity_mappings where medicine_id=%s", (med_id,))

    # --- constraint probes (each in its own rolled-back transaction) ---
    probes = [
        ("fk-claim-source",
         "insert into public.medicine_claims (medicine_id, source_id, claim_type, claim_text) "
         "values (%s, '00000000-0000-0000-0000-000000000000', 'storage', 'x')", (med_id,)),
        ("check-no-dosage-claim-type",
         "insert into public.medicine_claims (medicine_id, source_id, claim_type, claim_text) "
         "values (%s, %s, 'dosage', 'x')", (med_id, source_id)),
        ("unique-identity-same-country",
         "insert into public.medicines (generic_name, normalized_name, strength_normalized, "
         "dosage_form_normalized, route_normalized, country_code) "
         "values ('RehearsalTablet', 'rehearsaltablet', '5 %', 'tablet', 'oral', 'IN')", ()),
        ("check-jurisdiction-values",
         "insert into public.medicine_claims (medicine_id, source_id, claim_type, claim_text, jurisdiction) "
         "values (%s, %s, 'storage', 'x', 'XX')", (med_id, source_id)),
        ("check-published-requires-verified",
         "update public.medicines set is_published=true where id=%s", (med_id,)),
        ("check-verified-flag-sync",
         "update public.medicine_claims set verification_status='verified', reviewed_at=now() where id=%s",
         (claim_ids[0],)),
        ("check-verified-requires-review",
         "update public.medicine_claims set verification_status='verified', is_verified=true, reviewed_at=null "
         "where id=%s", (claim_ids[0],)),
        ("check-audit-action-whitelist",
         "insert into public.medicine_audit_log (medicine_id, action) values (%s, 'bogus_action')", (med_id,)),
        ("check-source-hash-format",
         "update public.medicine_sources set source_hash='not-a-hash' where id=%s", (source_id,)),
        ("check-licence-status-values",
         "update public.medicine_sources set licence_status='free' where id=%s", (source_id,)),
    ]
    for name, sql, params in probes:
        expect_error(cur, name, sql, params)

    # Same identity in a different country must be allowed (then rolled back).
    cur.execute("begin")
    try:
        cur.execute(
            "insert into public.medicines (generic_name, normalized_name, strength_normalized, "
            "dosage_form_normalized, route_normalized, country_code) "
            "values ('RehearsalTablet', 'rehearsaltablet', '5 %', 'tablet', 'oral', 'US')"
        )
        check("unique-identity-diff-country-allowed", True)
    except Exception as exc:
        check("unique-identity-diff-country-allowed", False, f"({exc})")
    cur.execute("rollback")

    # --- end-to-end review flow at SQL level (mirrors repository transitions) ---
    cur.execute(
        "update public.medicine_sources set licence_status='permitted' where id=%s", (source_id,)
    )
    cur.execute(
        "update public.medicine_sources set is_verified=true, verification_status='verified', "
        "verified_at=now(), reviewer='Rita Reviewer' where id=%s", (source_id,)
    )
    cur.execute("select is_verified from public.medicine_claims where medicine_id=%s and not is_verified", (med_id,))
    check("e2e-source-verify-does-not-verify-claims", cur.fetchall() != [])

    cur.execute(
        "update public.medicine_claims set verification_status='verified', is_verified=true, "
        "reviewer='Rita Reviewer', reviewed_at=now() where id=%s", (claim_ids[0],)
    )
    cur.execute(
        "select count(*) from public.medicine_claims where medicine_id=%s and verification_status in ('pending_review','needs_correction')",
        (med_id,),
    )
    check("e2e-undecided-claim-blocks-medicine", cur.fetchone()[0] == 1)

    cur.execute(
        "update public.medicine_claims set verification_status='rejected', reviewer='Rita Reviewer', "
        "reviewed_at=now(), review_notes='Unsupported by source.' where id=%s", (claim_ids[1],)
    )
    cur.execute(
        "update public.medicines set verification_status='verified', verified_by='Rita Reviewer', "
        "verified_at=now() where id=%s", (med_id,)
    )
    cur.execute("update public.medicines set is_published=true where id=%s", (med_id,))
    cur.execute("select is_published, verification_status from public.medicines where id=%s", (med_id,))
    check("e2e-medicine-published", cur.fetchone() == (True, "verified"))

    # Phase 2.9: snapshot RPC returns the accepted pair for the
    # published medicine, nothing under a mismatched jurisdiction,
    # and anon cannot execute it.
    cur.execute(
        """
        insert into public.medicine_identity_mappings (medicine_id, mapping_kind,
          proposed_rxcui, proposed_name, tty, match_classification,
          release_version, endpoint, retrieved_at,
          review_status, reviewer, reviewed_at)
        values (%s, 'generic', '161', 'Rehearsal Alias', 'IN', 'exact_name',
          'synthetic', '/REST/rxcui/161/properties', now(),
          'accepted', 'Rehearsal Reviewer', now())
        returning id
        """,
        (med_id,),
    )
    snapshot_mapping_id = cur.fetchone()[0]
    cur.execute(
        "select medicine_id from public.identity_candidates_for_terms(array['rehearsal alias'], null)"
    )
    check("snapshot-rpc-returns-pair", cur.fetchall() == [(med_id,)])
    cur.execute(
        "select medicine_id from public.identity_candidates_for_terms(array['rehearsal alias'], 'US')"
    )
    check("snapshot-rpc-jurisdiction-filter", cur.fetchall() == [])
    cur.execute(
        "select has_function_privilege('anon', "
        "'public.identity_candidates_for_terms(text[], text)', 'execute')"
    )
    check("snapshot-rpc-anon-denied", cur.fetchone()[0] is False)
    cur.execute(
        "delete from public.medicine_identity_mappings where id=%s", (snapshot_mapping_id,)
    )

    # Phase 3.0 Stage A: search_path pinned on all public functions;
    # untrusted roles hold no CREATE on schema public.
    cur.execute(
        """
        select count(*) from pg_proc p
        join pg_namespace n on n.oid = p.pronamespace
        where n.nspname = 'public'
          and p.proname in ('set_updated_at', 'normalize_identity_name',
            'medicine_identity_mappings_normalize', 'identity_candidates_for_terms')
          and 'search_path=pg_catalog, public' = any (coalesce(p.proconfig, array[]::text[]))
        """
    )
    check("function-search-path-pinned", cur.fetchone()[0] == 4)
    cur.execute(
        "select has_schema_privilege('anon', 'public', 'CREATE'), "
        "has_schema_privilege('authenticated', 'public', 'CREATE')"
    )
    check("schema-public-create-denied", cur.fetchone() == (False, False))

    # Correction: supersede claim 0 with a pending corrected version.
    cur.execute(
        """
        insert into public.medicine_claims (medicine_id, source_id, claim_type, claim_text,
          jurisdiction, data_version, supersedes_claim_id, review_notes)
        values (%s, %s, 'indication', 'Rehearsal indication, corrected.', 'IN', 2, %s, 'Correction by Rita Reviewer')
        returning id
        """,
        (med_id, source_id, claim_ids[0]),
    )
    corrected_id = cur.fetchone()[0]
    cur.execute(
        "update public.medicine_claims set verification_status='superseded', is_verified=false, "
        "superseded_by_claim_id=%s where id=%s",
        (corrected_id, claim_ids[0]),
    )

    # --- RLS by role (after publish + correction) ---
    cur.execute("set role anon")
    cur.execute("select generic_name from public.medicines order by 1")
    anon_meds = [r[0] for r in cur.fetchall()]
    cur.execute("select claim_text from public.medicine_claims order by 1")
    anon_claims = [r[0] for r in cur.fetchall()]
    cur.execute("reset role")
    check(
        "rls-anon-sees-only-published",
        anon_meds == ["PreexistingTablet", "RehearsalTablet"],
        f"({anon_meds})",
    )
    check(
        "rls-anon-claims-verified-only",
        anon_claims == ["Preexisting rehearsal claim."],
        f"({anon_claims})",
    )

    cur.execute("set role authenticated")
    expect_error(
        cur, "rls-authenticated-cannot-update-medicines",
        "update public.medicines set is_published=false where id=%s", (med_id,),
    )
    expect_error(
        cur, "rls-authenticated-cannot-insert-claims",
        "insert into public.medicine_claims (medicine_id, source_id, claim_type, claim_text) values (%s,%s,'storage','x')",
        (med_id, source_id),
    )
    cur.execute("reset role")

    cur.execute("set role anon")
    expect_error(cur, "rls-anon-no-access-ingestion-runs", "select id from public.ingestion_runs")
    expect_error(cur, "rls-anon-no-access-audit-log", "select id from public.medicine_audit_log")
    expect_error(
        cur, "anon-cannot-create-in-public",
        "create table public.phase30_probe_denied (id int)",
    )
    cur.execute("reset role")

    cur.execute("set role service_role")
    cur.execute("select count(*) from public.medicine_claims where medicine_id=%s", (med_id,))
    svc_count = cur.fetchone()[0]
    cur.execute("select count(*) from public.medicine_audit_log")
    svc_audit = cur.fetchone()[0]
    cur.execute("reset role")
    check("rls-service-role-sees-all", svc_count == 3 and svc_audit >= 1, f"(claims={svc_count}, audit={svc_audit})")

    # --- rollback scope: only run-staged rows, pre-existing untouched ---
    cur.execute(
        """
        update public.medicines set is_published=false, verification_status='pending_review',
          verified_at=null, verified_by=null, data_version=data_version+1
        where is_published and id in (
          select medicine_id from public.medicine_audit_log
          where ingestion_run_id=%s and action='staged')
        returning id
        """,
        (run_id,),
    )
    rolled = [r[0] for r in cur.fetchall()]
    cur.execute("select is_published from public.medicines where id=%s", (pre_id,))
    pre_still = cur.fetchone()[0]
    check(
        "rollback-scoped-to-run",
        rolled == [med_id] and pre_still is True,
        f"(rolled={rolled}, preexisting_published={pre_still})",
    )

    # --- Phase 4.7 admin auth schema probes ---
    cur.execute(
        "select count(*) from information_schema.tables where table_schema='public' "
        "and table_name like 'admin\\_%' escape '\\'"
    )
    check("admin-tables-exist", cur.fetchone()[0] == 11)
    cur.execute(
        "select (select count(*) from public.admin_roles), "
        "(select count(*) from public.admin_role_permissions rp "
        " join public.admin_roles r on r.id=rp.role_id where r.name='Super Admin')"
    )
    roles_count, super_perms = cur.fetchone()
    # 13 pre-4.16 permissions + sources.licence.review (migration 20).
    check("admin-seed-roles-permissions", roles_count == 5 and super_perms == 14,
          f"(roles={roles_count}, super_admin_permissions={super_perms})")
    cur.execute("set role anon")
    expect_error(cur, "rls-anon-no-access-admin-users", "select id from public.admin_users")
    expect_error(cur, "rls-anon-no-access-admin-sessions", "select id from public.admin_sessions")
    expect_error(cur, "rls-anon-no-access-admin-audit-logs", "select id from public.admin_audit_logs")
    cur.execute("reset role")
    cur.execute(
        "insert into public.admin_audit_logs (event_type, outcome) values ('probe','success') returning id"
    )
    audit_probe_id = cur.fetchone()[0]
    expect_error(
        cur, "admin-audit-logs-append-only",
        "update public.admin_audit_logs set outcome='failure' where id=%s", (audit_probe_id,),
    )

    cur.execute("set role anon")
    expect_error(cur, "rls-anon-no-access-admin-review-items", "select item_id from public.admin_review_items")
    expect_error(cur, "rls-anon-no-access-admin-review-decisions", "select id from public.admin_review_decisions")
    cur.execute("reset role")
    cur.execute(
        "insert into public.admin_users (email, password_hash) values ('probe-rehearsal@example.org','x') returning id"
    )
    probe_user_id = cur.fetchone()[0]
    cur.execute(
        "insert into public.admin_review_items (item_id, item_type, payload)"
        " values ('PROBE-001','proposal','{}') returning item_id"
    )
    cur.execute(
        "insert into public.admin_review_decisions (item_id, actor_id, decision, reason, version)"
        " values ('PROBE-001',%s,'approve','rehearsal probe',1) returning id",
        (probe_user_id,),
    )
    probe_decision_id = cur.fetchone()[0]
    expect_error(
        cur, "admin-review-decisions-append-only",
        "update public.admin_review_decisions set decision='reject' where id=%s", (probe_decision_id,),
    )
    expect_error(
        cur, "admin-review-decisions-version-unique",
        "insert into public.admin_review_decisions (item_id, actor_id, decision, reason, version)"
        " values ('PROBE-001',%s,'reject','duplicate version',1)", (probe_user_id,),
    )

    # --- Phase 4.9 evidence artifact schema probes ---
    cur.execute("set role anon")
    expect_error(cur, "rls-anon-no-access-evidence-artifacts", "select id from public.evidence_artifacts")
    expect_error(cur, "rls-anon-no-access-evidence-artifact-links", "select id from public.evidence_artifact_links")
    expect_error(cur, "rls-anon-no-access-evidence-artifact-events", "select id from public.evidence_artifact_events")
    cur.execute("reset role")
    cur.execute(
        "insert into public.evidence_artifacts"
        " (sha256, original_filename, storage_provider, object_key, mime_type, file_size_bytes)"
        " values (%s,'probe.pdf','local','artifacts/probe/key','application/pdf',123) returning id",
        ("a" * 64,),
    )
    probe_artifact_id = cur.fetchone()[0]
    expect_error(
        cur, "evidence-artifacts-sha-unique",
        "insert into public.evidence_artifacts"
        " (sha256, original_filename, storage_provider, object_key, mime_type, file_size_bytes)"
        " values (%s,'probe2.pdf','local','artifacts/probe/key2','application/pdf',123)", ("a" * 64,),
    )
    cur.execute(
        "insert into public.evidence_artifact_events (artifact_id, actor_id, event_type)"
        " values (%s,%s,'uploaded') returning id",
        (probe_artifact_id, probe_user_id),
    )
    probe_event_id = cur.fetchone()[0]
    expect_error(
        cur, "evidence-artifact-events-append-only",
        "update public.evidence_artifact_events set event_type='verified' where id=%s", (probe_event_id,),
    )
    # Phase 4.9.1: provider constraint now accepts supabase_storage only
    # (plus local); the retired cloudflare_r2 value must be rejected.
    cur.execute(
        "insert into public.evidence_artifacts"
        " (sha256, original_filename, storage_provider, object_key, mime_type, file_size_bytes)"
        " values (%s,'probe3.pdf','supabase_storage','artifacts/probe/key3','application/pdf',123)",
        ("b" * 64,),
    )
    check("evidence-artifacts-supabase-provider-accepted", True)
    expect_error(
        cur, "evidence-artifacts-r2-provider-rejected",
        "insert into public.evidence_artifacts"
        " (sha256, original_filename, storage_provider, object_key, mime_type, file_size_bytes)"
        " values (%s,'probe4.pdf','cloudflare_r2','artifacts/probe/key4','application/pdf',123)",
        ("c" * 64,),
    )

    # --- Phase 4.10 Stage C artifact lifecycle probes ---
    cur.execute(
        "select artifact_purpose, lifecycle_status from public.evidence_artifacts where id=%s",
        (probe_artifact_id,),
    )
    check(
        "evidence-artifact-lifecycle-columns",
        cur.fetchone() == ("evidence", "active"),
        "(pre-existing rows default to evidence/active; B7 qualifies only via "
        "the narrow code-level legacy exception)",
    )
    expect_error(
        cur, "evidence-artifact-purpose-whitelist",
        "insert into public.evidence_artifacts"
        " (sha256, original_filename, storage_provider, object_key, mime_type,"
        " file_size_bytes, artifact_purpose)"
        " values (%s,'probe5.pdf','local','artifacts/probe/key5','application/pdf',123,'bogus')",
        ("d" * 64,),
    )
    expect_error(
        cur, "evidence-artifact-lifecycle-whitelist",
        "update public.evidence_artifacts set lifecycle_status='bogus' where id=%s",
        (probe_artifact_id,),
    )
    cur.execute(
        "update public.evidence_artifacts set lifecycle_status='removed' where id=%s"
        " returning lifecycle_status",
        (probe_artifact_id,),
    )
    check("evidence-artifact-lifecycle-removed-value", cur.fetchone()[0] == "removed")
    cur.execute(
        "update public.evidence_artifacts set lifecycle_status='active' where id=%s",
        (probe_artifact_id,),
    )
    cur.execute(
        "select r.name from public.admin_role_permissions rp"
        " join public.admin_roles r on r.id=rp.role_id"
        " join public.admin_permissions p on p.id=rp.permission_id"
        " where p.name='artifacts.lifecycle.remove'"
    )
    check(
        "artifact-lifecycle-permission-super-admin-only",
        [r[0] for r in cur.fetchall()] == ["Super Admin"],
    )
    cur.execute(
        "insert into public.evidence_artifact_events (artifact_id, actor_id, event_type)"
        " values (%s,%s,'removal_requested') returning id",
        (probe_artifact_id, probe_user_id),
    )
    check("evidence-artifact-event-removal-types-accepted", cur.fetchone()[0] is not None)
    expect_error(
        cur, "evidence-artifact-event-bogus-rejected",
        "insert into public.evidence_artifact_events (artifact_id, actor_id, event_type)"
        " values (%s,%s,'bogus_event')",
        (probe_artifact_id, probe_user_id),
    )

    # --- Phase 4.12 source registry / licence / provenance probes ---
    cur.execute("select count(*) from public.sources")
    check("phase412-sources-seeded-23", cur.fetchone()[0] == 23)
    cur.execute(
        "select jurisdiction, usage from public.sources where source_id in"
        " ('who_eml_2025','ema_medicines','nhsrc_aam_shc_eml','nhsrc_aam_phc_uphc_eml')"
        " order by source_id"
    )
    check(
        "phase412-new-source-classifications",
        cur.fetchall() == [
            ("EU", "permission_required"),
            ("IN", "permission_required"),
            ("IN", "permission_required"),
            ("GLOBAL", "permission_required"),
        ],
    )
    cur.execute("select jurisdiction from public.sources where source_id='who_eml_2025'")
    check("phase412-who-global", cur.fetchone()[0] == "GLOBAL")
    cur.execute("select jurisdiction from public.sources where source_id='ema_medicines'")
    check("phase412-ema-eu", cur.fetchone()[0] == "EU")
    cur.execute(
        "select count(*) from public.sources where jurisdiction='IN'"
    )
    check("phase412-twenty-indian-sources", cur.fetchone()[0] == 20)
    # Phase 4.23: DailyMed registered as the 23rd source (US).
    cur.execute(
        "select jurisdiction, usage from public.sources where source_id='dailymed_spl'"
    )
    check(
        "phase423-dailymed-registered-us-permission-required",
        cur.fetchone() == ("US", "permission_required"),
    )
    # Pre-existing probe artifact stays unresolved (NULL) after migration 18.
    cur.execute("select source_id from public.evidence_artifacts where id=%s", (probe_artifact_id,))
    check("phase412-unmatched-artifact-source-null", cur.fetchone()[0] is None)
    # Valid FK assignment works; bogus source rejected by FK.
    cur.execute(
        "update public.evidence_artifacts set source_id='pib_pmbjp' where id=%s",
        (probe_artifact_id,),
    )
    check("phase412-artifact-source-fk-accepts", True)
    expect_error(
        cur, "phase412-artifact-source-fk-rejects-bogus",
        "update public.evidence_artifacts set source_id='bogus_source' where id=%s",
        (probe_artifact_id,),
    )
    cur.execute(
        "insert into public.evidence_artifact_events (artifact_id, actor_id, event_type)"
        " values (%s,%s,'source_assigned') returning id",
        (probe_artifact_id, probe_user_id),
    )
    check("phase412-source-assigned-event-accepted", cur.fetchone()[0] is not None)
    # Licence decisions: valid insert, append-only, FK/scope/decision checks.
    cur.execute(
        "insert into public.source_licence_decisions"
        " (source_id, scope, decision, evidence_reference, reason, reviewer_id)"
        " values ('gujarat_edl','identity_only','permitted','rehearsal evidence','rehearsal probe',%s)"
        " returning id",
        (probe_user_id,),
    )
    licence_probe_id = cur.fetchone()[0]
    check("phase412-licence-decision-insert", licence_probe_id is not None)
    expect_error(
        cur, "phase412-licence-decisions-append-only",
        "update public.source_licence_decisions set decision='not_permitted' where id=%s",
        (licence_probe_id,),
    )
    expect_error(
        cur, "phase412-licence-decision-bad-scope",
        "insert into public.source_licence_decisions"
        " (source_id, scope, decision, evidence_reference, reason)"
        " values ('gujarat_edl','bogus_scope','permitted','e','r')",
    )
    expect_error(
        cur, "phase412-licence-decision-unknown-source",
        "insert into public.source_licence_decisions"
        " (source_id, scope, decision, evidence_reference, reason)"
        " values ('bogus_source','identity_only','permitted','e','r')",
    )
    expect_error(
        cur, "phase412-source-bad-jurisdiction",
        "insert into public.sources (source_id, display_name, publisher, jurisdiction,"
        " source_type, usage) values ('bogus_src','X','Y','XX','regulator','supported')",
    )
    cur.execute(
        "select r.name from public.admin_role_permissions rp"
        " join public.admin_roles r on r.id=rp.role_id"
        " join public.admin_permissions p on p.id=rp.permission_id"
        " where p.name='review.queue.sync'"
    )
    check(
        "phase412-sync-permission-super-admin-only",
        [r[0] for r in cur.fetchall()] == ["Super Admin"],
    )
    cur.execute("set role anon")
    expect_error(cur, "rls-anon-no-access-sources", "select source_id from public.sources")
    expect_error(
        cur, "rls-anon-no-access-licence-decisions",
        "select id from public.source_licence_decisions",
    )
    cur.execute("reset role")

    # --- Phase 4.13 artifact replacement lineage probes ---
    cur.execute(
        "select replaces_artifact_id from public.evidence_artifacts where id=%s",
        (probe_artifact_id,),
    )
    check("phase413-replaces-column-null-default", cur.fetchone()[0] is None)
    cur.execute(
        "insert into public.evidence_artifacts"
        " (sha256, original_filename, storage_provider, object_key, mime_type,"
        " file_size_bytes, replaces_artifact_id)"
        " values (%s,'probe6.pdf','local','artifacts/probe/key6','application/pdf',123,%s)"
        " returning id",
        ("e" * 64, probe_artifact_id),
    )
    probe_replacement_id = cur.fetchone()[0]
    check("phase413-replacement-fk-accepts", probe_replacement_id is not None)
    expect_error(
        cur, "phase413-replacement-fk-rejects-bogus",
        "insert into public.evidence_artifacts"
        " (sha256, original_filename, storage_provider, object_key, mime_type,"
        " file_size_bytes, replaces_artifact_id)"
        " values (%s,'probe7.pdf','local','artifacts/probe/key7','application/pdf',123,"
        " '00000000-0000-0000-0000-000000000000')",
        ("f" * 64,),
    )
    for ev in ("replaced", "replaced_by"):
        cur.execute(
            "insert into public.evidence_artifact_events (artifact_id, actor_id, event_type)"
            " values (%s,%s,%s) returning id",
            (probe_artifact_id, probe_user_id, ev),
        )
        check(f"phase413-event-{ev}-accepted", cur.fetchone()[0] is not None)
    cur.execute(
        "select r.name from public.admin_role_permissions rp"
        " join public.admin_roles r on r.id=rp.role_id"
        " join public.admin_permissions p on p.id=rp.permission_id"
        " where p.name='artifacts.replace'"
    )
    check(
        "phase413-replace-permission-super-admin-only",
        [r[0] for r in cur.fetchall()] == ["Super Admin"],
    )

    # --- Phase 4.16: independent source licence review ---
    # Permission-scope audit: the broad source-management permission stays
    # Super-Admin-only; the dedicated licence-review permission is held by
    # Data Reviewer + Super Admin.
    cur.execute(
        "select r.name from public.admin_role_permissions rp"
        " join public.admin_roles r on r.id=rp.role_id"
        " join public.admin_permissions p on p.id=rp.permission_id"
        " where p.name='sources.manage' order by r.name"
    )
    check(
        "phase416-sources-manage-super-admin-only",
        [r[0] for r in cur.fetchall()] == ["Super Admin"],
    )
    cur.execute(
        "select r.name from public.admin_role_permissions rp"
        " join public.admin_roles r on r.id=rp.role_id"
        " join public.admin_permissions p on p.id=rp.permission_id"
        " where p.name='sources.licence.review' order by r.name"
    )
    check(
        "phase416-licence-review-data-reviewer-and-super-admin",
        [r[0] for r in cur.fetchall()] == ["Data Reviewer", "Super Admin"],
    )
    cur.execute(
        "select count(*) from public.admin_role_permissions rp"
        " join public.admin_roles r on r.id=rp.role_id where r.name='Data Reviewer'"
    )
    check("phase416-data-reviewer-permissions-4", cur.fetchone()[0] == 4)
    expect_error(
        cur, "phase416-restricted-without-restrictions-rejected",
        "insert into public.source_licence_decisions"
        " (source_id, scope, decision, evidence_reference, reason)"
        " values ('gujarat_edl','identity_only','permitted_with_restrictions','ev','why')",
    )
    cur.execute(
        "insert into public.source_licence_decisions"
        " (source_id, scope, decision, evidence_reference, reason, restrictions)"
        " values ('gujarat_edl','identity_only','permitted_with_restrictions','ev','why','internal review only')"
        " returning id"
    )
    check("phase416-restricted-with-restrictions-accepted", cur.fetchone()[0] is not None)
    expect_error(
        cur, "phase416-plain-permitted-with-restrictions-rejected",
        "insert into public.source_licence_decisions"
        " (source_id, scope, decision, evidence_reference, reason, restrictions)"
        " values ('gujarat_edl','store','permitted','ev','why','stray restrictions')",
    )
    cur.execute(
        "insert into public.source_licence_decisions"
        " (source_id, scope, decision, evidence_reference, reason)"
        " values ('gujarat_edl','extract','deferred','ev','awaiting GMSCL reply')"
        " returning id"
    )
    check("phase416-deferred-accepted", cur.fetchone()[0] is not None)

    failed = [name for name, ok in results if not ok]
    print(f"SUMMARY: {len(results) - len(failed)}/{len(results)} checks passed; failures={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
