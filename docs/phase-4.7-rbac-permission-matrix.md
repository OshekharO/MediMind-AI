# Phase 4.7 — RBAC Permission Matrix

Date: 2026-12-12. Seeded by migration `20261212220000_phase47_admin_auth.sql`;
verified live against the seeded database in integration tests
(`GET /api/admin/roles` + per-user `/auth/me` permissions).

## Permissions

| Permission | Meaning |
| --- | --- |
| `admin.users.manage` | Create invitations, assign roles, deactivate admins, issue password resets |
| `admin.roles.view` | View roles and permission assignments |
| `system.config.manage` | Manage system configuration |
| `sources.manage` | Manage the medicine source registry and eligibility |
| `audit.view` | View administrator audit history |
| `records.view` | View medicine records and review queues |
| `evidence.view` | Inspect supporting source evidence for a record |
| `review.identity.decide` | Submit identity proposal / conflict / duplicate / non-medicine decisions |
| `review.claims.verify` | Approve/reject clinical claim verification; request evidence |
| `review.publish` | Publish gate-checked records |

## Matrix (● = granted)

| Permission | Super Admin | Data Reviewer | Clinical Reviewer | Publisher | Auditor |
| --- | :-: | :-: | :-: | :-: | :-: |
| `admin.users.manage` | ● | | | | |
| `admin.roles.view` | ● | | | | |
| `system.config.manage` | ● | | | | |
| `sources.manage` | ● | | | | |
| `audit.view` | ● | | | ●(audit col) | ● |
| `records.view` | ● | ● | ● | ● | ● |
| `evidence.view` | ● | ● | ● | ● | |
| `review.identity.decide` | ● | ● | | | |
| `review.claims.verify` | ● | | ● | | |
| `review.publish` | ● | | | ● | |

(Auditor's ● under `audit.view` is the same row; Publisher does **not** have
`audit.view` — publisher sees records/evidence and the publish permission.)

## Enforcement points (this phase)

| Endpoint | Required permission |
| --- | --- |
| `POST /api/admin/auth/invitations` | `admin.users.manage` |
| `POST /api/admin/users/{id}/password-reset` | `admin.users.manage` |
| `GET /api/admin/users` | `admin.users.manage` |
| `PATCH /api/admin/users/{id}/roles` | `admin.users.manage` |
| `POST /api/admin/users/{id}/deactivate` | `admin.users.manage` |
| `GET /api/admin/roles` | `admin.roles.view` |
| `GET /api/admin/audit-logs` | `audit.view` |
| `POST /api/admin/auth/logout`, `change-password` | authenticated session + CSRF (any role) |
| `GET /api/admin/auth/me` | authenticated session |

`records.view`, `evidence.view`, `review.identity.decide`,
`review.claims.verify`, `review.publish`, `sources.manage`, and
`system.config.manage` are seeded and enforced-ready, but their endpoints
(review decisions API, claim verification API, publication, source registry)
do not exist yet — they arrive with the Phase 4.8 dashboard, gated by these
exact permissions. Until then the guarantees tested are: Data Reviewer and
Clinical Reviewer lack `review.publish` (cannot publish), Publisher lacks
`sources.manage`/`admin.users.manage` (cannot change eligibility or
accounts), Auditor lacks every mutating permission (read-only where granted),
and only Super Admin reaches user/role administration. Every role×permission
cell above was asserted exactly via `/me` and `/roles` in tests.

## Invariants (service-enforced, tested)

- Actor identity comes from the session row only; client-supplied ids/roles
  in bodies are ignored (spoof test).
- No administrator can change their own roles or deactivate themselves.
- The last active Super Admin cannot be demoted or deactivated (409).
- Only a Super Admin can grant the Super Admin role (403 otherwise).
- Deactivation revokes all sessions immediately; inactive accounts cannot
  log in (generic 401).
- Every denial on a permission-checked endpoint is audited (`access_denied`).
