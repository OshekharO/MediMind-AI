// Phase 4.14.1 manual invitation acceptance page (/admin/accept-invitation).
//
// The Super Admin creates invitations in /admin/users and shares the email
// + one-time token manually (no email is sent by MediMind). The invitee
// presents that pair here; the backend independently validates token hash,
// email match, expiry, revocation, single use, assigned role, and password
// policy. Acceptance creates the account but does NOT start a session --
// the invitee then signs in normally at /admin. Token and password live
// only in this component's state and are cleared on success.
import { useState, type FormEvent } from "react";
import { acceptInvitation, type AcceptInvitationResult } from "./api";

const inputClass =
  "mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none";

function PasswordField({
  id,
  label,
  value,
  onChange,
  visible,
  onToggle,
  autoComplete,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (next: string) => void;
  visible: boolean;
  onToggle: () => void;
  autoComplete: string;
}) {
  return (
    <div className="block">
      <span id={`${id}-label`} className="text-sm font-medium text-slate-800">{label}</span>
      <span className="mt-1 flex gap-2">
        <input
          id={id}
          aria-labelledby={`${id}-label`}
          type={visible ? "text" : "password"}
          required
          autoComplete={autoComplete}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className="mt-0 w-full min-w-0 flex-1 rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none"
        />
        <button
          type="button"
          aria-label={visible ? `Hide ${label.toLowerCase()}` : `Show ${label.toLowerCase()}`}
          onClick={onToggle}
          className="shrink-0 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          {visible ? "Hide" : "Show"}
        </button>
      </span>
    </div>
  );
}

export default function AcceptInvitation() {
  const [email, setEmail] = useState("");
  const [token, setToken] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<AcceptInvitationResult | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    if (!token.trim()) {
      setError("Enter the invitation token you were given.");
      return;
    }
    if (password !== confirmPassword) {
      setError("Passwords do not match.");
      return;
    }
    setSubmitting(true);
    try {
      const accepted = await acceptInvitation(email.trim(), token.trim(), password);
      setResult(accepted);
      // Never display or retain the token/password after acceptance.
      setToken("");
      setPassword("");
      setConfirmPassword("");
    } catch (err) {
      setError(
        err instanceof TypeError
          ? "Could not reach the server. Check your connection and try again."
          : err instanceof Error
            ? err.message
            : "Invitation could not be accepted.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-50 px-4 py-10">
      <section className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-8 shadow-sm">
        <p className="text-xs font-semibold tracking-widest text-teal-700 uppercase">MediMind AI</p>
        <h1 className="mt-2 text-2xl font-bold text-slate-900">Accept Admin Invitation</h1>

        {result ? (
          <div role="status" className="mt-4">
            <p className="rounded-lg border border-teal-200 bg-teal-50 px-4 py-3 text-sm text-teal-900">
              Invitation accepted successfully. Your administrator account is now active.
            </p>
            {result.roles && result.roles.length > 0 && (
              <p className="mt-3 text-sm text-slate-700">
                Assigned role{result.roles.length > 1 ? "s" : ""}: {result.roles.join(", ")}
              </p>
            )}
            <p className="mt-3 text-sm text-slate-600">
              You are not signed in yet. Go to the sign-in page and log in with your email
              and the password you just created.
            </p>
            <a
              href="/admin"
              className="mt-5 block w-full rounded-lg bg-teal-700 px-4 py-2.5 text-center text-sm font-semibold text-white transition hover:bg-teal-800"
            >
              Back to sign-in
            </a>
          </div>
        ) : (
          <>
            <p className="mt-2 text-sm text-slate-600">
              An administrator must have created an invitation for you first. Enter the
              email address and one-time token you were given, then choose a password.
              No email is sent by MediMind — your administrator shares these details
              directly.
            </p>
            {error && (
              <p
                role="alert"
                className="mt-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
              >
                {error}
              </p>
            )}
            <form onSubmit={onSubmit} className="mt-6 space-y-4">
              <label className="block">
                <span className="text-sm font-medium text-slate-800">Email address</span>
                <input
                  type="email"
                  required
                  autoComplete="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className={inputClass}
                />
              </label>
              <label className="block">
                <span className="text-sm font-medium text-slate-800">Invitation token</span>
                <input
                  type="text"
                  required
                  autoComplete="off"
                  spellCheck={false}
                  value={token}
                  onChange={(e) => setToken(e.target.value)}
                  className={`${inputClass} font-mono text-xs`}
                />
              </label>
              <PasswordField
                id="accept-new-password"
                label="New password"
                value={password}
                onChange={setPassword}
                visible={showPassword}
                onToggle={() => setShowPassword((v) => !v)}
                autoComplete="new-password"
              />
              <PasswordField
                id="accept-confirm-password"
                label="Confirm password"
                value={confirmPassword}
                onChange={setConfirmPassword}
                visible={showConfirmPassword}
                onToggle={() => setShowConfirmPassword((v) => !v)}
                autoComplete="new-password"
              />
              <p className="text-xs text-slate-500">
                Password must be at least 12 characters long, contain a letter and a
                digit, and must not be a commonly used password or match your email name.
              </p>
              <button
                type="submit"
                disabled={submitting}
                className="w-full rounded-lg bg-teal-700 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-teal-800 disabled:opacity-60"
              >
                {submitting ? "Accepting invitation…" : "Accept Invitation"}
              </button>
            </form>
            <p className="mt-4 text-sm">
              <a href="/admin" className="font-medium text-teal-700 underline hover:text-teal-800">
                Back to admin sign-in
              </a>
            </p>
          </>
        )}
        <p className="mt-4 text-xs text-slate-500">
          If this is a medical emergency, call 112 (India) or go to the nearest hospital now.
        </p>
      </section>
    </main>
  );
}
