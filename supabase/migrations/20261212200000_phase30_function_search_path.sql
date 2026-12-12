-- Phase 3.0 (Stage A): pin search_path on all public functions and
-- remove CREATE on schema public from untrusted roles (additive).
--
-- Function definitions are unchanged; ALTER FUNCTION ... SET only
-- records a fixed search_path for the function body. Every function
-- here is SECURITY INVOKER (the default) and already references
-- schema-qualified public.* objects and pg_catalog builtins, so
-- pinning search_path = pg_catalog, public is behaviour-preserving
-- while removing any dependence on the caller's search_path (a
-- session that places another schema first could otherwise shadow
-- unqualified names).
--
-- Signatures verified against the creating migrations:
--   public.set_updated_at()                          (20261211170000)
--   public.normalize_identity_name(text)             (20261212180000)
--   public.medicine_identity_mappings_normalize()    (20261212180000)
--   public.identity_candidates_for_terms(text[], text) (20261212190000)
--
-- Schema privileges: PUBLIC has had no CREATE on public since
-- PostgreSQL 15, and Supabase projects likewise do not grant it to
-- anon/authenticated. These revokes make that posture explicit and
-- durable (idempotent no-ops where the privilege was never granted).
-- USAGE is untouched: anon/authenticated still need it to reach the
-- objects their SELECT grants and RLS policies cover.

alter function public.set_updated_at()
  set search_path = pg_catalog, public;

alter function public.normalize_identity_name(text)
  set search_path = pg_catalog, public;

alter function public.medicine_identity_mappings_normalize()
  set search_path = pg_catalog, public;

alter function public.identity_candidates_for_terms(text[], text)
  set search_path = pg_catalog, public;

revoke create on schema public from public;
revoke create on schema public from anon, authenticated;
