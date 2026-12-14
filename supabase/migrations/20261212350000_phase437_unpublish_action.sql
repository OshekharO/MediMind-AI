-- Phase 4.37: audited unpublish action for reversible publication.
--
-- Fast-track identity-only publication (Phase 4.37, owner-directed Super
-- Admin bypass for identity-only records) must remain reversible through
-- the supported workflow. The new Super Admin unpublish endpoint flips
-- is_published back to false and appends an 'unpublished' audit row in
-- the same transaction; append-only history is never rewritten. This
-- migration only extends the allowed audit actions.

alter table public.medicine_audit_log
  drop constraint medicine_audit_log_action_check,
  add constraint medicine_audit_log_action_check check (
    action in (
      'staged', 'verified', 'published', 'rejected', 'rolled_back',
      'updated', 'source_added',
      'source_verified', 'source_rejected',
      'claim_verified', 'claim_rejected',
      'claim_correction_requested', 'claim_corrected',
      'claim_deferred', 'source_assigned', 'fields_completed',
      'unpublished'
    )
  );
