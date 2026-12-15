-- Phase 4.46 Part E: reusable extraction metadata on medicine_sources.
-- Adapters that recover layout-level detail (NPPA page/coordinate rows,
-- future manufacturer document locators) stamp provenance beyond the
-- fixed columns here, without per-source schema churn. Absence (NULL)
-- means unavailable - never fabricated. Fully backward compatible:
-- existing rows and readers are unaffected.

alter table public.medicine_sources
  add column if not exists extraction_meta jsonb;

comment on column public.medicine_sources.extraction_meta is
  'Adapter-specific extraction metadata (page, bounding boxes, layout outcome) as JSON. NULL = unavailable, never fabricated.';
