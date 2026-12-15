// Phase 4.13 Users & Admins view (admin.users.manage area).
//
// The backend is authoritative for every action here: self-modification
// and last-Super-Admin guards, role validation, and session revocation
// are all enforced server-side. Invitation tokens are shown exactly
// once after create/resend, held only in component state, and are
// operator-delivered -- this UI never claims an email was sent.
import { useCallback, useEffect, useState } from "react";
import {
  createInvitation,
  deactivateUser,
  fetchInvitations,
  fetchRoles,
  fetchUserDetail,
  fetchUsers,
  formatDateTime,
  reactivateUser,
  resendInvitation,
  revokeInvitation,
  revokeUserSessions,
  setUserRoles,
  updateUserProfile,
  type AdminMe,
  type AdminUser,
  type AdminUserDetail,
  type InvitationEntry,
} from "./api";

const PAGE_SIZE = 20;
const AUDIT_PAGE_SIZE = 5;

function fmtDate(value: string | null | undefined): string {
  return formatDateTime(value);
}

export default function UsersView({ me }: { me: AdminMe }) {
  const [users, setUsers] = useState<AdminUser[] | null>(null);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [roleFilter, setRoleFilter] = useState("");
  const [roleNames, setRoleNames] = useState<string[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<AdminUserDetail | null>(null);
  const [auditOffset, setAuditOffset] = useState(0);
  const [confirmAction, setConfirmAction] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [oneTimeToken, setOneTimeToken] = useState<{ label: string; token: string; expires: string; roles: string[] } | null>(null);
  const [tokenCopied, setTokenCopied] = useState(false);

  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRoles, setInviteRoles] = useState<string[]>([]);
  const [editRoles, setEditRoles] = useState<string[]>([]);
  const [displayName, setDisplayName] = useState("");
  const [reason, setReason] = useState("");

  const [invitations, setInvitations] = useState<InvitationEntry[] | null>(null);
  const [invStatus, setInvStatus] = useState("");

  const loadUsers = useCallback(() => {
    setError(null);
    fetchUsers({
      ...(search ? { search } : {}),
      ...(statusFilter ? { status: statusFilter } : {}),
      ...(roleFilter ? { role: roleFilter } : {}),
      limit: PAGE_SIZE,
      offset,
    })
      .then((res) => {
        setUsers(res.users);
        setTotal(res.total);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load administrators."));
  }, [search, statusFilter, roleFilter, offset]);

  const loadInvitations = useCallback(() => {
    fetchInvitations({ ...(invStatus ? { status: invStatus } : {}), limit: 50 })
      .then((res) => setInvitations(res.invitations))
      .catch(() => setInvitations([]));
  }, [invStatus]);

  useEffect(() => { loadUsers(); }, [loadUsers]);
  useEffect(() => { loadInvitations(); }, [loadInvitations]);
  useEffect(() => {
    fetchRoles()
      .then((res) => setRoleNames(res.roles.map((r) => r.role)))
      .catch(() => setRoleNames([]));
  }, []);

  const loadDetail = useCallback((id: string, offset: number, resetForm: boolean) => {
    fetchUserDetail(id, { auditLimit: AUDIT_PAGE_SIZE, auditOffset: offset })
      .then((fresh) => {
        setDetail(fresh);
        if (resetForm) {
          setEditRoles(fresh.roles);
          setDisplayName(fresh.display_name ?? "");
        }
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load administrator."));
  }, []);

  useEffect(() => {
    if (selectedId) {
      setAuditOffset(0);
      loadDetail(selectedId, 0, true);
    } else setDetail(null);
  }, [selectedId, loadDetail]);

  async function act(label: string, fn: () => Promise<unknown>, after?: () => void) {
    setBusy(true);
    setNotice(null);
    setError(null);
    try {
      await fn();
      setNotice(`${label} completed.`);
      setConfirmAction(null);
      loadUsers();
      loadInvitations();
      if (selectedId) loadDetail(selectedId, auditOffset, true);
      after?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : `${label} failed.`);
    } finally {
      setBusy(false);
    }
  }

  // Role dropdowns assign a single role; submitted as a one-element array
  // so the invitation / role-update APIs are unchanged.
  function selectRole(setList: (next: string[]) => void, role: string) {
    setList(role ? [role] : []);
  }

  // Copy the one-time token for manual delivery. The token stays only in
  // component state; nothing is persisted to storage or logs.
  async function copyToken(token: string) {
    try {
      await navigator.clipboard.writeText(token);
      setTokenCopied(true);
      return;
    } catch {
      const ta = document.createElement("textarea");
      ta.value = token;
      document.body.appendChild(ta);
      ta.select();
      try {
        document.execCommand("copy");
        setTokenCopied(true);
      } catch {
        setTokenCopied(false);
      }
      ta.remove();
    }
  }

  const isSelf = detail ? detail.id === me.user.id : false;

  return (
    <div>
      <h1 className="text-xl font-bold text-slate-900">Users &amp; Admins</h1>
      <p className="mt-1 text-sm text-slate-600">
        Administrator accounts, roles, sessions and invitations. Changes are recorded
        against your session; the safeguards (no self-demotion/deactivation, last
        active Super Admin protection) are enforced by the backend.
      </p>

      {oneTimeToken && (
        <div className="mt-4 rounded-2xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950">
          <p className="font-semibold">{oneTimeToken.label} — shown once, deliver it yourself to the invitee.</p>
          <p className="mt-1 break-all font-mono text-xs">{oneTimeToken.token}</p>
          {oneTimeToken.roles.length > 0 && (
            <p className="mt-1 text-xs">Assigned role{oneTimeToken.roles.length > 1 ? "s" : ""}: {oneTimeToken.roles.join(", ")}</p>
          )}
          <p className="mt-1 text-xs">Expires {fmtDate(oneTimeToken.expires)}. No email is sent by MediMind; only the hash is stored server-side.</p>
          <div className="mt-2 flex flex-wrap gap-2">
            <button type="button" onClick={() => void copyToken(oneTimeToken.token)}
              className="rounded-lg border border-amber-300 bg-white px-3 py-1.5 text-xs font-medium text-amber-900 hover:bg-amber-100">
              {tokenCopied ? "Copied" : "Copy token"}
            </button>
            <button type="button" onClick={() => { setOneTimeToken(null); setTokenCopied(false); }}
              className="rounded-lg border border-amber-300 bg-white px-3 py-1.5 text-xs font-medium text-amber-900 hover:bg-amber-100">
              Hide token
            </button>
          </div>
        </div>
      )}
      {notice && <p role="status" className="mt-3 rounded-lg border border-teal-200 bg-teal-50 px-4 py-3 text-sm text-teal-900">{notice}</p>}
      {error && <p role="alert" className="mt-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">{error}</p>}

      <section className="mt-5 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="text-sm font-semibold text-slate-900">Invite administrator</h2>
        <p className="mt-1 text-xs text-slate-500">The invitee accepts with their own password. Resending or revoking is managed below.</p>
        <form
          className="mt-3 flex flex-wrap items-end gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            act("Invitation created", async () => {
              const res = await createInvitation({ email: inviteEmail.trim(), roles: inviteRoles });
              setOneTimeToken({ label: `Invitation for ${res.email}`, token: res.invitation_token, expires: res.expires_at, roles: [...inviteRoles] });
              setTokenCopied(false);
              setInviteEmail("");
              setInviteRoles([]);
            });
          }}
        >
          <label className="block">
            <span className="text-xs font-medium text-slate-600">Email</span>
            <input type="email" required value={inviteEmail} onChange={(e) => setInviteEmail(e.target.value)}
              className="mt-1 block w-64 rounded-lg border border-slate-300 px-3 py-2 text-sm" />
          </label>
          <label className="block">
            <span className="text-xs font-medium text-slate-600">Role</span>
            <select
              aria-label="Invite role"
              required
              value={inviteRoles[0] ?? ""}
              onChange={(e) => selectRole(setInviteRoles, e.target.value)}
              className="mt-1 block min-h-[44px] w-64 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none"
            >
              <option value="">Select a role</option>
              {roleNames.map((role) => (
                <option key={role} value={role}>{role}</option>
              ))}
            </select>
          </label>
          <button type="submit" disabled={busy || !inviteEmail.trim() || inviteRoles.length === 0}
            className="rounded-lg bg-teal-700 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-800 disabled:opacity-50">
            Create invitation
          </button>
        </form>
      </section>

      <form
        className="mt-5 flex flex-wrap gap-2"
        onSubmit={(e) => { e.preventDefault(); setOffset(0); setSearch(searchInput.trim()); if (search === searchInput.trim()) loadUsers(); }}
      >
        <label className="sr-only" htmlFor="users-search">Search administrators</label>
        <input id="users-search" value={searchInput} onChange={(e) => setSearchInput(e.target.value)}
          placeholder="Search email or display name…"
          className="min-w-56 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none" />
        <select aria-label="Status filter" value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setOffset(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm">
          <option value="">All statuses</option>
          <option value="active">Active</option>
          <option value="inactive">Deactivated</option>
        </select>
        <select aria-label="Role filter" value={roleFilter} onChange={(e) => { setRoleFilter(e.target.value); setOffset(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm">
          <option value="">All roles</option>
          {roleNames.map((role) => <option key={role} value={role}>{role}</option>)}
        </select>
        <button type="submit" className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700">Search</button>
      </form>

      <div className="mt-4">
        {users === null && <p className="rounded-lg border border-slate-200 bg-white px-4 py-6 text-sm text-slate-600">Loading administrators…</p>}
        {users !== null && users.length === 0 && <p className="rounded-lg border border-slate-200 bg-white px-4 py-6 text-sm text-slate-600">No administrators match.</p>}
        {users !== null && users.length > 0 && (
          <>
            <p className="mb-2 text-xs text-slate-500">{total} administrator(s) · showing {users.length}</p>
            <ul className="divide-y divide-slate-200 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
              {users.map((u) => (
                <li key={u.id}>
                  <button type="button" onClick={() => { setSelectedId(u.id); setConfirmAction(null); setReason(""); }}
                    aria-current={selectedId === u.id ? "true" : undefined}
                    className="flex w-full flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3 text-left hover:bg-teal-50">
                    <span className="text-sm font-medium text-slate-900">{u.display_name ?? u.email}</span>
                    <span className="text-xs text-slate-500">{u.email}</span>
                    <span className={u.is_active
                      ? "rounded-full bg-teal-100 px-2 py-0.5 text-xs font-medium text-teal-900"
                      : "rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600"}>
                      {u.is_active ? "active" : "deactivated"}
                    </span>
                    <span className="text-xs text-slate-500">{u.roles.join(", ") || "no roles"}</span>
                    <span className="ml-auto text-xs text-slate-400">
                      last login {fmtDate(u.last_login_at)} · {u.active_session_count} active session(s)
                    </span>
                  </button>
                </li>
              ))}
            </ul>
            <div className="mt-3 flex gap-2">
              <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 disabled:opacity-40">Previous</button>
              <button type="button" disabled={offset + users.length >= total} onClick={() => setOffset(offset + PAGE_SIZE)}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 disabled:opacity-40">Next</button>
            </div>
          </>
        )}
      </div>

      {detail && (
        <section className="mt-5 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-sm font-semibold text-slate-900">
            {detail.display_name ?? detail.email}
            {isSelf ? <span className="ml-2 rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600">you</span> : null}
          </h2>
          <dl className="mt-3 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
            <div><dt className="text-slate-500">Email</dt><dd className="break-all text-slate-900">{detail.email}</dd></div>
            <div><dt className="text-slate-500">Status</dt><dd className="text-slate-900">{detail.is_active ? "active" : `deactivated ${fmtDate(detail.deactivated_at)}`}</dd></div>
            <div><dt className="text-slate-500">Created</dt><dd className="text-slate-900">{fmtDate(detail.created_at)}</dd></div>
            <div><dt className="text-slate-500">Last login</dt><dd className="text-slate-900">{fmtDate(detail.last_login_at)}</dd></div>
            <div><dt className="text-slate-500">Last activity</dt><dd className="text-slate-900">{fmtDate(detail.last_activity_at)}</dd></div>
            <div><dt className="text-slate-500">Active sessions</dt><dd className="text-slate-900">{detail.active_session_count}</dd></div>
            <div><dt className="text-slate-500">Password changed</dt><dd className="text-slate-900">{fmtDate(detail.password_changed_at)}</dd></div>
            <div><dt className="text-slate-500">Roles</dt><dd className="text-slate-900">{detail.roles.join(", ") || "—"}</dd></div>
          </dl>

          <label className="mt-4 block max-w-md">
            <span className="text-xs font-medium text-slate-600">Display name</span>
            <input value={displayName} onChange={(e) => setDisplayName(e.target.value)} maxLength={120}
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" />
          </label>
          <button type="button" disabled={busy}
            onClick={() => act("Profile updated", () => updateUserProfile(detail.id, displayName.trim() || null))}
            className="mt-2 rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50">
            Save display name
          </button>

          <div className="mt-5">
            <label htmlFor="edit-user-role" className="text-xs font-medium text-slate-600">Role</label>
            {isSelf && <p className="mt-1 text-xs text-slate-500">You cannot change your own roles (enforced server-side).</p>}
            {detail.roles.length > 1 && (
              <p className="mt-1 max-w-md text-xs text-slate-500">
                Currently assigned: {detail.roles.join(", ")}. Saving assigns only the selected role.
              </p>
            )}
            <select
              id="edit-user-role"
              aria-label="Edit user role"
              disabled={isSelf}
              value={editRoles[0] ?? ""}
              onChange={(e) => selectRole(setEditRoles, e.target.value)}
              className="mt-1 block min-h-[44px] w-full max-w-md rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none disabled:opacity-50"
            >
              <option value="">Select a role</option>
              {roleNames.map((role) => (
                <option key={role} value={role}>{role}</option>
              ))}
            </select>
            <button type="button" disabled={busy || isSelf || editRoles.length === 0}
              onClick={() => act("Roles updated", () => setUserRoles(detail.id, editRoles))}
              className="mt-2 rounded-lg bg-teal-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-800 disabled:opacity-50">
              Save role
            </button>
          </div>

          <label className="mt-5 block max-w-md">
            <span className="text-xs font-medium text-slate-600">Reason for sensitive actions (recorded in audit)</span>
            <input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500}
              placeholder="e.g. account no longer needed"
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" />
          </label>

          <div className="mt-4 flex flex-wrap gap-2">
            {detail.is_active ? (
              confirmAction === `deactivate:${detail.id}` ? (
                <>
                  <button type="button" disabled={busy} onClick={() => act("Administrator deactivated", () => deactivateUser(detail.id))}
                    className="rounded-lg bg-red-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-red-800 disabled:opacity-50">
                    Confirm deactivation
                  </button>
                  <button type="button" onClick={() => setConfirmAction(null)}
                    className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700">Cancel</button>
                </>
              ) : (
                <button type="button" disabled={isSelf} title={isSelf ? "You cannot deactivate yourself" : undefined}
                  onClick={() => setConfirmAction(`deactivate:${detail.id}`)}
                  className="rounded-lg border border-red-300 px-3 py-1.5 text-xs font-medium text-red-800 hover:bg-red-50 disabled:opacity-40">
                  Deactivate…
                </button>
              )
            ) : (
              confirmAction === `reactivate:${detail.id}` ? (
                <>
                  <button type="button" disabled={busy} onClick={() => act("Administrator reactivated", () => reactivateUser(detail.id, reason.trim() || undefined))}
                    className="rounded-lg bg-teal-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-800 disabled:opacity-50">
                    Confirm reactivation
                  </button>
                  <button type="button" onClick={() => setConfirmAction(null)}
                    className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700">Cancel</button>
                </>
              ) : (
                <button type="button" onClick={() => setConfirmAction(`reactivate:${detail.id}`)}
                  className="rounded-lg border border-teal-300 px-3 py-1.5 text-xs font-medium text-teal-900 hover:bg-teal-50">
                  Reactivate…
                </button>
              )
            )}
            {confirmAction === `revoke:${detail.id}` ? (
              <>
                <button type="button" disabled={busy} onClick={() => act("Sessions revoked", () => revokeUserSessions(detail.id, reason.trim() || undefined))}
                  className="rounded-lg bg-red-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-red-800 disabled:opacity-50">
                  Confirm session revocation
                </button>
                <button type="button" onClick={() => setConfirmAction(null)}
                  className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700">Cancel</button>
              </>
            ) : (
              <button type="button" onClick={() => setConfirmAction(`revoke:${detail.id}`)}
                className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100">
                Revoke sessions…
              </button>
            )}
          </div>

          {detail.invitations.length > 0 && (
            <div className="mt-5">
              <h3 className="text-sm font-semibold text-slate-900">Invitations for this email</h3>
              <ul className="mt-2 space-y-1 text-sm text-slate-700">
                {detail.invitations.map((inv) => (
                  <li key={inv.id} className="flex flex-wrap gap-x-3 gap-y-1 rounded-lg bg-slate-50 px-3 py-2">
                    <span className="font-medium">{inv.status}</span>
                    <span>{inv.role_names.join(", ")}</span>
                    <span className="text-slate-500">expires {fmtDate(inv.expires_at)}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {detail.recent_audit.length > 0 && (
            <div className="mt-5">
              <h3 className="text-sm font-semibold text-slate-900">Recent audit activity</h3>
              <ul className="mt-2 space-y-1 text-sm text-slate-700">
                {detail.recent_audit.map((row) => (
                  <li key={row.id} className="rounded-lg bg-slate-50 px-3 py-2">
                    <span className="font-medium text-slate-900">{row.event_type}</span>{" "}
                    <span className="text-slate-500">{row.outcome} · {fmtDate(row.created_at)}</span>
                    {row.reason ? <span className="block text-slate-600">{row.reason}</span> : null}
                  </li>
                ))}
              </ul>
              {(detail.recent_audit_total ?? detail.recent_audit.length) > AUDIT_PAGE_SIZE && (
                <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-slate-600">
                  <button
                    type="button"
                    disabled={auditOffset <= 0 || busy}
                    onClick={() => {
                      const next = Math.max(0, auditOffset - AUDIT_PAGE_SIZE);
                      setAuditOffset(next);
                      loadDetail(detail.id, next, false);
                    }}
                    className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-700 disabled:opacity-40"
                  >
                    Previous
                  </button>
                  <span>
                    Showing {auditOffset + 1}–{auditOffset + detail.recent_audit.length} of {detail.recent_audit_total ?? detail.recent_audit.length}
                  </span>
                  <button
                    type="button"
                    disabled={busy || auditOffset + AUDIT_PAGE_SIZE >= (detail.recent_audit_total ?? 0)}
                    onClick={() => {
                      const next = auditOffset + AUDIT_PAGE_SIZE;
                      setAuditOffset(next);
                      loadDetail(detail.id, next, false);
                    }}
                    className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-700 disabled:opacity-40"
                  >
                    Next
                  </button>
                </div>
              )}
            </div>
          )}
        </section>
      )}

      <section className="mt-5 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-sm font-semibold text-slate-900">Invitations</h2>
          <select aria-label="Invitation status filter" value={invStatus} onChange={(e) => setInvStatus(e.target.value)}
            className="rounded-lg border border-slate-300 px-2 py-1.5 text-sm">
            <option value="">All invitations</option>
            <option value="pending">Pending</option>
            <option value="consumed">Consumed</option>
            <option value="revoked">Revoked</option>
            <option value="expired">Expired</option>
          </select>
        </div>
        {invitations === null && <p className="mt-3 text-sm text-slate-600">Loading invitations…</p>}
        {invitations !== null && invitations.length === 0 && <p className="mt-3 text-sm text-slate-600">No invitations.</p>}
        {invitations !== null && invitations.length > 0 && (
          <ul className="mt-3 divide-y divide-slate-100 text-sm">
            {invitations.map((inv) => (
              <li key={inv.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
                <span className="font-medium text-slate-900">{inv.email}</span>
                <span className={inv.status === "pending"
                  ? "rounded-full bg-teal-100 px-2 py-0.5 text-xs font-medium text-teal-900"
                  : "rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600"}>{inv.status}</span>
                <span className="text-slate-600">{inv.role_names.join(", ")}</span>
                <span className="text-xs text-slate-400">expires {fmtDate(inv.expires_at)}</span>
                <span className="ml-auto flex gap-2">
                  {inv.status !== "consumed" && (
                    <button type="button" disabled={busy}
                      onClick={() => act("Invitation resent", async () => {
                        const res = await resendInvitation(inv.id);
                        setOneTimeToken({ label: `New invitation for ${res.email} (previous token invalidated)`, token: res.invitation_token, expires: res.expires_at, roles: [...inv.role_names] });
                        setTokenCopied(false);
                      })}
                      className="rounded-lg border border-slate-300 px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50">
                      Resend
                    </button>
                  )}
                  {inv.status === "pending" && (
                    confirmAction === `invrevoke:${inv.id}` ? (
                      <button type="button" disabled={busy} onClick={() => act("Invitation revoked", () => revokeInvitation(inv.id))}
                        className="rounded-lg bg-red-700 px-2 py-1 text-xs font-semibold text-white hover:bg-red-800 disabled:opacity-50">
                        Confirm revoke
                      </button>
                    ) : (
                      <button type="button" onClick={() => setConfirmAction(`invrevoke:${inv.id}`)}
                        className="rounded-lg border border-red-300 px-2 py-1 text-xs font-medium text-red-800 hover:bg-red-50">
                        Revoke…
                      </button>
                    )
                  )}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
