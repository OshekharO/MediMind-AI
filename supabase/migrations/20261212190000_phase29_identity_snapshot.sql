-- Phase 2.9: snapshot-consistent identity candidate lookup (additive).
--
-- identity_candidates_for_terms(terms, jurisdiction) returns every
-- (mapping, medicine) pair that identity resolution may use for the
-- given already-normalized search terms, reading BOTH tables in ONE
-- SQL statement:
--
--   * mappings: review_status = 'accepted' AND match_classification in
--     ('exact_name', 'related') AND a normalized lookup column (or the
--     RxCUI) equals one of the terms;
--   * medicines: is_published AND verification_status = 'verified' AND
--     (jurisdiction filter applied in the same statement);
--   * no row cap of any kind: the caller evaluates ambiguity over the
--     complete candidate set returned here.
--
-- Consistency guarantee (precise): the function body is a single
-- SELECT in a LANGUAGE sql STABLE function. PostgreSQL executes that
-- statement against one snapshot: under READ COMMITTED the snapshot
-- is the committed state as of statement start; inside a REPEATABLE
-- READ or SERIALIZABLE transaction it is that transaction's snapshot.
-- A mapping and its medicine are therefore always read as committed
-- together -- a concurrent accept/reject/publish/unpublish/verify
-- flip is either fully visible to this call or fully invisible to
-- it, never partially. What this does NOT cover: claim/brand/
-- ingredient enrichment reads that the repository performs afterwards
-- (each of those separately re-filters to verified rows), and the
-- legacy keyset fallback path used only by clients without RPC.
--
-- Transaction semantics for callers: PostgREST invokes the function
-- in its own transaction per request, so each RPC call is one
-- statement snapshot. Callers must not expect cross-request
-- consistency.
--
-- Security: SECURITY INVOKER (default). EXECUTE is revoked from
-- PUBLIC and granted only to service_role, the backend's server-side
-- role; anon/authenticated clients cannot call it. The returned
-- columns are terminology provenance + medicine identity fields
-- only: no claim text, no dosage information.

create or replace function public.identity_candidates_for_terms(p_terms text[], p_jurisdiction text)
returns table (
  mapping_id uuid,
  medicine_id uuid,
  mapping_kind text,
  proposed_rxcui text,
  proposed_name text,
  tty text,
  match_classification text,
  release_version text,
  endpoint text,
  reviewer text,
  reviewed_at timestamptz,
  generic_name text,
  strength_text text,
  dosage_form text,
  route_of_admin text,
  country_code text
)
language sql
stable
as $$
  select
    mp.id,
    m.id,
    mp.mapping_kind,
    mp.proposed_rxcui,
    mp.proposed_name,
    mp.tty,
    mp.match_classification,
    mp.release_version,
    mp.endpoint,
    mp.reviewer,
    mp.reviewed_at,
    m.generic_name,
    m.strength_text,
    m.dosage_form,
    m.route_of_admin,
    m.country_code
  from public.medicine_identity_mappings mp
  join public.medicines m
    on m.id = mp.medicine_id
  where mp.review_status = 'accepted'
    and mp.match_classification in ('exact_name', 'related')
    and (
      mp.proposed_name_normalized = any (p_terms)
      or mp.ingredient_name_normalized = any (p_terms)
      or mp.brand_name_normalized = any (p_terms)
      or mp.proposed_rxcui = any (p_terms)
    )
    and m.is_published = true
    and m.verification_status = 'verified'
    and (p_jurisdiction is null or m.country_code = upper(p_jurisdiction))
  order by m.id, mp.id
$$;

comment on function public.identity_candidates_for_terms(text[], text) is
  'Phase 2.9 snapshot identity lookup: one-statement join of accepted authoritative mappings to published+verified medicines for normalized terms. Complete candidate set (no row cap); service_role only.';

revoke all on function public.identity_candidates_for_terms(text[], text) from public;
grant execute on function public.identity_candidates_for_terms(text[], text) to service_role;
