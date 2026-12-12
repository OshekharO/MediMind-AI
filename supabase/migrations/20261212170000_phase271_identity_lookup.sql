-- Phase 2.7.1: index-driven identity lookup columns (additive only).
--
-- Phase 2.7 retrieval resolved identity candidates by scanning accepted
-- mappings in Python (capped), which could miss candidates beyond the
-- cap and under-detect ambiguity. Lookup is now term-scoped equality on
-- repository-maintained normalized columns:
--
--   * proposed_name_normalized    normalized RxNorm concept name
--   * ingredient_name_normalized  normalized ingredient name
--   * brand_name_normalized       normalized bracketed brand (brand kind)
--
-- Normalization matches `app.ingestion.normalizer.normalize_name`
-- (lowercase, non-alphanumeric runs to one space, trimmed). The
-- repository maintains these columns on every insert; the UPDATE below
-- backfills any pre-existing rows with the equivalent SQL expression.
-- Proposed RxCUI equality uses the existing proposed_rxcui column.
--
-- Partial indexes cover exactly the rows retrieval may use (accepted +
-- authoritative classifications), keeping them small. No behaviour
-- change for writers/readers that do not reference the new columns.

alter table public.medicine_identity_mappings
  add column proposed_name_normalized text,
  add column ingredient_name_normalized text,
  add column brand_name_normalized text;

comment on column public.medicine_identity_mappings.proposed_name_normalized is
  'normalize_name(proposed_name); maintained by the repository, used for term-scoped identity lookup (Phase 2.7.1).';
comment on column public.medicine_identity_mappings.ingredient_name_normalized is
  'normalize_name(ingredient_name); maintained by the repository, used for term-scoped identity lookup (Phase 2.7.1).';
comment on column public.medicine_identity_mappings.brand_name_normalized is
  'Bracketed brand from proposed_name, normalized (brand-kind rows); maintained by the repository (Phase 2.7.1).';

update public.medicine_identity_mappings
set proposed_name_normalized = nullif(btrim(regexp_replace(
      regexp_replace(lower(coalesce(proposed_name, '')), '[^a-z0-9]+', ' ', 'g'),
      '\s+', ' ', 'g')), ''),
    ingredient_name_normalized = nullif(btrim(regexp_replace(
      regexp_replace(lower(coalesce(ingredient_name, '')), '[^a-z0-9]+', ' ', 'g'),
      '\s+', ' ', 'g')), ''),
    brand_name_normalized = case
      when mapping_kind = 'brand' then nullif(btrim(regexp_replace(
        regexp_replace(lower(coalesce(substring(proposed_name from '\[([^\]]+)\]'), '')), '[^a-z0-9]+', ' ', 'g'),
        '\s+', ' ', 'g')), '')
      else null
    end;

create index medicine_identity_mappings_lookup_proposed_idx
  on public.medicine_identity_mappings (proposed_name_normalized)
  where review_status = 'accepted'
    and match_classification in ('exact_name', 'related');

create index medicine_identity_mappings_lookup_ingredient_idx
  on public.medicine_identity_mappings (ingredient_name_normalized)
  where review_status = 'accepted'
    and match_classification in ('exact_name', 'related');

create index medicine_identity_mappings_lookup_brand_idx
  on public.medicine_identity_mappings (brand_name_normalized)
  where review_status = 'accepted'
    and match_classification in ('exact_name', 'related');

create index medicine_identity_mappings_lookup_rxcui_idx
  on public.medicine_identity_mappings (proposed_rxcui)
  where review_status = 'accepted'
    and match_classification in ('exact_name', 'related');
