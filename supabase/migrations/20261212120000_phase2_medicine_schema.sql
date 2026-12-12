-- MediMind AI, Phase 2.1 verified medicine schema (additive, seeds nothing).
--
-- Builds on 20261211170000_phase1_schema.sql:
--   * medicines gains label identity fields (strength, dosage form, route,
--     jurisdiction, regulatory status, manufacturer) and a verification
--     lifecycle alongside the existing is_published flag.
--   * medicine identity becomes generic + strength + form + route, replacing
--     the Phase 1 single-name unique index. The medicines table ships empty;
--     if rows were ever added by hand, dedupe them before applying.
--   * medicine_sources gains reference identifier, data version, reviewer.
--   * medicine_claims stores individual sourced statements. There is
--     deliberately NO dosage claim type: this schema cannot hold dosage
--     recommendations.
--   * ingestion_runs / medicine_audit_log give import traceability and
--     publication rollback history. Both are service-role only (RLS on,
--     no client policies).
--
-- No medicine facts are inserted by this migration.

-- ---------------------------------------------------------------------------
-- medicines: label identity + verification lifecycle.
-- ---------------------------------------------------------------------------
alter table public.medicines
  add column manufacturer text,
  add column strength_text text,
  add column strength_normalized text not null default '',
  add column dosage_form text,
  add column dosage_form_normalized text not null default '',
  add column route_of_admin text,
  add column route_normalized text not null default '',
  add column country_code char(2) not null default 'IN',
  add column regulatory_status text not null default 'unknown' check (
    regulatory_status in ('approved', 'unknown', 'withdrawn', 'restricted')
  ),
  add column verification_status text not null default 'pending_review' check (
    verification_status in ('pending_review', 'verified', 'rejected')
  ),
  add column data_version integer not null default 1 check (data_version >= 1),
  add column verified_by text,
  add column verified_at timestamptz,
  add constraint medicines_published_requires_verified
    check (is_published = false or verification_status = 'verified'),
  add constraint medicines_verified_at_requires_status
    check (verified_at is null or verification_status = 'verified'),
  add constraint medicines_strength_normalized_is_lowercase
    check (strength_normalized = lower(strength_normalized)),
  add constraint medicines_dosage_form_normalized_is_lowercase
    check (dosage_form_normalized = lower(dosage_form_normalized)),
  add constraint medicines_route_normalized_is_lowercase
    check (route_normalized = lower(route_normalized));

drop index public.medicines_normalized_name_unique;

create unique index medicines_identity_unique
  on public.medicines (
    normalized_name,
    strength_normalized,
    dosage_form_normalized,
    route_normalized
  );
create index medicines_verification_status_idx
  on public.medicines (verification_status);
create index medicines_country_idx
  on public.medicines (country_code);

comment on column public.medicines.verification_status is
  'Review lifecycle: pending_review -> verified (-> is_published) or rejected. Retrieval requires verified AND published.';
comment on column public.medicines.strength_text is
  'Marketed product strength copied from the label (e.g. "500 mg"). Descriptive only; never a dosage recommendation.';

-- ---------------------------------------------------------------------------
-- medicine_sources: publication/reference-grade provenance fields.
-- ---------------------------------------------------------------------------
alter table public.medicine_sources
  add column reference_identifier text,
  add column data_version integer check (data_version is null or data_version >= 1),
  add column reviewer text;

-- ---------------------------------------------------------------------------
-- medicine_claims: one sourced factual statement per row.
-- Conflicting claims from different sources coexist; each keeps its source.
-- ---------------------------------------------------------------------------
create table public.medicine_claims (
  id uuid primary key default gen_random_uuid(),
  medicine_id uuid not null references public.medicines (id) on delete cascade,
  source_id uuid not null references public.medicine_sources (id) on delete restrict,
  claim_type text not null check (
    claim_type in (
      'indication',
      'contraindication',
      'warning',
      'interaction',
      'storage',
      'side_effect'
    )
  ),
  claim_text text not null,
  is_verified boolean not null default false,
  verification_status text not null default 'pending_review' check (
    verification_status in ('pending_review', 'verified', 'rejected')
  ),
  data_version integer not null default 1 check (data_version >= 1),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint medicine_claims_text_not_blank
    check (length(btrim(claim_text)) > 0),
  constraint medicine_claims_verified_requires_flag
    check ((verification_status = 'verified') = is_verified)
);

comment on table public.medicine_claims is
  'Individual sourced statements about a medicine. No dosage claim type exists by design.';

create index medicine_claims_medicine_type_idx
  on public.medicine_claims (medicine_id, claim_type);
create index medicine_claims_source_idx
  on public.medicine_claims (source_id);
create index medicine_claims_verified_idx
  on public.medicine_claims (is_verified);

create trigger medicine_claims_set_updated_at
  before update on public.medicine_claims
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- ingestion_runs: one row per controlled import.
-- ---------------------------------------------------------------------------
create table public.ingestion_runs (
  id uuid primary key default gen_random_uuid(),
  source_name text not null,
  source_type text check (
    source_type in (
      'official_label',
      'regulator',
      'pharmacopoeia',
      'peer_reviewed',
      'clinical_guideline',
      'other_verified'
    )
  ),
  source_url text,
  data_version text,
  status text not null default 'running' check (
    status in ('running', 'completed', 'failed', 'rolled_back')
  ),
  records_received integer not null default 0 check (records_received >= 0),
  records_staged integer not null default 0 check (records_staged >= 0),
  records_rejected integer not null default 0 check (records_rejected >= 0),
  records_duplicate integer not null default 0 check (records_duplicate >= 0),
  operator text,
  error_detail text,
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  created_at timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- medicine_audit_log: every staging/review/publication transition.
-- ---------------------------------------------------------------------------
create table public.medicine_audit_log (
  id uuid primary key default gen_random_uuid(),
  medicine_id uuid references public.medicines (id) on delete set null,
  ingestion_run_id uuid references public.ingestion_runs (id) on delete set null,
  action text not null check (
    action in (
      'staged',
      'verified',
      'published',
      'rejected',
      'rolled_back',
      'updated',
      'source_added'
    )
  ),
  actor text,
  details jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  constraint medicine_audit_log_details_is_object
    check (jsonb_typeof(details) = 'object')
);

create index medicine_audit_log_medicine_created_idx
  on public.medicine_audit_log (medicine_id, created_at desc);
create index medicine_audit_log_run_idx
  on public.medicine_audit_log (ingestion_run_id);

-- ---------------------------------------------------------------------------
-- Row Level Security for the new tables.
-- Claims: readable only when verified and belonging to a published,
-- verified medicine. Ingestion/audit tables: no client policies, so only
-- the service_role key (server-side) can access them.
-- ---------------------------------------------------------------------------
alter table public.medicine_claims enable row level security;
alter table public.ingestion_runs enable row level security;
alter table public.medicine_audit_log enable row level security;

create policy "verified claims of published medicines are readable"
  on public.medicine_claims for select
  to anon, authenticated
  using (
    is_verified = true
    and exists (
      select 1 from public.medicines m
      where m.id = medicine_claims.medicine_id
        and m.is_published = true
        and m.verification_status = 'verified'
    )
  );

grant select on public.medicine_claims to anon, authenticated;
grant all on public.medicine_claims, public.ingestion_runs,
  public.medicine_audit_log to service_role;
