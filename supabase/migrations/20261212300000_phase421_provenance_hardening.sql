-- MediMind AI, Phase 4.21 reproducible provenance hardening (additive).
--
-- Builds on all prior migrations; seeds no medicine or claim facts.
-- Identity records, licence decisions and audit history are untouched.
--
-- What this adds:
--   * medicine_sources gains the extraction-provenance block the adapters
--     already stamp in memory (Phase 4.12 provenance.py): registered
--     source_id, immutable artifact reference, parser identity, extraction
--     and ingestion run ids, deterministic source-row hash, original and
--     normalized extracted text, extraction timestamp, licence decision
--     reference, and an explicit provenance_status. Legacy rows keep NULLs
--     (status 'legacy_unavailable') until the reproducible backfill script
--     replays the SHA-256-pinned source document; NULL always means
--     "unavailable", never a fabricated zero/empty value.
--   * A trigger makes the evidence-bearing fields immutable once set:
--     original_text, source_row_hash, artifact_id, parser_name,
--     parser_version and extraction_run_id cannot be rewritten to a
--     different non-NULL value. First-time fill from NULL (the backfill)
--     stays allowed.
--   * medicine_claims gains evidence-traceability columns (locator,
--     document SHA-256, parser identity, extraction run, evidence
--     classification). Dosage remains unrepresentable: the claim_type
--     check from Phase 2.1 is unchanged and no dosage type exists.
--   * identity_quality_issues (+ append-only events) is the remediation
--     queue table: one row per medicine per issue category, status starts
--     'open', every population/status change writes an event. Nothing in
--     this table corrects a medicine by itself.
--
-- Rollback / recovery notes:
--   * All changes are additive nullable columns and new tables, so the
--     pre-4.21 application keeps working unchanged if this migration is
--     the last thing applied and the deploy is rolled back.
--   * To back out after writes: stop writers using the new columns, take
--     the queue/provenance values needed for the report, then restore the
--     database from the pre-migration backup/PITR point (the supported
--     path), or as a last resort remove the additive objects in a single
--     transaction in dependency order. Never edit staged identity rows to
--     "undo" provenance; the Phase 4.19/4.20 audit history must survive.
--   * The immutability trigger can only be lifted by a later migration;
--     do not disable triggers ad hoc to rewrite evidence.

-- ---------------------------------------------------------------------------
-- medicine_sources: persistent extraction provenance.
-- ---------------------------------------------------------------------------
alter table public.medicine_sources
  add column source_id text references public.sources (source_id) on delete restrict,
  add column artifact_id uuid references public.evidence_artifacts (id) on delete restrict,
  add column parser_name text,
  add column parser_version text,
  add column extraction_run_id text,
  add column ingestion_run_id uuid references public.ingestion_runs (id) on delete set null,
  add column source_row_hash text check (
    source_row_hash is null or source_row_hash ~ '^[0-9a-f]{64}$'
  ),
  add column original_text text,
  add column normalized_text text,
  add column extracted_at timestamptz,
  add column licence_decision_id uuid references public.source_licence_decisions (id) on delete restrict,
  add column provenance_schema_version text,
  add column provenance_status text not null default 'legacy_unavailable' check (
    provenance_status in ('current', 'legacy_unavailable', 'replayed_backfill')
  );

create index medicine_sources_artifact_idx
  on public.medicine_sources (artifact_id);
create index medicine_sources_source_id_idx
  on public.medicine_sources (source_id);
create index medicine_sources_extraction_run_idx
  on public.medicine_sources (extraction_run_id);

comment on column public.medicine_sources.provenance_status is
  'current = stamped by the staging adapter run; replayed_backfill = deterministically recomputed from the SHA-256-pinned document by the Phase 4.21 backfill; legacy_unavailable = historical row predating persisted provenance (NULL fields mean unavailable, never invented).';
comment on column public.medicine_sources.original_text is
  'Original extracted text preserved losslessly from the source row/section. Normalization never overwrites it; normalized_text holds the canonical form used for hashing.';
comment on column public.medicine_sources.source_row_hash is
  'Deterministic SHA-256 over (source_id, locator, canonical original text, jurisdiction) per provenance.py. Detects source-document or extraction drift when recomputed.';
comment on column public.medicine_sources.artifact_id is
  'Immutable evidence artifact this extraction came from. Complements source_hash (content identity) with the governed artifact record.';
comment on column public.medicine_sources.licence_decision_id is
  'The recorded source licence decision relied on at staging time (scope identity_only for identity rows). Licence scope enforcement stays fail-closed: only an exact permitted decision satisfies staging.';

-- Evidence immutability: once set, evidence-bearing provenance cannot be
-- rewritten to a different value. NULL -> value (first fill / backfill)
-- and value -> same value remain allowed.
create or replace function public.medicine_sources_provenance_immutable()
returns trigger
language plpgsql
as $$
begin
  if old.original_text is not null and new.original_text is distinct from old.original_text then
    raise exception 'medicine_sources.original_text is immutable once set';
  end if;
  if old.source_row_hash is not null and new.source_row_hash is distinct from old.source_row_hash then
    raise exception 'medicine_sources.source_row_hash is immutable once set';
  end if;
  if old.artifact_id is not null and new.artifact_id is distinct from old.artifact_id then
    raise exception 'medicine_sources.artifact_id is immutable once set';
  end if;
  if old.parser_name is not null and new.parser_name is distinct from old.parser_name then
    raise exception 'medicine_sources.parser_name is immutable once set';
  end if;
  if old.parser_version is not null and new.parser_version is distinct from old.parser_version then
    raise exception 'medicine_sources.parser_version is immutable once set';
  end if;
  if old.extraction_run_id is not null and new.extraction_run_id is distinct from old.extraction_run_id then
    raise exception 'medicine_sources.extraction_run_id is immutable once set';
  end if;
  return new;
end;
$$;

create trigger medicine_sources_provenance_immutable
  before update on public.medicine_sources
  for each row execute function public.medicine_sources_provenance_immutable();

-- ---------------------------------------------------------------------------
-- medicine_claims: evidence traceability per claim.
-- ---------------------------------------------------------------------------
alter table public.medicine_claims
  add column evidence_locator text,
  add column document_sha256 text check (
    document_sha256 is null or document_sha256 ~ '^[0-9a-f]{64}$'
  ),
  add column parser_name text,
  add column parser_version text,
  add column extraction_run_id text,
  add column evidence_classification text check (
    evidence_classification is null or evidence_classification in (
      'direct_extraction', 'manual_transcription', 'corroborated_correction'
    )
  );

comment on column public.medicine_claims.evidence_locator is
  'Exact page/section/table/structured locator of the supporting evidence in the source document (e.g. SPL section LOINC, SmPC section, PDF page). A claim without a locator stays held at pending_review.';
comment on column public.medicine_claims.evidence_classification is
  'direct_extraction = copied from the cited document section; manual_transcription = operator-transcribed verbatim (e.g. CDSCO manual); corroborated_correction = reviewer-approved correction with lineage. Never model-generated.';

-- ---------------------------------------------------------------------------
-- identity_quality_issues: remediation queue (Phase 4.21 section 3).
-- Append-only events preserve the review trail; issues never auto-correct
-- the medicine rows they reference.
-- ---------------------------------------------------------------------------
create table public.identity_quality_issues (
  id uuid primary key default gen_random_uuid(),
  issue_key text not null unique,
  medicine_id uuid not null references public.medicines (id) on delete cascade,
  medicine_source_id uuid references public.medicine_sources (id) on delete set null,
  category text not null check (category in (
    'unbalanced_parenthesis',
    'formless_twin',
    'missing_strength',
    'missing_form',
    'missing_ingredient_decomposition'
  )),
  severity text not null check (severity in ('low', 'medium', 'high')),
  evidence_text text,
  source_locator text,
  proposed_action text,
  status text not null default 'open' check (
    status in ('open', 'in_review', 'resolved', 'accepted_as_is', 'deferred')
  ),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint identity_quality_issues_medicine_category_unique
    unique (medicine_id, category)
);

create index identity_quality_issues_status_idx
  on public.identity_quality_issues (status, category);

create trigger identity_quality_issues_set_updated_at
  before update on public.identity_quality_issues
  for each row execute function public.set_updated_at();

create table public.identity_quality_issue_events (
  id uuid primary key default gen_random_uuid(),
  issue_id uuid not null references public.identity_quality_issues (id) on delete cascade,
  action text not null check (action in (
    'created', 'status_changed', 'note_added', 'assigned'
  )),
  actor text,
  from_status text,
  to_status text,
  note text,
  created_at timestamptz not null default now()
);

create index identity_quality_issue_events_issue_created_idx
  on public.identity_quality_issue_events (issue_id, created_at desc);

comment on table public.identity_quality_issues is
  'Remediation queue for staged identity quality defects found in the Phase 4.20 audit. Queueing an issue changes no medicine data; resolution requires the normal reviewer workflow.';
comment on table public.identity_quality_issue_events is
  'Append-only audit trail for identity quality issues. Service-role only.';

alter table public.identity_quality_issues enable row level security;
alter table public.identity_quality_issue_events enable row level security;

grant all on public.identity_quality_issues,
  public.identity_quality_issue_events to service_role;
