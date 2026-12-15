-- Phase 4.50: widen medicine_audit_log.action vocabulary for Phase 4.49
-- decision types. The Phase 4.49 workspace inserted precise action names
-- (identity_rejected, review_state_changed, regulatory_verified,
-- source_evidence_requested) that the original CHECK constraint did not
-- allow; those writes failed transactionally against real PostgreSQL
-- (caught by the first disposable-PostgreSQL run of the gated tests).
-- This migration supersedes the constraint with a strict superset:
-- every previously allowed value remains allowed, historical rows are
-- untouched, and no other table or API is affected.
-- Rollback: restore the original 17-value CHECK (only safe while no rows
-- use the new values; new-value rows would need mapping to 'updated'
-- first). Applied after 20261212370000_phase449_review_workspace.sql.

alter table public.medicine_audit_log
  drop constraint if exists medicine_audit_log_action_check;

alter table public.medicine_audit_log
  add constraint medicine_audit_log_action_check
  check (action in (
    'staged', 'verified', 'published', 'rejected', 'rolled_back', 'updated',
    'source_added', 'source_verified', 'source_rejected', 'claim_verified',
    'claim_rejected', 'claim_correction_requested', 'claim_corrected',
    'claim_deferred', 'source_assigned', 'fields_completed', 'unpublished',
    'identity_rejected', 'review_state_changed', 'regulatory_verified',
    'source_evidence_requested'
  ));
