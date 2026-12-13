-- Phase 4.12: durable source registry, licence-decision workflow, and
-- artifact-to-source provenance (prepared locally; NOT applied to
-- production in this phase; requires a separate approved gate).
--
-- Implements remediation R1-R3/R7 of
-- docs/phase-4.11-evidence-reconciliation-audit-report.md:
--   * public.sources: DB-backed registry seeded with the 16 existing
--     code-registry sources (jurisdiction IN) plus the 6 corpus sources
--     that had no registry entry (gujarat_edl, delhi_eml,
--     nhsrc_aam_shc_eml, nhsrc_aam_phc_uphc_eml, who_eml_2025,
--     ema_medicines). Every seeded classification is exactly as recorded
--     in backend/app/ingestion/source_registry.py / Phase 4.11; the six
--     new sources start permission_required with licence basis
--     "unresolved" -- nothing is invented, and private retention of the
--     stored document never implies any usage right.
--   * public.source_licence_decisions: append-only human licence
--     decisions, one row per (source, scope) evaluation, recorded from
--     the authenticated session by the backend (never by request-body
--     identity). Scopes separate retention from identity-only use and
--     clinical-claim extraction (R3).
--   * evidence_artifacts.source_id: nullable FK to public.sources.
--     Backfilled ONLY by exact full-document SHA-256 match against the
--     Phase 4.4 manifest hashes of the nine stored corpus documents
--     (controlled, auditable; a source_assigned event is written per
--     backfilled row). The B7 synthetic-test tombstone (Phase 4.10) is
--     deliberately NOT matched: its source_id stays NULL and every
--     other B7 field is untouched. Rows with no exact hash match stay
--     explicitly unresolved (NULL) -- never inferred from filename,
--     organisation, or URL similarity.
--   * review.queue.sync permission (Super Admin only): the review-queue
--     sync becomes an explicit, permissioned, audited action; read
--     paths no longer write (remediation R5, enforced in backend code).
--
-- RLS is enabled with no policies on the new tables, following the
-- existing Phase 4.7-4.10 model: anon/authenticated PostgREST roles see
-- nothing; only the direct service-role psycopg connection used by the
-- FastAPI backend can read or write.

-- ---------------------------------------------------------------------------
-- R1/R2: DB-backed source registry (22 seeded sources)
-- ---------------------------------------------------------------------------

create table if not exists public.sources (
    source_id text primary key
        check (source_id ~ '^[a-z0-9_]+$'),
    display_name text not null check (length(btrim(display_name)) > 0),
    publisher text not null check (length(btrim(publisher)) > 0),
    jurisdiction text not null
        check (jurisdiction in ('IN', 'US', 'GB', 'EU', 'GLOBAL')),
    source_type text not null check (length(btrim(source_type)) > 0),
    usage text not null
        check (usage in ('supported', 'permission_required', 'manual_only', 'excluded')),
    licence_basis text not null default '',
    formats text[] not null default '{}'::text[],
    homepage text not null default '',
    canonical_url text not null default '',
    publication_date date,
    notes text not null default '',
    registered_by uuid references public.admin_users(id) on delete set null,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

alter table public.sources enable row level security;

-- The first 16 rows mirror backend/app/ingestion/source_registry.py
-- exactly (display name, publisher, IN jurisdiction, type, usage,
-- licence basis, formats, homepage, notes). canonical_url carries the
-- stored corpus document URL where one is recorded in the Phase 4.4
-- manifest (pib_pmbjp, nppa_prices, nlem), else the homepage.
-- publication_date is intentionally NULL everywhere: no date is
-- recorded in repo evidence for these sources at seed accuracy, and
-- NULL (unknown) is never silently replaced with a fabricated value.
insert into public.sources
    (source_id, display_name, publisher, jurisdiction, source_type, usage,
     licence_basis, formats, homepage, canonical_url, notes)
values
    ('pib_pmbjp', 'PIB PMBJP medicine-list annexure',
     'Press Information Bureau, Government of India', 'IN', 'regulator', 'supported',
     'PIB Copyright Policy: material may be reproduced free of charge with no prior approval, accurately and with prominent source acknowledgement; third-party material excluded (reviewer confirms annexure applicability).',
     array['pdf', 'txt', 'csv'], 'https://pib.gov.in/',
     'https://static.pib.gov.in/WriteReadData/specificdocs/documents/2026/feb/doc202626781701.pdf',
     'Identity fields only. Annexure republishes PMBJP list values quarterly.'),
    ('nppa_prices', 'NPPA ceiling-price lists and Gazette orders',
     'National Pharmaceutical Pricing Authority', 'IN', 'regulator', 'supported',
     'NPPA Copyright Policy: material may be reproduced free of charge in any format or media without requiring specific permission, accurately and with prominent source acknowledgement; third-party material excluded.',
     array['pdf', 'txt', 'csv', 'json', 'xlsx'], 'https://nppa.gov.in/',
     'https://nppa.gov.in/storage/uploads/pdf/Compendium-Prices-2022pdf-464b22085495ff4e3f8700c0e00cf45d.pdf',
     'Scheduled formulations only. Prices are parsed solely to be discarded; MediMind stores no prices.'),
    ('pmbi_products', 'PMBI Jan Aushadhi product and MRP list (CSV)',
     'Pharmaceuticals & Medical Devices Bureau of India (PMBI)', 'IN', 'regulator', 'permission_required',
     'PMBI Copyright Policy: reproduction allowed after taking proper permission by mail, accurately and with prominent acknowledgement.',
     array['csv', 'xlsx'], 'https://pmbi.co.in/', 'https://pmbi.co.in/',
     'Identity fields only; MRP/unit-size columns are discarded by the adapter.'),
    ('nlem', 'National List of Essential Medicines (NLEM)',
     'Ministry of Health and Family Welfare', 'IN', 'regulator', 'permission_required',
     'Unresolved: no single governing reuse text located for the NLEM PDF (MoHFW vs host-domain policies conflict). Written clarification required.',
     array['csv', 'json', 'xlsx'], 'https://www.mohfw.gov.in/',
     'https://cdsco.gov.in/opencms/resources/UploadCDSCOWeb/2018/UploadConsumer/nlem2022.pdf',
     'Operator-transcribed structured supply only; PDF table layout is not auto-parsed.'),
    ('cdsco_manual', 'CDSCO manual submissions',
     'Central Drugs Standard Control Organisation', 'IN', 'regulator', 'manual_only',
     'CDSCO Copyright Policy: contents may not be reproduced partially or fully without due permission from CDSCO. Manual transcription still needs the operator licence attestation and, for claims, permission scope.',
     array['json'], 'https://cdsco.gov.in/', 'https://cdsco.gov.in/',
     'Backed by the existing CDSCOAdapter manual-submission path; no automated CDSCO fetching.'),
    ('ipc_nfi', 'National Formulary of India (NFI)',
     'Indian Pharmacopoeia Commission', 'IN', 'pharmacopoeia', 'permission_required',
     'NFI is sold (digital/print) under IPC copyright; edition notices prohibit reproduction without prior written permission of IPC.',
     array['json', 'csv'], 'https://ipc.gov.in/', 'https://ipc.gov.in/',
     'Structured/manual supply only under IPC written permission. Best-structured Indian claim source if licensed.'),
    ('ipc_pharmacopoeia', 'Indian Pharmacopoeia monographs',
     'Indian Pharmacopoeia Commission', 'IN', 'pharmacopoeia', 'permission_required',
     'IP is sold by subscription (IP Online); terms prohibit unauthorised circulation/copying. Quality standards, not label claims.',
     array['json', 'csv'], 'https://ipc.gov.in/', 'https://ipc.gov.in/',
     'Identity corroboration at most; never a clinical-claim source.'),
    ('mohfw_stg', 'MoHFW Standard Treatment Guidelines',
     'Ministry of Health and Family Welfare', 'IN', 'clinical_guideline', 'excluded',
     'Mixed/unknown portal policies; documents contain dosing regimens.',
     array['pdf'], 'https://clinicalestablishments.mohfw.gov.in/standard-treatment-guidelines',
     'https://clinicalestablishments.mohfw.gov.in/standard-treatment-guidelines',
     'Excluded: guideline statements are not medicine-label claims and dosage annexures must not be ingested. Revisit only under a dedicated governance decision.'),
    ('cdsco_sugam_web', 'CDSCO SUGAM search website',
     'Central Drugs Standard Control Organisation', 'IN', 'regulator', 'excluded',
     'CDSCO prohibits reproduction without due permission; search UI JSON is not a licensed API.',
     array['html', 'json'], 'https://cdsco.gov.in/', 'https://cdsco.gov.in/',
     'Excluded: no automated collection from the approvals-search UI. Use cdsco_manual with permission scope instead.'),
    ('sun_pharma', 'Sun Pharmaceutical Industries',
     'Sun Pharmaceutical Industries', 'IN', 'official_label', 'permission_required',
     'Manufacturer copyright; sampled Indian MAH terms (CiplaMed, Sun Pharma) allow personal/non-commercial use only and prohibit scraping without prior written permission. Per-MAH written licence required.',
     array['pdf', 'html', 'json', 'csv'], '', '',
     'Structured/manual supply only under a recorded per-MAH licence; no automated fetching.'),
    ('cipla', 'Cipla', 'Cipla', 'IN', 'official_label', 'permission_required',
     'Manufacturer copyright; sampled Indian MAH terms (CiplaMed, Sun Pharma) allow personal/non-commercial use only and prohibit scraping without prior written permission. Per-MAH written licence required.',
     array['pdf', 'html', 'json', 'csv'], '', '',
     'Structured/manual supply only under a recorded per-MAH licence; no automated fetching.'),
    ('dr_reddy', 'Dr. Reddy''s Laboratories',
     'Dr. Reddy''s Laboratories', 'IN', 'official_label', 'permission_required',
     'Manufacturer copyright; sampled Indian MAH terms (CiplaMed, Sun Pharma) allow personal/non-commercial use only and prohibit scraping without prior written permission. Per-MAH written licence required.',
     array['pdf', 'html', 'json', 'csv'], '', '',
     'Structured/manual supply only under a recorded per-MAH licence; no automated fetching.'),
    ('lupin', 'Lupin', 'Lupin', 'IN', 'official_label', 'permission_required',
     'Manufacturer copyright; sampled Indian MAH terms (CiplaMed, Sun Pharma) allow personal/non-commercial use only and prohibit scraping without prior written permission. Per-MAH written licence required.',
     array['pdf', 'html', 'json', 'csv'], '', '',
     'Structured/manual supply only under a recorded per-MAH licence; no automated fetching.'),
    ('zydus', 'Zydus Lifesciences', 'Zydus Lifesciences', 'IN', 'official_label', 'permission_required',
     'Manufacturer copyright; sampled Indian MAH terms (CiplaMed, Sun Pharma) allow personal/non-commercial use only and prohibit scraping without prior written permission. Per-MAH written licence required.',
     array['pdf', 'html', 'json', 'csv'], '', '',
     'Structured/manual supply only under a recorded per-MAH licence; no automated fetching.'),
    ('torrent_pharma', 'Torrent Pharmaceuticals',
     'Torrent Pharmaceuticals', 'IN', 'official_label', 'permission_required',
     'Manufacturer copyright; sampled Indian MAH terms (CiplaMed, Sun Pharma) allow personal/non-commercial use only and prohibit scraping without prior written permission. Per-MAH written licence required.',
     array['pdf', 'html', 'json', 'csv'], '', '',
     'Structured/manual supply only under a recorded per-MAH licence; no automated fetching.'),
    ('abbott_india', 'Abbott India', 'Abbott India', 'IN', 'official_label', 'permission_required',
     'Manufacturer copyright; sampled Indian MAH terms (CiplaMed, Sun Pharma) allow personal/non-commercial use only and prohibit scraping without prior written permission. Per-MAH written licence required.',
     array['pdf', 'html', 'json', 'csv'], '', '',
     'Structured/manual supply only under a recorded per-MAH licence; no automated fetching.')
on conflict (source_id) do nothing;

-- The six corpus sources missing from the registry (Phase 4.11 R1).
-- All start permission_required: licence classification is unresolved
-- and no identity/clinical use is established. Jurisdictions are data:
-- WHO is GLOBAL and EMA is EU; the other four are Indian state/national
-- lists. The two NHSRC documents are distinct sources (separate
-- artifacts/hashes in production) and are seeded as separate rows.
insert into public.sources
    (source_id, display_name, publisher, jurisdiction, source_type, usage,
     licence_basis, formats, homepage, canonical_url, notes)
values
    ('gujarat_edl', 'Gujarat Essential Drugs List 2025-26',
     'Gujarat Medical Services Corporation Ltd (GMSCL)', 'IN', 'regulator', 'permission_required',
     'Unresolved: no licence classification researched or recorded for this document in repo evidence. Private retention only; reproduction, extraction, and identity-only use are not established pending a recorded human licence decision.',
     array['pdf'], 'https://gmscl.gujarat.gov.in/',
     'https://gmscl.gujarat.gov.in/images/pdf/EDL_2025_2026.pdf',
     'State essential-drugs list (identity/presence evidence only). 26 of 32 Phase 4.5 research proposals cite this document; that research reading does not establish a usage right.'),
    ('delhi_eml', 'Delhi Essential Medicines List 2013',
     'Government of NCT of Delhi', 'IN', 'regulator', 'permission_required',
     'Unresolved: licence classification unresearched in repo evidence. Private retention only pending a recorded human licence decision.',
     array['pdf'], 'https://aaagh.delhi.gov.in/',
     'https://aaagh.delhi.gov.in/sites/default/files/aaagh/circulars-orders/essentialmedicineslist2013_1.pdf',
     'Superseded 2013 list (identity/presence evidence only; OCR-grade source).'),
    ('nhsrc_aam_shc_eml', 'NHSRC Ayushman Arogya Mandir SHC essential medicines list',
     'National Health Systems Resource Centre (NHSRC)', 'IN', 'regulator', 'permission_required',
     'Unresolved: licence classification unresearched in repo evidence; no prior registry entry existed. Private retention only pending a recorded human licence decision.',
     array['pdf'], 'https://nhsrcindia.org/',
     'https://qps.nhsrcindia.org/sites/default/files/2026-06/AAM-SHC-EML.pdf',
     'Facility-level (SHC) essential medicines list; name-only identity evidence. Distinct source from the PHC/UPHC list.'),
    ('nhsrc_aam_phc_uphc_eml', 'NHSRC Ayushman Arogya Mandir PHC/UPHC essential medicines list',
     'National Health Systems Resource Centre (NHSRC)', 'IN', 'regulator', 'permission_required',
     'Unresolved: licence classification unresearched in repo evidence; no prior registry entry existed. Private retention only pending a recorded human licence decision.',
     array['pdf'], 'https://nhsrcindia.org/',
     'https://qps.nhsrcindia.org/sites/default/files/2026-06/AAM-PHC_UPHC-EML.pdf',
     'Facility-level (PHC/UPHC) essential medicines list; name-only identity evidence. Distinct source from the SHC list.'),
    ('who_eml_2025', 'WHO Model List of Essential Medicines 2025 (24th)',
     'World Health Organization', 'GLOBAL', 'guideline_list', 'permission_required',
     'Recorded in Phase 4.5 research as CC BY-NC-SA (exact version and IGO terms unverified from document front matter). Supplementary international presence evidence only; never Indian approval. A human licence decision is required before any reliance.',
     array['pdf'], 'https://www.who.int/',
     'https://iris.who.int/server/api/core/bitstreams/17642505-ecd3-4940-a691-4f1dfa0d835a/content',
     'International model list. Jurisdiction GLOBAL must never be presented as Indian approval.'),
    ('ema_medicines', 'EMA medicines output report (dataset)',
     'European Medicines Agency', 'EU', 'regulator', 'permission_required',
     'Unresolved: reuse terms not captured in repo research. Private retention only; supplementary product-index/presence evidence in research only. A human licence decision is required before any reliance.',
     array['xlsx'], 'https://www.ema.europa.eu/en',
     'https://www.ema.europa.eu/en/documents/report/medicines-output-medicines-report_en.xlsx',
     'EU product index (not product information). Jurisdiction EU must never be presented as Indian approval.')
on conflict (source_id) do nothing;

-- ---------------------------------------------------------------------------
-- R3: append-only licence-decision workflow (per-scope)
-- ---------------------------------------------------------------------------

create table if not exists public.source_licence_decisions (
    id uuid primary key default gen_random_uuid(),
    source_id text not null references public.sources(source_id) on delete restrict,
    scope text not null check (scope in (
        'store', 'extract', 'reproduce', 'display', 'publish',
        'identity_only', 'clinical_claims'
    )),
    decision text not null check (decision in ('permitted', 'not_permitted')),
    evidence_reference text not null check (length(btrim(evidence_reference)) > 0),
    reason text not null check (length(btrim(reason)) > 0),
    reviewer_id uuid references public.admin_users(id) on delete set null,
    created_at timestamptz not null default now()
);

create index if not exists source_licence_decisions_source_idx
    on public.source_licence_decisions (source_id, scope, created_at desc);

alter table public.source_licence_decisions enable row level security;

create or replace function public.source_licence_decisions_append_only()
returns trigger
language plpgsql
security invoker
set search_path = pg_catalog, public
as $$
begin
    raise exception 'source_licence_decisions is append-only';
end;
$$;

drop trigger if exists source_licence_decisions_append_only on public.source_licence_decisions;
create trigger source_licence_decisions_append_only
    before update or delete on public.source_licence_decisions
    for each row execute function public.source_licence_decisions_append_only();

-- ---------------------------------------------------------------------------
-- R1: durable artifact-to-source provenance (nullable FK + exact-hash seed)
-- ---------------------------------------------------------------------------

alter table public.evidence_artifacts
    add column if not exists source_id text
        references public.sources(source_id) on delete set null;

create index if not exists evidence_artifacts_source_idx
    on public.evidence_artifacts (source_id);

alter table public.evidence_artifact_events
    drop constraint if exists evidence_artifact_events_event_type_check;
alter table public.evidence_artifact_events
    add constraint evidence_artifact_events_event_type_check
    check (event_type in (
        'uploaded', 'duplicate_upload', 'verified', 'verification_failed',
        'retrieved', 'downloaded', 'missing', 'hash_mismatch',
        'rejected_upload', 'linked', 'reconciled', 'storage_error',
        'removal_requested', 'removal_executed', 'removal_verified',
        'removal_failed', 'source_assigned'
    ));

-- Controlled backfill by exact document SHA-256 (Phase 4.4 manifest,
-- re-verified byte-for-byte in Phase 4.11). Guarded on source_id IS
-- NULL so a re-run can never silently re-point a row. One
-- source_assigned event per backfilled row records the method, the
-- matched hash, and the previous value (NULL). The B7 tombstone hash
-- (2dfe898f...) is intentionally absent: B7 keeps source_id NULL.
with seed (sha, sid) as (
    values
        ('f54a140d9dc82880dcbb7672c18942417e8c9fe904376c742b6319665cdf9a08', 'pib_pmbjp'),
        ('af77341daa9dc5e6a17823dfd62a45c504ac2efb1b8f3a9e0d48404150ff7e57', 'nppa_prices'),
        ('17dfa27760a73cee226392109a4e96f2594921431cfd6b7a8acfe8eab5e01533', 'nlem'),
        ('73df25962cf941b10fb513c3fd4c896e6383e5ac8a265ed604f0f9d7dfc5f2ac', 'gujarat_edl'),
        ('dd0fd7940087188fcdcbbe675efe7df7c43de4ea6161b6b6bdcf43bd1d105050', 'delhi_eml'),
        ('113d4e6a94a6a0d05b11fdaa939554ca67e961dc76bd9200ab7e26d3e78821fb', 'nhsrc_aam_shc_eml'),
        ('0677d3c5cd39d8f093cc37d6bdd0af03993aa123896ad9c095fae22d85a586f0', 'nhsrc_aam_phc_uphc_eml'),
        ('69daf7c8399b85978ba85e143d3af34e6ccf7f3d493b1e056daa7ef909d64eb2', 'who_eml_2025'),
        ('9998be545198fef589dd932ee3262b9917b4e030d69d7e2eda48653f97075fb1', 'ema_medicines')
), updated as (
    update public.evidence_artifacts a
    set source_id = seed.sid, updated_at = now()
    from seed
    where a.sha256 = seed.sha and a.source_id is null
    returning a.id, a.sha256, seed.sid
)
insert into public.evidence_artifact_events (artifact_id, actor_id, event_type, detail)
select id, null, 'source_assigned',
       jsonb_build_object(
           'source_id', sid,
           'previous_source_id', null,
           'method', 'migration_20261212270000_exact_sha256_backfill',
           'matched_sha256', sha256)
from updated;

-- ---------------------------------------------------------------------------
-- R5: explicit queue-sync permission (Super Admin only, deny by default)
-- ---------------------------------------------------------------------------

insert into public.admin_permissions (name, description) values
    ('review.queue.sync',
     'Explicitly sync the Phase 4.6 review queue into the hosted dashboard (insert-if-missing only; read paths never write).')
on conflict (name) do nothing;

insert into public.admin_role_permissions (role_id, permission_id)
select r.id, p.id
from public.admin_roles r
join public.admin_permissions p
    on p.name = 'review.queue.sync'
where r.name = 'Super Admin'
on conflict (role_id, permission_id) do nothing;
