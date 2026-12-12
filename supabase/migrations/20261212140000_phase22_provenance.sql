-- MediMind AI, Phase 2.2 claim-level provenance (additive, seeds nothing).
--
-- Verification verdicts this supports:
--   * A source row keeps the exact document it came from: SHA-256 of the
--     original XML (source_hash), the label's effective date (effective_at),
--     and who submitted a manual document (submitted_by). The submitter is
--     deliberately NOT the reviewer: CDSCO attestation proves submission
--     authority only, never claim accuracy.
--   * A claim row keeps its own reviewer and review time, set only when
--     that individual claim is verified. Verifying a source never touches
--     claim rows, so a verified source cannot auto-verify extracted claims.

alter table public.medicine_sources
  add column source_hash text check (
    source_hash is null or source_hash ~ '^[0-9a-f]{64}$'
  ),
  add column effective_at date,
  add column submitted_by text;

alter table public.medicine_claims
  add column reviewer text,
  add column reviewed_at timestamptz,
  add constraint medicine_claims_reviewed_requires_verified
    check (reviewed_at is null or is_verified = true);

comment on column public.medicine_sources.source_hash is
  'SHA-256 (hex) of the original source document bytes, e.g. DailyMed SPL XML. Makes later label changes auditable against what was ingested.';
comment on column public.medicine_sources.effective_at is
  'Effective date of the source document itself (DailyMed SPL effectiveTime), distinct from accessed_at.';
comment on column public.medicine_sources.submitted_by is
  'Operator who submitted a manual document (CDSCO). Submission authority only; never a verification reviewer.';
comment on column public.medicine_claims.reviewer is
  'Reviewer who verified this individual claim. Set only by claim-level verification, never inherited from source verification.';
