# Phase 4.7 — Security Review

Date: 2026-12-12. Scope: custom admin auth/RBAC implementation vs §1–§6 of
the Phase 4.7 brief. Verdict: requirements implemented as specified, with the
documented limitations below. No requirement was weakened to fit the design.

## Requirement-by-requirement assessment

| Requirement | Implementation | Evidence |
| --- | --- | --- |
| No JWT/Supabase Auth/OAuth/bearer/public registration | Cookie-only opaque sessions; no registration endpoint exists | Route inventory (13 admin routes, none public-register); integration tests |
| Argon2id, never plaintext | `argon2-cffi` Type.ID, m=65536 t=3 p=4; rehash-on-login | Unit tests (prefix `$argon2id$`, salt uniqueness) |
| Secure random session ids, hash-only storage | `secrets.token_urlsafe(32)`; SHA-256 at rest (unique index) | Security unit tests; DB inspection in integration tests |
| HttpOnly / Secure(prod) / SameSite / path=/api/admin / expiry | Config-derived flags; production validation rejects insecure cookie & `SameSite=none` without Secure; idle 30m sliding + absolute 12h | Config tests; idle/absolute expiry integration tests |
| Revocation + rotation + logout invalidation | Login revokes presented session; logout/password-change/reset/deactivation revoke appropriately | Rotation, logout, change-password, reset, deactivation tests |
| No tokens in URLs/logs/localStorage | Cookie/header only; audit stores hashes/fingerprints; frontend keeps CSRF in memory | Audit-hygiene test asserts secrets absent from audit rows |
| Expired/revoked/malformed rejected | Length guard + hash lookup + revoked/expired/inactive checks | Malformed-cookie and expiry tests |
| CSRF synchronizer + Origin validation | Per-session hashed token, `X-CSRF-Token`, `/me` rotation; Origin/Referer allow-list ahead of token check; SameSite never sole defense | Missing/wrong-token and evil-origin tests (403 + `csrf_failed` audit) |
| Rate limiting | ≥5 failures/15 min (email-hash or IP-hash, DB audit counts) → generic 401 | Lockout integration test |
| Enumeration resistance | Single generic message for all failure causes; dummy Argon2id verify on unknown/locked/inactive paths | Identical-response test (status + body byte-equal) |
| Password policy | 12–128 chars, letter+digit, blocklist, ≠ email | Parametrized unit tests |
| Controlled provisioning, hashed one-time invitations, short TTL, consumed marking, audit | Super-Admin-only create; 48 h; single-use; reuse + expiry tests | Invitation lifecycle tests |
| Bootstrap safety | Explicit flag + env password + refuse-if-Super-Admin-exists; never at startup | CLI refusal smokes (exit 2, no DB contact); service Conflict test |
| RBAC deny-by-default, backend-enforced, actor from session | Permission dependencies on every protected route; client-supplied ids/roles ignored | Spoof test; full role×permission matrix tests |
| No self-privilege-modification; last Super Admin protected | Service guards + 403/409 mapping | Self/last-super tests (API + service level) |
| RLS: anon denied, admins can't self-edit via DB, public policies unchanged | RLS enabled, zero policies on 9 tables; rehearsal probes | Rehearsal `rls-anon-no-access-admin-*` PASS; count 60/60 |
| Audit coverage, no secrets, append-only | 14 event types incl. denied attempts; DB trigger blocks UPDATE/DELETE | Audit-trail test incl. trigger probe |

## Operational incident during this phase (transparency)

While smoke-testing, a login POST was sent with the developer `.env`
`DATABASE_URL` (which points at production). It failed on the missing
Phase 4.7 tables **before any write** (the first query, the rate-limit
count, errored read-only). No production data was created or modified, and
no write was attempted afterward. Fixes landed: (1) admin DB failures now
map to a generic 503 scoped to `/api/admin`; (2) integration tests require
an explicit `MEDIMIND_ADMIN_TEST_DATABASE_URL` and skip otherwise;
(3) the suite header warns never to point it at production. Recommendation:
keep disposable-DB env vars distinct from `.env` chains in future work.

## Known limitations (accepted, documented)

1. **No email delivery.** Invitation/reset tokens are returned once to an
   authenticated Super Admin for operator-chosen delivery. Self-service
   password reset by email does not exist until a mail provider is
   configured and approved.
2. **CSRF rotation on every `/me`** invalidates other tabs' tokens until
   they refresh — intended for an admin surface; noted for Phase 4.8 UX.
3. **Rate limiting is per-email/per-IP-hash over the audit table** — good
   for this scale; a configured reverse-proxy limiter is still recommended
   in production (Render edge) as defense in depth.
4. **Permission-gated product endpoints don't exist yet** (review decisions,
   claims, publishing, sources). Permissions are seeded and matrix-tested;
   Phase 4.8 must attach them via the same dependencies — do not ship those
   endpoints without `require_permission`.
5. **Argon2id parameters** are library-strong defaults; re-benchmark on
   Render instance size before production (login latency budget).

## Not implemented (by design this phase)

Dashboard UI beyond the auth shell, review/publication APIs, mail sending,
MFA, SSO. None were in scope; none are implied by this foundation.
