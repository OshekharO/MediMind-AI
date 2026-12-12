-- MediMind AI, Phase 4.8 hosted identity-review workflow storage (additive).
--
-- Persists the Phase 4.6 review queue for the admin dashboard:
--   * admin_review_items: immutable snapshot of build_review_items() output,
--     synced from the Phase 4.6 artifacts (never rewritten by decisions).
--   * admin_review_decisions: append-only decision history. Every row binds
--     the decision to the authenticated administrator (FK to admin_users),
--     a monotonically increasing per-item version (optimistic concurrency),
--     and an optional client idempotency key (unique). Latest version wins;
--     history is never edited -- corrections are new versions.
-- RLS enabled with NO policies (deny-all for anon/authenticated), exactly as
-- Phase 4.7: only the backend admin service reaches these tables. Existing
-- public medicine policies are untouched. No medicines/claims are created.

create table public.admin_review_items (
  item_id text primary key,
  item_type text not null,
  priority int not null default 4,
  tier_label text,
  reference_identifier text,
  payload jsonb not null,
  created_at timestamptz not null default now()
);

create index admin_review_items_type_priority_idx
  on public.admin_review_items (item_type, priority, item_id);
create index admin_review_items_reference_idx
  on public.admin_review_items (reference_identifier);

create table public.admin_review_decisions (
  id uuid primary key default gen_random_uuid(),
  item_id text not null references public.admin_review_items (item_id),
  actor_id uuid not null references public.admin_users (id),
  decision text not null check (decision in (
    'approve', 'reject', 'request_more_evidence', 'defer',
    'exact_duplicate', 'same_ingredient_different_strength',
    'different_formulation', 'combination_mismatch',
    'spelling_or_salt_variant', 'insufficient_evidence',
    'exclude', 'include', 'acknowledge'
  )),
  reason text not null check (char_length(btrim(reason)) > 0),
  version int not null check (version > 0),
  idempotency_key text unique,
  correlation_id uuid,
  created_at timestamptz not null default now(),
  unique (item_id, version)
);

create index admin_review_decisions_item_idx
  on public.admin_review_decisions (item_id, version desc);
create index admin_review_decisions_actor_idx
  on public.admin_review_decisions (actor_id, created_at desc);
create index admin_review_decisions_created_idx
  on public.admin_review_decisions (created_at desc);

create function public.admin_review_decisions_append_only()
returns trigger
language plpgsql
set search_path = pg_catalog, public
as $$
begin
  raise exception 'admin_review_decisions is append-only';
end;
$$;

create trigger admin_review_decisions_no_update
  before update on public.admin_review_decisions
  for each row execute function public.admin_review_decisions_append_only();

create trigger admin_review_decisions_no_delete
  before delete on public.admin_review_decisions
  for each row execute function public.admin_review_decisions_append_only();

alter table public.admin_review_items enable row level security;
alter table public.admin_review_decisions enable row level security;
