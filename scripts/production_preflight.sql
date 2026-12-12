-- MediMind AI production preflight verification (READ-ONLY).
--
-- Run against the target database at an operator-approved moment:
-- before applying migrations (expect FAILs naming what is missing),
-- after applying migrations (expect all PASS, except possibly the
-- WARN row), and during rollback assessment. Also safe to run against
-- any disposable database at any time.
--
-- Every statement is a SELECT inside a READ ONLY transaction; this
-- script modifies nothing and grants nothing. Output is one row per
-- check: check_name, status (PASS / FAIL / WARN), detail. Any FAIL
-- row is a deployment blocker until explained.
--
-- Expected state: docs/medicine-database.md §19 (12-migration chain).
-- Assumes a Supabase-provisioned database (anon / authenticated /
-- service_role roles, supabase_migrations history). On a vanilla
-- PostgreSQL restore those checks report FAIL with an explicit
-- detail instead of erroring, except checks that reference tables
-- which must already exist (missing tables fail at parse time for
-- the counts-based checks; the tables_present row still prints).

begin transaction read only;

select 'tables_present' as check_name,
       case when missing = '' then 'PASS' else 'FAIL' end as status,
       case when missing = '' then '12/12 public tables present'
            else 'missing: ' || missing end as detail
from (select coalesce(string_agg(m, ',' order by m), '') as missing
      from unnest(array[
        'chat_messages', 'chat_sessions', 'ingestion_runs', 'ingredients',
        'medicine_audit_log', 'medicine_brands', 'medicine_claims',
        'medicine_identity_mappings', 'medicine_ingredients',
        'medicine_sources', 'medicines', 'safety_rules']) as m
      where m not in (select tablename from pg_tables where schemaname = 'public')) s

union all
select 'rls_enabled_all_tables',
       case when missing = '' then 'PASS' else 'FAIL' end,
       case when missing = '' then 'RLS enabled on all 12 tables'
            else 'RLS disabled: ' || missing end
from (select coalesce(string_agg(m, ',' order by m), '') as missing
      from unnest(array[
        'chat_messages', 'chat_sessions', 'ingestion_runs', 'ingredients',
        'medicine_audit_log', 'medicine_brands', 'medicine_claims',
        'medicine_identity_mappings', 'medicine_ingredients',
        'medicine_sources', 'medicines', 'safety_rules']) as m
      where exists (select 1 from pg_class c
                    join pg_namespace n on n.oid = c.relnamespace
                    where n.nspname = 'public' and c.relname = m
                      and c.relkind = 'r' and not c.relrowsecurity)) s

union all
select 'policies_present_14',
       case when missing = '' then 'PASS' else 'FAIL' end,
       case when missing = '' then '14/14 expected policies present'
            else 'missing: ' || missing end
from (select coalesce(string_agg(m, ',' order by m), '') as missing
      from unnest(array[
        'published medicines are readable',
        'published ingredients are readable',
        'ingredient links of published medicines are readable',
        'brands of published medicines are readable',
        'verified sources of published records are readable',
        'active safety rules are readable',
        'users can read their own chat sessions',
        'users can create their own chat sessions',
        'users can update their own chat sessions',
        'users can delete their own chat sessions',
        'users can read messages of their own sessions',
        'users can add messages to their own sessions',
        'verified claims of published medicines are readable',
        'accepted identity mappings of published medicines are readable']) as m
      where m not in (select policyname from pg_policies where schemaname = 'public')) s

union all
select 'indexes_present',
       case when missing = '' then 'PASS' else 'FAIL' end,
       case when missing = '' then 'critical indexes present'
            else 'missing: ' || missing end
from (select coalesce(string_agg(m, ',' order by m), '') as missing
      from unnest(array[
        'medicines_identity_unique', 'medicines_generic_name_trgm_idx',
        'medicines_published_idx', 'medicines_country_idx',
        'medicine_claims_medicine_type_idx', 'medicine_claims_verified_idx',
        'medicine_claims_jurisdiction_idx', 'medicine_claims_supersedes_idx',
        'medicine_sources_jurisdiction_idx',
        'medicine_identity_mappings_lookup_proposed_idx',
        'medicine_identity_mappings_lookup_ingredient_idx',
        'medicine_identity_mappings_lookup_brand_idx',
        'medicine_identity_mappings_lookup_rxcui_idx',
        'medicine_identity_mappings_pending_idx',
        'chat_messages_session_created_idx']) as m
      where m not in (select indexname from pg_indexes where schemaname = 'public')) s

union all
select 'constraints_present',
       case when missing = '' then 'PASS' else 'FAIL' end,
       case when missing = '' then 'key constraints present'
            else 'missing: ' || missing end
from (select coalesce(string_agg(m, ',' order by m), '') as missing
      from unnest(array[
        'chat_sessions_user_fk',
        'medicine_claims_verification_status_check',
        'medicine_audit_log_action_check']) as m
      where m not in (select conname from pg_constraint
                      where connamespace = 'public'::regnamespace)) s

union all
select 'functions_present',
       case when missing = '' then 'PASS' else 'FAIL' end,
       case when missing = '' then '4/4 application functions present'
            else 'missing: ' || missing end
from (select coalesce(string_agg(m, ',' order by m), '') as missing
      from unnest(array[
        'set_updated_at', 'normalize_identity_name',
        'medicine_identity_mappings_normalize',
        'identity_candidates_for_terms']) as m
      where m not in (select proname from pg_proc p
                      join pg_namespace n on n.oid = p.pronamespace
                      where n.nspname = 'public')) s

union all
select 'function_search_path_pinned',
       case when missing = '' then 'PASS' else 'FAIL' end,
       case when missing = '' then 'search_path=pg_catalog, public on all 4 functions'
            else 'unpinned: ' || missing end
from (select coalesce(string_agg(m, ',' order by m), '') as missing
      from unnest(array[
        'set_updated_at', 'normalize_identity_name',
        'medicine_identity_mappings_normalize',
        'identity_candidates_for_terms']) as m
      where not exists (select 1 from pg_proc p
                        join pg_namespace n on n.oid = p.pronamespace
                        where n.nspname = 'public' and p.proname = m
                          and p.proconfig @> array['search_path=pg_catalog, public'])) s

union all
select 'rpc_acl_service_role_only',
       case
         when not exists (select 1 from pg_roles
                          where rolname in ('anon', 'authenticated', 'service_role'))
           then 'FAIL'
         when has_function_privilege('service_role', 'public.identity_candidates_for_terms(text[], text)', 'EXECUTE')
          and not has_function_privilege('anon', 'public.identity_candidates_for_terms(text[], text)', 'EXECUTE')
          and not has_function_privilege('authenticated', 'public.identity_candidates_for_terms(text[], text)', 'EXECUTE')
          and not has_function_privilege('public', 'public.identity_candidates_for_terms(text[], text)', 'EXECUTE')
           then 'PASS'
         else 'FAIL'
       end,
       case
         when not exists (select 1 from pg_roles
                          where rolname in ('anon', 'authenticated', 'service_role'))
           then 'Supabase roles missing; not a Supabase-provisioned database'
         when has_function_privilege('service_role', 'public.identity_candidates_for_terms(text[], text)', 'EXECUTE')
          and not has_function_privilege('anon', 'public.identity_candidates_for_terms(text[], text)', 'EXECUTE')
          and not has_function_privilege('authenticated', 'public.identity_candidates_for_terms(text[], text)', 'EXECUTE')
          and not has_function_privilege('public', 'public.identity_candidates_for_terms(text[], text)', 'EXECUTE')
           then 'EXECUTE held by service_role only (F3 lockdown applied)'
         else 'EXECUTE held by an untrusted role; apply 20261212210000_phase30_rpc_execute_lockdown.sql'
       end

union all
select 'schema_create_revoked',
       case
         when not exists (select 1 from pg_roles where rolname in ('anon', 'authenticated'))
           then 'FAIL'
         when not has_schema_privilege('public', 'public', 'CREATE')
          and not has_schema_privilege('anon', 'public', 'CREATE')
          and not has_schema_privilege('authenticated', 'public', 'CREATE')
           then 'PASS'
         else 'FAIL'
       end,
       case
         when not exists (select 1 from pg_roles where rolname in ('anon', 'authenticated'))
           then 'Supabase roles missing; not a Supabase-provisioned database'
         when not has_schema_privilege('public', 'public', 'CREATE')
          and not has_schema_privilege('anon', 'public', 'CREATE')
          and not has_schema_privilege('authenticated', 'public', 'CREATE')
           then 'CREATE on schema public denied to PUBLIC, anon, authenticated'
         else 'CREATE still granted; apply 20261212200000_phase30_function_search_path.sql'
       end

union all
select 'triggers_present',
       case when missing = '' then 'PASS' else 'FAIL' end,
       case when missing = '' then '8/8 expected triggers present'
            else 'missing: ' || missing end
from (select coalesce(string_agg(m, ',' order by m), '') as missing
      from unnest(array[
        'chat_sessions_set_updated_at', 'ingredients_set_updated_at',
        'medicine_brands_set_updated_at', 'medicine_claims_set_updated_at',
        'medicine_identity_mappings_normalize', 'medicine_sources_set_updated_at',
        'medicines_set_updated_at', 'safety_rules_set_updated_at']) as m
      where m not in (select trigger_name from information_schema.triggers
                      where trigger_schema = 'public')) s

union all
select 'normalized_identity_columns',
       case when missing = '' then 'PASS' else 'FAIL' end,
       case when missing = '' then '3/3 normalized identity columns present'
            else 'missing: ' || missing end
from (select coalesce(string_agg(m, ',' order by m), '') as missing
      from unnest(array[
        'proposed_name_normalized', 'ingredient_name_normalized',
        'brand_name_normalized']) as m
      where m not in (select column_name from information_schema.columns
                      where table_schema = 'public'
                        and table_name = 'medicine_identity_mappings')) s

union all
select 'extension_pg_trgm',
       case when exists (select 1 from pg_extension where extname = 'pg_trgm')
            then 'PASS' else 'FAIL' end,
       case when exists (select 1 from pg_extension where extname = 'pg_trgm')
            then 'pg_trgm installed' else 'pg_trgm missing' end

union all
select 'migration_history_12',
       case
         when to_regclass('supabase_migrations.schema_migrations') is null then 'FAIL'
         when applied = 12 then 'PASS'
         else 'FAIL'
       end,
       case
         when to_regclass('supabase_migrations.schema_migrations') is null
           then 'supabase_migrations history absent (CLI-managed; Supabase DB expected)'
         else applied || '/12 migrations recorded'
       end
from (select count(*) as applied from supabase_migrations.schema_migrations
      where version in (
        '20261211170000', '20261211170100', '20261212120000', '20261212130000',
        '20261212140000', '20261212150000', '20261212160000', '20261212170000',
        '20261212180000', '20261212190000', '20261212200000', '20261212210000')) s

union all
select 'safety_rules_seeded',
       case when (select count(*) from public.safety_rules) >= 4 then 'PASS' else 'FAIL' end,
       (select count(*) from public.safety_rules) || ' safety rules present (expected >= 4)'

union all
select 'untrusted_write_policies',
       case when n = 4 then 'PASS' else 'WARN' end,
       n || ' non-SELECT policies for anon/authenticated (expected 4: own chat sessions/messages)'
from (select count(*) as n from pg_policies
      where schemaname = 'public' and cmd <> 'SELECT'
        and roles && array['anon', 'authenticated']::name[]) s

union all
select 'no_auto_published_medicines',
       case when (select count(*) from public.medicines where is_published) = 0
            then 'PASS' else 'WARN' end,
       (select count(*) from public.medicines where is_published)
       || ' published medicines present (0 expected before first governed ingestion)';

commit;
