-- Phase 4.13: artifact replacement lineage + permission (prepared locally;
-- NOT applied to production in Phase 4.13; requires a separate approved gate).
--
-- Replacement never overwrites an existing artifact or storage object.
-- A replacement upload creates a NEW evidence_artifacts row whose
-- replaces_artifact_id points at the predecessor. The predecessor row,
-- its metadata, its links, and its append-only event history are
-- preserved unchanged; link redirection requires a separate explicit
-- action and is deliberately NOT performed by replacement.
--
-- artifacts.replace is Super Admin only (deny by default), enforced again
-- at the API layer via require_permission + CSRF + Origin. Artifact upload
-- itself remains gated by the existing sources.manage permission; this
-- migration deliberately does not add or widen any upload permission.

alter table public.evidence_artifacts
    add column if not exists replaces_artifact_id uuid
        references public.evidence_artifacts(id) on delete set null;

create index if not exists evidence_artifacts_replaces_idx
    on public.evidence_artifacts (replaces_artifact_id);

insert into public.admin_permissions (name, description) values
    ('artifacts.replace',
     'Upload a replacement version of an existing evidence artifact as a new immutable artifact (predecessor preserved; links are never redirected automatically).')
on conflict (name) do nothing;

insert into public.admin_role_permissions (role_id, permission_id)
select r.id, p.id
from public.admin_roles r
join public.admin_permissions p
    on p.name = 'artifacts.replace'
where r.name = 'Super Admin'
on conflict (role_id, permission_id) do nothing;

-- Extend the append-only event vocabulary with replacement lineage:
--   replaced     -- recorded on the NEW artifact (points back to predecessor)
--   replaced_by  -- recorded on the predecessor artifact (points to successor)
alter table public.evidence_artifact_events
    drop constraint if exists evidence_artifact_events_event_type_check;
alter table public.evidence_artifact_events
    add constraint evidence_artifact_events_event_type_check
    check (event_type in (
        'uploaded', 'duplicate_upload', 'verified', 'verification_failed',
        'retrieved', 'downloaded', 'missing', 'hash_mismatch',
        'rejected_upload', 'linked', 'reconciled', 'storage_error',
        'removal_requested', 'removal_executed', 'removal_verified',
        'removal_failed', 'source_assigned', 'replaced', 'replaced_by'
    ));
