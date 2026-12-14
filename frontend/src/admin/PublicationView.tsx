// Phase 4.28 hosted publication governance dashboard.
//
// Publication is the final publisher decision, separate from identity
// review, source verification and clinical verification. Every gate below
// is computed and enforced by the backend (`review.publish` + CSRF); this
// view only renders the server-reported gate state and submits a rationale.
// A medicine is publishable only when every gate passes: identity and
// claims verified, sources verified, no undecided claims, complete
// provenance, jurisdictions matching, publish licence permitted, and
// regulatory status recorded as approved for that jurisdiction. "Not
// verified" (review still pending) and "regulatory approval unknown" are
// different blockers and are shown distinctly -- unknown is never upgraded
// to approval, and evidence in one jurisdiction never implies approval in
// another. Phase 4.34: the backend also reports `super_admin_bypass` for a
// session-derived Super Admin; this view then offers an explicit, audited
// bypass publish (blocked gates listed, confirmation required) instead of
// the disabled state. Every other actor keeps the disabled state.

import { useCallback, useEffect, useState } from "react";
import {
  fetchPublicationEligibility,
  fetchPublicationMedicines,
  fetchSources,
  formatDateTime,
  hasPermission,
  publishMedicine,
  verifyMedicineIdentity,
  type AdminMe,
  type PublicationEligibility,
  type PublicationGate,
  type PublicationMedicineRow,
} from "./api";

const JURISDICTIONS = [
  { code: "", label: "All jurisdictions" },
  { code: "IN", label: "IN — India" },
  { code: "US", label: "US — United States" },
  { code: "GB", label: "GB — United Kingdom" },
  { code: "EU", label: "EU — European Union" },
  { code: "GLOBAL", label: "GLOBAL — global guidance (not national approval)" },
];

const PAGE_SIZE = 50;

function jurisdictionLabel(code: string | null | undefined): string {
  switch ((code ?? "").toUpperCase()) {
    case "IN": return "IN · India";
    case "US": return "US · United States";
    case "GB": return "GB · United Kingdom";
    case "EU": return "EU · European Union";
    case "GLOBAL": return "GLOBAL · global guidance";
    default: return code ? String(code) : "—";
  }
}

function gateBadge(gate: PublicationGate) {
  if (gate.status === "passed") {
    return <span className="rounded-full bg-teal-100 px-2 py-0.5 text-xs font-medium text-teal-900">Passed</span>;
  }
  if (gate.status === "blocked") {
    return <span className="rounded-full bg-red-100 px-2 py-0.5 text-xs font-medium text-red-900">Blocked</span>;
  }
  return <span className="rounded-full bg-slate-200 px-2 py-0.5 text-xs font-medium text-slate-700">Not applicable</span>;
}

function regulatoryBadge(status: string | null | undefined) {
  if (status === "approved") {
    return <span className="rounded-full bg-teal-100 px-2 py-0.5 text-xs font-medium text-teal-900">Regulatory: approved</span>;
  }
  if (status === "unknown" || !status) {
    return (
      <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-900">
        Regulatory: approval unknown
      </span>
    );
  }
  return <span className="rounded-full bg-red-100 px-2 py-0.5 text-xs font-medium text-red-900">Regulatory: {status}</span>;
}

function verificationBadge(status: string | null | undefined) {
  if (status === "verified") {
    return <span className="rounded-full bg-teal-100 px-2 py-0.5 text-xs font-medium text-teal-900">Identity verified</span>;
  }
  if (status === "rejected") {
    return <span className="rounded-full bg-red-100 px-2 py-0.5 text-xs font-medium text-red-900">Rejected</span>;
  }
  return <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-900">Not verified ({status ?? "pending"})</span>;
}

export function PublicationView({ me }: { me: AdminMe }) {
  const canPublish = hasPermission(me, "review.publish");
  const canVerifyIdentity = hasPermission(me, "review.identity.decide");
  const [jurisdiction, setJurisdiction] = useState("");
  const [verificationStatus, setVerificationStatus] = useState("");
  const [publishedFilter, setPublishedFilter] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [sourceOptions, setSourceOptions] = useState<Array<{ source_id: string; display_name: string }>>([]);
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [items, setItems] = useState<PublicationMedicineRow[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<PublicationEligibility | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [rationale, setRationale] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [identityRationale, setIdentityRationale] = useState("");
  const [identityEvidence, setIdentityEvidence] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const loadList = useCallback(() => {
    setError(null);
    fetchPublicationMedicines({
      ...(jurisdiction ? { jurisdiction } : {}),
      ...(verificationStatus ? { verification_status: verificationStatus } : {}),
      ...(publishedFilter ? { published: publishedFilter } : {}),
      ...(sourceId ? { source_id: sourceId } : {}),
      ...(search.trim() ? { search: search.trim() } : {}),
      limit: PAGE_SIZE,
      offset,
    })
      .then((res) => { setItems(res.items); setTotal(res.total); })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load medicines."));
  }, [jurisdiction, verificationStatus, publishedFilter, sourceId, search, offset]);

  useEffect(() => { loadList(); }, [loadList]);

  useEffect(() => {
    fetchSources()
      .then((res) => setSourceOptions(res.sources ?? []))
      .catch(() => setSourceOptions([]));
  }, []);

  const loadDetail = useCallback((id: string) => {
    setDetail(null);
    setDetailError(null);
    setNotice(null);
    setRationale("");
    setConfirmed(false);
    setIdentityRationale("");
    setIdentityEvidence("");
    fetchPublicationEligibility(id)
      .then(setDetail)
      .catch((e) => setDetailError(e instanceof Error ? e.message : "Could not load eligibility."));
  }, []);

  function openMedicine(id: string) {
    setSelectedId(id);
    loadDetail(id);
  }

  async function onVerifyIdentity(event: React.FormEvent) {
    event.preventDefault();
    if (!selectedId) return;
    setNotice(null);
    setBusy(true);
    try {
      await verifyMedicineIdentity(
        selectedId,
        identityRationale.trim(),
        identityEvidence.trim() || undefined,
      );
      setNotice("Medicine identity verified and recorded against your administrator account. This verifies identity only — it does not publish the medicine, verify claims or sources, or imply regulatory approval.");
      setIdentityRationale("");
      setIdentityEvidence("");
      loadDetail(selectedId);
      loadList();
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "Identity verification could not be recorded.");
    } finally {
      setBusy(false);
    }
  }

  async function onPublish(event: React.FormEvent) {
    event.preventDefault();
    if (!detail || !selectedId) return;
    setNotice(null);
    setBusy(true);
    try {
      const res = await publishMedicine(selectedId, { rationale: rationale.trim() });
      const bypassed = res.bypassed_gate_ids;
      setNotice(
        res.super_admin_bypass && Array.isArray(bypassed) && bypassed.length > 0
          ? `Medicine published with Super Admin gate bypass (${bypassed.join(", ")}). The bypassed gates are recorded in both audit trails under your administrator account.`
          : "Medicine published. The decision is recorded against your administrator account with both audit trails."
      );
      loadDetail(selectedId);
      loadList();
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "Publication could not be recorded.");
    } finally {
      setBusy(false);
    }
  }

  const eligible = Boolean(detail?.eligible);
  const bypassBlocked =
    Boolean(detail?.super_admin_bypass) && !eligible && !detail?.already_published;
  const publishReady =
    (eligible || bypassBlocked) &&
    canPublish &&
    rationale.trim().length >= 3 &&
    confirmed &&
    !busy;

  return (
    <div>
      <h1 className="text-xl font-bold text-slate-900">Publication management</h1>
      <p className="mt-1 text-sm text-slate-600">
        Multi-jurisdiction publication governance (IN, US, GB, EU, GLOBAL). A medicine publishes
        only after every server-side gate passes for its own jurisdiction. Evidence never crosses
        jurisdictions by inference: US is not IN, IN is not US, EU is not GB, and GLOBAL guidance
        is not national approval.
      </p>
      <div className="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
        <strong>Not verified</strong> means identity or clinical review is still pending.{" "}
        <strong>Regulatory approval unknown</strong> means no approval has been recorded for that
        jurisdiction. They are different blockers, shown separately below; neither is ever treated
        as approval.
      </div>

      <form
        className="mt-4 flex flex-wrap gap-2"
        onSubmit={(e) => { e.preventDefault(); setOffset(0); loadList(); }}
      >
        <label className="sr-only" htmlFor="pub-jurisdiction">Jurisdiction</label>
        <select
          id="pub-jurisdiction"
          value={jurisdiction}
          onChange={(e) => { setJurisdiction(e.target.value); setOffset(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          {JURISDICTIONS.map((j) => (
            <option key={j.code || "all"} value={j.code}>{j.label}</option>
          ))}
        </select>
        <label className="sr-only" htmlFor="pub-verification">Verification status</label>
        <select
          id="pub-verification"
          value={verificationStatus}
          onChange={(e) => { setVerificationStatus(e.target.value); setOffset(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">All verification statuses</option>
          <option value="pending_review">Pending review</option>
          <option value="verified">Verified</option>
          <option value="rejected">Rejected</option>
        </select>
        <label className="sr-only" htmlFor="pub-published">Publication status</label>
        <select
          id="pub-published"
          value={publishedFilter}
          onChange={(e) => { setPublishedFilter(e.target.value); setOffset(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">Published and unpublished</option>
          <option value="false">Unpublished</option>
          <option value="true">Published</option>
        </select>
        <label className="sr-only" htmlFor="pub-source">Source</label>
        <select
          id="pub-source"
          value={sourceId}
          onChange={(e) => { setSourceId(e.target.value); setOffset(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">All sources</option>
          {sourceOptions.map((s) => (
            <option key={s.source_id} value={s.source_id}>{s.display_name} ({s.source_id})</option>
          ))}
        </select>
        <label className="sr-only" htmlFor="pub-search">Search</label>
        <input
          id="pub-search"
          value={search}
          onChange={(e) => { setSearch(e.target.value); setOffset(0); }}
          placeholder="Search generic name…"
          className="min-w-48 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none"
        />
        <button type="submit" className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700">
          Search
        </button>
      </form>

      <div className="mt-4">
        {error && (
          <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">{error}</p>
        )}
        {!error && items === null && (
          <p role="status" className="rounded-lg border border-slate-200 bg-white px-4 py-6 text-sm text-slate-600">Loading medicines…</p>
        )}
        {!error && items !== null && items.length === 0 && (
          <p role="status" className="rounded-lg border border-slate-200 bg-white px-4 py-6 text-sm text-slate-600">
            No medicines match these filters. Unverified and unpublished records are valid outcomes — nothing is auto-filled or auto-published.
          </p>
        )}
        {!error && items !== null && items.length > 0 && (
          <>
            <p className="mb-2 text-xs text-slate-500">
              {total} medicine(s) · showing {total === 0 ? 0 : offset + 1}–{offset + items.length} of {total} · eligibility is evaluated for your permissions
            </p>
            <ul className="divide-y divide-slate-200 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
              {items.map((m) => (
                <li key={m.id}>
                  <button
                    type="button"
                    onClick={() => openMedicine(m.id)}
                    aria-current={selectedId === m.id ? "true" : undefined}
                    className="flex w-full flex-wrap items-center gap-2 px-4 py-3 text-left hover:bg-teal-50"
                  >
                    <span className="text-sm font-medium text-slate-900">{m.generic_name}</span>
                    <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-600">
                      {jurisdictionLabel(m.jurisdiction ?? m.country_code)}
                    </span>
                    {verificationBadge(m.verification_status)}
                    {regulatoryBadge(m.regulatory_status)}
                    {m.is_published ? (
                      <span className="rounded-full bg-slate-900 px-2 py-0.5 text-xs font-medium text-white">Published</span>
                    ) : m.eligible ? (
                      <span className="rounded-full bg-teal-100 px-2 py-0.5 text-xs font-medium text-teal-900">Eligible to publish</span>
                    ) : m.super_admin_bypass ? (
                      <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-900">Super Admin bypass available</span>
                    ) : (
                      <span className="rounded-full bg-red-100 px-2 py-0.5 text-xs font-medium text-red-900">
                        Blocked ({m.blocked_gate_ids.length} gate{m.blocked_gate_ids.length === 1 ? "" : "s"})
                      </span>
                    )}
                  </button>
                </li>
              ))}
            </ul>
            {total > PAGE_SIZE && (
              <div className="mt-3 flex items-center gap-2">
                <button
                  type="button"
                  disabled={offset <= 0}
                  onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                >
                  Previous page
                </button>
                <button
                  type="button"
                  disabled={offset + PAGE_SIZE >= total}
                  onClick={() => setOffset(offset + PAGE_SIZE)}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                >
                  Next page
                </button>
              </div>
            )}
          </>
        )}
      </div>

      {selectedId && detailError && (
        <p role="alert" className="mt-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">{detailError}</p>
      )}
      {selectedId && !detail && !detailError && (
        <p role="status" className="mt-4 rounded-lg border border-slate-200 bg-white px-4 py-6 text-sm text-slate-600">Loading publication eligibility…</p>
      )}

      {detail && (
        <div className="mt-6 space-y-4">
          <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold text-slate-900">
                {String(detail.medicine.generic_name ?? "Medicine")}
              </h2>
              <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-600">
                {jurisdictionLabel(detail.jurisdiction)}
              </span>
              {verificationBadge(detail.medicine.verification_status as string)}
              {regulatoryBadge(detail.medicine.regulatory_status as string)}
              {detail.already_published && (
                <span className="rounded-full bg-slate-900 px-2 py-0.5 text-xs font-medium text-white">Published</span>
              )}
            </div>
            <dl className="mt-3 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
              <div><dt className="text-slate-500">Strength</dt><dd className="text-slate-900">{String(detail.medicine.strength_text ?? "—")}</dd></div>
              <div><dt className="text-slate-500">Dosage form</dt><dd className="text-slate-900">{String(detail.medicine.dosage_form ?? "—")}</dd></div>
              <div><dt className="text-slate-500">Route</dt><dd className="text-slate-900">{String(detail.medicine.route_of_admin ?? "—")}</dd></div>
              <div><dt className="text-slate-500">Manufacturer</dt><dd className="text-slate-900">{String(detail.medicine.manufacturer ?? "—")}</dd></div>
              <div><dt className="text-slate-500">Verified by</dt><dd className="text-slate-900">{String(detail.medicine.verified_by ?? "—")}</dd></div>
              <div><dt className="text-slate-500">Verified at</dt><dd className="text-slate-900">{formatDateTime(detail.medicine.verified_at)}</dd></div>
            </dl>
            <p className="mt-3 text-sm">
              {detail.already_published ? (
                <span className="font-medium text-slate-700">This medicine is already published in {jurisdictionLabel(detail.jurisdiction)}. Publishing again is not possible.</span>
              ) : eligible ? (
                <span className="font-medium text-teal-900">Eligible: every gate passes for {jurisdictionLabel(detail.jurisdiction)}.</span>
              ) : detail.super_admin_bypass ? (
                <span className="font-medium text-amber-900">
                  Super Admin bypass available: {detail.blocked_gate_ids.join(", ")} blocked. Publishing records every bypassed gate in both audit trails.
                </span>
              ) : (
                <span className="font-medium text-red-900">
                  Not eligible: {detail.blocked_gate_ids.join(", ")} blocked. See outstanding items per gate below.
                </span>
              )}
            </p>
          </section>

          <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
            <h2 className="text-sm font-semibold text-slate-900">Eligibility gates</h2>
            <ul className="mt-3 space-y-3">
              {detail.gates.map((gate) => (
                <li key={gate.id} className="rounded-lg bg-slate-50 px-3 py-2">
                  <span className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-medium text-slate-900">{gate.id}</span>
                    {gateBadge(gate)}
                  </span>
                  <p className="mt-1 text-sm text-slate-700">{gate.explanation}</p>
                  {gate.outstanding.length > 0 && (
                    <ul className="mt-1 list-disc pl-5 text-sm text-red-800">
                      {gate.outstanding.map((item, i) => <li key={i}>{item}</li>)}
                    </ul>
                  )}
                </li>
              ))}
            </ul>
          </section>

          <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
            <h2 className="text-sm font-semibold text-slate-900">Evidence summary</h2>
            <p className="mt-2 text-sm text-slate-700">
              Sources: {detail.sources.length} · Claims by type/status:{" "}
              {Object.entries(detail.claims_summary).map(([type, byStatus]) =>
                `${type}: ${Object.entries(byStatus).map(([s, n]) => `${n} ${s}`).join(", ")}`,
              ).join(" · ") || "none"}
            </p>
            {detail.sources.length > 0 && (
              <ul className="mt-3 space-y-2 text-sm">
                {detail.sources.map((s, i) => (
                  <li key={String(s.id ?? i)} className="rounded-lg bg-slate-50 px-3 py-2">
                    <span className="font-medium text-slate-900">{String(s.title ?? "Untitled source")}</span>{" "}
                    <span className="text-slate-600">
                      · {String(s.publisher ?? "—")} · {jurisdictionLabel(String(s.jurisdiction ?? ""))}
                      {" · "}{String(s.verification_status ?? "pending")}
                      {s.is_verified ? " (verified)" : ""}
                      {s.source_id ? ` · registered source ${String(s.source_id)}` : " · legacy unregistered source"}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            {Object.keys(detail.licence_by_source).length > 0 && (
              <p className="mt-3 text-sm text-slate-700">
                <strong>Publish licence (latest):</strong>{" "}
                {Object.entries(detail.licence_by_source).map(([sid, scopes]) => {
                  const publish = scopes["publish"] as Record<string, unknown> | undefined;
                  return `${sid}: ${String(publish?.decision ?? "missing")}`;
                }).join(" · ")}
              </p>
            )}
          </section>

          {notice && (
            <p role="status" className="rounded-lg border border-teal-200 bg-teal-50 px-3 py-2 text-sm text-teal-900">{notice}</p>
          )}

          {String(detail.medicine.verification_status ?? "") === "pending_review" && !detail.already_published && (
            canVerifyIdentity ? (
              <form onSubmit={onVerifyIdentity} className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
                <h2 className="text-sm font-semibold text-slate-900">Verify medicine identity</h2>
                <p className="mt-1 text-xs text-slate-500">
                  Records an explicit identity decision for this {jurisdictionLabel(detail.jurisdiction)} record
                  only, as {me.user.email} from your server-side session. Identity verification is distinct from
                  source verification, clinical verification, regulatory approval, and publication — every
                  publication gate is still evaluated separately below.
                </p>
                <label className="mt-3 block">
                  <span className="text-sm font-medium text-slate-800">Rationale (required)</span>
                  <textarea
                    required
                    minLength={3}
                    maxLength={2000}
                    value={identityRationale}
                    onChange={(e) => setIdentityRationale(e.target.value)}
                    rows={3}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none"
                  />
                </label>
                <label className="mt-3 block">
                  <span className="text-sm font-medium text-slate-800">Evidence reference (optional)</span>
                  <input
                    type="text"
                    maxLength={100}
                    value={identityEvidence}
                    onChange={(e) => setIdentityEvidence(e.target.value)}
                    placeholder="e.g. CONF-0437"
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none"
                  />
                </label>
                <button
                  type="submit"
                  disabled={identityRationale.trim().length < 3 || busy}
                  className="mt-3 rounded-lg bg-teal-700 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-800 disabled:opacity-60"
                >
                  {busy ? "Recording…" : "Verify medicine identity"}
                </button>
              </form>
            ) : (
              <p role="status" className="rounded-lg border border-slate-200 bg-white px-4 py-3 text-sm text-slate-600">
                Identity verification requires review.identity.decide. The medicine_identity gate above
                stays blocked until an authorized reviewer records a decision.
              </p>
            )
          )}

          {canPublish ? (
            <form onSubmit={onPublish} className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
              <h2 className="text-sm font-semibold text-slate-900">Publish this medicine</h2>
              <p className="mt-1 text-xs text-slate-500">
                {bypassBlocked ? (
                  <>
                    Super Admin bypass: recorded as {me.user.email} from your server-side session.
                    The backend will publish despite the blocked gates listed above and record
                    every bypassed gate in both audit trails under your account. Publication
                    applies only to this record in {jurisdictionLabel(detail.jurisdiction)}.
                  </>
                ) : (
                  <>
                    Recorded as {me.user.email} from your server-side session. The backend re-checks
                    every gate transactionally; this form cannot override a blocked gate. Publication
                    applies only to this record in {jurisdictionLabel(detail.jurisdiction)} — records
                    for the same medicine in other jurisdictions are unaffected.
                  </>
                )}
              </p>
              <label className="mt-3 block">
                <span className="text-sm font-medium text-slate-800">Rationale (required)</span>
                <textarea
                  required
                  minLength={3}
                  maxLength={2000}
                  value={rationale}
                  onChange={(e) => setRationale(e.target.value)}
                  rows={3}
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none"
                />
              </label>
              <label className="mt-3 flex items-start gap-2 text-sm text-slate-800">
                <input
                  type="checkbox"
                  checked={confirmed}
                  onChange={(e) => setConfirmed(e.target.checked)}
                  className="mt-0.5"
                />
                <span>
                  {bypassBlocked ? (
                    <>
                      I confirm I am publishing with a Super Admin gate bypass. Blocked gates
                      ({detail.blocked_gate_ids.join(", ")}) will be recorded in both audit trails.
                    </>
                  ) : (
                    <>
                      I confirm every gate passes for this jurisdiction, the regulatory status is
                      recorded as approved here, and I am publishing only this jurisdiction record.
                    </>
                  )}
                </span>
              </label>
              <button
                type="submit"
                disabled={!publishReady}
                className="mt-3 rounded-lg bg-teal-700 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-800 disabled:opacity-60"
              >
                {busy ? "Publishing…" : detail.already_published ? "Already published" : bypassBlocked ? "Publish with Super Admin bypass" : "Publish medicine"}
              </button>
              {!eligible && !detail.already_published && !publishReady && (
                <p className="mt-2 text-xs text-slate-500">
                  {bypassBlocked
                    ? "Super Admin bypass available: enter a rationale and tick the bypass confirmation to publish despite the blocked gates."
                    : "Disabled until every gate passes. Resolve the outstanding items above first."}
                </p>
              )}
            </form>
          ) : (
            <p role="status" className="rounded-lg border border-slate-200 bg-white px-4 py-3 text-sm text-slate-600">
              Your roles do not include review.publish, so publication is disabled. The backend
              enforces this regardless of the UI.
            </p>
          )}
        </div>
      )}
    </div>
  );
}
