-- Phase 4.10 Stage C: controlled lifecycle removal for synthetic test
-- artifacts (prepared locally; NOT applied to production in this stage).
--
-- Adds two orthogonal axes to evidence_artifacts:
--   artifact_purpose: 'evidence' (default for every pre-existing row,
--     including the Phase 4.10 B7 smoke artifact) or 'synthetic_test'
--     (explicitly uploaded disposable fixtures only).
--   lifecycle_status: 'active' (default), 'pending_removal',
--     'removal_failed', 'removed' (tombstone: row and event history are
--     retained; the stored object is gone and retrieval refuses).
-- The existing integrity `status` column (stored/verified/hash_mismatch/
-- missing/rejected) is untouched and stays independent of lifecycle.
--
-- Removal eligibility is enforced by the ArtifactService, never by these
-- columns alone: synthetic_test rows with zero links, plus one narrow
-- legacy exception for the exact B7 smoke artifact (matched in code on
-- id + filename + sha256 + size + provider + zero links). This migration
-- deliberately does NOT mark the B7 row synthetic_test.

alter table public.evidence_artifacts
    add column if not exists artifact_purpose text not null default 'evidence'
        check (artifact_purpose in ('evidence', 'synthetic_test')),
    add column if not exists lifecycle_status text not null default 'active'
        check (lifecycle_status in ('active', 'pending_removal', 'removal_failed', 'removed')),
    add column if not exists removal_operation_id uuid,
    add column if not exists removal_requested_by uuid
        references public.admin_users(id) on delete set null,
    add column if not exists removal_requested_at timestamptz,
    add column if not exists removed_at timestamptz,
    add column if not exists removal_reason text;

create index if not exists evidence_artifacts_lifecycle_idx
    on public.evidence_artifacts (lifecycle_status, artifact_purpose);

-- Removal is a Super Admin-only capability, enforced again at the API
-- layer via require_permission. Deny by default for every other role.
insert into public.admin_permissions (name, description) values
    ('artifacts.lifecycle.remove',
     'Inspect and confirm removal of synthetic test artifacts (evidence artifacts are never removable through this path).')
on conflict (name) do nothing;

insert into public.admin_role_permissions (role_id, permission_id)
select r.id, p.id
from public.admin_roles r
join public.admin_permissions p
    on p.name = 'artifacts.lifecycle.remove'
where r.name = 'Super Admin'
on conflict (role_id, permission_id) do nothing;

-- Extend the append-only event vocabulary with the removal lifecycle.
alter table public.evidence_artifact_events
    drop constraint if exists evidence_artifact_events_event_type_check;
alter table public.evidence_artifact_events
    add constraint evidence_artifact_events_event_type_check
    check (event_type in (
        'uploaded', 'duplicate_upload', 'verified', 'verification_failed',
        'retrieved', 'downloaded', 'missing', 'hash_mismatch',
        'rejected_upload', 'linked', 'reconciled', 'storage_error',
        'removal_requested', 'removal_executed', 'removal_verified',
        'removal_failed'
    ));
