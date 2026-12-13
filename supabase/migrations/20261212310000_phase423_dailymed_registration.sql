-- Phase 4.23: DailyMed source registration + historical assignment.
--
-- DailyMed SPL labels were acquired in the Phase 4.22 pilot before the
-- source existed in the registry: the six stored documents carry
-- source_id NULL on evidence_artifacts and the two staged US medicine
-- sources carry source_id NULL on medicine_sources (parser_name
-- retained the truth). This migration makes DailyMed a first-class
-- registered source and assigns the historical rows explicitly:
--
--   * public.sources: one new row, 'dailymed_spl' (US, official_label,
--     permission_required). Registration is NOT permission: store and
--     extract require separate recorded licence decisions, and no
--     publish/display/reproduce scope is granted here.
--   * evidence_artifacts: the six pilot documents are assigned by
--     EXACT full-document SHA-256 only (guarded on source_id IS NULL),
--     one source_assigned event per row. No other artifact matches;
--     the B7 tombstone hash is intentionally absent and stays NULL.
--   * medicine_sources: rows stamped parser_name='dailymed_spl' with
--     source_id NULL and jurisdiction US are assigned to the new
--     source (the immutability trigger permits NULL -> value), one
--     medicine_audit_log 'source_assigned' row per medicine recording
--     the method. Original provenance values are untouched.
--   * medicine_claims: the five pilot claims lacked the claim-level
--     evidence stamps the adapter now writes. They are completed
--     deterministically from their linked source row (same document
--     hash, parser identity, extraction run) -- no new facts, only the
--     linkage that was always true of these rows.
--   * medicine_audit_log action check: add 'claim_deferred' and
--     'source_assigned' for the Phase 4.23 clinical-review workflow.
--
-- No licence decision is recorded by this migration; applying it must
-- never be read as permission. Licence decisions remain append-only
-- human rows recorded from an authenticated session.

insert into public.sources
    (source_id, display_name, publisher, jurisdiction, source_type, usage,
     licence_basis, formats, homepage, canonical_url, notes)
values
    ('dailymed_spl', 'DailyMed SPL drug labels (US)',
     'US National Library of Medicine (DailyMed)', 'US', 'official_label',
     'permission_required',
     'NLM Web Policies (Copyright): works produced by the U.S. government are not subject to copyright protection in the United States and may be freely used or reproduced without permission in the U.S. with NLM acknowledgement (''Courtesy of the National Library of Medicine'' / ''Source: National Library of Medicine''). DailyMed also states that NLM does not review SPL content prior to publication and no endorsement is implied by inclusion; SPLs are manufacturer-submitted labeling, and NLM cannot guarantee the copyright status of any item. Store/extract decisions are therefore recorded separately by a human licence reviewer; registration alone grants nothing.',
     array['xml'], 'https://dailymed.nlm.nih.gov/dailymed/',
     'https://dailymed.nlm.nih.gov/dailymed/',
     'US jurisdiction only; presence of a label is not an approval claim (regulatory_status stays unknown). The SPL dosage section (34068-7) is deliberately unmapped. Document version identity is setid + SPL version + effective date + SHA-256. Acquisition method: DailyMed SPL XML download from the official setid URL.')
on conflict (source_id) do nothing;

-- Audit actions used by the Phase 4.23 clinical-review workflow.
alter table public.medicine_audit_log
  drop constraint medicine_audit_log_action_check,
  add constraint medicine_audit_log_action_check check (
    action in (
      'staged', 'verified', 'published', 'rejected', 'rolled_back',
      'updated', 'source_added',
      'source_verified', 'source_rejected',
      'claim_verified', 'claim_rejected',
      'claim_correction_requested', 'claim_corrected',
      'claim_deferred', 'source_assigned'
    )
  );

-- Controlled artifact assignment by exact document SHA-256 (the six
-- Phase 4.22 pilot documents). Guarded on source_id IS NULL so a
-- re-run can never silently re-point a row. One source_assigned event
-- per row records the method, the matched hash, and the previous
-- value (NULL).
with seed (sha) as (
    values
        ('d8e6907e6de2d9269bda2744bd6b6a7272e508b59987db8f7378113b73beabe6'),
        ('085e33f5de24e8bd5cfad0f8efbc91511421001ca3e590a0c3b29f1a7eeb098f'),
        ('18c74ac08c28e92cc608f33880e58eb4d8281845f3f933a72d4ac8977991653b'),
        ('eb12f2f522f2db91ee81d8a6611dfd23eb642025f2ed30f13ea21afc8ae5d6f9'),
        ('e29a3c522976c9ec10c91c5c8535a607a6be4b91d66c7c002e3f2964e762fedb'),
        ('0bb3843a14680d13549d1547689414ea92cb497d4c3a9b7232caab7841072292')
), updated as (
    update public.evidence_artifacts a
    set source_id = 'dailymed_spl', updated_at = now()
    from seed
    where a.sha256 = seed.sha and a.source_id is null
    returning a.id, a.sha256
)
insert into public.evidence_artifact_events (artifact_id, actor_id, event_type, detail)
select id, null, 'source_assigned',
       jsonb_build_object(
           'source_id', 'dailymed_spl',
           'previous_source_id', null,
           'method', 'migration_20261212310000_exact_sha256_backfill',
           'matched_sha256', sha256)
from updated;

-- Historical medicine_sources assignment: only rows already stamped as
-- DailyMed extractions (parser identity + US jurisdiction) with a NULL
-- source reference. Audited per medicine; all other provenance values
-- (hash, parser version, runs, original text) are untouched.
with assigned as (
    update public.medicine_sources ms
    set source_id = 'dailymed_spl'
    where ms.source_id is null
      and ms.parser_name = 'dailymed_spl'
      and ms.jurisdiction = 'US'
    returning ms.id, ms.medicine_id
)
insert into public.medicine_audit_log (medicine_id, action, actor, details)
select medicine_id, 'source_assigned', 'phase423-migration-22',
       jsonb_build_object(
           'medicine_source_id', id,
           'source_id', 'dailymed_spl',
           'previous_source_id', null,
           'method', 'migration_20261212310000_parser_name_backfill')
from assigned;

-- Claim-level evidence stamps completed from the linked source row
-- (only where currently NULL; existing values are never overwritten).
update public.medicine_claims c
set document_sha256 = coalesce(c.document_sha256, ms.source_hash),
    parser_name = coalesce(c.parser_name, ms.parser_name),
    parser_version = coalesce(c.parser_version, ms.parser_version),
    extraction_run_id = coalesce(c.extraction_run_id, ms.extraction_run_id),
    updated_at = now()
from public.medicine_sources ms
where c.source_id = ms.id
  and ms.parser_name = 'dailymed_spl'
  and (c.document_sha256 is null
       or c.parser_name is null
       or c.parser_version is null
       or c.extraction_run_id is null);
