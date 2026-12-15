// Phase 4.54 automated identity verification (Super Admin-assigned).
//
// Deterministic batch verification over every medicine identity. Dry-run
// writes only append-only run/outcome accounting rows. Execute records
// identity verification only, for records the deterministic rules mark
// auto-verified, under the initiating Super Admin session. Clinical
// claims are inventoried per outcome on the server but are never used
// as identity evidence and never verified, altered or published here.
// Regulatory state is never recorded and nothing is published by this
// pipeline. Already-verified published records are preserved untouched.

import { useEffect, useState } from "react";
import {
  fetchIdentityRunOutcomes,
  fetchIdentityRunReport,
  fetchIdentityVerificationRuns,
  fetchIdentityVerificationSummary,
  resumeIdentityRun,
  runIdentityDryRun,
  runIdentityExecute,
  type AdminMe,
  type IdentityOutcomeItem,
  type IdentityRunReport,
  type IdentityRunResult,
  type IdentityVerificationRun,
  type IdentityVerificationSummary,
} from "./api";

function StateBox({ kind, message }: { kind: "loading" | "empty" | "error"; message: string }) {
  return (
    <p
      role={kind === "error" ? "alert" : "status"}
      className={
        kind === "error"
          ? "rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
          : "rounded-lg border border-slate-200 bg-white px-4 py-6 text-sm text-slate-600"
      }
    >
      {message}
    </p>
  );
}

const OUTCOME_OPTIONS = [
  "auto_verified",
  "pending_manual",
  "already_verified",
  "published_preserved",
  "deferred",
  "rejected_quarantined",
];

const OUTCOME_CLS: Record<string, string> = {
  auto_verified: "bg-emerald-50 text-emerald-800",
  published_preserved: "bg-teal-50 text-teal-800",
  already_verified: "bg-slate-100 text-slate-700",
  pending_manual: "bg-amber-50 text-amber-800",
  deferred: "bg-slate-100 text-slate-700",
  rejected_quarantined: "bg-red-50 text-red-800",
};

const PAGE_SIZE = 50;

export default function IdentityVerificationView({ me }: { me: AdminMe }) {
  const isSuperAdmin = me.roles.includes("Super Admin");

  const [summary, setSummary] = useState<IdentityVerificationSummary | null>(null);
  const [summaryError, setSummaryError] = useState<string | null>(null);
  const [runs, setRuns] = useState<IdentityVerificationRun[]>([]);

  const [jurisdiction, setJurisdiction] = useState("");
  const [batchSize, setBatchSize] = useState(200);
  const [maxRecords, setMaxRecords] = useState(1000);
  const [rationale, setRationale] = useState("");
  const [executeConfirmed, setExecuteConfirmed] = useState(false);
  const [busyMode, setBusyMode] = useState<"dry_run" | "execute" | "resume" | null>(null);
  const [runError, setRunError] = useState<string | null>(null);
  const [lastResult, setLastResult] = useState<IdentityRunResult | null>(null);

  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [outcomes, setOutcomes] = useState<IdentityOutcomeItem[] | null>(null);
  const [outcomesTotal, setOutcomesTotal] = useState(0);
  const [outcomesBusy, setOutcomesBusy] = useState(false);
  const [outcomesError, setOutcomesError] = useState<string | null>(null);
  const [outcomeFilter, setOutcomeFilter] = useState("");
  const [classificationFilter, setClassificationFilter] = useState("");
  const [jurisdictionFilter, setJurisdictionFilter] = useState("");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);

  const [report, setReport] = useState<IdentityRunReport | null>(null);
  const [reportBusy, setReportBusy] = useState(false);
  const [reportError, setReportError] = useState<string | null>(null);

  function loadSummary() {
    fetchIdentityVerificationSummary()
      .then((s) => {
        setSummaryError(null);
        setSummary(s);
        setRuns((prev) => (prev.length > 0 ? prev : s.recent_runs));
      })
      .catch((e) =>
        setSummaryError(e instanceof Error ? e.message : "Could not load identity verification summary."),
      );
  }

  function loadRuns() {
    fetchIdentityVerificationRuns(10)
      .then((res) => setRuns(res.runs))
      .catch(() => undefined);
  }

  useEffect(loadSummary, []);

  const rationaleOk = rationale.trim().length >= 10;
  const selectedRun = runs.find((r) => r.id === selectedRunId) ?? null;
  const progressPct =
    selectedRun && selectedRun.total_records > 0
      ? Math.min(100, Math.round((selectedRun.processed_records / selectedRun.total_records) * 100))
      : 0;

  async function loadOutcomes(runId: string, nextOffset: number, filters?: {
    outcome: string; classification: string; jurisdiction: string; search: string;
  }) {
    const f = filters ?? { outcome: outcomeFilter, classification: classificationFilter, jurisdiction: jurisdictionFilter, search };
    setOutcomesBusy(true);
    setOutcomesError(null);
    try {
      const res = await fetchIdentityRunOutcomes(runId, {
        outcome: f.outcome || undefined,
        classification: f.classification || undefined,
        jurisdiction: f.jurisdiction || undefined,
        search: f.search.trim() || undefined,
        limit: PAGE_SIZE,
        offset: nextOffset,
      });
      setOutcomes(res.items);
      setOutcomesTotal(res.total);
      setOffset(nextOffset);
    } catch (e) {
      setOutcomes(null);
      setOutcomesError(e instanceof Error ? e.message : "Could not load run outcomes.");
    } finally {
      setOutcomesBusy(false);
    }
  }

  async function loadReport(runId: string) {
    setReportBusy(true);
    setReportError(null);
    try {
      setReport(await fetchIdentityRunReport(runId));
    } catch (e) {
      setReport(null);
      setReportError(e instanceof Error ? e.message : "Could not load run report.");
    } finally {
      setReportBusy(false);
    }
  }

  function selectRun(runId: string) {
    setSelectedRunId(runId);
    setOutcomeFilter("");
    setClassificationFilter("");
    setJurisdictionFilter("");
    setSearch("");
    setOffset(0);
    void loadOutcomes(runId, 0, { outcome: "", classification: "", jurisdiction: "", search: "" });
    void loadReport(runId);
  }

  async function applyResult(res: IdentityRunResult) {
    setLastResult(res);
    loadSummary();
    loadRuns();
    selectRun(res.id);
  }

  async function runMode(mode: "dry_run" | "execute") {
    setBusyMode(mode);
    setRunError(null);
    setLastResult(null);
    try {
      const payload = {
        jurisdiction: jurisdiction || null,
        batch_size: batchSize,
        max_records: maxRecords,
        rationale: rationale.trim(),
      };
      const res = mode === "dry_run" ? await runIdentityDryRun(payload) : await runIdentityExecute(payload);
      await applyResult(res);
    } catch (e) {
      setRunError(e instanceof Error ? e.message : "Identity verification run failed.");
    } finally {
      setBusyMode(null);
    }
  }

  async function runResume() {
    if (!selectedRunId) return;
    setBusyMode("resume");
    setRunError(null);
    setLastResult(null);
    try {
      const res = await resumeIdentityRun(selectedRunId, {
        batch_size: batchSize,
        max_records: maxRecords,
        rationale: rationale.trim(),
      });
      await applyResult(res);
    } catch (e) {
      setRunError(e instanceof Error ? e.message : "Resume failed.");
    } finally {
      setBusyMode(null);
    }
  }

  function downloadReportJson() {
    if (!report) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `identity-verification-report-${report.run_id}.json`;
    anchor.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
  }

  const pendingTotal = (summary?.by_jurisdiction_status ?? [])
    .filter((r) => r.verification_status === "pending_review" && !r.is_published)
    .reduce((a, r) => a + r.count, 0);
  const publishedTotal = (summary?.by_jurisdiction_status ?? [])
    .filter((r) => r.is_published)
    .reduce((a, r) => a + r.count, 0);
  const classificationOptions = report
    ? Object.keys(report.by_classification).filter((k) => k !== "null" && k !== "undefined")
    : [];

  const controlCls = "mt-1 min-h-[44px] w-full rounded-lg border border-slate-300 px-3 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none";
  const labelCls = "text-xs font-semibold tracking-wider text-slate-500 uppercase";

  return (
    <div>
      <h1 className="text-xl font-bold text-slate-900">Automated Identity Verification</h1>
      <p className="mt-1 text-sm text-slate-600">
        Deterministic batch verification of medicine identities against their strongest
        permitted source evidence. Dry-run writes only run and outcome accounting rows.
        Execute records identity verification only, under your Super Admin session, for
        records the rules mark exact, normalization-equivalent or unit-equivalent.
        Clinical claims are inventoried on each outcome but never used as identity
        evidence and never changed here. No regulatory approval is recorded and nothing
        is published. Published records are assessed and preserved untouched.
      </p>

      <section aria-label="Identity verification summary" className="mt-5">
        {summaryError ? (
          <StateBox kind="error" message={summaryError} />
        ) : !summary ? (
          <StateBox kind="loading" message="Loading identity verification summary…" />
        ) : !summary.tables_present ? (
          <StateBox
            kind="error"
            message="Identity verification tables are not installed in this database yet (migration 20261212400000_phase454_identity_verification). Apply the migration, then reload this page."
          />
        ) : (
          <>
            <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
              {[
                ["Total identities", summary.total_identities, `rules ${summary.rule_set_version}`],
                ["Pending review", pendingTotal, "awaiting identity verification"],
                ["Published (preserved)", publishedTotal, "never mutated by runs"],
                ["Duplicate identity groups", summary.duplicate_identity_groups, "held for human review"],
              ].map(([label, value, detail]) => (
                <div key={String(label)} className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
                  <p className="text-xs font-semibold tracking-wider text-slate-500 uppercase">{label}</p>
                  <p className="mt-1 text-2xl font-bold text-slate-900">{value}</p>
                  <p className="mt-1 text-xs text-slate-500">{detail}</p>
                </div>
              ))}
            </div>
            <p className="mt-2 text-xs text-slate-500">
              Algorithm {summary.algorithm_version} · identities with a permitted source:{" "}
              {summary.identities_with_permitted_source} · pending identities missing fields:{" "}
              strength {summary.pending_missing_fields.no_strength ?? 0}, dosage form{" "}
              {summary.pending_missing_fields.no_form ?? 0}, manufacturer{" "}
              {summary.pending_missing_fields.no_manufacturer ?? 0}. Missing fields are never
              treated as matching evidence.
            </p>

            <div className="mt-3 overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm">
              <table className="w-full min-w-[640px] text-left text-sm">
                <caption className="px-4 pt-3 text-left text-sm font-semibold text-slate-900">
                  Identities by jurisdiction and status
                </caption>
                <thead>
                  <tr className="border-b border-slate-200 text-xs tracking-wider text-slate-500 uppercase">
                    <th scope="col" className="px-4 py-2 font-semibold">Jurisdiction</th>
                    <th scope="col" className="px-4 py-2 font-semibold">Verification status</th>
                    <th scope="col" className="px-4 py-2 font-semibold">Published</th>
                    <th scope="col" className="px-4 py-2 text-right font-semibold">Count</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.by_jurisdiction_status.map((r) => (
                    <tr key={`${r.jurisdiction}-${r.verification_status}-${r.is_published}`} className="border-b border-slate-100">
                      <td className="px-4 py-2 text-slate-900">{r.jurisdiction ?? "unknown"}</td>
                      <td className="px-4 py-2 text-slate-700">{r.verification_status}</td>
                      <td className="px-4 py-2 text-slate-700">{r.is_published ? "yes" : "no"}</td>
                      <td className="px-4 py-2 text-right font-medium text-slate-900">{r.count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="mt-3 overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm">
              <table className="w-full min-w-[720px] text-left text-sm">
                <caption className="px-4 pt-3 text-left text-sm font-semibold text-slate-900">
                  Reference identifier coverage by source family
                </caption>
                <thead>
                  <tr className="border-b border-slate-200 text-xs tracking-wider text-slate-500 uppercase">
                    <th scope="col" className="px-4 py-2 font-semibold">Source</th>
                    <th scope="col" className="px-4 py-2 text-right font-semibold">Stored identifier</th>
                    <th scope="col" className="px-4 py-2 text-right font-semibold">Meta application no.</th>
                    <th scope="col" className="px-4 py-2 text-right font-semibold">Meta SETID</th>
                    <th scope="col" className="px-4 py-2 text-right font-semibold">Title document locator</th>
                    <th scope="col" className="px-4 py-2 text-right font-semibold">Total rows</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.reference_coverage_by_source.map((r) => (
                    <tr key={r.source_id} className="border-b border-slate-100">
                      <td className="px-4 py-2 font-medium text-slate-900">{r.source_id}</td>
                      <td className="px-4 py-2 text-right text-slate-700">{r.stored_reference_identifier}</td>
                      <td className="px-4 py-2 text-right text-slate-700">{r.meta_application_number}</td>
                      <td className="px-4 py-2 text-right text-slate-700">{r.meta_setid}</td>
                      <td className="px-4 py-2 text-right text-slate-700">{r.title_document_locator}</td>
                      <td className="px-4 py-2 text-right font-medium text-slate-900">{r.total}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="px-4 py-3 text-xs text-slate-500">
                A title document locator names the source file the row came from. It is a
                document locator, not a publisher registration number, and is recorded as
                such on every outcome. No identifier is ever derived from a medicine name.
              </p>
            </div>
          </>
        )}
      </section>

      <section aria-label="Run identity verification" className="mt-6 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="text-sm font-semibold text-slate-900">Run a batch (Super Admin-assigned)</h2>
        <p className="mt-1 text-sm text-slate-600">
          One request processes up to the chosen number of records in chunks and is safe to
          repeat: records already accounted in the run are never reprocessed, and an
          interrupted run resumes in its original mode and jurisdiction scope. Conflicting,
          incomplete, duplicate-group and human-held records stay pending for manual review.
        </p>
        {!isSuperAdmin && (
          <p className="mt-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
            Identity verification runs are Super Admin-assigned only. Your session can view
            the summary, runs and reports, but cannot start or resume a run.
          </p>
        )}
        <div className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <div>
            <label htmlFor="idv-jurisdiction" className={labelCls}>Jurisdiction scope</label>
            <select id="idv-jurisdiction" value={jurisdiction} onChange={(e) => setJurisdiction(e.target.value)} className={controlCls}>
              <option value="">All jurisdictions</option>
              <option value="IN">IN (India)</option>
              <option value="US">US (United States)</option>
              <option value="GLOBAL">GLOBAL (WHO)</option>
            </select>
          </div>
          <div>
            <label htmlFor="idv-batch" className={labelCls}>Batch size (25–1000)</label>
            <input id="idv-batch" type="number" min={25} max={1000} value={batchSize}
              onChange={(e) => setBatchSize(Number(e.target.value))} className={controlCls} />
          </div>
          <div>
            <label htmlFor="idv-max" className={labelCls}>Max records this request (1–5000)</label>
            <input id="idv-max" type="number" min={1} max={5000} value={maxRecords}
              onChange={(e) => setMaxRecords(Number(e.target.value))} className={controlCls} />
          </div>
        </div>
        <div className="mt-3">
          <label htmlFor="idv-rationale" className={labelCls}>Rationale (min 10 characters)</label>
          <textarea id="idv-rationale" value={rationale} rows={3} maxLength={1600}
            onChange={(e) => setRationale(e.target.value)}
            placeholder="Why is this Super Admin-requested identity verification run being executed?"
            className={controlCls} />
        </div>
        <label className="mt-3 flex min-h-[44px] items-center gap-2 text-sm text-slate-700">
          <input type="checkbox" checked={executeConfirmed}
            onChange={(e) => setExecuteConfirmed(e.target.checked)}
            className="h-5 w-5 shrink-0 accent-teal-700" />
          I understand Execute records identity verification only. It does not verify
          claims, record regulatory approvals, or publish anything.
        </label>
        <div className="flex flex-wrap gap-3">
          <button type="button" onClick={() => void runMode("dry_run")}
            disabled={busyMode !== null || !isSuperAdmin || !rationaleOk}
            className="min-h-[44px] rounded-lg border border-slate-300 px-4 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50">
            {busyMode === "dry_run" ? "Running dry-run…" : "Dry-run (writes accounting only)"}
          </button>
          <button type="button" onClick={() => void runMode("execute")}
            disabled={busyMode !== null || !isSuperAdmin || !rationaleOk || !executeConfirmed}
            className="min-h-[44px] rounded-lg bg-teal-700 px-4 text-sm font-semibold text-white hover:bg-teal-800 disabled:opacity-50">
            {busyMode === "execute" ? "Executing…" : "Execute identity verification"}
          </button>
          {selectedRun && selectedRun.status !== "completed" && (
            <button type="button" onClick={() => void runResume()}
              disabled={busyMode !== null || !isSuperAdmin || !rationaleOk}
              className="min-h-[44px] rounded-lg border border-teal-700 px-4 text-sm font-medium text-teal-800 hover:bg-teal-50 disabled:opacity-50">
              {busyMode === "resume" ? "Resuming…" : `Resume run ${selectedRun.id.slice(0, 8)} (original mode)`}
            </button>
          )}
        </div>
        {runError && <div className="mt-3"><StateBox kind="error" message={runError} /></div>}
        {lastResult && (
          <div className="mt-3 rounded-xl bg-teal-50 p-3 text-sm text-teal-900" role="status">
            <p>
              Run <strong>{lastResult.id}</strong> · mode {lastResult.mode_applied ?? lastResult.mode} ·
              status {lastResult.status}: processed <strong>{lastResult.processed_records}</strong> of{" "}
              {lastResult.total_records} record(s) in scope
              {typeof lastResult.processed_this_request === "number"
                ? ` (${lastResult.processed_this_request} this request)`
                : ""}
              {lastResult.already_completed ? " · already completed, nothing reprocessed" : ""}.
            </p>
            <p className="mt-1 text-xs">{lastResult.resumed ? "Resumed existing run; outcomes are append-only and never duplicated." : "New run initiated under your Super Admin session."}</p>
          </div>
        )}
      </section>

      <section aria-label="Recent runs" className="mt-6 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="text-sm font-semibold text-slate-900">Recent runs</h2>
        {runs.length === 0 ? (
          <div className="mt-3">
            <StateBox
              kind="empty"
              message="No identity verification runs yet. A Super Admin can start a dry-run above to preview outcomes without changing any medicine."
            />
          </div>
        ) : (
          <ul className="mt-3 divide-y divide-slate-100 text-sm">
            {runs.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
                <button
                  type="button"
                  onClick={() => selectRun(r.id)}
                  aria-pressed={selectedRunId === r.id}
                  className="min-h-[44px] font-mono text-xs font-medium text-teal-800 underline"
                >
                  {r.id.slice(0, 8)}
                </button>
                <span className="font-medium text-slate-900">{r.mode}</span>
                <span className="text-xs text-slate-500">
                  {r.status} · {r.jurisdiction ?? "all"} · {r.processed_records}/{r.total_records}
                </span>
                <span className="text-xs text-slate-500">
                  {Object.entries(r.counts).map(([k, v]) => `${k}: ${v}`).join(" · ") || "no outcomes yet"}
                </span>
                <span className="ml-auto text-xs text-slate-400">
                  {r.initiated_by_email} · {r.created_at ?? ""}
                </span>
              </li>
            ))}
          </ul>
        )}
        {selectedRun && (
          <div className="mt-3">
            <div
              role="progressbar"
              aria-valuenow={progressPct}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-label={`Run ${selectedRun.id} progress`}
              className="h-2 overflow-hidden rounded-full bg-slate-200"
            >
              <div className="h-full bg-teal-600" style={{ width: `${progressPct}%` }} />
            </div>
            <p className="mt-1 text-xs text-slate-500">
              {selectedRun.processed_records} of {selectedRun.total_records} processed ({progressPct}%)
              {" · "}initiated by {selectedRun.initiated_by_email}
            </p>
          </div>
        )}
      </section>

      {selectedRunId && (
        <section aria-label="Run report and outcomes" className="mt-6 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="flex flex-wrap items-center gap-3">
            <h2 className="text-sm font-semibold text-slate-900">
              Run {selectedRunId.slice(0, 8)} report and outcomes
            </h2>
            <button
              type="button"
              onClick={downloadReportJson}
              disabled={!report}
              className="ml-auto min-h-[44px] rounded-lg border border-slate-300 px-4 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
            >
              Download report JSON
            </button>
          </div>

          {reportError && <div className="mt-3"><StateBox kind="error" message={reportError} /></div>}
          {reportBusy && !report && <div className="mt-3"><StateBox kind="loading" message="Loading run report…" /></div>}
          {report && (
            <div className="mt-3 text-sm text-slate-700" role="status">
              <p>
                Accounted <strong>{report.accounted_records}</strong> of {report.processed_records} processed
                {" · "}scope total {report.total_records}
                {" · "}{report.reconciliation_ok ? "reconciliation OK" : "reconciliation mismatch"}
                {" · "}{report.complete ? "complete" : "not complete"}
                {" · "}mode {report.mode ?? "unknown"} · jurisdiction {report.jurisdiction_scope ?? "all"}
                {" · "}initiated by {report.initiated_by ?? "unknown"}.
              </p>
              <dl className="mt-3 grid gap-3 sm:grid-cols-2">
                <div>
                  <dt className={labelCls}>By outcome</dt>
                  <dd className="mt-1">{Object.entries(report.by_outcome).map(([k, v]) => `${k}: ${v}`).join(" · ") || "none"}</dd>
                </div>
                <div>
                  <dt className={labelCls}>By classification</dt>
                  <dd className="mt-1">{Object.entries(report.by_classification).map(([k, v]) => `${k === "null" ? "(none)" : k}: ${v}`).join(" · ") || "none"}</dd>
                </div>
                <div>
                  <dt className={labelCls}>By jurisdiction</dt>
                  <dd className="mt-1">
                    {Object.entries(report.by_jurisdiction).map(([jur, outs]) =>
                      `${jur} (${Object.entries(outs).map(([k, v]) => `${k}: ${v}`).join(", ")})`,
                    ).join(" · ") || "none"}
                  </dd>
                </div>
                <div>
                  <dt className={labelCls}>By primary source</dt>
                  <dd className="mt-1">{Object.entries(report.by_primary_source).map(([k, v]) => `${k}: ${v}`).join(" · ") || "none"}</dd>
                </div>
              </dl>
            </div>
          )}

          <form
            className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-[1fr_1fr_1fr_1fr_auto] xl:items-end"
            onSubmit={(e) => {
              e.preventDefault();
              void loadOutcomes(selectedRunId, 0, { outcome: outcomeFilter, classification: classificationFilter, jurisdiction: jurisdictionFilter, search });
            }}
          >
            <div>
              <label htmlFor="idv-outcome-filter" className={labelCls}>Outcome</label>
              <select id="idv-outcome-filter" value={outcomeFilter} onChange={(e) => setOutcomeFilter(e.target.value)} className={controlCls}>
                <option value="">All outcomes</option>
                {OUTCOME_OPTIONS.map((o) => <option key={o} value={o}>{o}</option>)}
              </select>
            </div>
            <div>
              <label htmlFor="idv-class-filter" className={labelCls}>Classification</label>
              <select id="idv-class-filter" value={classificationFilter} onChange={(e) => setClassificationFilter(e.target.value)} className={controlCls}>
                <option value="">All classifications</option>
                {classificationOptions.map((c) => <option key={c} value={c}>{c}</option>)}
              </select>
            </div>
            <div>
              <label htmlFor="idv-jur-filter" className={labelCls}>Jurisdiction</label>
              <select id="idv-jur-filter" value={jurisdictionFilter} onChange={(e) => setJurisdictionFilter(e.target.value)} className={controlCls}>
                <option value="">All jurisdictions</option>
                <option value="IN">IN</option>
                <option value="US">US</option>
                <option value="GLOBAL">GLOBAL</option>
              </select>
            </div>
            <div>
              <label htmlFor="idv-search" className={labelCls}>Search generic name</label>
              <input id="idv-search" type="text" value={search} onChange={(e) => setSearch(e.target.value)} className={controlCls} />
            </div>
            <button type="submit" disabled={outcomesBusy}
              className="min-h-[44px] rounded-lg bg-slate-900 px-4 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50">
              {outcomesBusy ? "Loading…" : "Filter outcomes"}
            </button>
          </form>

          <div className="mt-4">
            {outcomesError && <StateBox kind="error" message={outcomesError} />}
            {!outcomesError && outcomes === null && (
              <StateBox kind="loading" message="Loading run outcomes…" />
            )}
            {!outcomesError && outcomes !== null && outcomes.length === 0 && (
              <StateBox
                kind="empty"
                message="No outcomes match these filters for this run. Clear the filters or choose another run; outcomes are append-only and are never deleted."
              />
            )}
            {!outcomesError && outcomes !== null && outcomes.length > 0 && (
              <>
                <ul className="divide-y divide-slate-100 text-sm">
                  {outcomes.map((o) => {
                    const ref = o.evidence_references[0];
                    return (
                      <li key={o.medicine_id} className="py-3">
                        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                          <span className="font-medium text-slate-900">{o.generic_name ?? o.medicine_id}</span>
                          <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${OUTCOME_CLS[o.outcome] ?? "bg-slate-100 text-slate-700"}`}>
                            {o.outcome}
                          </span>
                          {o.classification && <span className="text-xs text-slate-500">{o.classification}</span>}
                          <span className="text-xs text-slate-500">{o.jurisdiction ?? "unknown"}</span>
                          <span className="ml-auto font-mono text-[11px] text-slate-400">{o.medicine_id}</span>
                        </div>
                        <p className="mt-1 text-xs text-slate-600">
                          {o.previous_status ?? "unknown"} → {o.new_status ?? "unknown"}
                          {o.primary_source_id ? ` · primary source ${o.primary_source_id}` : " · no primary source"}
                          {ref?.reference_identifier
                            ? ` · reference ${ref.reference_identifier}${ref.reference_derivation ? ` (${ref.reference_derivation})` : ""}`
                            : ""}
                        </p>
                        {o.reasons.length > 0 && (
                          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-xs text-slate-500">
                            {o.reasons.slice(0, 3).map((r, i) => <li key={i}>{r}</li>)}
                          </ul>
                        )}
                      </li>
                    );
                  })}
                </ul>
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <button type="button" disabled={offset <= 0 || outcomesBusy}
                    onClick={() => void loadOutcomes(selectedRunId, Math.max(0, offset - PAGE_SIZE))}
                    className="min-h-[44px] rounded-lg border border-slate-300 px-4 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50">
                    Previous page
                  </button>
                  <button type="button" disabled={offset + outcomes.length >= outcomesTotal || outcomesBusy}
                    onClick={() => void loadOutcomes(selectedRunId, offset + PAGE_SIZE)}
                    className="min-h-[44px] rounded-lg border border-slate-300 px-4 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50">
                    Next page
                  </button>
                  <p className="text-xs text-slate-500">
                    {outcomesTotal} outcome(s) · showing {offset + 1}–{offset + outcomes.length}
                  </p>
                </div>
              </>
            )}
          </div>
        </section>
      )}
    </div>
  );
}
