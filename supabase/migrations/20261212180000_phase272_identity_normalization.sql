-- Phase 2.7.2: database-enforced identity normalization.
--
-- The normalized lookup columns from Phase 2.7.1 were maintained by the
-- repository staging path only; a direct SQL insert (or any other writer)
-- could leave them wrong or null, making a mapping invisible to
-- identity retrieval. Normalization is now enforced by the database:
--
--   * normalize_identity_name(text): immutable SQL equivalent of
--     app.ingestion.normalizer.normalize_name (lowercase, non-alphanumerics
--     to single spaces, trimmed; empty -> null);
--   * a BEFORE INSERT/UPDATE trigger recomputes all three normalized
--     columns from their source columns on every write, whichever client
--     wrote the row. The repository still sends values (identical for
--     its inputs, and required for non-PostgreSQL test doubles); the
--     trigger is the authority in PostgreSQL.
--
-- Existing rows are repaired by touching proposed_name, which fires the
-- trigger. Additive only; the Phase 2.7.1 columns/indexes are unchanged.

create or replace function public.normalize_identity_name(value text)
returns text
language sql
immutable
parallel safe
as $$
  select nullif(
    btrim(regexp_replace(
      regexp_replace(lower(coalesce($1, '')), '[^a-z0-9]+', ' ', 'g'),
      '\s+', ' ', 'g')),
    '')
$$;

comment on function public.normalize_identity_name(text) is
  'Identity-name normalization equivalent to app.ingestion.normalizer.normalize_name; used by the medicine_identity_mappings trigger (Phase 2.7.2).';

create or replace function public.medicine_identity_mappings_normalize()
returns trigger
language plpgsql
as $$
begin
  new.proposed_name_normalized := public.normalize_identity_name(new.proposed_name);
  new.ingredient_name_normalized := public.normalize_identity_name(new.ingredient_name);
  new.brand_name_normalized := case
    when new.mapping_kind = 'brand'
    then public.normalize_identity_name(substring(new.proposed_name from '\[([^\]]+)\]'))
    else null
  end;
  return new;
end;
$$;

drop trigger if exists medicine_identity_mappings_normalize
  on public.medicine_identity_mappings;

create trigger medicine_identity_mappings_normalize
  before insert or update of proposed_name, ingredient_name, mapping_kind
  on public.medicine_identity_mappings
  for each row
  execute function public.medicine_identity_mappings_normalize();

-- Repair any drifted rows written before this trigger existed.
update public.medicine_identity_mappings
set proposed_name = proposed_name;
