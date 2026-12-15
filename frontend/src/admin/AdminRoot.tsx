// Phase 4.7/4.8 /admin entry: session gate + login, then the dashboard shell.
//
// States: checking session -> login | dashboard | session expired -> login.
// The backend remains authoritative: this component only renders what
// /api/admin/auth/me returns and never treats frontend state as security.

import { useCallback, useEffect, useState, type FormEvent } from "react";
import AcceptInvitation from "./AcceptInvitation";
import Dashboard from "./Dashboard";
import { adminLogin, adminLogout, fetchAdminMe, type AdminMe } from "./api";

type Phase = "checking" | "anonymous" | "authenticated" | "expired";

export default function AdminRoot() {
  const [phase, setPhase] = useState<Phase>("checking");
  const [me, setMe] = useState<AdminMe | null>(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [signingIn, setSigningIn] = useState(false);

  useEffect(() => {
    let cancelled = false;
    fetchAdminMe()
      .then((fresh) => {
        if (cancelled) return;
        setMe(fresh);
        setPhase("authenticated");
      })
      .catch(() => {
        if (!cancelled) setPhase("anonymous");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function onLogin(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setSigningIn(true);
    try {
      const fresh = await adminLogin(email, password);
      setPassword("");
      setMe(fresh);
      setPhase("authenticated");
      setNotice(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Administrator sign-in failed.");
    } finally {
      setSigningIn(false);
    }
  }

  const onLogout = useCallback(async () => {
    try {
      await adminLogout();
    } catch {
      // Drop local state regardless; the server-side session is the
      // authority and expires independently.
    }
    setMe(null);
    setPhase("anonymous");
    setNotice("You have been signed out.");
  }, []);

  const onRefreshSession = useCallback(() => {
    fetchAdminMe()
      .then((fresh) => {
        setMe(fresh);
        setPhase("authenticated");
      })
      .catch(() => {
        setMe(null);
        setPhase("expired");
        setNotice("Your session has expired. Please sign in again.");
      });
  }, []);

  // Phase 4.14.1: /admin/accept-invitation is public (pre-authentication).
  // It renders regardless of session phase; the backend validates the
  // email/token pair on submit. Placed after all hooks.
  if (window.location.pathname.startsWith("/admin/accept-invitation")) {
    return <AcceptInvitation />;
  }

  if (phase === "checking") {
    return (
      <main className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
        <p className="text-sm text-slate-600">Checking your administrator session…</p>
      </main>
    );
  }

  if (phase === "authenticated" && me) {
    // Phase 4.13: /admin/users, /admin/artifacts and /admin/audit open on
    // the matching dashboard view. The Dashboard re-checks permissions
    // against the session payload and falls back to Overview when the
    // signed-in administrator may not see that area; the backend remains
    // the authority on every request.
    const path = window.location.pathname;
    const initialView = path.startsWith("/admin/users")
      ? "users"
      : path.startsWith("/admin/inventory")
        ? "inventory"
        : path.startsWith("/admin/source-data")
          ? "source-data"
          : path.startsWith("/admin/automation")
            ? "automation"
            : path.startsWith("/admin/identity-verification")
              ? "identity-verification"
              : path.startsWith("/admin/review")
                ? "medicine-review"
                : path.startsWith("/admin/artifacts")
                  ? "artifacts"
                  : path.startsWith("/admin/audit")
                    ? "audit"
                    : undefined;
    return (
      <Dashboard
        me={me}
        onLogout={onLogout}
        onRefreshSession={onRefreshSession}
        initialView={initialView}
      />
    );
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-50 px-4 py-10">
      <section className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-8 shadow-sm">
        <p className="text-xs font-semibold tracking-widest text-teal-700 uppercase">MediMind AI</p>
        <h1 className="mt-2 text-2xl font-bold text-slate-900">Administrator sign in</h1>
        <p className="mt-2 text-sm text-slate-600">
          Restricted area for medicine data reviewers and administrators.
          Accounts are provisioned by invitation only.
        </p>
        {(notice || error) && (
          <p
            role={error ? "alert" : "status"}
            className={
              error
                ? "mt-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
                : "mt-4 rounded-lg border border-teal-200 bg-teal-50 px-4 py-3 text-sm text-teal-900"
            }
          >
            {error ?? notice}
          </p>
        )}
        <form onSubmit={onLogin} className="mt-6 space-y-4">
          <label className="block">
            <span className="text-sm font-medium text-slate-800">Email address</span>
            <input
              type="email"
              required
              autoComplete="username"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none"
            />
          </label>
          <label className="block">
            <span className="text-sm font-medium text-slate-800">Password</span>
            <input
              type="password"
              required
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none"
            />
          </label>
          <button
            type="submit"
            disabled={signingIn}
            className="w-full rounded-lg bg-teal-700 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-teal-800 disabled:opacity-60"
          >
            {signingIn ? "Signing in…" : "Sign in"}
          </button>
        </form>
        <p className="mt-4 text-sm">
          <a
            href="/admin/accept-invitation"
            className="font-medium text-teal-700 underline hover:text-teal-800"
          >
            Don’t have an account? Accept an invitation
          </a>
        </p>
        <p className="mt-4 text-xs text-slate-500">
          If this is a medical emergency, call 112 (India) or go to the nearest hospital now.
        </p>
      </section>
    </main>
  );
}
