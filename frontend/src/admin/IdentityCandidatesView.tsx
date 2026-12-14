import { useCallback, useEffect, useState } from "react";
import {
  fetchIdentityCandidateDetail,
  fetchIdentityCandidates,
  fetchReviewItem,
  formatDateTime,
  hasPermission,
  submitReviewDecision,
  verifyIdentityBatch,
  type AdminMe,
  type IdentityCandidateDetail,
  type IdentityCandidateSummary,
  type IdentityCandidatesResponse,
} from "./api";

// Phase 4.32: high-throughput identity verification queue. Readiness is
// always computed server-side by the deterministic identity_match
// algorithm; this view only lets a reviewer inspect candidates, select
// exact-match-ready records, and record explicit decisions. Verification
// never publishes and never implies regulatory approval.

const PAGE_SIZE = 25;
const JURISDICTIONS = ["IN", "US", "GB", "EU", "GLOBAL"];
const CLASSIFICATIONS = [
  "exact_corroboration",
  "normalization_equivalent",
  "unit_equivalent",
  "salt_variant",
  "partial_match",
  "conflicting_evidence",
  "insufficient_evidence",
  "already_verified",
];

function classificationLabel(classification: string): string {
  // Phase 4.33 §2: correspondence with the record's own PIB source row is
  // labelled as such — it is not independent corroboration.
  const labels: Record<string, string> = {
    exact_corroboration: "exact source correspondence",
    normalization_equivalent: "normalized source correspondence",
    unit_equivalent: "unit-equivalent source correspondence",
  };
  return labels[classification] ?? classification.replaceAll("_", " ");
}

function classificationBadge(classification: string) {
  const ready =
    classification === "exact_corroboration" ||
    classification === "normalization_equivalent" ||
    classification === "unit_equivalent";
  const cls = ready
    ? "bg-teal-100 px-2 py-0.5 text-xs font-medium text-teal-900"
    : classification === "already_verified"
      ? "bg-slate-200 px-2 py-0.5 text-xs font-medium text-slate-700"
      : "bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-900";
  return <span className={`rounded-full ${cls}`}>{classificationLabel(classification)}</span>;
}

function textVal(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  return String(value);
}

export function IdentityCandidatesView({ me }: { me: AdminMe }) {
  const canVerify = hasPermission(me, "review.identity.decide");
  const [jurisdiction, setJurisdiction] = useState("IN");
  const [readiness, setReadiness] = useState("ready");
  const [classification, setClassification] = useState("");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState<IdentityCandidatesResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [detailId, setDetailId] = useState<string | null>(null);
  const [detail, setDetail] = useState<IdentityCandidateDetail | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [rationale, setRationale] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const loadList = useCallback(async () => {
    try {
      const body = await fetchIdentityCandidates({
        jurisdiction,
        readiness: readiness || undefined,
        classification: classification || undefined,
        search: search || undefined,
        limit: PAGE_SIZE,
        offset,
      });
      setData(body);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load identity candidates.");
    }
  }, [jurisdiction, readiness, classification, search, offset]);

  useEffect(() => {
    void loadList();
  }, [loadList]);

  const loadDetail = useCallback(async (id: string) => {
    try {
      setDetail(await fetchIdentityCandidateDetail(id));
      setDetailError(null);
    } catch (err) {
      setDetail(null);
      setDetailError(err instanceof Error ? err.message : "Failed to load candidate detail.");
    }
  }, []);

  useEffect(() => {
    if (detailId) void loadDetail(detailId);
  }, [detailId, loadDetail]);

  function toggle(id: string, checked: boolean) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  async function onBatchVerify(event: React.FormEvent) {
    event.preventDefault();
    if (!canVerify || selected.size === 0 || rationale.trim().length < 3 || !confirmed) return;
    setBusy(true);
    setNotice(null);
    try {
      const result = await verifyIdentityBatch([...selected], rationale.trim());
      const verifiedIds = new Set(result.verified.map((v) => v.medicine_id));
      setSelected((prev) => new Set([...prev].filter((id) => !verifiedIds.has(id))));
      const skippedNote = result.skipped
        .slice(0, 5)
        .map((s) => `${s.medicine_id.slice(0, 8)}…: ${s.reason}`)
        .join(" · ");
      setNotice(
        `Verified ${result.verified_count} identit${result.verified_count === 1 ? "y" : "ies"}` +
          `; skipped ${result.skipped_count}.` +
          (skippedNote ? ` Skipped: ${skippedNote}` : ""),
      );
      setConfirmed(false);
      setRationale("");
      await loadList();
      if (detailId && verifiedIds.has(detailId)) await loadDetail(detailId);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "Batch verification failed.");
    } finally {
      setBusy(false);
    }
  }

  async function onDeferItem(itemId: string) {
    if (rationale.trim().length < 3) {
      setDetailError("Enter a rationale (at least 3 characters) before deferring a linked review item.");
      return;
    }
    setBusy(true);
    try {
      const itemDetail = await fetchReviewItem(itemId);
      await submitReviewDecision(itemId, {
        decision: "defer",
        reason: rationale.trim(),
        expected_version: itemDetail.current_version,
        idempotency_key: crypto.randomUUID(),
      });
      setNotice(`Deferred linked review item ${itemId}.`);
      if (detailId) await loadDetail(detailId);
      await loadList();
    } catch (err) {
      setDetailError(err instanceof Error ? err.message : "Defer failed.");
    } finally {
      setBusy(false);
    }
  }

  const items: IdentityCandidateSummary[] = data?.items ?? [];
  const batchReady = canVerify && selected.size > 0 && rationale.trim().length >= 3 && confirmed && !busy;
  const source0 = detail?.sources?.[0];

  return (
    <div>
      <h1 className="text-xl font-bold text-slate-900">Identity verification queue</h1>
      <p className="mt-1 text-sm text-slate-600">
        Deterministic exact-match candidates from authorized source evidence
        ({data?.algorithm ?? "identity_match 1.0.0"}). Readiness is computed server-side for
        every record on every load. Missing fields never count as matching; strengths must
        corroborate the source row component-by-component, denominators included.
        Verification records identity only — it never publishes, verifies claims or sources,
        or implies regulatory approval.
      </p>

      {data && (
        <div className="mt-3 flex flex-wrap gap-2 text-xs">
          <span className="rounded-full bg-slate-100 px-3 py-1 text-slate-700">
            Population ({jurisdiction}): {data.population_total}
          </span>
          <span className="rounded-full bg-teal-100 px-3 py-1 font-medium text-teal-900">
            Batch-ready: {data.ready_total}
          </span>
          {Object.entries(data.counts_by_classification).map(([cls, n]) => (
            <button
              key={cls}
              type="button"
              onClick={() => { setClassification((c) => (c === cls ? "" : cls)); setOffset(0); }}
              className="rounded-full bg-white px-3 py-1 text-slate-600 ring-1 ring-slate-300 hover:bg-slate-50"
              aria-pressed={classification === cls}
            >
              {cls.replaceAll("_", " ")}: {n}
            </button>
          ))}
        </div>
      )}

      <form
        className="mt-4 flex flex-wrap gap-2"
        onSubmit={(e) => { e.preventDefault(); setOffset(0); void loadList(); }}
      >
        <label className="sr-only" htmlFor="cand-jurisdiction">Jurisdiction</label>
        <select
          id="cand-jurisdiction"
          value={jurisdiction}
          onChange={(e) => { setJurisdiction(e.target.value); setOffset(0); setSelected(new Set()); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          {JURISDICTIONS.map((j) => (
            <option key={j} value={j}>{j}</option>
          ))}
        </select>
        <label className="sr-only" htmlFor="cand-readiness">Readiness</label>
        <select
          id="cand-readiness"
          value={readiness}
          onChange={(e) => { setReadiness(e.target.value); setOffset(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="ready">Exact-match ready</option>
          <option value="blocked">Blocked / not ready</option>
          <option value="">All records</option>
        </select>
        <label className="sr-only" htmlFor="cand-classification">Classification</label>
        <select
          id="cand-classification"
          value={classification}
          onChange={(e) => { setClassification(e.target.value); setOffset(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">All classifications</option>
          {CLASSIFICATIONS.map((c) => (
            <option key={c} value={c}>{c.replaceAll("_", " ")}</option>
          ))}
        </select>
        <label className="sr-only" htmlFor="cand-search">Search</label>
        <input
          id="cand-search"
          value={search}
          onChange={(e) => { setSearch(e.target.value); setOffset(0); }}
          placeholder="Search generic name…"
          className="min-w-48 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none"
        />
        <button type="submit" className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700">
          Search
        </button>
      </form>

      {notice && (
        <p role="status" className="mt-3 rounded-lg border border-teal-200 bg-teal-50 px-4 py-3 text-sm text-teal-900">
          {notice}
        </p>
      )}

      <div className="mt-4">
        {error && (
          <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">{error}</p>
        )}
        {!error && !data && <p role="status" className="text-sm text-slate-600">Loading candidates…</p>}
        {data && items.length === 0 && (
          <p role="status" className="rounded-lg border border-slate-200 bg-white px-4 py-6 text-sm text-slate-600">
            No records match these filters.
          </p>
        )}
        {data && items.length > 0 && (
          <>
            <p className="mb-2 text-xs text-slate-500">
              {data.filtered_total} record(s) match · showing {data.filtered_total === 0 ? 0 : offset + 1}–
              {offset + items.length} of {data.filtered_total} · {selected.size} selected for batch verification
            </p>
            <ul className="divide-y divide-slate-200 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
              {items.map((m) => (
                <li key={m.medicine_id} className="flex flex-wrap items-center gap-2 px-4 py-3">
                  <input
                    type="checkbox"
                    aria-label={`Select ${m.generic_name ?? m.medicine_id} for batch verification`}
                    checked={selected.has(m.medicine_id)}
                    disabled={!m.ready_for_batch || !canVerify}
                    onChange={(e) => toggle(m.medicine_id, e.target.checked)}
                    className="h-4 w-4"
                  />
                  <button
                    type="button"
                    onClick={() => setDetailId(detailId === m.medicine_id ? null : m.medicine_id)}
                    aria-current={detailId === m.medicine_id ? "true" : undefined}
                    className="flex flex-wrap items-center gap-2 text-left"
                  >
                    <span className="text-sm font-medium text-slate-900">{textVal(m.generic_name)}</span>
                    <span className="text-xs text-slate-500">
                      {textVal(m.strength_text)} · {textVal(m.dosage_form)}
                    </span>
                    {classificationBadge(m.classification)}
                    <span className="text-xs text-slate-400">{textVal(m.reference_identifier)}</span>
                  </button>
                </li>
              ))}
            </ul>
            <div className="mt-3 flex gap-2">
              <button
                type="button"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm disabled:opacity-40"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={offset + items.length >= data.filtered_total}
                onClick={() => setOffset(offset + PAGE_SIZE)}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm disabled:opacity-40"
              >
                Next
              </button>
            </div>
          </>
        )}
      </div>

      {detailId && (
        <section aria-label="Candidate comparison" className="mt-6 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
          {detailError && (
            <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">{detailError}</p>
          )}
          {!detail && !detailError && <p className="text-sm text-slate-600">Loading comparison…</p>}
          {detail && (
            <>
              <h2 className="text-base font-semibold text-slate-900">
                {textVal(detail.generic_name)}{" "}
                {classificationBadge(detail.classification)}
              </h2>
              <p className="mt-1 text-xs text-slate-500">
                {detail.evidence_basis_note ??
                  "Matched against the record's own authorized PIB source row; this is source correspondence, not independent corroboration."}
              </p>
              <div className="mt-3 overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead>
                    <tr className="border-b border-slate-200 text-xs text-slate-500">
                      <th className="py-1 pr-3 font-medium">Field</th>
                      <th className="py-1 pr-3 font-medium">Identity record</th>
                      <th className="py-1 font-medium">Authorized source row</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr className="border-b border-slate-100">
                      <td className="py-1.5 pr-3 text-slate-500">Generic name</td>
                      <td className="py-1.5 pr-3">{textVal(detail.medicine.generic_name)}</td>
                      <td className="py-1.5">{textVal(source0?.original_text)}</td>
                    </tr>
                    <tr className="border-b border-slate-100">
                      <td className="py-1.5 pr-3 text-slate-500">Strength</td>
                      <td className="py-1.5 pr-3">{textVal(detail.medicine.strength_text)}</td>
                      <td className="py-1.5">{textVal(source0?.original_text)}</td>
                    </tr>
                    <tr className="border-b border-slate-100">
                      <td className="py-1.5 pr-3 text-slate-500">Dosage form</td>
                      <td className="py-1.5 pr-3">{textVal(detail.medicine.dosage_form)}</td>
                      <td className="py-1.5">{textVal(source0?.original_text)}</td>
                    </tr>
                    <tr>
                      <td className="py-1.5 pr-3 text-slate-500">Proposed normalized identity</td>
                      <td className="py-1.5 pr-3" colSpan={2}>
                        {textVal(detail.proposed_normalized_identity?.generic_name)} ·{" "}
                        {textVal(detail.proposed_normalized_identity?.strength_text)} ·{" "}
                        {textVal(detail.proposed_normalized_identity?.dosage_form)}
                      </td>
                    </tr>
                    <tr>
                      <td className="py-1.5 pr-3 text-slate-500">Provenance</td>
                      <td className="py-1.5 pr-3">
                        {textVal(detail.evidence.reference_identifier)} · algorithm{" "}
                        {textVal(detail.evidence.algorithm)}
                      </td>
                      <td className="py-1.5 break-all text-xs">
                        source_hash {textVal(detail.evidence.source_hash)} · row_hash{" "}
                        {textVal(detail.evidence.source_row_hash)} · artifact{" "}
                        {textVal(detail.evidence.artifact_id)} · parser {textVal(detail.evidence.parser)}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <h3 className="mt-4 text-sm font-semibold text-slate-900">Why this classification</h3>
              <ul className="mt-1 list-disc pl-5 text-sm text-slate-700">
                {detail.reasons.map((r, i) => (
                  <li key={i}>{r}</li>
                ))}
              </ul>
              <pre className="mt-3 overflow-x-auto rounded-lg bg-slate-50 p-3 text-xs text-slate-600">
                {JSON.stringify(detail.comparison, null, 1)}
              </pre>
              <h3 className="mt-4 text-sm font-semibold text-slate-900">Ingredients</h3>
              {detail.ingredients && detail.ingredients.length > 0 ? (
                <ul className="mt-1 list-disc pl-5 text-sm text-slate-700">
                  {detail.ingredients.map((ing, i) => (
                    <li key={i}>
                      {ing.name} · {textVal(ing.strength_text)} · in generic name:{" "}
                      {ing.name_in_generic ? "yes" : "no"}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-1 text-sm text-slate-500">No structured ingredient rows linked.</p>
              )}
              <h3 className="mt-4 text-sm font-semibold text-slate-900">Audit history</h3>
              <ul className="mt-1 space-y-0.5 text-xs text-slate-600">
                {(detail.audit_history?.medicine_audit_log ?? []).map((row, i) => (
                  <li key={`m-${i}`}>
                    medicine_audit_log · {textVal(row.action)} · {textVal(row.actor)}
                    {row.actor_type === "automation" ? " (automation)" : ""} ·{" "}
                    {formatDateTime(row.created_at)}
                  </li>
                ))}
                {(detail.audit_history?.admin_audit_logs ?? []).map((row, i) => (
                  <li key={`a-${i}`}>
                    admin_audit_logs · {textVal(row.event_type)} ({textVal(row.outcome)}) ·{" "}
                    {formatDateTime(row.created_at)}
                    {row.reason ? ` · ${String(row.reason).slice(0, 160)}` : ""}
                  </li>
                ))}
                {!detail.audit_history?.medicine_audit_log?.length &&
                  !detail.audit_history?.admin_audit_logs?.length && (
                    <li>No audit rows recorded for this medicine.</li>
                  )}
              </ul>
              {detail.linked_items.length > 0 && (
                <>
                  <h3 className="mt-4 text-sm font-semibold text-slate-900">Linked review items</h3>
                  <ul className="mt-1 space-y-1 text-sm text-slate-700">
                    {detail.linked_items.map((it) => (
                      <li key={it.item_id} className="flex flex-wrap items-center gap-2">
                        <span>
                          {it.item_id} ({it.item_type}) · latest decision: {textVal(it.latest_decision)}
                        </span>
                        {canVerify && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void onDeferItem(it.item_id)}
                            className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs hover:bg-slate-50 disabled:opacity-40"
                          >
                            Defer via this item (uses rationale below)
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </>
          )}
        </section>
      )}

      <form onSubmit={onBatchVerify} className="mt-6 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
        <h2 className="text-base font-semibold text-slate-900">Batch identity verification</h2>
        <p className="mt-1 text-sm text-slate-600">
          Applies only to selected <strong>batch-ready</strong> records. Each record is
          re-classified server-side and verified individually with its own audit trail;
          anything no longer ready is skipped with a stated reason. The same rationale is
          recorded on every item in the batch. To defer instead, leave records unselected,
          or defer a linked review item from the comparison panel above.
        </p>
        {!canVerify && (
          <p className="mt-2 text-sm text-amber-800">
            Your roles do not include <code>review.identity.decide</code>; you can inspect
            candidates but cannot verify identities.
          </p>
        )}
        <label className="mt-3 block text-sm font-medium text-slate-700" htmlFor="cand-rationale">
          Rationale (recorded on every verified item)
        </label>
        <textarea
          id="cand-rationale"
          value={rationale}
          onChange={(e) => setRationale(e.target.value)}
          rows={3}
          maxLength={2000}
          placeholder="e.g. Exact PIB annexure row corroboration checked component-by-component against source hashes."
          className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none"
        />
        <label className="mt-2 flex items-center gap-2 text-sm text-slate-700">
          <input
            type="checkbox"
            checked={confirmed}
            onChange={(e) => setConfirmed(e.target.checked)}
            className="h-4 w-4"
          />
          I inspected the selected candidates and their source evidence.
        </label>
        <div className="mt-3 flex flex-wrap gap-2">
          <button
            type="submit"
            disabled={!batchReady}
            className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-40"
          >
            Verify {selected.size} selected identit{selected.size === 1 ? "y" : "ies"}
          </button>
          <button
            type="button"
            disabled={selected.size === 0}
            onClick={() => { setSelected(new Set()); setConfirmed(false); }}
            className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm disabled:opacity-40"
          >
            Clear selection
          </button>
        </div>
      </form>
    </div>
  );
}
