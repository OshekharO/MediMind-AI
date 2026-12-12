-- MediMind AI, Phase 2.3 claim-level review workflow (additive, seeds nothing).
--
-- No medicine or claim becomes user-visible merely because it came from an
-- official source: each source and each claim is reviewed separately, and
-- corrections supersede instead of editing history.
--
-- Constraint replacements in this migration (documented, no data transform
-- beyond the sources backfill below; existing values are subsets):
--   * medicine_claims verification_status check: + needs_correction, superseded.
--   * medicine_claims reviewed_at check: was "reviewed only when verified";
--     superseding a formerly verified claim must keep its review history, so
--     the rule becomes "verified claims must have a review timestamp".
--   * medicine_audit_log action check: expanded with per-decision actions so
--     every review/publication decision is auditable in the live database.

-- ---------------------------------------------------------------------------
-- medicine_claims: review states + correction chain.
-- ---------------------------------------------------------------------------
alter table public.medicine_claims
  drop constraint medicine_claims_verification_status_check,
  add constraint medicine_claims_verification_status_check check (
    verification_status in (
      'pending_review', 'verified', 'rejected', 'needs_correction', 'superseded'
    )
  ),
  drop constraint medicine_claims_reviewed_requires_verified,
  add constraint medicine_claims_verified_requires_review
    check (verification_status <> 'verified' or reviewed_at is not null),
  add column review_notes text,
  add column supersedes_claim_id uuid references public.medicine_claims (id) on delete restrict,
  add column superseded_by_claim_id uuid references public.medicine_claims (id) on delete set null;

create index medicine_claims_supersedes_idx
  on public.medicine_claims (supersedes_claim_id);

comment on column public.medicine_claims.verification_status is
  'Claim review state: pending_review -> verified | rejected | needs_correction; corrected claims become superseded (history preserved, never served).';
comment on column public.medicine_claims.review_notes is
  'Reviewer notes: rejection reason, correction request, or correction provenance.';
comment on column public.medicine_claims.supersedes_claim_id is
  'Previous claim version this corrected claim replaces. Null for an originally extracted claim.';
comment on column public.medicine_claims.superseded_by_claim_id is
  'Corrected claim version that replaced this one. Set together with verification_status=superseded.';

-- ---------------------------------------------------------------------------
-- medicine_sources: authenticity review distinct from licence permission.
-- ---------------------------------------------------------------------------
alter table public.medicine_sources
  add column verification_status text not null default 'pending_review' check (
    verification_status in ('pending_review', 'verified', 'rejected')
  ),
  add column licence_status text not null default 'unknown' check (
    licence_status in ('unknown', 'permitted', 'restricted')
  ),
  add column licence_notes text,
  add column review_notes text,
  add constraint medicine_sources_verified_requires_status
    check ((verification_status = 'verified') = is_verified);

-- Backfill only: existing verified flags become verified status; everything
-- else stays pending_review. No other data transformation.
update public.medicine_sources
  set verification_status = 'verified'
  where is_verified = true;

comment on column public.medicine_sources.verification_status is
  'Source authenticity review state, decided separately from licence_status and from claim verification.';
comment on column public.medicine_sources.licence_status is
  'Licence/reuse decision for this source (unknown|permitted|restricted). A restricted source cannot be verified for claim evidence.';
comment on column public.medicine_sources.review_notes is
  'Source reviewer notes or rejection reason.';

-- ---------------------------------------------------------------------------
-- medicine_audit_log: per-decision actions.
-- ---------------------------------------------------------------------------
alter table public.medicine_audit_log
  drop constraint medicine_audit_log_action_check,
  add constraint medicine_audit_log_action_check check (
    action in (
      'staged', 'verified', 'published', 'rejected', 'rolled_back',
      'updated', 'source_added',
      'source_verified', 'source_rejected',
      'claim_verified', 'claim_rejected',
      'claim_correction_requested', 'claim_corrected'
    )
  );
