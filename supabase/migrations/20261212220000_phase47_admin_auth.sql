-- MediMind AI, Phase 4.7 custom administrator authentication & RBAC (additive).
--
-- Custom server-side sessions only: no JWT, no Supabase Auth. Passwords are
-- Argon2id hashes; session / invitation / reset tokens are stored ONLY as
-- SHA-256 hashes. Raw tokens exist solely in the HttpOnly cookie (sessions)
-- or in the one-time operator-delivered response (invitations/resets).
--
-- RLS is enabled on every admin table with NO policies: the anon and
-- authenticated roles get zero access (no rows readable or writable), so
-- administrators cannot touch these tables through direct database access
-- at all. Only the backend (service role / postgres connection) reaches
-- them, and only through the authorized admin service layer. Existing
-- public medicine retrieval policies are untouched.
--
-- Seeds roles + permissions + role grants only. Creates NO administrator
-- user: the first Super Admin is provisioned by the explicit bootstrap CLI.

-- ---------------------------------------------------------------------------
-- Roles and permissions (database-backed RBAC, deny by default).
-- ---------------------------------------------------------------------------
create table public.admin_roles (
  id uuid primary key default gen_random_uuid(),
  name text not null unique,
  description text not null default '',
  created_at timestamptz not null default now()
);

create table public.admin_permissions (
  id uuid primary key default gen_random_uuid(),
  name text not null unique,
  description text not null default '',
  created_at timestamptz not null default now()
);

create table public.admin_role_permissions (
  role_id uuid not null references public.admin_roles (id) on delete cascade,
  permission_id uuid not null references public.admin_permissions (id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (role_id, permission_id)
);

insert into public.admin_roles (name, description) values
  ('Super Admin', 'Manage administrators, sources and system configuration; view all workflows and audit history.'),
  ('Data Reviewer', 'Review medicine identities, proposals, conflicts, duplicates and non-medicine candidates.'),
  ('Clinical Reviewer', 'Review clinical claims and supporting sources. Cannot publish.'),
  ('Publisher', 'Publish records only after every verification gate has passed. Cannot bypass gates.'),
  ('Auditor', 'Read-only access to permitted records and audit history.')
on conflict (name) do nothing;

insert into public.admin_permissions (name, description) values
  ('admin.users.manage', 'Create invitations, assign roles, deactivate administrators, issue password resets.'),
  ('admin.roles.view', 'View roles and permission assignments.'),
  ('system.config.manage', 'Manage system configuration.'),
  ('sources.manage', 'Manage the medicine source registry and eligibility.'),
  ('audit.view', 'View the administrator audit history.'),
  ('records.view', 'View medicine records and review queues.'),
  ('evidence.view', 'Inspect supporting source evidence for a record.'),
  ('review.identity.decide', 'Submit decisions on identity proposals, conflicts, duplicates and non-medicine candidates.'),
  ('review.claims.verify', 'Approve or reject clinical claim verification; request more evidence.'),
  ('review.publish', 'Publish records that have passed every verification gate.')
on conflict (name) do nothing;

insert into public.admin_role_permissions (role_id, permission_id)
select r.id, p.id
from public.admin_roles r
join public.admin_permissions p on (
  (r.name = 'Super Admin')
  or (r.name = 'Data Reviewer' and p.name in ('records.view', 'evidence.view', 'review.identity.decide'))
  or (r.name = 'Clinical Reviewer' and p.name in ('records.view', 'evidence.view', 'review.claims.verify'))
  or (r.name = 'Publisher' and p.name in ('records.view', 'evidence.view', 'review.publish'))
  or (r.name = 'Auditor' and p.name in ('records.view', 'audit.view'))
)
on conflict (role_id, permission_id) do nothing;

-- ---------------------------------------------------------------------------
-- Administrator accounts. Deactivation is a state, never a hard delete of
-- accounts with history; admin_users rows are never deleted by the service.
-- ---------------------------------------------------------------------------
create table public.admin_users (
  id uuid primary key default gen_random_uuid(),
  email text not null,
  password_hash text not null,
  display_name text,
  is_active boolean not null default true,
  last_login_at timestamptz,
  password_changed_at timestamptz not null default now(),
  deactivated_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create unique index admin_users_email_lower_unique
  on public.admin_users (lower(email));

create table public.admin_user_roles (
  user_id uuid not null references public.admin_users (id) on delete cascade,
  role_id uuid not null references public.admin_roles (id) on delete cascade,
  assigned_by uuid references public.admin_users (id) on delete set null,
  assigned_at timestamptz not null default now(),
  primary key (user_id, role_id)
);

create index admin_user_roles_role_idx on public.admin_user_roles (role_id);

-- ---------------------------------------------------------------------------
-- Server-side sessions. Only SHA-256 hashes of the opaque session id and of
-- the CSRF synchronizer token are stored. Idle + absolute expiry enforced
-- by the service; revoked_at supports explicit logout/revocation.
-- ---------------------------------------------------------------------------
create table public.admin_sessions (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.admin_users (id) on delete cascade,
  session_token_hash text not null unique,
  csrf_token_hash text not null,
  created_at timestamptz not null default now(),
  last_seen_at timestamptz not null default now(),
  idle_expires_at timestamptz not null,
  absolute_expires_at timestamptz not null,
  revoked_at timestamptz,
  revoked_reason text,
  ip_hash text,
  user_agent_hash text
);

create index admin_sessions_user_idx on public.admin_sessions (user_id);
create index admin_sessions_hash_idx on public.admin_sessions (session_token_hash);

-- ---------------------------------------------------------------------------
-- Invitations and password-reset tokens: hashed, expiring, single-use.
-- Invitation role names are a jsonb string array validated by the service
-- against admin_roles before insert.
-- ---------------------------------------------------------------------------
create table public.admin_invitations (
  id uuid primary key default gen_random_uuid(),
  email text not null,
  token_hash text not null unique,
  role_names jsonb not null default '[]'::jsonb,
  invited_by uuid references public.admin_users (id) on delete set null,
  created_at timestamptz not null default now(),
  expires_at timestamptz not null,
  consumed_at timestamptz,
  consumed_by uuid references public.admin_users (id) on delete set null,
  revoked_at timestamptz
);

create index admin_invitations_email_idx on public.admin_invitations (lower(email));
create index admin_invitations_hash_idx on public.admin_invitations (token_hash);

create table public.admin_password_reset_tokens (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.admin_users (id) on delete cascade,
  token_hash text not null unique,
  created_by uuid references public.admin_users (id) on delete set null,
  created_at timestamptz not null default now(),
  expires_at timestamptz not null,
  consumed_at timestamptz
);

create index admin_password_reset_hash_idx on public.admin_password_reset_tokens (token_hash);
create index admin_password_reset_user_idx on public.admin_password_reset_tokens (user_id);

-- ---------------------------------------------------------------------------
-- Append-only audit history. The trigger below makes UPDATE/DELETE of audit
-- rows fail at the database level for every backend connection too, so
-- history cannot be edited through ordinary APIs or ad-hoc SQL mistakes.
-- ---------------------------------------------------------------------------
create table public.admin_audit_logs (
  id uuid primary key default gen_random_uuid(),
  actor_id uuid references public.admin_users (id) on delete set null,
  event_type text not null,
  outcome text not null,
  target_type text,
  target_id text,
  reason text,
  correlation_id uuid,
  ip_hash text,
  email_hash text,
  created_at timestamptz not null default now()
);

create index admin_audit_logs_actor_idx on public.admin_audit_logs (actor_id);
create index admin_audit_logs_email_hash_idx on public.admin_audit_logs (email_hash, created_at desc);
create index admin_audit_logs_event_idx on public.admin_audit_logs (event_type, created_at desc);
create index admin_audit_logs_created_idx on public.admin_audit_logs (created_at desc);

create function public.admin_audit_logs_append_only()
returns trigger
language plpgsql
set search_path = pg_catalog, public
as $$
begin
  raise exception 'admin_audit_logs is append-only';
end;
$$;

create trigger admin_audit_logs_no_update
  before update on public.admin_audit_logs
  for each row execute function public.admin_audit_logs_append_only();

create trigger admin_audit_logs_no_delete
  before delete on public.admin_audit_logs
  for each row execute function public.admin_audit_logs_append_only();

-- ---------------------------------------------------------------------------
-- RLS: enabled everywhere, policy-free (deny-all for anon/authenticated).
-- ---------------------------------------------------------------------------
alter table public.admin_roles enable row level security;
alter table public.admin_permissions enable row level security;
alter table public.admin_role_permissions enable row level security;
alter table public.admin_users enable row level security;
alter table public.admin_user_roles enable row level security;
alter table public.admin_sessions enable row level security;
alter table public.admin_invitations enable row level security;
alter table public.admin_password_reset_tokens enable row level security;
alter table public.admin_audit_logs enable row level security;
