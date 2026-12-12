# Phase 4.8 — Production readiness

Verdict: **NO-GO for production deployment of Phase 4.8.** Everything is
implemented and validated locally on disposable PostgreSQL. Nothing was
committed, pushed, migrated, or deployed; production was not written to.

## What is ready (locally validated)

- Migrations 13 (`phase47_admin_auth`) and 14 (`phase48_review_workflow`)
  pass manifest checks (14 total) and the 65/65 disposable-PostgreSQL
  rehearsal.
- Backend: 287 passed (56 skipped without DSN); Phase 4.7+4.8 admin
  integration 41 passed on disposable PostgreSQL.
- Frontend: lint exit 0 (3 advisories), build PASS, Playwright 11/11.
- Dashboard: live-data `/admin` over the Phase 4.6 workflow with Phase 4.7
  session/RBAC/CSRF; transactional, audited, idempotent, version-checked
  decisions; append-only history; read-only QA/apply-preview; metadata-only
  evidence with SHA status; no merge/delete/publish actions anywhere.

## Blockers before any production step

1. **Separate approvals required**: production migration (13+14), backend
   deploy, frontend deploy, commit/push — each needs explicit operator
   approval. This phase performed none of them.
2. **Human Super Admin bootstrap**: no admin user exists anywhere yet.
   Production bootstrap must be run deliberately
   (`scripts/bootstrap_admin.py`, explicit confirmation, strong password)
   after migration 13 is applied. Never via the dashboard (no public
   registration exists).
3. **Deploy order & topology**: apply migrations → deploy backend (Render)
   with `DATABASE_URL` (session pooler), secure cookie config
   (`SameSite=none` + `Secure` for cross-site Cloudflare→Render, or
   same-site if proxied) → bootstrap Super Admin → deploy frontend →
   verify `/admin` deep-link serves `index.html` on Cloudflare Pages →
   run review-item sync (`sync-db` with the preserved
   `review_items.json`, or rely on first-request `ensure_synced` if the
   file is shipped). Verify `CORS_ORIGINS` contains the exact Pages origin.
4. **Preserved artifacts**: `backend/var/review/review_items.json` and the
   preserved source documents are local-only (gitignored). Decide how the
   hosted backend obtains them (ship via deploy artifact or pre-sync into
   PostgreSQL from a trusted workstation with an explicit DSN) — do not
   improvise this at deploy time.
5. **Licence decisions still pending** (unchanged from Phase 4.5/4.7):
   CDSCO/manufacturer/IPC terms, Gujarat/Delhi/NHSRC/NLEM classification.
   The dashboard changes none of this; staging/publishing remains NO-GO.
6. **Identity correction application does not exist**: there is still no
   medicine identity-field update service. Apply-preview is read-only by
   design. Real corrections need a separately approved service/migration.
7. **Credential hygiene**: rotate the previously pasted Supabase password
   and review shared `.env` credentials; confirm Render/Cloudflare secrets
   are set only via platform env config.
8. **Process warning from this phase**: local `.env` currently points at
   production. Any future local CLI/script run must explicitly control
   `DATABASE_URL` (the hardened `sync-db` now refuses without it, but other
   scripts may still read settings). Consider a separate local-only `.env`
   with a disposable database before further development.
9. **Known product caveats carried over**: 536 conflicts / 1143 unresolved
   in the preserved queue need real human reviewers; no automated result
   may be presented as human approval; medicines DB remains intentionally
   empty/unpublished.

## Suggested next approved steps (not taken)

1. Operator approval → commit Phase 4.7+4.8 work (review diff first).
2. Operator approval → apply migrations 13–14 to production (session
   pooler), re-run read-only preflight.
3. Deploy backend, bootstrap Super Admin, deploy frontend, sync review
   items, smoke `/admin` incl. login/decide/logout paths.
4. Human reviewer session on the real queue; licence decisions in parallel.
