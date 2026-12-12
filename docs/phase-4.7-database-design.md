# Phase 4.7 — Database Design

Date: 2026-12-12. Migration file (prepared, **not applied to production**):
`supabase/migrations/20261212220000_phase47_admin_auth.sql` (13th migration;
manifest checker updated to 13 files and passing locally).

## Tables (9, all `public`, UUID PKs `gen_random_uuid()`)

| Table | Purpose / key columns | Constraints & indexes |
| --- | --- | --- |
| `admin_roles` | id, name (unique), description | seed: 5 roles |
| `admin_permissions` | id, name (unique), description | seed: 10 permissions |
| `admin_role_permissions` | role_id→roles (cascade), permission_id→permissions (cascade) | PK pair; seed grants per matrix |
| `admin_users` | id, email, password_hash (Argon2id), display_name, is_active, last_login_at, password_changed_at, deactivated_at, timestamps | unique index on `lower(email)` |
| `admin_user_roles` | user_id→users (cascade), role_id→roles (cascade), assigned_by→users (set null), assigned_at | PK pair; index on role_id (last-Super-Admin counts) |
| `admin_sessions` | id, user_id→users (cascade), session_token_hash (unique), csrf_token_hash, last_seen_at, idle_expires_at, absolute_expires_at, revoked_at, revoked_reason, ip_hash, user_agent_hash | indexes on token hash + user_id |
| `admin_invitations` | id, email, token_hash (unique), role_names jsonb, invited_by→users (set null), expires_at, consumed_at, consumed_by→users, revoked_at | indexes on hash + lower(email) |
| `admin_password_reset_tokens` | id, user_id→users (cascade), token_hash (unique), created_by→users (set null), expires_at, consumed_at | indexes on hash + user_id |
| `admin_audit_logs` | id, actor_id→users (set null), event_type, outcome, target_type, target_id, reason, correlation_id, ip_hash, email_hash, created_at | indexes on actor, (event_type, created), email_hash |

## Security properties

- **Hash-only secrets:** session ids, CSRF tokens, invitation tokens and
  reset tokens are stored exclusively as SHA-256 hex (64 chars, asserted in
  tests). Raw values exist only in the HttpOnly cookie or the one-time
  API response to an authorized Super Admin.
- **RLS deny-all:** RLS enabled on all 9 tables with **zero policies**, so
  `anon`/`authenticated` (and any direct DB client using those roles) can
  neither read nor write admin data — including an administrator's own
  roles. Only the backend service connection (service role / postgres)
  reaches these tables, through `AdminAuthService`. Existing public
  medicine policies are untouched (rehearsal probes confirm).
- **Append-only audit:** BEFORE UPDATE/DELETE triggers on
  `admin_audit_logs` raise `admin_audit_logs is append-only` for every
  connection, including the backend's. Verified in rehearsal and tests.
- **Deletion semantics:** accounts are deactivated (`is_active=false`,
  `deactivated_at`), never deleted by the service; role grants cascade with
  account deletion at schema level only; audit `actor_id` survives via
  `SET NULL` if a user row were ever removed by an operator.
- **Rate-limit support:** `email_hash`/`ip_hash` columns on audit enable the
  DB-backed login lockout without storing emails/IPs in logs.

## Migration status

- Local files: 13 migrations; `scripts/check_migration_manifest.py` PASS.
- Disposable PG16 rehearsal: applies cleanly (see test report).
- **Production: NOT applied.** Production still has the 12-migration schema.
  Applying requires separate explicit approval (and a fresh backup first).
  Until applied, `/api/admin/*` against production would fail closed (503) —
  the router exception handler guarantees no 500/internal leakage.
- `scripts/production_preflight.sql` does not yet assert admin tables;
  extend it when the migration is approved for production.
