-- Phase 4.16: independent source licence review.
--
-- Production application requires EXPLICIT operator approval (Gate: apply
-- this migration first, then deploy the Phase 4.16 backend/frontend).
-- This migration is intentionally narrow:
--
--   * Adds a DEDICATED `sources.licence.review` permission and grants it
--     to the Data Reviewer and Super Admin roles. A final permission-scope
--     audit showed the existing source-management permission also gates
--     evidence-artifact upload, artifact-to-source assignment, and
--     artifact-to-item linking -- broader than licence review -- so it is
--     deliberately NOT granted to the Data Reviewer here; it remains
--     Super-Admin-only exactly as in production today. The new permission
--     gates ONLY recording licence decisions. Super Admin keeps every
--     existing permission and additionally receives the new one (13 -> 14)
--     so licence recording keeps working for them. The registrar/uploader
--     self-approval block in `SourceService.record_licence_decision` is
--     untouched: in production the Data Reviewer neither registered the
--     seeded sources (registered_by is NULL from migration 18) nor
--     uploaded the nine corpus artifacts (Super Admin did), so the Data
--     Reviewer can now decide independently while the Super Admin
--     uploader remains blocked for those sources.
--
--   * Extends licence decisions beyond a binary permitted/not_permitted:
--       - permitted                    (approved for the defined scope)
--       - permitted_with_restrictions  (approved with restrictions;
--                                       `restrictions` text then REQUIRED)
--       - not_permitted                (rejected for the scope)
--       - deferred                     (pending further evidence)
--     `restrictions` may be set ONLY for permitted_with_restrictions
--     (enforced by CHECK below and in the service). The history stays
--     append-only (trigger from migration 18 untouched); the latest row
--     per (source, scope) is the current status. Identity staging still
--     requires exactly `permitted` (staging gate unchanged), so
--     restricted/deferred states fail closed for staging.
--
-- RLS posture is unchanged: this migration alters no policies and grants
-- no table privileges to anon/authenticated.

-- ---------------------------------------------------------------------------
-- 1. Dedicated licence-review permission for Data Reviewer + Super Admin.
--    (Source-registry management permissions are NOT granted here.)
-- ---------------------------------------------------------------------------

insert into public.admin_permissions (name, description)
values (
    'sources.licence.review',
    'Record independent per-scope source licence decisions (registrar/uploader self-approval still blocked).'
)
on conflict (name) do nothing;

insert into public.admin_role_permissions (role_id, permission_id)
select r.id, p.id
from public.admin_roles r
join public.admin_permissions p on p.name = 'sources.licence.review'
where r.name in ('Data Reviewer', 'Super Admin')
on conflict (role_id, permission_id) do nothing;

-- ---------------------------------------------------------------------------
-- 2. Licence decision vocabulary + mandatory restrictions text.
-- ---------------------------------------------------------------------------

alter table public.source_licence_decisions
    add column if not exists restrictions text;

-- Replace whichever CHECK currently constrains `decision` (created
-- unnamed in migration 18; its generated name is deterministic, but find
-- it by definition so this stays correct if the name ever differs).
do $$
declare
    con_name text;
begin
    select c.conname into con_name
    from pg_constraint c
    where c.conrelid = 'public.source_licence_decisions'::regclass
      and c.contype = 'c'
      and pg_get_constraintdef(c.oid) like '%not_permitted%';
    if con_name is not null then
        execute format(
            'alter table public.source_licence_decisions drop constraint %I',
            con_name);
    end if;
end $$;

alter table public.source_licence_decisions
    add constraint source_licence_decisions_decision_check check (
        decision in (
            'permitted', 'permitted_with_restrictions',
            'not_permitted', 'deferred'
        )
        and (
            (decision = 'permitted_with_restrictions'
                and restrictions is not null
                and length(btrim(restrictions)) > 0)
            or (decision <> 'permitted_with_restrictions'
                and restrictions is null)
        )
    );
