-- Phase 3.0 (Stage B local-stack finding): lock down EXECUTE on the
-- Phase 2.9 identity snapshot RPC to service_role only.
--
-- Supabase default privileges grant EXECUTE on newly created public
-- functions to anon, authenticated, and service_role. The Phase 2.9
-- migration revoked PUBLIC and granted service_role, but that left the
-- default-privilege grants to anon and authenticated in place, so
-- untrusted clients could execute
-- public.identity_candidates_for_terms(text[], text) through
-- PostgREST (verified locally: anon received HTTP 200). The function
-- only returns published+verified medicine identity data, so this was
-- not a leak of unpublished records, but it broke the intended
-- service-role-only boundary for an internal retrieval RPC.
--
-- This migration revokes EXECUTE from PUBLIC, anon, and authenticated
-- (idempotent where a role never held it) and re-grants it to
-- service_role. The function body is unchanged.

revoke execute on function public.identity_candidates_for_terms(text[], text) from public, anon, authenticated;
grant execute on function public.identity_candidates_for_terms(text[], text) to service_role;
