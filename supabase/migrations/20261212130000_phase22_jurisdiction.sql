-- MediMind AI, Phase 2.2 jurisdiction separation (additive, seeds nothing).
--
-- A medicine product is jurisdiction-specific: the same generic name,
-- strength, form, and route marketed in the US and in India are different
-- records with different regulatory status. Country therefore joins the
-- Phase 2.1 identity key, and every source/claim carries the jurisdiction
-- it actually came from. US label claims can never be read as Indian
-- approval, or vice versa.

drop index public.medicines_identity_unique;

create unique index medicines_identity_unique
  on public.medicines (
    normalized_name,
    strength_normalized,
    dosage_form_normalized,
    route_normalized,
    country_code
  );

alter table public.medicine_sources
  add column jurisdiction char(2) not null default 'IN' check (
    jurisdiction in ('IN', 'US', 'GB', 'EU')
  );

alter table public.medicine_claims
  add column jurisdiction char(2) not null default 'IN' check (
    jurisdiction in ('IN', 'US', 'GB', 'EU')
  );

create index medicine_claims_jurisdiction_idx
  on public.medicine_claims (jurisdiction);
create index medicine_sources_jurisdiction_idx
  on public.medicine_sources (jurisdiction);

comment on column public.medicine_claims.jurisdiction is
  'Regulatory jurisdiction the claim was sourced from (e.g. US for DailyMed). Never present a foreign-jurisdiction claim as local approval.';
