// Phase 4.13 Audit Logs view (audit.view area, read-only).
// Rows come from GET /api/admin/audit-logs; the backend enforces the
// permission regardless of what this client renders.
import { useCallback, useEffect, useState } from "react";
import { fetchAuditLogs, formatDateTime, type AuditEntry } from "./api";

const PAGE_SIZE = 7;

export default function AuditLogsView() {
  const [rows, setRows] = useState<AuditEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [eventType, setEventType] = useState("");
  const [appliedType, setAppliedType] = useState("");
  const [offset, setOffset] = useState(0);

  const load = useCallback(() => {
    setError(null);
    fetchAuditLogs({ ...(appliedType ? { event_type: appliedType } : {}), limit: PAGE_SIZE, offset })
      .then((res) => setRows(res.audit_logs))
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load audit logs."));
  }, [appliedType, offset]);

  useEffect(() => { load(); }, [load]);

  return (
    <div>
      <h1 className="text-xl font-bold text-slate-900">Audit Logs</h1>
      <p className="mt-1 text-sm text-slate-600">
        Append-only administrator audit history (authentication, user administration,
        and access denials). Secrets and raw tokens are never recorded here.
      </p>
      <form
        className="mt-4 flex flex-wrap gap-2"
        onSubmit={(e) => { e.preventDefault(); setOffset(0); setAppliedType(eventType.trim()); }}
      >
        <label className="sr-only" htmlFor="audit-event-type">Event type</label>
        <input id="audit-event-type" value={eventType} onChange={(e) => setEventType(e.target.value)}
          placeholder="Filter by event type (e.g. login_failed)…"
          className="min-w-64 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none" />
        <button type="submit" className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700">
          Filter
        </button>
      </form>

      <div className="mt-4">
        {error && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">{error}</p>}
        {!error && rows === null && <p className="rounded-lg border border-slate-200 bg-white px-4 py-6 text-sm text-slate-600">Loading audit logs…</p>}
        {!error && rows !== null && rows.length === 0 && <p className="rounded-lg border border-slate-200 bg-white px-4 py-6 text-sm text-slate-600">No audit entries match.</p>}
        {!error && rows !== null && rows.length > 0 && (
          <>
            <div className="overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm">
              <table className="min-w-full text-left text-sm">
                <thead className="bg-slate-50 text-xs text-slate-500 uppercase">
                  <tr>
                    <th className="px-4 py-3">When</th>
                    <th className="px-4 py-3">Event</th>
                    <th className="px-4 py-3">Outcome</th>
                    <th className="px-4 py-3">Target</th>
                    <th className="px-4 py-3">Reason</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {rows.map((row) => (
                    <tr key={row.id}>
                      <td className="px-4 py-3 whitespace-nowrap text-slate-500">{formatDateTime(row.created_at)}</td>
                      <td className="px-4 py-3 font-medium text-slate-900">{row.event_type}</td>
                      <td className="px-4 py-3 text-slate-700">{row.outcome}</td>
                      <td className="px-4 py-3 text-slate-600">
                        {row.target_type ?? "—"}
                        {row.target_id ? <span className="block font-mono text-xs break-all text-slate-400">{row.target_id}</span> : null}
                      </td>
                      <td className="max-w-md px-4 py-3 break-words text-slate-600">{row.reason ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="mt-3 flex gap-2">
              <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 disabled:opacity-40">Previous</button>
              <button type="button" disabled={rows.length < PAGE_SIZE} onClick={() => setOffset(offset + PAGE_SIZE)}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 disabled:opacity-40">Next</button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
