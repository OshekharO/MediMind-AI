-- Phase 4.35: disposable automation worker roles (least privilege).
--
-- Small set of reusable, isolated worker identities for high-throughput
-- deterministic operations. Worker roles deliberately receive NO
-- review.publish, review.claims.verify, sources.licence.review, or
-- admin.* permissions: automation never publishes, never approves
-- clinical claims, and never administers accounts. Identity decisions
-- recorded by a worker account are stamped actor_type=automation in both
-- audit trails (application-enforced), never as independent human review.

insert into public.admin_roles (name, description) values
  ('Automation Acquisition', 'Disposable worker: authoritative source acquisition and registry maintenance only. No publication, clinical verification, or account administration.'),
  ('Automation Extraction', 'Disposable worker: artifact registration/replacement and extraction processing only. No publication, clinical verification, or account administration.'),
  ('Automation Matching', 'Disposable worker: deterministic identity matching, missing-field completion from pinned source rows, and policy-exact identity decisions recorded as automation. No publication or clinical verification.'),
  ('Automation Evidence', 'Disposable worker: evidence reconciliation and review-queue synchronization only. No publication, clinical verification, or account administration.'),
  ('Automation QA', 'Disposable worker: read-only validation of records, evidence, and audit history. No decisions of any kind.')
on conflict (name) do nothing;

insert into public.admin_role_permissions (role_id, permission_id)
select r.id, p.id
from public.admin_roles r
join public.admin_permissions p on (
  (r.name = 'Automation Acquisition' and p.name in ('records.view', 'evidence.view', 'sources.manage'))
  or (r.name = 'Automation Extraction' and p.name in ('records.view', 'evidence.view', 'artifacts.replace'))
  or (r.name = 'Automation Matching' and p.name in ('records.view', 'evidence.view', 'review.identity.decide'))
  or (r.name = 'Automation Evidence' and p.name in ('records.view', 'evidence.view', 'review.queue.sync'))
  or (r.name = 'Automation QA' and p.name in ('records.view', 'evidence.view', 'audit.view'))
)
on conflict (role_id, permission_id) do nothing;

-- Audit action for deterministic missing-field completion (Phase 4.35).
alter table public.medicine_audit_log
  drop constraint medicine_audit_log_action_check,
  add constraint medicine_audit_log_action_check check (
    action in (
      'staged', 'verified', 'published', 'rejected', 'rolled_back',
      'updated', 'source_added',
      'source_verified', 'source_rejected',
      'claim_verified', 'claim_rejected',
      'claim_correction_requested', 'claim_corrected',
      'claim_deferred', 'source_assigned', 'fields_completed'
    )
  );
