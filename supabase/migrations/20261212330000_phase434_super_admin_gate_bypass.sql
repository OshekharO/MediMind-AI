-- Phase 4.34: Super Admin audited publication-gate bypass (owner-directed).
--
-- The Phase 2 row-level constraint mirrored the medicine_identity
-- publication gate at the database level: a medicine could be flagged
-- published only when verification_status = 'verified'. The owner has
-- directed that a session-derived Super Admin may bypass every
-- publication gate (Phase 4.34), with every bypassed gate recorded in
-- both append-only audit trails by the application transaction.
--
-- Dropping this constraint makes the application evaluator the single
-- enforcement point: non-Super-Admin actors remain blocked by every
-- gate in PublicationService.publish, and public retrieval still
-- independently requires verified medicine/claims before anything is
-- served, so relaxing the row constraint alone exposes nothing publicly.
-- Already-published idempotency is enforced transactionally by the
-- application (row lock + conditional update), not by this constraint.

alter table public.medicines
    drop constraint if exists medicines_published_requires_verified;
