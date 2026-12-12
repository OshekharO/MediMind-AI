-- Phase 4.9: secure hosted evidence artifact storage metadata.
-- Prepared locally; NOT applied to production in this phase.
--
-- Stores metadata + provenance for original evidence documents held in a
-- private object store (Cloudflare R2 via S3-compatible API; see
-- docs/phase-4.9-storage-provider-assessment.md). The database never holds
-- object bytes, storage credentials, or signed URLs. All access goes
-- through the authenticated FastAPI backend (direct psycopg service
-- connection, like Phases 4.7/4.8); RLS is enabled with no policies so the
-- anon/authenticated PostgREST roles have no access at all.
--
-- Original documents are never overwritten: sha256 is unique, object keys
-- are server-generated, and there is no delete path in the application.

create table if not exists public.evidence_artifacts (
    id uuid primary key default gen_random_uuid(),
    -- Content identity: one row per distinct document bytes (idempotent upload).
    sha256 text not null unique
        check (sha256 ~ '^[0-9a-f]{64}$'),
    original_filename text not null check (length(btrim(original_filename)) > 0),
    storage_provider text not null check (storage_provider in ('local', 'cloudflare_r2', 's3')),
    object_key text not null unique check (length(object_key) > 0),
    mime_type text not null check (length(mime_type) > 0),
    file_size_bytes bigint not null check (file_size_bytes > 0),
    -- Provenance (preserved from the Phase 4.4/4.5 records; never invented).
    source_url text not null default '',
    source_organisation text not null default '',
    document_title text not null default '',
    publication_date date,
    retrieved_at timestamptz,
    jurisdiction text not null default 'IN'
        check (jurisdiction in ('IN', 'US', 'GB', 'EU', 'GLOBAL')),
    -- stored: uploaded, not yet hash-verified against expected value.
    -- verified: stored bytes re-hashed and matching sha256 (and any expected hash).
    -- hash_mismatch: expected hash was supplied and differs, or stored bytes
    --   no longer match sha256. Object is preserved but never shown verified.
    -- missing: metadata exists but the object is absent from the store.
    -- rejected: validation failed before storage (kept for audit trail; no object).
    status text not null default 'stored'
        check (status in ('stored', 'verified', 'hash_mismatch', 'missing', 'rejected')),
    expected_sha256 text check (expected_sha256 is null or expected_sha256 ~ '^[0-9a-f]{64}$'),
    uploaded_by uuid references public.admin_users(id) on delete set null,
    verified_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index if not exists evidence_artifacts_status_idx
    on public.evidence_artifacts (status, created_at);
create index if not exists evidence_artifacts_org_idx
    on public.evidence_artifacts (source_organisation);

-- Links artifacts to Phase 4.8 review items with the exact locator
-- (page/section/item code) the evidence was extracted from.
create table if not exists public.evidence_artifact_links (
    id uuid primary key default gen_random_uuid(),
    artifact_id uuid not null references public.evidence_artifacts(id) on delete restrict,
    item_id text not null references public.admin_review_items(item_id) on delete restrict,
    locator text not null default '',
    created_by uuid references public.admin_users(id) on delete set null,
    created_at timestamptz not null default now(),
    unique (artifact_id, item_id, locator)
);
create index if not exists evidence_artifact_links_item_idx
    on public.evidence_artifact_links (item_id);
create index if not exists evidence_artifact_links_artifact_idx
    on public.evidence_artifact_links (artifact_id);

-- Append-only artifact event log (upload/duplicate/verify/retrieval/
-- download/missing/mismatch/rejected/link/reconcile). Never records
-- secrets, session ids, signed URLs, or auth headers.
create table if not exists public.evidence_artifact_events (
    id uuid primary key default gen_random_uuid(),
    artifact_id uuid references public.evidence_artifacts(id) on delete set null,
    actor_id uuid references public.admin_users(id) on delete set null,
    event_type text not null check (event_type in (
        'uploaded', 'duplicate_upload', 'verified', 'verification_failed',
        'retrieved', 'downloaded', 'missing', 'hash_mismatch',
        'rejected_upload', 'linked', 'reconciled', 'storage_error'
    )),
    detail jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);
create index if not exists evidence_artifact_events_artifact_idx
    on public.evidence_artifact_events (artifact_id, created_at);
create index if not exists evidence_artifact_events_type_idx
    on public.evidence_artifact_events (event_type, created_at);

create or replace function public.evidence_artifact_events_append_only()
returns trigger
language plpgsql
security invoker
set search_path = pg_catalog, public
as $$
begin
    raise exception 'evidence_artifact_events is append-only';
end;
$$;

drop trigger if exists evidence_artifact_events_append_only on public.evidence_artifact_events;
create trigger evidence_artifact_events_append_only
    before update or delete on public.evidence_artifact_events
    for each row execute function public.evidence_artifact_events_append_only();

alter table public.evidence_artifacts enable row level security;
alter table public.evidence_artifact_links enable row level security;
alter table public.evidence_artifact_events enable row level security;
