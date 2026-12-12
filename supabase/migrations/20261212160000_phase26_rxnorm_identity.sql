-- Phase 2.6: RxNorm identity-enrichment mappings.
--
-- RxNorm (NLM) is a US terminology vocabulary. A row here records that an
-- RxCUI has been *proposed* (and, after human review, *accepted*) as the
-- terminology identity for one medicine, ingredient, or brand of a stored
-- medicine record. It is terminology provenance only:
--
--   * no clinical claims are stored here (no indications, warnings,
--     interactions, side effects, or dosage information of any kind);
--   * accepting a mapping never verifies a medicine or any claim;
--   * accepting a mapping never publishes anything;
--   * mappings are per-medicine: enriching an IN medicine never touches a
--     US medicine (or vice versa), however similar the names;
--   * once a mapping is accepted for a (medicine, kind), automated
--     enrichment must not overwrite it (enforced again in the repository).
--
-- Review states mirror the claim lifecycle: proposals start
-- `pending_review` with no reviewer; only a reviewer decision moves a row
-- to `accepted`/`rejected` and stamps reviewer + reviewed_at.
--
-- Audit actions gain two Phase 2.6 decision names so enrichment proposals
-- and mapping reviews appear in medicine_audit_log alongside the Phase 2.3
-- per-decision actions.

create table public.medicine_identity_mappings (
  id uuid primary key default gen_random_uuid(),
  medicine_id uuid not null references public.medicines(id) on delete cascade,
  mapping_kind text not null check (mapping_kind in ('generic', 'brand', 'ingredient')),
  proposed_rxcui text not null check (proposed_rxcui ~ '^[0-9]+$'),
  proposed_name text,
  tty text,
  match_classification text not null check (
    match_classification in (
      'exact_name', 'approximate', 'ambiguous',
      'deprecated_remapped', 'strength_form_mismatch', 'related'
    )
  ),
  match_score numeric,
  ingredient_rxcui text check (ingredient_rxcui is null or ingredient_rxcui ~ '^[0-9]+$'),
  ingredient_name text,
  ndc_count integer check (ndc_count is null or ndc_count >= 0),
  release_version text not null,
  endpoint text not null,
  retrieved_at timestamptz not null,
  review_status text not null default 'pending_review' check (
    review_status in ('pending_review', 'accepted', 'rejected')
  ),
  reviewer text,
  reviewed_at timestamptz,
  review_notes text,
  created_at timestamptz not null default now(),
  -- One proposal of the same kind+RxCUI per medicine per RxNorm release.
  constraint medicine_identity_mappings_unique_proposal
    unique (medicine_id, mapping_kind, proposed_rxcui, release_version),
  -- Reviewer stamps exist only after a decision (mirrors medicine_claims).
  constraint medicine_identity_mappings_review_sync check (
    (review_status = 'pending_review' and reviewer is null and reviewed_at is null)
    or (review_status in ('accepted', 'rejected')
        and reviewer is not null and reviewed_at is not null)
  )
);

comment on table public.medicine_identity_mappings is
  'RxNorm terminology identity proposals per medicine. Accepted rows are readable by clients only for published, verified medicines; they carry no clinical claims and never verify or publish a medicine.';

create index medicine_identity_mappings_medicine_idx
  on public.medicine_identity_mappings (medicine_id, mapping_kind);
create index medicine_identity_mappings_pending_idx
  on public.medicine_identity_mappings (created_at desc)
  where review_status = 'pending_review';

-- ---------------------------------------------------------------------------
-- RLS: accepted mappings of published, verified medicines are readable;
-- everything else is service-role only (server-side), like the audit log.
-- ---------------------------------------------------------------------------
alter table public.medicine_identity_mappings enable row level security;

create policy "accepted identity mappings of published medicines are readable"
  on public.medicine_identity_mappings for select
  to anon, authenticated
  using (
    review_status = 'accepted'
    and exists (
      select 1 from public.medicines m
      where m.id = medicine_identity_mappings.medicine_id
        and m.is_published = true
        and m.verification_status = 'verified'
    )
  );

grant select on public.medicine_identity_mappings to anon, authenticated;
grant all on public.medicine_identity_mappings to service_role;

-- ---------------------------------------------------------------------------
-- medicine_audit_log: Phase 2.6 enrichment actions (list = Phase 2.3 + 2).
-- ---------------------------------------------------------------------------
alter table public.medicine_audit_log
  drop constraint medicine_audit_log_action_check,
  add constraint medicine_audit_log_action_check check (
    action in (
      'staged', 'verified', 'published', 'rejected', 'rolled_back',
      'updated', 'source_added',
      'source_verified', 'source_rejected',
      'claim_verified', 'claim_rejected',
      'claim_correction_requested', 'claim_corrected',
      'identity_enrichment_proposed', 'identity_mapping_reviewed'
    )
  );
