-- Phase 4.9.1: replace the storage provider constraint.
-- Prepared locally; NOT applied to production in this phase.
--
-- Phase 4.9 allowed ('local', 'cloudflare_r2', 's3') anticipating R2.
-- R2 requires payment-card verification and is not viable here, so the
-- hosted provider is now Supabase Storage ('supabase_storage', private
-- bucket medimind-evidence on the existing Free project). Row data is
-- untouched; only the allowed-values check changes. No rows exist yet in
-- any environment (rehearsal inserts use 'local'/'supabase_storage').

alter table public.evidence_artifacts
    drop constraint if exists evidence_artifacts_storage_provider_check;

alter table public.evidence_artifacts
    add constraint evidence_artifacts_storage_provider_check
    check (storage_provider in ('local', 'supabase_storage'));
