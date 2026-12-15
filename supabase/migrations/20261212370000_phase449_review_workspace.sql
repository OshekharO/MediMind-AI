-- Phase 4.49: Super Admin medicine-review workspace state.
-- Additive only. Two new append-oriented tables plus one permission.
-- Existing verification/publication gates and public APIs are untouched:
-- medicines.verification_status / regulatory_status vocabularies are NOT
-- widened; regulatory decisions are stored verbatim here and mapped onto
-- the existing medicines.regulatory_status vocabulary by the service.

create table if not exists public.medicine_review_state (
  medicine_id uuid primary key
    references public.medicines(id) on delete cascade,
  assignee_id uuid references public.admin_users(id) on delete set null,
  review_state text not null default 'unassigned'
    check (review_state in ('unassigned', 'assigned', 'in_review',
                            'needs_evidence', 'blocked')),
  notes text,
  updated_by_id uuid references public.admin_users(id) on delete set null,
  updated_by_email text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.medicine_review_state enable row level security;

create index if not exists medicine_review_state_assignee_idx
  on public.medicine_review_state (assignee_id);
create index if not exists medicine_review_state_state_idx
  on public.medicine_review_state (review_state);

comment on table public.medicine_review_state is
  'Phase 4.49 workflow state per medicine: assignment + reviewer progress. '
  'Independent of verification_status, regulatory_status and publication; '
  'rows are created lazily by explicit reviewer actions only.';

-- Append-only regulatory verification history. One row per recorded
-- decision; previous decisions are never rewritten.
create table if not exists public.medicine_regulatory_verifications (
  id uuid primary key default gen_random_uuid(),
  medicine_id uuid not null references public.medicines(id) on delete cascade,
  jurisdiction text not null,
  decision text not null
    check (decision in ('approved', 'not_approved', 'withdrawn', 'suspended',
                        'unknown', 'needs_review')),
  regulatory_authority text,
  reference_identifier text,
  effective_on date,
  expires_on date,
  evidence_reference text,
  rationale text not null,
  previous_regulatory_status text,
  recorded_regulatory_status text not null,
  reviewer_id uuid references public.admin_users(id) on delete set null,
  reviewer_email text not null,
  created_at timestamptz not null default now(),
  check (expires_on is null or effective_on is null or expires_on >= effective_on)
);

alter table public.medicine_regulatory_verifications enable row level security;

create index if not exists medicine_regulatory_verifications_medicine_idx
  on public.medicine_regulatory_verifications (medicine_id, created_at desc);

comment on table public.medicine_regulatory_verifications is
  'Phase 4.49 append-only jurisdiction-specific regulatory decisions. '
  'WHO GLOBAL listing, foreign approvals and name matches are never '
  'recorded here as local approval; the reviewer decision and its '
  'evidence reference are stored verbatim.';

-- Queue sort support (existing single-column indexes are retained).
create index if not exists medicines_review_updated_idx
  on public.medicines (updated_at desc, id desc);
create index if not exists medicine_sources_review_idx
  on public.medicine_sources (verification_status, is_verified);

-- New permission for regulatory recording. Granted only to Super Admin and
-- Data Reviewer (the human roles holding identity/licence review); never
-- to automation workers, auditors, clinical reviewers or publishers.
insert into public.admin_permissions (name, description)
values ('review.regulatory.verify',
        'Record jurisdiction-specific regulatory approval decisions with evidence references.')
on conflict (name) do nothing;

insert into public.admin_role_permissions (role_id, permission_id)
select r.id, p.id
from public.admin_roles r
join public.admin_permissions p on p.name = 'review.regulatory.verify'
where r.name in ('Super Admin', 'Data Reviewer')
on conflict do nothing;
