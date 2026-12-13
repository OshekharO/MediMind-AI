# Phase 4.14.1 — Manual Admin Invitation Acceptance

**Verdict: PASS (local implementation and verification complete; production untouched)**

Local-only phase. No production invitation was accepted or created, no
production user/role was modified, no migration was applied, nothing was
deployed, and nothing was committed or pushed. The existing production
invitation remains untouched; deploying this change is a separate gate.

## 1. Implementation

### Backend — reuse of the Phase 4.7 acceptance endpoint (extended, not duplicated)

Endpoint unchanged: `POST /api/admin/auth/accept-invitation`
(`backend/app/admin/router.py`), Origin-validated, no session required.
Two surgical extensions in `backend/app/admin/service.py` /
`router.py`:

1. **Email is now part of the contract.**
   `AcceptInvitationRequest` gained a required `email` field (max 254).
   `AdminAuthService.accept_invitation(..., email=...)` looks the invitation
   up by SHA-256 token hash, then verifies
   `normalize_email(email) == invitation.email` before anything else. A
   missing email is a 422 validation error; a mismatched email is a 401
   failure that does **not** consume the invitation.
2. **Distinct safe failure classes** (401, fixed message strings, audit
   reason codes — never the raw token or password):
   - `Invalid invitation token.`
   - `The email address does not match this invitation.`
   - `This invitation has expired.`
   - `This invitation has been revoked.`
   - `This invitation has already been used.`
   - `An account with this email already exists.`
   - `This invitation is not valid.` (empty or unknown assigned role)
   Precedence after token lookup: email match → already used → revoked →
   expired → password policy (422 with the existing policy messages) →
   existing-account → role existence. All failures write the existing
   append-only `invitation_acceptance_failed` audit event with a
   machine-readable reason code only.

Unchanged and reused as-is: token generation/hashing
(`secrets.token_urlsafe(32)` + SHA-256 at rest), single-use consumption
(`consumed_at`/`consumed_by` set in the same transaction as account +
role inserts), Argon2id password hashing (`Type.ID`, existing
`validate_password` policy: ≥12 chars, ≤128, letter + digit, blocklist,
not equal to the email local part — now also checked against the
invitation email), opaque server-side sessions (acceptance sets **no**
cookie — verified by test — the invitee logs in normally afterwards),
Origin validation, and the generic login failure (account enumeration via
login remains closed). No JWT, Supabase Auth, email delivery, magic links,
or external providers were introduced.

### Frontend

- **Login link** (`frontend/src/admin/AdminRoot.tsx`): beneath the existing
  sign-in form, “Don’t have an account? Accept an invitation” →
  `/admin/accept-invitation`. Login behavior otherwise unchanged.
- **Routing:** `AdminRoot` renders the new public page for any
  `/admin/accept-invitation` path regardless of session phase (placed
  after all hooks); every other `/admin*` path keeps the existing
  session-gated shell. The public chatbot is untouched.
- **Acceptance page** (`frontend/src/admin/AcceptInvitation.tsx`, new):
  title “Accept Admin Invitation”; fields Email address, Invitation token,
  New password, Confirm password; per-field Show/Hide visibility toggles
  (button outside the label, input labelled via `aria-labelledby` —
  Playwright caught and this fixed a strict-mode/a11y ambiguity);
  password-requirements hint mirroring backend policy; explanation that an
  invitation must already have been created by an administrator and that no
  email is sent; “Back to admin sign-in” link. Client-side validation:
  token present, passwords match. On success the token/password state is
  cleared, a success panel confirms activation, shows the assigned
  role(s) returned by the API, states the user is not signed in yet, and
  links back to `/admin`. Backend 401/422 detail messages are displayed
  verbatim (expired/revoked/used/mismatch/policy); fetch failures show
  “Could not reach the server…”. No token is placed in any URL, storage,
  or log.
- **API client** (`frontend/src/admin/api.ts`): new `acceptInvitation()`
  helper over the existing `adminFetch`; surfaces the backend `detail`
  string on failure, configured-server wording on 503. Nothing is stored.
- **Invitation creation display** (`frontend/src/admin/UsersView.tsx`):
  the existing one-time token panel (shown once, component state only,
  “No email is sent” notice, formatted expiry, Hide action) now also shows
  the **assigned role(s)** (captured at create, or from the invitation row
  at resend) and a **Copy token** button (clipboard API with textarea
  fallback, transient “Copied” label; clipboard content is the operator’s
  manual delivery channel, as before).

## 2. Tests

### Backend (disposable PostgreSQL only)

New `backend/tests/test_admin_invitation_acceptance_api.py` (11 tests):
valid acceptance assigning both invited roles + no session cookie +
login works; invalid token (401, fixed message, token not echoed);
wrong email (401 mismatch, invitation still usable afterwards); expired
(401); revoked via the Phase 4.13 revoke endpoint (401); reuse and
duplicate submission (401 “already been used”, no duplicate account);
weak passwords — too short, blocklisted (`password1234`), and
email-local-part-equal — each 422 without consuming the invitation;
missing `email` field → 422; corrupted role list on the invitation row →
401 “not valid”, no account; cross-origin submission → 403; and an
audit-trail sweep proving neither the raw token, its hash, nor either
password appears in any audit field.

The new required `email` field was added to all 14 pre-existing
accept-invitation call sites across 7 test files
(`test_admin_auth_api.py`, `test_admin_users_api.py`,
`test_admin_artifacts_api.py`, `test_admin_artifact_lifecycle_api.py`,
`test_admin_artifacts_phase413_api.py`, `test_admin_review_api.py`,
`test_admin_review_sync.py`, `test_admin_sources_api.py` helpers).

Results (env-gated, disposable container, run in batches):

- Acceptance + users + auth: **41 passed**.
- Artifacts + lifecycle + review + sources + review-sync: **53 passed**.
- Phase 4.13 artifacts alone: **5 passed**.
- Full backend without DB env: **396 passed, 114 skipped** (skipped =
  env-gated suites; 103 prior + 11 new).

Known pre-existing batching limitation (unchanged by this phase): running
`test_admin_artifacts_phase413_api.py` in the same process *before*
`test_admin_review_api.py` makes `test_sources_registry_readonly` fail
(expected 22 sources, sees 1) because that suite’s `clean` fixture
truncates `public.sources` via cascade and reseeds only `pib_pmbjp`.
The review suite passes alone (19 passed) and in the prior batch order
above; this fixture interaction predates Phase 4.14.1 and was not
modified.

### Frontend

- `npm run lint`: exit 0 (8 pre-existing `set-state-in-effect` warnings
  in Dashboard/Users/Artifacts/Audit views; none in the new component).
- `npm run build`: PASS (`index-B9VV3ej8.js`, 337.47 kB, gzip 92.26 kB).
- `npm run test:e2e`: **18/18 passed**, including 5 new specs in
  `frontend/e2e/admin.spec.ts`: login→acceptance navigation + deep-route
  render; confirm-password validation + visibility toggles; backend
  failure-class message surfacing (route-intercepted, since the hermetic
  Playwright backend has no admin DB); network-failure message; success
  flow asserting the assigned role is shown, the token is cleared from
  the page, and return-to-sign-in works. The request payload’s `email`
  and `token` fields are asserted in the intercepted call.

Disposable containers were stopped after verification.

## 3. Limitations and deployment notes

- Failure-class messages are distinct by design (per spec §7): a caller
  must already possess the valid token to learn anything beyond “invalid
  token”, and login enumeration remains generic. Audit reasons are codes
  only.
- The acceptance page collects exactly the specified fields; `display_name`
  remains optional in the API and is left unset by this UI (account shows
  by email; Super Admin can set a display name later via profile edit).
- Compatibility: the new frontend sends `email`, which the currently
  deployed (pre-4.14.1) backend ignores as an unknown field — so this
  frontend is safe to deploy before the backend — while the new backend
  requires `email`, which only this new UI (or API callers) will send.
  A coordinated backend+frontend deployment is still the recommended
  sequence when separately approved.
- Invitations remain manually delivered: the token is shown once to the
  creating Super Admin (now with copy action), stored only as a hash, and
  no email/link is generated. Generalizing `resend` past one pending
  invitation per email remains pre-existing behavior.

## 4. Explicitly not performed

Accepting or creating any production invitation; production logins; user or
role modification; migrations; deploys; environment changes; commits;
pushes. `git status` shows only local Phase 4.14.1 files (modified backend/
frontend/tests, new acceptance page/tests, this report) plus the two
untracked Phase 4.14 reports.

**Stopping after local verification. Production deployment of Phase 4.14.1
awaiting separate approval (Gate B/C from Phase 4.14 remain separate).**

## 5. Addendum — Evidence & Storage UI polish (same local session)

Two operator-reported display issues in `/admin/artifacts` were fixed locally
in `frontend/src/admin/ArtifactsView.tsx`:

- **Overview card overflow:** breakdown cards (By status / lifecycle /
  jurisdiction / MIME type) rendered long strings such as
  `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet: 1` as
  large bold card values that overflowed their grid cells. The `Stat`
  component now supports a `small` mode (14px semibold, `overflow-wrap:
  anywhere`, `min-w-0` card) used by all breakdown cards, 11px detail text,
  and shortened MIME labels (`PDF`, `XLSX`, `CSV`, `JSON`, `Text`) with the
  full unabbreviated breakdown preserved in the `title` tooltip.
- **Upload dropzone:** the bare file input in “Upload evidence document” is
  now a dashed drag-and-drop zone (drag-active highlighting, click or
  Enter/Space to choose, upload icon, selected filename + size shown,
  click-again-to-change). Dropped files are transferred onto the same
  uncontrolled file input via `DataTransfer`, so `submitUpload` and the
  XHR progress flow are unchanged; the selection display resets after a
  successful upload. The now-hidden input drops its `required` attribute
  (unfocusable-control validation); the existing submit-time
  “Choose a file to upload.” check covers the empty case.

Re-verified after the polish: `npm run build` PASS
(`index-D5yk6KcH.js`, 339.88 kB), `npm run lint` exit 0 (same 8 pre-existing
warnings), Playwright **18/18 passed**. No backend, migration, or deployment
change involved.

## 6. Addendum 2 — Audit pagination polish (same local session)

- **Users & Admins → Recent audit activity: 5 per page.** The user-detail
  endpoint now accepts `audit_limit`/`audit_offset` query parameters
  (clamped 1–100, offset ≥0, stable `created_at desc, id desc` ordering),
  returns `recent_audit_total`, and defaults to the previous behaviour
  (20 rows). The detail panel pages at 5 rows with Previous/Next and a
  “Showing X–Y of Z” label; paging reloads do not clobber in-progress
  role/display-name edits, and the page resets when a different user is
  selected.
- **Audit Logs view: 7 per page.** `PAGE_SIZE` changed 50 → 7; the existing
  Previous/Next controls (enabled by page fullness) work unchanged.
- Coverage: new `test_user_detail_recent_audit_pagination` (disjoint pages,
  total, default compatibility, clamping). Re-verified: users + acceptance
  env-gated suites **20 passed**; full backend **396 passed, 115 skipped**;
  frontend build PASS (`index-e00lSK_j.js`, 340.96 kB), lint exit 0,
  Playwright **18/18**. Local only; nothing deployed.
