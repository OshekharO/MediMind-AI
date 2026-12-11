-- MediMind AI, Phase 1 foundation schema.
--
-- Safety note: this migration creates empty reference tables only.
-- No medicine, dosage, or treatment facts are seeded. Reference rows
-- must be added later from verified sources and only exposed to API
-- clients after review (see is_published flags and RLS policies).

create extension if not exists pgcrypto;
create extension if not exists pg_trgm;

-- ---------------------------------------------------------------------------
-- Helper: keep updated_at current on every mutable table below.
-- ---------------------------------------------------------------------------
create or replace function public.set_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

-- ---------------------------------------------------------------------------
-- medicines: one row per generic medicine (curated later, empty in Phase 1).
-- ---------------------------------------------------------------------------
create table public.medicines (
  id uuid primary key default gen_random_uuid(),
  generic_name text not null,
  normalized_name text not null,
  description text,
  requires_prescription boolean,
  is_published boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint medicines_generic_name_not_blank
    check (length(btrim(generic_name)) > 0),
  constraint medicines_normalized_name_not_blank
    check (length(btrim(normalized_name)) > 0),
  constraint medicines_normalized_name_is_lowercase
    check (normalized_name = lower(normalized_name))
);

comment on table public.medicines is
  'Generic medicines. Rows stay unpublished (is_published = false) until reviewed against a verified source.';

create unique index medicines_normalized_name_unique
  on public.medicines (normalized_name);
create index medicines_generic_name_trgm_idx
  on public.medicines using gin (generic_name gin_trgm_ops);
create index medicines_published_idx
  on public.medicines (is_published);

create trigger medicines_set_updated_at
  before update on public.medicines
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- ingredients: active pharmaceutical ingredients, referenced by medicines.
-- ---------------------------------------------------------------------------
create table public.ingredients (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  normalized_name text not null,
  cas_number text,
  is_published boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint ingredients_name_not_blank
    check (length(btrim(name)) > 0),
  constraint ingredients_normalized_name_not_blank
    check (length(btrim(normalized_name)) > 0),
  constraint ingredients_normalized_name_is_lowercase
    check (normalized_name = lower(normalized_name))
);

create unique index ingredients_normalized_name_unique
  on public.ingredients (normalized_name);

create trigger ingredients_set_updated_at
  before update on public.ingredients
  for each row execute function public.set_updated_at();

-- Join table: which ingredients a medicine contains.
-- strength_text is free text on purpose in Phase 1. Doses are never
-- inferred here; a value may only be recorded later from a verified source.
create table public.medicine_ingredients (
  medicine_id uuid not null references public.medicines (id) on delete cascade,
  ingredient_id uuid not null references public.ingredients (id) on delete cascade,
  strength_text text,
  created_at timestamptz not null default now(),
  primary key (medicine_id, ingredient_id)
);

create index medicine_ingredients_ingredient_idx
  on public.medicine_ingredients (ingredient_id);

-- ---------------------------------------------------------------------------
-- medicine_brands: marketed brand names for a generic medicine.
-- ---------------------------------------------------------------------------
create table public.medicine_brands (
  id uuid primary key default gen_random_uuid(),
  medicine_id uuid not null references public.medicines (id) on delete cascade,
  brand_name text not null,
  normalized_brand_name text not null,
  manufacturer text,
  country_code char(2) not null default 'IN',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint medicine_brands_brand_name_not_blank
    check (length(btrim(brand_name)) > 0),
  constraint medicine_brands_normalized_not_blank
    check (length(btrim(normalized_brand_name)) > 0),
  constraint medicine_brands_normalized_is_lowercase
    check (normalized_brand_name = lower(normalized_brand_name)),
  constraint medicine_brands_unique_per_medicine
    unique (medicine_id, normalized_brand_name)
);

create index medicine_brands_medicine_idx
  on public.medicine_brands (medicine_id);
create index medicine_brands_normalized_trgm_idx
  on public.medicine_brands using gin (brand_name gin_trgm_ops);

create trigger medicine_brands_set_updated_at
  before update on public.medicine_brands
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- medicine_sources: provenance for medicine/ingredient facts.
-- Every future factual claim must trace to a row here.
-- ---------------------------------------------------------------------------
create table public.medicine_sources (
  id uuid primary key default gen_random_uuid(),
  medicine_id uuid references public.medicines (id) on delete cascade,
  ingredient_id uuid references public.ingredients (id) on delete cascade,
  title text not null,
  url text not null,
  source_type text not null check (
    source_type in (
      'official_label',
      'regulator',
      'pharmacopoeia',
      'peer_reviewed',
      'clinical_guideline',
      'other_verified'
    )
  ),
  publisher text,
  accessed_at timestamptz,
  verified_at timestamptz,
  is_verified boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint medicine_sources_title_not_blank
    check (length(btrim(title)) > 0),
  constraint medicine_sources_url_not_blank
    check (length(btrim(url)) > 0),
  constraint medicine_sources_has_subject
    check (medicine_id is not null or ingredient_id is not null),
  constraint medicine_sources_verified_at_requires_flag
    check (verified_at is null or is_verified = true)
);

create index medicine_sources_medicine_idx
  on public.medicine_sources (medicine_id);
create index medicine_sources_ingredient_idx
  on public.medicine_sources (ingredient_id);

create trigger medicine_sources_set_updated_at
  before update on public.medicine_sources
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- safety_rules: operational assistant-behaviour rules (not medical facts).
-- The backend safety engine enforces Phase 1 behaviour in code; this table
-- is the database-backed home for those rules as the product grows.
-- ---------------------------------------------------------------------------
create table public.safety_rules (
  id uuid primary key default gen_random_uuid(),
  rule_key text not null unique,
  category text not null,
  description text not null,
  severity text not null check (severity in ('info', 'warning', 'critical')),
  action text not null check (action in ('allow', 'warn', 'block', 'escalate')),
  priority integer not null default 0,
  is_active boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint safety_rules_rule_key_not_blank
    check (length(btrim(rule_key)) > 0),
  constraint safety_rules_description_not_blank
    check (length(btrim(description)) > 0)
);

create index safety_rules_active_priority_idx
  on public.safety_rules (is_active, priority desc);

create trigger safety_rules_set_updated_at
  before update on public.safety_rules
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- chat_sessions / chat_messages: user-specific data.
-- Phase 1 demo is anonymous (user_id is null, anonymous_id is used by the
-- backend only). When Supabase Auth is enabled, user_id links to auth.users.
-- ---------------------------------------------------------------------------
create table public.chat_sessions (
  id uuid primary key default gen_random_uuid(),
  user_id uuid,
  anonymous_id text,
  title text,
  last_message_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint chat_sessions_anonymous_id_length
    check (anonymous_id is null or length(anonymous_id) <= 128)
);

-- Link to Supabase Auth users when that schema exists (it always does on
-- Supabase itself). Guarded so the migration also applies on plain
-- PostgreSQL where auth.users does not exist.
do $$
begin
  if exists (
    select 1
    from information_schema.tables
    where table_schema = 'auth' and table_name = 'users'
  ) then
    alter table public.chat_sessions
      add constraint chat_sessions_user_fk
      foreign key (user_id) references auth.users (id) on delete set null;
  end if;
end;
$$;

create index chat_sessions_user_idx on public.chat_sessions (user_id);
create index chat_sessions_anonymous_idx on public.chat_sessions (anonymous_id);
create index chat_sessions_last_message_idx
  on public.chat_sessions (last_message_at desc);

create trigger chat_sessions_set_updated_at
  before update on public.chat_sessions
  for each row execute function public.set_updated_at();

create table public.chat_messages (
  id uuid primary key default gen_random_uuid(),
  session_id uuid not null
    references public.chat_sessions (id) on delete cascade,
  role text not null check (role in ('user', 'assistant', 'system')),
  content text not null,
  intent text,
  entities jsonb not null default '{}'::jsonb,
  safety_flags jsonb not null default '[]'::jsonb,
  model_name text,
  created_at timestamptz not null default now(),
  constraint chat_messages_content_not_blank
    check (length(btrim(content)) > 0),
  constraint chat_messages_entities_is_object
    check (jsonb_typeof(entities) = 'object'),
  constraint chat_messages_safety_flags_is_array
    check (jsonb_typeof(safety_flags) = 'array')
);

create index chat_messages_session_created_idx
  on public.chat_messages (session_id, created_at);

-- ---------------------------------------------------------------------------
-- Row Level Security.
--
-- Reference tables: anon/authenticated clients may read only reviewed,
-- published rows. There are deliberately no INSERT/UPDATE/DELETE policies
-- for anon/authenticated, so writes are possible only with the
-- service_role key, which bypasses RLS and must stay server-side only.
--
-- Chat tables: authenticated users may access only their own sessions and
-- messages. The Phase 1 anonymous demo writes chat rows through the
-- FastAPI backend with the service_role key; the anon key therefore gets
-- no direct access to chat data (deny by default).
-- ---------------------------------------------------------------------------
alter table public.medicines enable row level security;
alter table public.ingredients enable row level security;
alter table public.medicine_ingredients enable row level security;
alter table public.medicine_brands enable row level security;
alter table public.medicine_sources enable row level security;
alter table public.safety_rules enable row level security;
alter table public.chat_sessions enable row level security;
alter table public.chat_messages enable row level security;

create policy "published medicines are readable"
  on public.medicines for select
  to anon, authenticated
  using (is_published = true);

create policy "published ingredients are readable"
  on public.ingredients for select
  to anon, authenticated
  using (is_published = true);

create policy "ingredient links of published medicines are readable"
  on public.medicine_ingredients for select
  to anon, authenticated
  using (
    exists (
      select 1 from public.medicines m
      where m.id = medicine_ingredients.medicine_id
        and m.is_published = true
    )
  );

create policy "brands of published medicines are readable"
  on public.medicine_brands for select
  to anon, authenticated
  using (
    exists (
      select 1 from public.medicines m
      where m.id = medicine_brands.medicine_id
        and m.is_published = true
    )
  );

create policy "verified sources of published records are readable"
  on public.medicine_sources for select
  to anon, authenticated
  using (
    is_verified = true
    and (
      exists (
        select 1 from public.medicines m
        where m.id = medicine_sources.medicine_id
          and m.is_published = true
      )
      or exists (
        select 1 from public.ingredients i
        where i.id = medicine_sources.ingredient_id
          and i.is_published = true
      )
    )
  );

create policy "active safety rules are readable"
  on public.safety_rules for select
  to anon, authenticated
  using (is_active = true);

create policy "users can read their own chat sessions"
  on public.chat_sessions for select
  to authenticated
  using (auth.uid() = user_id);

create policy "users can create their own chat sessions"
  on public.chat_sessions for insert
  to authenticated
  with check (auth.uid() = user_id);

create policy "users can update their own chat sessions"
  on public.chat_sessions for update
  to authenticated
  using (auth.uid() = user_id)
  with check (auth.uid() = user_id);

create policy "users can delete their own chat sessions"
  on public.chat_sessions for delete
  to authenticated
  using (auth.uid() = user_id);

create policy "users can read messages of their own sessions"
  on public.chat_messages for select
  to authenticated
  using (
    exists (
      select 1 from public.chat_sessions s
      where s.id = chat_messages.session_id
        and s.user_id = auth.uid()
    )
  );

create policy "users can add messages to their own sessions"
  on public.chat_messages for insert
  to authenticated
  with check (
    exists (
      select 1 from public.chat_sessions s
      where s.id = chat_messages.session_id
        and s.user_id = auth.uid()
    )
  );

-- ---------------------------------------------------------------------------
-- Table privileges (RLS still decides which rows each role can touch).
-- ---------------------------------------------------------------------------
grant select on public.medicines, public.ingredients,
  public.medicine_ingredients, public.medicine_brands,
  public.medicine_sources, public.safety_rules
  to anon, authenticated;

grant select, insert, update, delete on public.chat_sessions
  to authenticated;
grant select, insert on public.chat_messages
  to authenticated;

-- Server-side only. The service_role key bypasses RLS, so it must never
-- be placed in frontend code or any VITE_-prefixed variable.
grant all on all tables in schema public to service_role;
