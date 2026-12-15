-- Phase 4.54: automated identity verification runs + per-record outcomes.
-- Append-only outcome history for reproducible, resumable batch processing
-- at dataset scale. Outcome rows are never updated or deleted by the
-- application; a later run supersedes an earlier one by adding new rows.
-- Identity verification outcomes here never verify clinical claims,
-- record regulatory approvals, or publish anything.

create table if not exists public.medicine_identity_verification_runs (
    id uuid primary key,
    mode text not null check (mode in ('dry_run', 'execute')),
    status text not null check (status in ('running', 'completed', 'failed', 'interrupted')),
    jurisdiction text,
    batch_size int not null default 200,
    rule_set_version text not null,
    algorithm_version text not null,
    initiated_by_email text not null,
    actor_type text not null default 'human',
    rationale text not null default '',
    correlation_id text,
    total_records int not null default 0,
    processed_records int not null default 0,
    counts jsonb not null default '{}'::jsonb,
    error text,
    created_at timestamptz not null default now(),
    started_at timestamptz not null default now(),
    finished_at timestamptz
);

create table if not exists public.medicine_identity_verification_outcomes (
    id uuid primary key,
    run_id uuid not null references public.medicine_identity_verification_runs(id)
        on delete restrict,
    medicine_id uuid not null references public.medicines(id) on delete restrict,
    outcome text not null check (outcome in (
        'auto_verified', 'pending_manual', 'rejected_quarantined',
        'deferred', 'already_verified', 'published_preserved')),
    classification text not null,
    previous_status text,
    new_status text,
    primary_source_row_id uuid,
    primary_source_id text,
    jurisdiction text,
    evidence_references jsonb not null default '[]'::jsonb,
    reasons jsonb not null default '[]'::jsonb,
    details jsonb not null default '{}'::jsonb,
    rule_set_version text not null,
    algorithm_version text not null,
    actor_email text not null,
    actor_type text not null default 'human',
    method text not null default 'automated_identity_verification',
    created_at timestamptz not null default now(),
    unique (run_id, medicine_id)
);

create index if not exists idv_runs_created_idx
    on public.medicine_identity_verification_runs (created_at desc, id desc);
create index if not exists idv_runs_status_idx
    on public.medicine_identity_verification_runs (status, created_at desc);
create index if not exists idv_outcomes_run_idx
    on public.medicine_identity_verification_outcomes (run_id, outcome);
create index if not exists idv_outcomes_medicine_idx
    on public.medicine_identity_verification_outcomes (medicine_id, created_at desc);
create index if not exists idv_outcomes_class_idx
    on public.medicine_identity_verification_outcomes (run_id, classification);
