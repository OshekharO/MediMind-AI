-- Phase 4.51: source-observation explorer ordering index.
-- Additive and idempotent. Supports the stable created_at ordering of
-- GET /api/admin/sources/observations over the 36k-row observation table.
-- Rollback: drop index medicine_sources_created_idx (no data impact).

create index if not exists medicine_sources_created_idx
  on public.medicine_sources (created_at desc, id desc);
