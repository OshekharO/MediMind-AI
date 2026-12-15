// Phase 4.53/4.54 Review Automation (Super Admin-assigned).
//
// Triage prepares, prioritizes and assigns review work. Phase 4.54 adds
// one bulk-decide path: a Super Admin initiates a capped (<=100),
// previewable run that executes identity verification, source-evidence
// verification and — US approval-evidence queue only — a recorded FDA
// approval, with optional identity-only publication. Every executed
// decision records "Bulk automation requested by admin <email> run <id>"
// in its rationale/audit. Clinical claims are never auto-decided, and
// conflicting/incomplete/IN/GLOBAL records never receive a recorded
// approval. Publication still goes through the audited Publication
// workflow semantics (publish_batch); this view only initiates runs.

import { useEffect, useState } from "react";
import {
  executeBulkDecide,
  fetchAutomationReadiness,
  fetchMedicinePacket,
  fetchPublishCandidates,
  previewBulkDecide,
  runAutomationTriage,
  type AdminMe,
  type AutomationReadiness,
  type BulkDecidePreview,
  type BulkDecideResult,
  type MedicinePacket,
  type PublishCandidate,
  type TriageResult,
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

const QUEUE_FALLBACK: Record<string, string> = {
  us_approval: "US approval-evidence candidates",
  us_conflicting: "US conflicting-evidence candidates (adjudication first)",
  us_incomplete: "US incomplete-evidence candidates",
  us_no_evidence: "US identities without authoritative evidence",
  in: "IN pending identities",
  global: "GLOBAL (WHO) pending identities",
};

export default function AutomationView({
  me,
  onOpenPublication,
}: {
  me: AdminMe;
  onOpenPublication: () => void;
}) {
  const isSuperAdmin = me.roles.includes("Super Admin");
  const canTriage = isSuperAdmin; // backend enforces the same rule server-side

  const [readiness, setReadiness] = useState<AutomationReadiness | null>(null);
  const [readinessError, setReadinessError] = useState<string | null>(null);

  const [queue, setQueue] = useState("us_approval");
  const [maxAssignments, setMaxAssignments] = useState(25);
  const [triageBusy, setTriageBusy] = useState(false);
  const [triageError, setTriageError] = useState<string | null>(null);
  const [triageResult, setTriageResult] = useState<TriageResult | null>(null);

  const [bulkQueue, setBulkQueue] = useState("us_approval");
  const [bulkMax, setBulkMax] = useState(25);
  const [bulkRationale, setBulkRationale] = useState("");
  const [bulkPublish, setBulkPublish] = useState(false);
  const [preview, setPreview] = useState<BulkDecidePreview | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [executeBusy, setExecuteBusy] = useState(false);
  const [executeError, setExecuteError] = useState<string | null>(null);
  const [executeResult, setExecuteResult] = useState<BulkDecideResult | null>(null);

  const [candidateMode, setCandidateMode] = useState<"eligible" | "identity_only">("eligible");
  const [candidates, setCandidates] = useState<PublishCandidate[] | null>(null);
  const [candidatesMeta, setCandidatesMeta] = useState<string | null>(null);
  const [candidatesBusy, setCandidatesBusy] = useState(false);

  const [packetId, setPacketId] = useState("");
  const [packet, setPacket] = useState<MedicinePacket | null>(null);
  const [packetBusy, setPacketBusy] = useState(false);
  const [packetError, setPacketError] = useState<string | null>(null);

  function loadReadiness() {
    fetchAutomationReadiness()
      .then(setReadiness)
      .catch((e) => setReadinessError(e instanceof Error ? e.message : "Could not load automation readiness."));
  }

  useEffect(loadReadiness, []);

  async function runTriage() {
    setTriageBusy(true);
    setTriageError(null);
    setTriageResult(null);
    try {
      const res = await runAutomationTriage({ queue, max_assignments: maxAssignments });
      setTriageResult(res);
      loadReadiness();
    } catch (e) {
      setTriageError(e instanceof Error ? e.message : "Triage run failed.");
    } finally {
      setTriageBusy(false);
    }
  }

  async function loadCandidates() {
    setCandidatesBusy(true);
    try {
      const res = await fetchPublishCandidates({ mode: candidateMode, limit: 25 });
      setCandidates(res.items);
      setCandidatesMeta(`Scanned ${res.scanned} verified record(s); showing ${res.returned}.`);
    } catch (e) {
      setCandidates(null);
      setCandidatesMeta(e instanceof Error ? e.message : "Could not load publish candidates.");
    } finally {
      setCandidatesBusy(false);
    }
  }

  async function loadPacket() {
    setPacketBusy(true);
    setPacketError(null);
    setPacket(null);
    try {
      setPacket(await fetchMedicinePacket(packetId.trim()));
    } catch (e) {
      setPacketError(e instanceof Error ? e.message : "Could not load the evidence packet.");
    } finally {
      setPacketBusy(false);
    }
  }

  const bulkRationaleOk = bulkRationale.trim().length >= 10;

  async function loadPreview() {
    setPreviewBusy(true);
    setPreviewError(null);
    setExecuteResult(null);
    setExecuteError(null);
    try {
      setPreview(await previewBulkDecide({ queue: bulkQueue, max_records: bulkMax }));
    } catch (e) {
      setPreview(null);
      setPreviewError(e instanceof Error ? e.message : "Bulk-decide preview failed.");
    } finally {
      setPreviewBusy(false);
    }
  }

  async function runExecute() {
    setExecuteBusy(true);
    setExecuteError(null);
    setExecuteResult(null);
    try {
      const res = await executeBulkDecide({
        queue: bulkQueue,
        max_records: bulkMax,
        publish_identity_only: bulkPublish,
        rationale: bulkRationale.trim(),
      });
      setExecuteResult(res);
      loadReadiness();
    } catch (e) {
      setExecuteError(e instanceof Error ? e.message : "Bulk-decide execution failed.");
    } finally {
      setExecuteBusy(false);
    }
  }

  const queues = readiness?.queues ?? QUEUE_FALLBACK;
  const evidenceRows = readiness?.regulatory_evidence?.by_jurisdiction_state ?? [];
  const controlCls = "mt-1 min-h-[44px] w-full rounded-lg border border-slate-300 px-3 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none";
  const labelCls = "text-xs font-semibold tracking-wider text-slate-500 uppercase";

  return (
    <div>
      <h1 className="text-xl font-bold text-slate-900">Review Automation</h1>
      <p className="mt-1 text-sm text-slate-600">
        Super Admin-assigned automation: you initiate each run, and every
        write is recorded under your session. Triage assigns review work.
        Bulk-decide (below) additionally executes identity verification,
        source-evidence verification and — US approval-evidence queue
        only — a recorded FDA approval, each stamped “Bulk automation
        requested by admin …”. Clinical claims are never auto-decided;
        use Medicine Review / Publication for anything outside those
        rules.
      </p>

      <section aria-label="Automation readiness" className="mt-5">
        {readinessError ? (
          <StateBox kind="error" message={readinessError} />
        ) : !readiness ? (
          <StateBox kind="loading" message="Loading automation readiness…" />
        ) : (
          <>
            <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
              {[
                ["Pending identities", readiness.totals.pending_identity],
                ["Unassigned in review workload", readiness.review_workload?.unassigned ?? readiness.totals.pending_identity],
                ["Gate-eligible candidates", readiness.publication?.eligible ?? 0],
                ["Pending clinical claims", readiness.claims_by_status.filter((c) => c.verification_status === "pending_review").reduce((a, c) => a + c.n, 0)],
              ].map(([label, value]) => (
                <div key={String(label)} className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
                  <p className="text-xs font-semibold tracking-wider text-slate-500 uppercase">{label}</p>
                  <p className="mt-1 text-2xl font-bold text-slate-900">{value}</p>
                </div>
              ))}
            </div>
            {evidenceRows.length > 0 && (
              <div className="mt-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
                <h2 className="text-sm font-semibold text-slate-900">Regulatory evidence classification (not decisions)</h2>
                <ul className="mt-2 grid gap-x-6 gap-y-1 text-sm text-slate-700 sm:grid-cols-2">
                  {evidenceRows.map((r) => (
                    <li key={`${r.country_code}-${r.evidence_state}`} className="flex justify-between gap-3">
                      <span>{r.country_code} · {r.evidence_state}</span>
                      <span className="font-medium text-slate-900">{r.n}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </>
        )}
      </section>

      <section aria-label="Run triage assignment" className="mt-6 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="text-sm font-semibold text-slate-900">1 · Assign work (Super Admin-assigned)</h2>
        <p className="mt-1 text-sm text-slate-600">
          Assigns up to the chosen number of still-unassigned pending
          medicines in the selected queue to the least-loaded Data
          Reviewer. Already-assigned or in-progress records are never
          overwritten, and re-running simply assigns the next batch.
          Assignment is not verification.
        </p>
        {!isSuperAdmin && (
          <p className="mt-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
            Triage runs are Super Admin-assigned only. Your session can view
            readiness and candidates, but cannot initiate a run.
          </p>
        )}
        <form
          className="mt-3 grid gap-3 sm:grid-cols-[1fr_180px_auto] sm:items-end"
          onSubmit={(e) => { e.preventDefault(); void runTriage(); }}
        >
          <div>
            <label htmlFor="auto-queue" className={labelCls}>Queue</label>
            <select id="auto-queue" value={queue} onChange={(e) => setQueue(e.target.value)} className={controlCls}>
              {Object.entries(queues).map(([key, label]) => (
                <option key={key} value={key}>{label}</option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="auto-max" className={labelCls}>Max assignments</label>
            <input id="auto-max" type="number" min={1} max={500} value={maxAssignments}
              onChange={(e) => setMaxAssignments(Number(e.target.value))}
              className={controlCls} />
          </div>
          <button type="submit" disabled={triageBusy || !canTriage}
            className="min-h-[44px] rounded-lg bg-teal-700 px-4 text-sm font-semibold text-white hover:bg-teal-800 disabled:opacity-50">
            {triageBusy ? "Assigning…" : "Run triage assignment"}
          </button>
        </form>
        {triageError && <div className="mt-3"><StateBox kind="error" message={triageError} /></div>}
        {triageResult && (
          <div className="mt-3 rounded-xl bg-teal-50 p-3 text-sm text-teal-900" role="status">
            <p>
              Run <strong>{triageResult.run_id}</strong> · {triageResult.queue_label}: assigned{" "}
              <strong>{triageResult.assigned_count}</strong> of {triageResult.candidate_total} candidate(s) to{" "}
              {triageResult.assignee.email} (initiated by {triageResult.initiated_by}).
              {triageResult.skipped_count > 0 ? ` Skipped ${triageResult.skipped_count} record(s).` : ""}
            </p>
            <p className="mt-1 text-xs">
              These records now await a human Data Reviewer decision in Medicine Review; nothing was verified by this run.
            </p>
          </div>
        )}
      </section>

      <section aria-label="Bulk decide" className="mt-6 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="text-sm font-semibold text-slate-900">2 · Bulk decide (Super Admin-requested automation)</h2>
        <p className="mt-1 text-sm text-slate-600">
          One capped run (max 100 records) over an explicit named queue.
          Preview writes nothing. Execute records, per record and under
          your Super Admin session: identity verification (complete
          identities only), source-evidence verification (rows passing
          the existing blockers), and — US approval-evidence queue only —
          an FDA approval recorded from the stored application number.
          Every rationale states “Bulk automation requested by admin …
          run …”. Clinical claims are never auto-decided; conflicting,
          incomplete, IN and GLOBAL records never receive a recorded
          approval. Optional publish runs identity-only records through
          the existing audited batch publish after their identity step.
        </p>
        {!isSuperAdmin && (
          <p className="mt-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
            Bulk-decide execution is Super Admin-assigned only. Your
            session may preview the plan, but cannot execute a run.
          </p>
        )}
        <form
          className="mt-3 grid gap-3"
          onSubmit={(e) => { e.preventDefault(); void runExecute(); }}
        >
          <div className="grid gap-3 sm:grid-cols-[1fr_180px]">
            <div>
              <label htmlFor="bulk-queue" className={labelCls}>Queue</label>
              <select id="bulk-queue" value={bulkQueue} onChange={(e) => { setBulkQueue(e.target.value); setPreview(null); setExecuteResult(null); }} className={controlCls}>
                {Object.entries(queues).map(([key, label]) => (
                  <option key={key} value={key}>{label}</option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="bulk-max" className={labelCls}>Max records (1–100)</label>
              <input id="bulk-max" type="number" min={1} max={100} value={bulkMax}
                onChange={(e) => { setBulkMax(Number(e.target.value)); setPreview(null); setExecuteResult(null); }}
                className={controlCls} />
            </div>
          </div>
          <div>
            <label htmlFor="bulk-rationale" className={labelCls}>Rationale (min 10 characters)</label>
            <textarea id="bulk-rationale" value={bulkRationale} rows={3} maxLength={1600}
              onChange={(e) => setBulkRationale(e.target.value)}
              placeholder="Why is this admin-requested automation run being executed?"
              className={controlCls} />
          </div>
          <label className="flex min-h-[44px] items-center gap-2 text-sm text-slate-700">
            <input type="checkbox" checked={bulkPublish}
              onChange={(e) => setBulkPublish(e.target.checked)}
              className="h-5 w-5 accent-teal-700" />
            After a successful identity step, also publish identity-only
            records via the existing audited batch publish
          </label>
          <div className="flex flex-wrap gap-3">
            <button type="button" onClick={() => void loadPreview()} disabled={previewBusy}
              className="min-h-[44px] rounded-lg border border-slate-300 px-4 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50">
              {previewBusy ? "Previewing…" : "Preview plan (writes nothing)"}
            </button>
            <button type="submit" disabled={executeBusy || !isSuperAdmin || !bulkRationaleOk}
              className="min-h-[44px] rounded-lg bg-teal-700 px-4 text-sm font-semibold text-white hover:bg-teal-800 disabled:opacity-50">
              {executeBusy ? "Executing…" : "Execute bulk decide"}
            </button>
          </div>
        </form>
        {previewError && <div className="mt-3"><StateBox kind="error" message={previewError} /></div>}
        {preview && (
          <div className="mt-3 rounded-xl bg-slate-50 p-3 text-sm text-slate-800" role="status">
            <p>
              Preview · {preview.queue_label}: {preview.planned_records} planned of{" "}
              {preview.candidate_total} candidate(s)
              {preview.skipped_human_state > 0 ? `; ${preview.skipped_human_state} skipped (human review state)` : ""}.
              Identity verify: <strong>{preview.summary.identity_verify}</strong> ·
              skip incomplete: <strong>{preview.summary.identity_skip}</strong> ·
              sources to verify: <strong>{preview.summary.sources_to_verify}</strong> ·
              regulatory approvals to record: <strong>{preview.summary.regulatory_record}</strong> ·
              records with pending claims (untouched): <strong>{preview.summary.records_with_pending_claims}</strong>
            </p>
            {preview.plans.length > 0 && (
              <ul className="mt-2 divide-y divide-slate-200">
                {preview.plans.map((p) => (
                  <li key={p.medicine_id} className="flex flex-wrap gap-x-3 gap-y-1 py-2">
                    <span className="font-medium text-slate-900">{p.generic_name ?? p.medicine_id}</span>
                    <span className="text-xs text-slate-500">{p.jurisdiction ?? "—"}</span>
                    <span className="text-xs">identity: {p.identity}</span>
                    <span className="text-xs">sources: {p.source_ids_to_verify.length}</span>
                    <span className="text-xs">regulatory: {p.regulatory}</span>
                    <span className="text-xs text-slate-500">pending claims: {p.pending_claims}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
        {executeError && <div className="mt-3"><StateBox kind="error" message={executeError} /></div>}
        {executeResult && (
          <div className="mt-3 rounded-xl bg-teal-50 p-3 text-sm text-teal-900" role="status">
            <p>
              Run <strong>{executeResult.run_id}</strong> · {executeResult.queue_label}:
              processed <strong>{executeResult.processed}</strong> record(s) ·
              identity verified: <strong>{executeResult.counts.identity_verified}</strong> ·
              sources verified: <strong>{executeResult.counts.sources_verified}</strong> ·
              regulatory recorded: <strong>{executeResult.counts.regulatory_recorded}</strong> ·
              published: <strong>{executeResult.counts.published}</strong>
              (requested by admin {executeResult.requested_by_admin}).
            </p>
            {executeResult.records.length > 0 && (
              <ul className="mt-2 divide-y divide-teal-100">
                {executeResult.records.map((r) => (
                  <li key={r.medicine_id} className="py-2">
                    <span className="font-medium">{r.generic_name ?? r.medicine_id}</span>
                    <span className="ml-2 text-xs">
                      {Object.entries(r.steps).map(([k, v]) => (
                        <span key={k} className="mr-3">{k}: {Array.isArray(v) ? v.join(", ") || "—" : String(v)}</span>
                      ))}
                    </span>
                    {r.source_failures && r.source_failures.length > 0 && (
                      <span className="text-xs text-red-800">
                        source failures: {r.source_failures.map((f) => f.reason).join("; ")}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            )}
            <p className="mt-1 text-xs">{executeResult.note}</p>
          </div>
        )}
      </section>

      <section aria-label="Publish candidates" className="mt-6 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="text-sm font-semibold text-slate-900">3 · Prepare publication candidates</h2>
        <p className="mt-1 text-sm text-slate-600">
          Lists verified records for a human publication decision.
          <em> Gate-eligible</em> records pass every publication gate as a
          Publisher. <em>Identity-only</em> records need the existing
          Super Admin-assigned bypass (audited, rationale required) in
          Publication — or the optional identity-only publish step of a
          bulk-decide run above, which uses the same audited path.
        </p>
        <div className="mt-3 flex flex-wrap items-end gap-3">
          <div>
            <label htmlFor="auto-candidate-mode" className={labelCls}>Candidate list</label>
            <select id="auto-candidate-mode" value={candidateMode}
              onChange={(e) => setCandidateMode(e.target.value as "eligible" | "identity_only")}
              className={controlCls}>
              <option value="eligible">Gate-eligible (Publisher path)</option>
              <option value="identity_only">Identity-only (Super Admin bypass)</option>
            </select>
          </div>
          <button type="button" onClick={() => void loadCandidates()} disabled={candidatesBusy}
            className="min-h-[44px] rounded-lg border border-slate-300 px-4 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50">
            {candidatesBusy ? "Loading…" : "Load candidates"}
          </button>
          <button type="button" onClick={onOpenPublication}
            className="min-h-[44px] rounded-lg bg-teal-700 px-4 text-sm font-semibold text-white hover:bg-teal-800">
            Open Publication
          </button>
        </div>
        {candidatesMeta && <p className="mt-2 text-xs text-slate-500">{candidatesMeta}</p>}
        {candidates !== null && (
          candidates.length === 0 ? (
            <div className="mt-3"><StateBox kind="empty" message="No candidates match this list right now. Decisions in Medicine Review come first." /></div>
          ) : (
            <ul className="mt-3 divide-y divide-slate-100 text-sm">
              {candidates.map((c) => (
                <li key={c.medicine_id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
                  <span className="font-medium text-slate-900">{c.generic_name}</span>
                  <span className="text-xs text-slate-500">{c.jurisdiction}</span>
                  <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${c.eligible ? "bg-emerald-50 text-emerald-800" : "bg-amber-50 text-amber-800"}`}>
                    {c.eligible ? "gate-eligible" : "needs Super Admin bypass"}
                  </span>
                  {!c.eligible && c.blocked_gate_ids.length > 0 && (
                    <span className="text-xs text-slate-500">blocked: {c.blocked_gate_ids.join(", ")}</span>
                  )}
                </li>
              ))}
            </ul>
          )
        )}
      </section>

      <section aria-label="Evidence packet lookup" className="mt-6 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="text-sm font-semibold text-slate-900">4 · Evidence packet for one medicine</h2>
        <p className="mt-1 text-sm text-slate-600">
          Paste a medicine ID (from Medicine Inventory or Medicine Review)
          to assemble its identity, source, regulatory-evidence and
          eligibility summary with suggested human next steps.
        </p>
        <form className="mt-3 flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); void loadPacket(); }}>
          <div className="min-w-64 flex-1">
            <label htmlFor="auto-packet-id" className={labelCls}>Medicine ID</label>
            <input id="auto-packet-id" type="text" value={packetId} onChange={(e) => setPacketId(e.target.value)}
              placeholder="UUID of the medicine identity" className={controlCls} />
          </div>
          <button type="submit" disabled={packetBusy || !packetId.trim()}
            className="min-h-[44px] rounded-lg border border-slate-300 px-4 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50">
            {packetBusy ? "Loading…" : "Load packet"}
          </button>
        </form>
        {packetError && <div className="mt-3"><StateBox kind="error" message={packetError} /></div>}
        {packet && (
          <div className="mt-4 rounded-xl bg-slate-50 p-4 text-sm">
            <p className="font-semibold text-slate-900">
              {packet.identity.generic_name ?? packet.medicine_id}
              <span className="ml-2 text-xs font-normal text-slate-500">
                {packet.identity.jurisdiction ?? "—"} · identity {packet.identity.verification_status ?? "—"} ·
                regulatory {packet.identity.regulatory_status ?? "—"} · evidence: {packet.regulatory_evidence?.state ?? "—"}
              </span>
            </p>
            <p className="mt-1 text-slate-700">
              Sources: {packet.sources.length} observation(s) · Eligibility:{" "}
              {packet.eligibility.eligible ? "passes all gates" : `blocked (${packet.eligibility.blocked_gate_ids.join(", ") || "see Publication"})`}
            </p>
            <h3 className="mt-3 text-xs font-semibold tracking-wider text-slate-500 uppercase">Suggested human next steps</h3>
            {packet.suggested_next_steps.length === 0 ? (
              <p className="mt-1 text-slate-600">No steps outstanding.</p>
            ) : (
              <ul className="mt-1 list-disc space-y-1 pl-5 text-slate-700">
                {packet.suggested_next_steps.map((s) => <li key={s}>{s}</li>)}
              </ul>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
