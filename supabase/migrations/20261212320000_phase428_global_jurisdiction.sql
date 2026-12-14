-- MediMind AI, Phase 4.28 multi-jurisdiction publication governance:
-- GLOBAL jurisdiction support (additive column widening, seeds nothing).
--
-- medicines.country_code and the jurisdiction columns on
-- medicine_sources / medicine_claims were char(2) restricted to
-- IN/US/GB/EU, so a GLOBAL record (global guidance such as a WHO listing)
-- could not be represented at all. sources.jurisdiction and
-- evidence_artifacts.jurisdiction already allow GLOBAL (Phases 4.9/4.12).
-- This migration widens the char(2) columns to text with checks over the
-- known jurisdiction set (IN, US, GB, EU, GLOBAL -- the same set as
-- staging_gate.KNOWN_JURISDICTIONS). Existing values are valid members of
-- the set and are preserved exactly; no row is rewritten, added, or
-- removed, and no column or table is destroyed. A GLOBAL record remains
-- global guidance only: jurisdiction matching elsewhere is exact, so
-- GLOBAL evidence never implies approval in IN/US/GB/EU.
--
-- Prepared locally by Phase 4.28 and rehearsed on disposable PostgreSQL.
-- NOT applied to production by Phase 4.28: the operator applies it
-- deliberately (migration 23) before deploying code that writes GLOBAL
-- rows. Until then GLOBAL writes fail closed at this schema.

alter table public.medicines
  alter column country_code type text;

alter table public.medicines
  add constraint medicines_country_code_known check (
    country_code in ('IN', 'US', 'GB', 'EU', 'GLOBAL')
  );

alter table public.medicine_brands
  alter column country_code type text;

alter table public.medicine_brands
  add constraint medicine_brands_country_code_known check (
    country_code in ('IN', 'US', 'GB', 'EU', 'GLOBAL')
  );

-- Remove the Phase 2.2 char(2) jurisdiction checks by name lookup (the
-- auto-generated constraint names), then widen the columns and re-check
-- over the known set including GLOBAL.
do $$
declare con record;
begin
  for con in
    select c.conname, t.relname as table_name
    from pg_constraint c
    join pg_class t on t.oid = c.conrelid
    where t.relname in ('medicine_sources', 'medicine_claims')
      and c.contype = 'c'
      and pg_get_constraintdef(c.oid) like '%jurisdiction%'
  loop
    execute format('alter table public.%I drop constraint %I', con.table_name, con.conname);
  end loop;
end $$;

alter table public.medicine_sources
  alter column jurisdiction type text;

alter table public.medicine_sources
  add constraint medicine_sources_jurisdiction_known check (
    jurisdiction in ('IN', 'US', 'GB', 'EU', 'GLOBAL')
  );

alter table public.medicine_claims
  alter column jurisdiction type text;

alter table public.medicine_claims
  add constraint medicine_claims_jurisdiction_known check (
    jurisdiction in ('IN', 'US', 'GB', 'EU', 'GLOBAL')
  );

comment on column public.medicines.country_code is
  'Record jurisdiction (IN, US, GB, EU, or GLOBAL for global guidance). GLOBAL is never a national approval. Publication governance is per-jurisdiction (Phase 4.28).';
