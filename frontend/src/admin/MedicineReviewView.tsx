// Phase 4.49 medicine review workspace: queue + evidence detail + audited
// decisions (identity, source, regulatory, review state, bulk publish).
//
// The backend is authoritative for every gate and permission; this view
// only hides controls the session lacks (display hint) and renders server
// results verbatim, including per-record bulk failures. No reviewer
// identity is ever sent in payloads -- the backend derives it from the
// session. Identity verification, source verification, regulatory
// verification and clinical review remain separate decision areas.

import { useCallback, useEffect, useRef, useState } from "react";
import {
  bulkAssignReview,
  bulkPublishMedicines,
  decideMedicineSource,
  fetchMedicineReviewDetail,
  fetchReviewOverview,
  fetchReviewQueue,
  fetchSources,
  formatDateTime,
  hasPermission,
  recordRegulatoryVerification,
  rejectMedicineIdentity,
  setMedicineReviewState,
  verifyMedicineIdentity,
  type AdminMe,
  type MedicineReviewDetail,
  type ReviewOverview,
  type ReviewQueueRow,
} from "./api";

const PAGE_SIZE = 25;
const JURISDICTIONS = ["IN", "US", "GLOBAL", "GB", "EU"];
const MISSING_OPTIONS: Array<[string, string]> = [
  ["", "Any completeness"],
  ["strength", "Missing strength"],
  ["dosage_form", "Missing dosage form"],
  ["manufacturer", "Missing manufacturer"],
  ["route", "Missing route"],
  ["brands", "No brand evidence"],
  ["ingredients", "No ingredients"],
  ["verified_source", "No verified source"],
  ["sources", "No sources"],
];
const CLINICAL_OPTIONS: Array<[string, string]> = [
  ["", "Any clinical state"],
  ["no_claims", "No claims"],
  ["has_verified_claim", "Has verified claim"],
  ["has_undecided_claim", "Has undecided claims"],
];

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

function Chip({ children, tone = "slate" }: { children: React.ReactNode; tone?: string }) {
  const tones: Record<string, string> = {
    slate: "bg-slate-100 text-slate-700",
    teal: "bg-teal-50 text-teal-800",
    amber: "bg-amber-50 text-amber-800",
    red: "bg-red-50 text-red-800",
    green: "bg-emerald-50 text-emerald-800",
  };
  return (
    <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ${tones[tone] ?? tones.slate}`}>
      {children}
    </span>
  );
}

function statusTone(status: string | null | undefined): string {
  if (status === "verified" || status === "approved") return "green";
  if (status === "rejected" || status === "withdrawn" || status === "restricted") return "red";
  if (status === "pending_review" || status === "unknown") return "amber";
  return "slate";
}

type ConfirmKind =
  | { kind: "verify-identity"; medicineId: string }
  | { kind: "reject-identity"; medicineId: string }
  | { kind: "needs-evidence"; medicineId: string }
  | { kind: "source-decision"; sourceRowId: string; decision: string }
  | { kind: "bulk-publish"; ids: string[] }
  | { kind: "bulk-assign"; ids: string[]; assignee: string | null };

const CONFIRM_COPY: Record<ConfirmKind["kind"], { title: string; body: string; action: string }> = {
  "verify-identity": {
    title: "Verify medicine identity",
    body: "Records an identity-only verification under your session. This does not verify sources, approve the medicine regulatorily, or publish anything.",
    action: "Verify identity",
  },
  "reject-identity": {
    title: "Reject medicine identity",
    body: "Marks this identity rejected. The record and its evidence are preserved; publication gates will keep blocking it.",
    action: "Reject identity",
  },
  "needs-evidence": {
    title: "Mark needs additional evidence",
    body: "Moves this record to the needs-evidence review state with your rationale recorded. Verification state is unchanged.",
    action: "Mark needs evidence",
  },
  "source-decision": {
    title: "Confirm source decision",
    body: "Records this decision for the single source observation only. It does not verify the medicine identity or any clinical claim.",
    action: "Record decision",
  },
  "bulk-publish": {
    title: "Bulk publish selected records",
    body: "Each record is re-checked against every publication gate server-side. Blocked records are skipped with reasons and listed afterwards; nothing is published silently. A Super Admin bypass, when the gates block, is recorded per record in the audit log.",
    action: "Publish eligible records",
  },
  "bulk-assign": {
    title: "Confirm bulk assignment",
    body: "Assigns (or unassigns) each selected record individually, with a per-record audit entry. Records that fail are listed afterwards.",
    action: "Apply assignment",
  },
};

function ConfirmDialog({
  confirm,
  busy,
  onCancel,
  onConfirm,
}: {
  confirm: ConfirmKind;
  busy: boolean;
  onCancel: () => void;
  onConfirm: (rationale: string) => void;
}) {
  const [rationale, setRationale] = useState("");
  const cancelRef = useRef<HTMLButtonElement>(null);
  const copy = CONFIRM_COPY[confirm.kind];
  const needsEvidenceRef = confirm.kind === "bulk-assign" ? "" : "";
  void needsEvidenceRef;

  useEffect(() => {
    cancelRef.current?.focus();
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") onCancel();
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onCancel]);

  const valid = rationale.trim().length >= 3;
  return (
    <div className="fixed inset-0 z-50 flex items-end justify-center bg-slate-900/50 p-4 sm:items-center" role="presentation">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="confirm-title"
        className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-xl"
      >
        <h2 id="confirm-title" className="text-lg font-bold text-slate-900">{copy.title}</h2>
        <p className="mt-2 text-sm text-slate-600">{copy.body}</p>
        <label className="mt-4 block text-sm font-medium text-slate-800" htmlFor="confirm-rationale">
          Rationale (required, recorded in the audit log)
        </label>
        <textarea
          id="confirm-rationale"
          value={rationale}
          onChange={(e) => setRationale(e.target.value)}
          rows={3}
          className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none"
          placeholder="Why is this decision correct for the selected record(s)?"
        />
        <div className="mt-5 flex flex-wrap justify-end gap-2">
          <button
            ref={cancelRef}
            type="button"
            onClick={onCancel}
            disabled={busy}
            className="min-h-[44px] rounded-lg border border-slate-300 px-4 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-60"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={!valid || busy}
            onClick={() => onConfirm(rationale.trim())}
            className="min-h-[44px] rounded-lg bg-teal-700 px-4 text-sm font-semibold text-white hover:bg-teal-800 disabled:opacity-50"
          >
            {busy ? "Working…" : copy.action}
          </button>
        </div>
      </div>
    </div>
  );
}

interface BulkResult {
  title: string;
  ok: string[];
  failed: Array<{ id: string; reason: string }>;
}

export default function MedicineReviewView({ me, initialDetailId }: { me: AdminMe; initialDetailId?: string | null }) {
  const canDecide = hasPermission(me, "review.identity.decide");
  const canRegulatory = hasPermission(me, "review.regulatory.verify");
  const canPublish = hasPermission(me, "review.publish");
  const canSourceDecide = hasPermission(me, "sources.licence.review");
  const isSuperAdmin = me.roles.includes("Super Admin");

  const [overview, setOverview] = useState<ReviewOverview | null>(null);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  const [sources, setSources] = useState<Array<{ source_id: string; display_name: string }>>([]);
  const [rows, setRows] = useState<ReviewQueueRow[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [offset, setOffset] = useState(0);

  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [jurisdiction, setJurisdiction] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [identityStatus, setIdentityStatus] = useState("");
  const [regulatoryStatus, setRegulatoryStatus] = useState("");
  const [published, setPublished] = useState("");
  const [reviewState, setReviewState] = useState("");
  const [missing, setMissing] = useState("");
  const [clinical, setClinical] = useState("");
  const [regulatoryEvidence, setRegulatoryEvidence] = useState("");
  const [sort, setSort] = useState("priority");

  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [detail, setDetail] = useState<MedicineReviewDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [confirm, setConfirm] = useState<ConfirmKind | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [bulkResult, setBulkResult] = useState<BulkResult | null>(null);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(search.trim()), 400);
    return () => clearTimeout(t);
  }, [search]);

  useEffect(() => { setOffset(0); }, [debouncedSearch, jurisdiction, sourceId, identityStatus, regulatoryStatus, published, reviewState, missing, clinical, regulatoryEvidence, sort]);

  const reloadOverview = useCallback(() => {
    fetchReviewOverview()
      .then(setOverview)
      .catch((e) => setOverviewError(e instanceof Error ? e.message : "Could not load the overview."));
  }, []);

  useEffect(() => { reloadOverview(); }, [reloadOverview]);

  useEffect(() => {
    fetchSources()
      .then((r) => setSources(r.sources.map((s) => ({ source_id: s.source_id, display_name: s.display_name }))))
      .catch(() => setSources([]));
  }, []);

  useEffect(() => {
    setLoading(true);
    setListError(null);
    fetchReviewQueue({
      jurisdiction: jurisdiction || undefined,
      source_id: sourceId || undefined,
      search: debouncedSearch || undefined,
      verification_status: identityStatus || undefined,
      regulatory_status: regulatoryStatus || undefined,
      published: published || undefined,
      review_state: reviewState || undefined,
      missing: missing || undefined,
      clinical: clinical || undefined, regulatory_evidence: regulatoryEvidence || undefined,
      sort,
      limit: PAGE_SIZE,
      offset,
    })
      .then((r) => { setRows(r.items); setTotal(r.total); })
      .catch((e) => setListError(e instanceof Error ? e.message : "Could not load the review queue."))
      .finally(() => setLoading(false));
  }, [debouncedSearch, jurisdiction, sourceId, identityStatus, regulatoryStatus, published, reviewState, missing, clinical, regulatoryEvidence, sort, offset]);

  const openDetail = useCallback((medicineId: string) => {
    setDetail(null);
    setDetailLoading(true);
    fetchMedicineReviewDetail(medicineId)
      .then(setDetail)
      .catch((e) => setActionError(e instanceof Error ? e.message : "Could not load the medicine detail."))
      .finally(() => setDetailLoading(false));
  }, []);

  // Phase 4.51: deep-link from Inventory / Source Data explorer.
  useEffect(() => {
    if (initialDetailId) openDetail(initialDetailId);
  }, [initialDetailId, openDetail]);

  const refreshAfterWrite = useCallback((message: string) => {
    setNotice(message);
    reloadOverview();
    if (detail) openDetail(detail.medicine.id);
    // Reload current queue page.
    fetchReviewQueue({
      jurisdiction: jurisdiction || undefined, source_id: sourceId || undefined,
      search: debouncedSearch || undefined, verification_status: identityStatus || undefined,
      regulatory_status: regulatoryStatus || undefined, published: published || undefined,
      review_state: reviewState || undefined, missing: missing || undefined,
      clinical: clinical || undefined, regulatory_evidence: regulatoryEvidence || undefined, sort, limit: PAGE_SIZE, offset,
    }).then((r) => { setRows(r.items); setTotal(r.total); }).catch(() => undefined);
  }, [detail, openDetail, reloadOverview, jurisdiction, sourceId, debouncedSearch, identityStatus, regulatoryStatus, published, reviewState, missing, clinical, regulatoryEvidence, sort, offset]);

  async function runConfirm(rationale: string) {
    if (!confirm) return;
    setBusy(true);
    setActionError(null);
    try {
      if (confirm.kind === "verify-identity") {
        await verifyMedicineIdentity(confirm.medicineId, rationale);
        setConfirm(null);
        refreshAfterWrite("Identity verified (identity only). Publication gates still apply.");
      } else if (confirm.kind === "reject-identity") {
        await rejectMedicineIdentity(confirm.medicineId, rationale);
        setConfirm(null);
        refreshAfterWrite("Identity rejected; the record remains preserved for audit.");
      } else if (confirm.kind === "needs-evidence") {
        await setMedicineReviewState(confirm.medicineId, { state: "needs_evidence", rationale });
        setConfirm(null);
        refreshAfterWrite("Record marked needs additional evidence.");
      } else if (confirm.kind === "source-decision") {
        await decideMedicineSource(confirm.sourceRowId, { decision: confirm.decision, rationale });
        setConfirm(null);
        refreshAfterWrite(`Source decision recorded: ${confirm.decision}.`);
      } else if (confirm.kind === "bulk-publish") {
        const r = await bulkPublishMedicines(confirm.ids, rationale);
        setBulkResult({
          title: "Bulk publication results",
          ok: r.published.map((p) => `${String(p.medicine_id)}${p.super_admin_bypass ? " (Super Admin bypass recorded)" : ""}`),
          failed: r.skipped.map((s) => ({ id: s.medicine_id, reason: s.reason })),
        });
        setSelected(new Set());
        setConfirm(null);
        refreshAfterWrite(`Published ${r.published_count}; skipped ${r.skipped_count}.`);
      } else if (confirm.kind === "bulk-assign") {
        const r = await bulkAssignReview(confirm.ids, confirm.assignee, rationale);
        setBulkResult({
          title: confirm.assignee ? "Bulk assignment results" : "Bulk unassignment results",
          ok: r.updated.map((u) => String(u.medicine_id)),
          failed: r.skipped.map((s) => ({ id: s.medicine_id, reason: s.reason })),
        });
        setSelected(new Set());
        setConfirm(null);
        refreshAfterWrite(`Updated ${r.updated_count}; skipped ${r.skipped_count}.`);
      }
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "The action failed. No change was made by this request.");
    } finally {
      setBusy(false);
    }
  }

  function toggleRow(id: string, checked: boolean) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (checked) next.add(id); else next.delete(id);
      return next;
    });
  }

  const page = Math.floor(offset / PAGE_SIZE) + 1;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const selectCtrl = "min-h-[44px] w-full rounded-lg border border-slate-300 px-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none";

  return (
    <div>
      <h1 className="text-xl font-bold text-slate-900">Medicine review workspace</h1>
      <p className="mt-1 text-sm text-slate-600">
        Pending identities with their evidence. Identity, source, regulatory and
        clinical decisions stay separate; publication re-checks every gate
        server-side. Counts below are live database values.
      </p>

      {overviewError && <div className="mt-4"><StateBox kind="error" message={overviewError} /></div>}
      {overview && (
        <div className="mt-5 grid grid-cols-2 gap-3 xl:grid-cols-4" aria-label="Review overview">
          {[
            ["Medicine identities", overview.totals.total, `${overview.totals.published} published`],
            ["Pending identity review", overview.totals.pending_identity, `${overview.totals.identity_verified} identity-verified`],
            ["Regulatory approved (recorded)", overview.totals.regulatory_approved, "never inferred across jurisdictions"],
            ["Approval-evidence candidates", overview.regulatory_evidence?.approval_evidence_candidates ?? "—", "stored FDA/CDSCO evidence; decisions still need a reviewer"],
            ["Gate-eligible candidates", overview.publication.eligible, `${overview.publication.gate_prefilter_candidates} pass the data pre-filter`],
            ["Unassigned", overview.review_workload["unassigned"] ?? 0, "awaiting a reviewer"],
            ["In review", overview.review_workload["in_review"] ?? 0, ""],
            ["Needs evidence", overview.review_workload["needs_evidence"] ?? 0, ""],
            ["Rejected identities", overview.totals.rejected, `${overview.brands.brand_rows} brand rows · ${overview.brands.medicines_with_brands} branded medicines`],
          ].map(([label, value, detailText]) => (
            <div key={String(label)} className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
              <p className="text-xs font-semibold tracking-wider text-slate-500 uppercase">{label}</p>
              <p className="mt-1 text-2xl font-bold text-slate-900">{value}</p>
              {detailText ? <p className="mt-1 text-xs text-slate-500">{detailText}</p> : null}
            </div>
          ))}
        </div>
      )}

      {(notice || actionError) && (
        <p role={actionError ? "alert" : "status"} className={`mt-4 rounded-lg border px-4 py-3 text-sm ${actionError ? "border-red-200 bg-red-50 text-red-800" : "border-teal-200 bg-teal-50 text-teal-900"}`}>
          {actionError ?? notice}
        </p>
      )}

      {bulkResult && (
        <section aria-label={bulkResult.title} className="mt-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900">{bulkResult.title}</h2>
            <button type="button" onClick={() => setBulkResult(null)} className="min-h-[44px] rounded-lg border border-slate-300 px-3 text-sm font-medium text-slate-700 hover:bg-slate-100">
              Dismiss
            </button>
          </div>
          <p className="mt-2 text-sm text-slate-600">{bulkResult.ok.length} succeeded · {bulkResult.failed.length} skipped</p>
          {bulkResult.failed.length > 0 && (
            <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-slate-700">
              {bulkResult.failed.map((f) => (
                <li key={f.id}><span className="font-mono text-xs">{f.id}</span> — {f.reason}</li>
              ))}
            </ul>
          )}
        </section>
      )}

      <section aria-label="Queue filters" className="mt-6 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label htmlFor="rq-search" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Search</label>
            <input id="rq-search" type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Generic, brand, ingredient, manufacturer" className="mt-1 min-h-[44px] w-full rounded-lg border border-slate-300 px-3 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none" />
          </div>
          <div>
            <label htmlFor="rq-jurisdiction" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Jurisdiction</label>
            <select id="rq-jurisdiction" value={jurisdiction} onChange={(e) => setJurisdiction(e.target.value)} className={`mt-1 ${selectCtrl}`}>
              <option value="">All jurisdictions</option>
              {JURISDICTIONS.map((j) => <option key={j} value={j}>{j}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor="rq-source" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Source</label>
            <select id="rq-source" value={sourceId} onChange={(e) => setSourceId(e.target.value)} className={`mt-1 ${selectCtrl}`}>
              <option value="">All sources</option>
              {sources.map((s) => <option key={s.source_id} value={s.source_id}>{s.display_name}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor="rq-sort" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Sort</label>
            <select id="rq-sort" value={sort} onChange={(e) => setSort(e.target.value)} className={`mt-1 ${selectCtrl}`}>
              <option value="priority">Review priority</option>
              <option value="updated">Recently updated</option>
              <option value="generic">Generic name</option>
              <option value="created">Recently created</option>
            </select>
          </div>
          <div>
            <label htmlFor="rq-identity" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Identity status</label>
            <select id="rq-identity" value={identityStatus} onChange={(e) => setIdentityStatus(e.target.value)} className={`mt-1 ${selectCtrl}`}>
              <option value="">Any</option><option value="pending_review">Pending review</option><option value="verified">Verified</option><option value="rejected">Rejected</option>
            </select>
          </div>
          <div>
            <label htmlFor="rq-regulatory" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Regulatory status</label>
            <select id="rq-regulatory" value={regulatoryStatus} onChange={(e) => setRegulatoryStatus(e.target.value)} className={`mt-1 ${selectCtrl}`}>
              <option value="">Any</option><option value="approved">Approved</option><option value="unknown">Unknown</option><option value="withdrawn">Withdrawn</option><option value="restricted">Restricted</option>
            </select>
          </div>
          <div>
            <label htmlFor="rq-published" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Publication</label>
            <select id="rq-published" value={published} onChange={(e) => setPublished(e.target.value)} className={`mt-1 ${selectCtrl}`}>
              <option value="">Any</option><option value="false">Unpublished</option><option value="true">Published</option>
            </select>
          </div>
          <div>
            <label htmlFor="rq-state" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Review state</label>
            <select id="rq-state" value={reviewState} onChange={(e) => setReviewState(e.target.value)} className={`mt-1 ${selectCtrl}`}>
              <option value="">Any</option><option value="unassigned">Unassigned</option><option value="assigned">Assigned</option><option value="in_review">In review</option><option value="needs_evidence">Needs evidence</option><option value="blocked">Blocked</option>
            </select>
          </div>
          <div>
            <label htmlFor="rq-missing" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Missing evidence</label>
            <select id="rq-missing" value={missing} onChange={(e) => setMissing(e.target.value)} className={`mt-1 ${selectCtrl}`}>
              {MISSING_OPTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor="rq-clinical" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Clinical state</label>
            <select id="rq-clinical" value={clinical} onChange={(e) => setClinical(e.target.value)} className={`mt-1 ${selectCtrl}`}>
              {CLINICAL_OPTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor="rq-evidence" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Regulatory evidence</label>
            <select id="rq-evidence" value={regulatoryEvidence} onChange={(e) => setRegulatoryEvidence(e.target.value)} className={`mt-1 ${selectCtrl}`}>
              <option value="">Any evidence state</option>
              <option value="official_approval_evidence">Official approval evidence found</option>
              <option value="official_withdrawal_evidence">Official withdrawal evidence found</option>
              <option value="evidence_incomplete">Evidence incomplete</option>
              <option value="conflicting_evidence">Conflicting evidence</option>
              <option value="no_authoritative_evidence">No authoritative evidence located</option>
            </select>
          </div>
        </div>
      </section>

      {selected.size > 0 && (
        <div className="sticky bottom-0 z-10 mt-4 flex flex-wrap items-center gap-2 rounded-2xl border border-teal-200 bg-teal-50 p-3 shadow-sm" role="region" aria-label="Bulk actions">
          <span className="text-sm font-semibold text-teal-900">{selected.size} selected</span>
          {canDecide && (
            <>
              <button type="button" onClick={() => setConfirm({ kind: "bulk-assign", ids: [...selected], assignee: me.user.id })} className="min-h-[44px] rounded-lg bg-teal-700 px-3 text-sm font-semibold text-white hover:bg-teal-800">Assign to me</button>
              <button type="button" onClick={() => setConfirm({ kind: "bulk-assign", ids: [...selected], assignee: null })} className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 text-sm font-medium text-slate-700 hover:bg-slate-100">Unassign</button>
            </>
          )}
          {canPublish && (
            <button type="button" onClick={() => setConfirm({ kind: "bulk-publish", ids: [...selected] })} className="min-h-[44px] rounded-lg bg-slate-900 px-3 text-sm font-semibold text-white hover:bg-slate-700">Bulk publish…</button>
          )}
          <button type="button" onClick={() => setSelected(new Set())} className="min-h-[44px] rounded-lg px-3 text-sm font-medium text-teal-800 underline">Clear selection</button>
        </div>
      )}

      {loading ? (
        <div className="mt-4"><StateBox kind="loading" message="Loading review queue…" /></div>
      ) : listError ? (
        <div className="mt-4"><StateBox kind="error" message={listError} /></div>
      ) : rows.length === 0 ? (
        <div className="mt-4"><StateBox kind="empty" message="No medicine identities match these filters." /></div>
      ) : (
        <>
          {/* Desktop table */}
          <div className="mt-4 hidden overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm md:block">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="border-b border-slate-200 text-xs tracking-wider text-slate-500 uppercase">
                  <th className="px-3 py-3"><span className="sr-only">Select</span></th>
                  <th className="px-3 py-3">Medicine</th>
                  <th className="px-3 py-3">Strength / form</th>
                  <th className="px-3 py-3">Manufacturer</th>
                  <th className="px-3 py-3">Sources</th>
                  <th className="px-3 py-3">Claims</th>
                  <th className="px-3 py-3">Identity</th>
                  <th className="px-3 py-3">Regulatory</th>
                  <th className="px-3 py-3">Review</th>
                  <th className="px-3 py-3">Priority</th>
                  <th className="px-3 py-3"><span className="sr-only">Open</span></th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} className="border-b border-slate-100 last:border-0">
                    <td className="px-3 py-3">
                      <input type="checkbox" aria-label={`Select ${r.generic_name}`} checked={selected.has(r.id)} onChange={(e) => toggleRow(r.id, e.target.checked)} className="h-5 w-5 accent-teal-700" />
                    </td>
                    <td className="px-3 py-3">
                      <p className="font-medium text-slate-900">{r.generic_name}</p>
                      <p className="text-xs text-slate-500">
                        {r.country_code ?? "—"}{r.brands.length ? ` · ${r.brands.slice(0, 3).join(", ")}${r.brands.length > 3 ? ` +${r.brands.length - 3}` : ""}` : ""}
                      </p>
                      <p className="text-xs text-slate-400">{r.ingredients.slice(0, 3).join(", ") || "no ingredients recorded"}</p>
                    </td>
                    <td className="px-3 py-3 text-slate-700">{r.strength_text ?? "—"}<br /><span className="text-xs text-slate-500">{r.dosage_form ?? "—"}</span></td>
                    <td className="px-3 py-3 text-slate-700">{r.manufacturer ?? "—"}</td>
                    <td className="px-3 py-3 text-slate-700">{r.source_count} ({r.verified_source_count} verified)</td>
                    <td className="px-3 py-3 text-slate-700">{r.verified_claim_count} verified · {r.undecided_claim_count} undecided</td>
                    <td className="px-3 py-3"><Chip tone={statusTone(r.verification_status)}>{r.verification_status ?? "—"}</Chip>{r.is_published ? <span className="ml-1"><Chip tone="teal">published</Chip></span> : null}</td>
                    <td className="px-3 py-3"><Chip tone={statusTone(r.regulatory_status)}>{r.regulatory_status ?? "—"}</Chip>{r.regulatory_evidence_state ? <span className="mt-1 block text-xs text-slate-500">evidence: {r.regulatory_evidence_state}</span> : null}</td>
                    <td className="px-3 py-3 text-slate-700">{r.review_state}{r.assignee_email ? <span className="block text-xs text-slate-500">{r.assignee_email}</span> : null}</td>
                    <td className="px-3 py-3 text-slate-700" title={r.priority_reasons.join("; ")}>{r.priority_score}</td>
                    <td className="px-3 py-3">
                      <button type="button" onClick={() => openDetail(r.id)} className="min-h-[44px] rounded-lg border border-slate-300 px-3 text-sm font-medium text-slate-700 hover:bg-slate-100">Review</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* Mobile cards */}
          <div className="mt-4 grid gap-3 md:hidden">
            {rows.map((r) => (
              <article key={r.id} className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <h3 className="font-semibold text-slate-900">{r.generic_name}</h3>
                    <p className="text-xs text-slate-500">{r.country_code ?? "—"} · {r.manufacturer ?? "manufacturer unknown"}</p>
                  </div>
                  <input type="checkbox" aria-label={`Select ${r.generic_name}`} checked={selected.has(r.id)} onChange={(e) => toggleRow(r.id, e.target.checked)} className="h-6 w-6 shrink-0 accent-teal-700" />
                </div>
                <p className="mt-2 text-sm text-slate-700">{r.strength_text ?? "strength —"} · {r.dosage_form ?? "form —"}</p>
                {r.brands.length > 0 && <p className="mt-1 text-sm text-slate-600">Brands: {r.brands.slice(0, 3).join(", ")}</p>}
                <div className="mt-3 flex flex-wrap gap-1">
                  <Chip tone={statusTone(r.verification_status)}>{r.verification_status ?? "—"}</Chip>
                  <Chip tone={statusTone(r.regulatory_status)}>{r.regulatory_status ?? "—"}</Chip>
                  {r.regulatory_evidence_state ? <Chip>{r.regulatory_evidence_state}</Chip> : null}
                  <Chip>{r.review_state}</Chip>
                  <Chip>{r.source_count} source(s)</Chip>
                  <Chip>priority {r.priority_score}</Chip>
                  {r.is_published && <Chip tone="teal">published</Chip>}
                </div>
                <button type="button" onClick={() => openDetail(r.id)} className="mt-3 min-h-[44px] w-full rounded-lg bg-teal-700 px-3 text-sm font-semibold text-white hover:bg-teal-800">Review record</button>
              </article>
            ))}
          </div>
        </>
      )}

      {!loading && !listError && total > 0 && (
        <nav aria-label="Queue pagination" className="mt-4 flex items-center justify-between">
          <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))} className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-4 text-sm font-medium text-slate-700 disabled:opacity-50">Previous</button>
          <p className="text-sm text-slate-600">Page {page} of {pageCount} · {total} records</p>
          <button type="button" disabled={offset + PAGE_SIZE >= total} onClick={() => setOffset(offset + PAGE_SIZE)} className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-4 text-sm font-medium text-slate-700 disabled:opacity-50">Next</button>
        </nav>
      )}

      {detailLoading && <div className="mt-6"><StateBox kind="loading" message="Loading medicine evidence…" /></div>}
      {detail && (
        <MedicineDetail
          detail={detail}
          me={me}
          canDecide={canDecide}
          canRegulatory={canRegulatory}
          canPublish={canPublish}
          canSourceDecide={canSourceDecide}
          isSuperAdmin={isSuperAdmin}
          onClose={() => setDetail(null)}
          onConfirm={setConfirm}
          onRefresh={(msg) => refreshAfterWrite(msg)}
          onError={setActionError}
        />
      )}

      {confirm && (
        <ConfirmDialog
          confirm={confirm}
          busy={busy}
          onCancel={() => setConfirm(null)}
          onConfirm={runConfirm}
        />
      )}
    </div>
  );
}

function DetailSection({ id, title, children }: { id: string; title: string; children: React.ReactNode }) {
  return (
    <section aria-labelledby={`ds-${id}`} className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <h3 id={`ds-${id}`} className="text-sm font-semibold tracking-wide text-slate-900 uppercase">{title}</h3>
      <div className="mt-3">{children}</div>
    </section>
  );
}

function MedicineDetail({
  detail, me, canDecide, canRegulatory, canPublish, canSourceDecide, isSuperAdmin,
  onClose, onConfirm, onRefresh, onError,
}: {
  detail: MedicineReviewDetail;
  me: AdminMe;
  canDecide: boolean;
  canRegulatory: boolean;
  canPublish: boolean;
  canSourceDecide: boolean;
  isSuperAdmin: boolean;
  onClose: () => void;
  onConfirm: (c: ConfirmKind) => void;
  onRefresh: (msg: string) => void;
  onError: (msg: string) => void;
}) {
  const m = detail.medicine;
  const [regDecision, setRegDecision] = useState("approved");
  const [regAuthority, setRegAuthority] = useState("");
  const [regReference, setRegReference] = useState("");
  const [regEffective, setRegEffective] = useState("");
  const [regExpires, setRegExpires] = useState("");
  const [regEvidence, setRegEvidence] = useState("");
  const [regRationale, setRegRationale] = useState("");
  const [regBusy, setRegBusy] = useState(false);
  const [stateBusy, setStateBusy] = useState(false);

  async function submitRegulatory() {
    setRegBusy(true);
    onError("");
    try {
      await recordRegulatoryVerification(String(m.id), {
        decision: regDecision,
        rationale: regRationale.trim(),
        authority: regAuthority.trim() || null,
        reference_identifier: regReference.trim() || null,
        effective_on: regEffective || null,
        expires_on: regExpires || null,
        evidence_reference: regEvidence.trim() || null,
      });
      onRefresh(`Regulatory decision recorded: ${regDecision} for ${String(m.country_code ?? "")}.`);
    } catch (e) {
      onError(e instanceof Error ? e.message : "Regulatory recording failed.");
    } finally {
      setRegBusy(false);
    }
  }

  async function setState(state: string) {
    setStateBusy(true);
    onError("");
    try {
      await setMedicineReviewState(String(m.id), { state });
      onRefresh(`Review state set to ${state}.`);
    } catch (e) {
      onError(e instanceof Error ? e.message : "Review state update failed.");
    } finally {
      setStateBusy(false);
    }
  }

  const eligibility = detail.eligibility;
  const verifiedClaims = detail.claims.filter((c) => c.verification_status === "verified");
  const undecidedClaims = detail.claims.filter((c) => c.verification_status === "pending_review" || c.verification_status === "needs_correction");

  return (
    <div className="mt-6 space-y-4" aria-label={`Review detail for ${m.generic_name}`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-slate-900">{m.generic_name}</h2>
          <p className="text-sm text-slate-500">
            {String(m.country_code ?? "—")} · identity: {String(m.verification_status ?? "—")}
            {m.verified_by ? ` · verified by ${String(m.verified_by)}` : ""}
          </p>
        </div>
        <button type="button" onClick={onClose} className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-4 text-sm font-medium text-slate-700 hover:bg-slate-100">
          Close detail
        </button>
      </div>

      <DetailSection id="identity" title="A · Medicine identity (original vs normalized)">
        <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
          {([
            ["Generic name", m.generic_name, m.normalized_name],
            ["Strength", m.strength_text, m.strength_normalized],
            ["Dosage form", m.dosage_form, m.dosage_form_normalized],
            ["Route", m.route_of_admin, m.route_normalized],
            ["Manufacturer", m.manufacturer, null],
            ["Regulatory status (gate)", m.regulatory_status, null],
          ] as Array<[string, unknown, unknown]>).map(([label, orig, norm]) => (
            <div key={String(label)} className="flex flex-wrap gap-x-2">
              <dt className="font-medium text-slate-500">{label}:</dt>
              <dd className="text-slate-800">{orig ? String(orig) : "—"}{norm ? <span className="text-slate-400"> (normalized: {String(norm)})</span> : null}</dd>
            </div>
          ))}
        </dl>
        <p className="mt-3 text-sm text-slate-700">
          <span className="font-medium text-slate-500">Brands:</span>{" "}
          {detail.brands.length ? detail.brands.map((b) => String(b.brand_name)).join(", ") : "none recorded"}
        </p>
        <p className="mt-1 text-sm text-slate-700">
          <span className="font-medium text-slate-500">Ingredients:</span>{" "}
          {detail.ingredients.length
            ? detail.ingredients.map((i) => `${String(i.name)}${i.strength_text ? ` ${String(i.strength_text)}` : ""}`).join(", ")
            : "none recorded"}
        </p>
        <p className="mt-1 text-sm text-slate-700">
          <span className="font-medium text-slate-500">Review state:</span> {detail.review_state.review_state}
          {detail.review_state.assignee_email ? ` · assigned to ${detail.review_state.assignee_email}` : " · unassigned"}
        </p>
      </DetailSection>

      <DetailSection id="sources" title="B · Source evidence">
        {detail.sources.length === 0 ? (
          <p className="text-sm text-slate-600">No source observations for this identity.</p>
        ) : (
          <ul className="divide-y divide-slate-100">
            {detail.sources.map((s) => (
              <li key={String(s.id)} className="py-3">
                <div className="flex flex-wrap items-center gap-2">
                  <p className="font-medium text-slate-900">{String(s.title ?? "Untitled source")}</p>
                  <Chip tone={statusTone(String(s.verification_status ?? ""))}>{String(s.verification_status ?? "—")}</Chip>
                  <Chip>{String(s.licence_status ?? "licence —")}</Chip>
                  {s.source_id ? <Chip>{String(s.source_id)}</Chip> : null}
                </div>
                <p className="mt-1 text-xs text-slate-500">
                  {String(s.publisher ?? "publisher —")} · {String(s.jurisdiction ?? "—")} ·{" "}
                  {s.url ? <a className="text-teal-700 underline" href={String(s.url)} target="_blank" rel="noreferrer">source URL</a> : "no URL"}
                </p>
                <p className="mt-1 font-mono text-xs break-all text-slate-400">
                  hash: {s.source_hash ? `${String(s.source_hash).slice(0, 16)}…` : "—"}
                  {s.reference_identifier ? ` · ref: ${String(s.reference_identifier)}` : ""}
                  {s.parser_name ? ` · parser: ${String(s.parser_name)} ${String(s.parser_version ?? "")}` : ""}
                  {s.extraction_run_id ? ` · extraction run: ${String(s.extraction_run_id).slice(0, 8)}…` : ""}
                </p>
                {canSourceDecide && s.verification_status === "pending_review" && (
                  <div className="mt-2 flex flex-wrap gap-2">
                    <button type="button" onClick={() => onConfirm({ kind: "source-decision", sourceRowId: String(s.id), decision: "verify" })} className="min-h-[44px] rounded-lg bg-teal-700 px-3 text-sm font-semibold text-white hover:bg-teal-800">Verify source</button>
                    <button type="button" onClick={() => onConfirm({ kind: "source-decision", sourceRowId: String(s.id), decision: "reject" })} className="min-h-[44px] rounded-lg border border-red-300 bg-white px-3 text-sm font-medium text-red-700 hover:bg-red-50">Reject source</button>
                    <button type="button" onClick={() => onConfirm({ kind: "source-decision", sourceRowId: String(s.id), decision: "request_evidence" })} className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 text-sm font-medium text-slate-700 hover:bg-slate-100">Request evidence</button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </DetailSection>

      <DetailSection id="relationships" title="C · Product & brand relationships">
        <p className="text-sm text-slate-700">
          {detail.brands.length} brand relationship(s) preserved as distinct products; identities are
          never merged by name alone.
        </p>
        <p className="mt-2 text-sm text-slate-700">
          Same normalized name in other jurisdictions: {detail.related.same_name_other_jurisdictions} candidate(s) —{" "}
          {detail.related.note}
        </p>
        {detail.related.same_normalized_name.length > 0 && (
          <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-slate-600">
            {detail.related.same_normalized_name.map((r) => (
              <li key={String(r.id)}>{String(r.generic_name)} · {String(r.country_code)} · {String(r.verification_status)}{r.is_published ? " · published" : ""}</li>
            ))}
          </ul>
        )}
      </DetailSection>

      <DetailSection id="decisions" title="D · Verification decisions">
        <div className="space-y-5">
          <div>
            <h4 className="text-sm font-semibold text-slate-900">1 · Identity verification</h4>
            {canDecide ? (
              <div className="mt-2 flex flex-wrap gap-2">
                {m.verification_status === "pending_review" && (
                  <>
                    <button type="button" onClick={() => onConfirm({ kind: "verify-identity", medicineId: String(m.id) })} className="min-h-[44px] rounded-lg bg-teal-700 px-3 text-sm font-semibold text-white hover:bg-teal-800">Verify identity</button>
                    <button type="button" onClick={() => onConfirm({ kind: "reject-identity", medicineId: String(m.id) })} className="min-h-[44px] rounded-lg border border-red-300 bg-white px-3 text-sm font-medium text-red-700 hover:bg-red-50">Reject identity</button>
                  </>
                )}
                <button type="button" disabled={stateBusy} onClick={() => setState("in_review")} className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-60">Mark in review</button>
                <button type="button" onClick={() => onConfirm({ kind: "needs-evidence", medicineId: String(m.id) })} className="min-h-[44px] rounded-lg border border-amber-300 bg-white px-3 text-sm font-medium text-amber-800 hover:bg-amber-50">Needs evidence</button>
                <button type="button" disabled={stateBusy} onClick={() => setState("blocked")} className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-3 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-60">Mark blocked</button>
              </div>
            ) : (
              <p className="mt-1 text-sm text-slate-500">Your role cannot record identity decisions (needs review.identity.decide).</p>
            )}
          </div>

          <div>
            <h4 className="text-sm font-semibold text-slate-900">2 · Regulatory verification ({String(m.country_code ?? "—")})</h4>
            {detail.regulatory_evidence && (
              <p className="mt-1 text-sm text-slate-600">
                Stored evidence classification: <span className="font-medium text-slate-800">{detail.regulatory_evidence.state}</span>
                {detail.regulatory_evidence.reasons.length > 0 ? <> — {detail.regulatory_evidence.reasons.join("; ")}</> : null}
                {" "}Classification is not a decision; recording one requires the form below.
              </p>
            )}
            {canRegulatory ? (
              <div className="mt-2 grid gap-3 sm:grid-cols-2">
                <div>
                  <label htmlFor="reg-decision" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Decision</label>
                  <select id="reg-decision" value={regDecision} onChange={(e) => setRegDecision(e.target.value)} className="mt-1 min-h-[44px] w-full rounded-lg border border-slate-300 px-2 text-sm">
                    <option value="approved">Approved / registered</option>
                    <option value="not_approved">Not approved</option>
                    <option value="withdrawn">Withdrawn</option>
                    <option value="suspended">Suspended</option>
                    <option value="unknown">Unknown</option>
                    <option value="needs_review">Needs review</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="reg-authority" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Regulatory authority</label>
                  <input id="reg-authority" value={regAuthority} onChange={(e) => setRegAuthority(e.target.value)} className="mt-1 min-h-[44px] w-full rounded-lg border border-slate-300 px-3 text-sm" placeholder="e.g. CDSCO / FDA" />
                </div>
                <div>
                  <label htmlFor="reg-reference" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Reference / application no.</label>
                  <input id="reg-reference" value={regReference} onChange={(e) => setRegReference(e.target.value)} className="mt-1 min-h-[44px] w-full rounded-lg border border-slate-300 px-3 text-sm" placeholder="As recorded by the authority" />
                </div>
                <div>
                  <label htmlFor="reg-evidence" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Evidence reference</label>
                  <input id="reg-evidence" value={regEvidence} onChange={(e) => setRegEvidence(e.target.value)} className="mt-1 min-h-[44px] w-full rounded-lg border border-slate-300 px-3 text-sm" placeholder="Document / URL reference" />
                </div>
                <div>
                  <label htmlFor="reg-effective" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Effective on</label>
                  <input id="reg-effective" type="date" value={regEffective} onChange={(e) => setRegEffective(e.target.value)} className="mt-1 min-h-[44px] w-full rounded-lg border border-slate-300 px-3 text-sm" />
                </div>
                <div>
                  <label htmlFor="reg-expires" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Expires on</label>
                  <input id="reg-expires" type="date" value={regExpires} onChange={(e) => setRegExpires(e.target.value)} className="mt-1 min-h-[44px] w-full rounded-lg border border-slate-300 px-3 text-sm" />
                </div>
                <div className="sm:col-span-2">
                  <label htmlFor="reg-rationale" className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Rationale (required)</label>
                  <textarea id="reg-rationale" value={regRationale} onChange={(e) => setRegRationale(e.target.value)} rows={2} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" placeholder="Evidence inspected and why this decision follows" />
                </div>
                <div className="sm:col-span-2">
                  <button type="button" disabled={regBusy || regRationale.trim().length < 3} onClick={submitRegulatory} className="min-h-[44px] rounded-lg bg-teal-700 px-4 text-sm font-semibold text-white hover:bg-teal-800 disabled:opacity-50">
                    {regBusy ? "Recording…" : "Record regulatory decision"}
                  </button>
                  <p className="mt-2 text-xs text-slate-500">Decisions are append-only; approval requires authority, reference and evidence. Foreign listings never count as local approval.</p>
                </div>
              </div>
            ) : (
              <p className="mt-1 text-sm text-slate-500">Your role cannot record regulatory decisions (needs review.regulatory.verify).</p>
            )}
            {detail.regulatory_history.length > 0 && (
              <ul className="mt-3 divide-y divide-slate-100 text-sm">
                {detail.regulatory_history.map((r) => (
                  <li key={String(r.id)} className="py-2">
                    <span className="font-medium text-slate-800">{String(r.decision)}</span> · {String(r.jurisdiction)} · recorded as {String(r.recorded_regulatory_status)} · by {String(r.reviewer_email)} · {formatDateTime(r.created_at)}
                    {r.reference_identifier ? <span className="block text-xs text-slate-500">ref: {String(r.reference_identifier)}{r.regulatory_authority ? ` · ${String(r.regulatory_authority)}` : ""}</span> : null}
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div>
            <h4 className="text-sm font-semibold text-slate-900">3 · Clinical evidence (separate)</h4>
            <p className="mt-1 text-sm text-slate-600">
              {detail.claims.length} claim(s): {verifiedClaims.length} verified · {undecidedClaims.length} undecided.{" "}
              Clinical decisions are made claim-by-claim in the Clinical Review area; identity verification never approves claims.
            </p>
          </div>

          <div>
            <h4 className="text-sm font-semibold text-slate-900">4 · Publication eligibility</h4>
            {eligibility ? (
              <div className="mt-2">
                <p className="text-sm text-slate-700">
                  {eligibility.already_published ? (
                    <Chip tone="teal">already published</Chip>
                  ) : eligibility.eligible ? (
                    <Chip tone="green">eligible</Chip>
                  ) : (
                    <Chip tone="amber">blocked: {eligibility.blocked_gate_ids.join(", ")}</Chip>
                  )}
                  {isSuperAdmin && !eligibility.eligible && !eligibility.already_published ? (
                    <span className="ml-2 text-xs text-slate-500">As Super Admin, publication would use the audited bypass with these gates recorded.</span>
                  ) : null}
                </p>
                <ul className="mt-2 space-y-1 text-sm">
                  {eligibility.gates.map((g) => (
                    <li key={g.id} className="flex flex-wrap items-baseline gap-2">
                      <Chip tone={g.status === "passed" ? "green" : g.status === "blocked" ? "red" : "slate"}>{g.status}</Chip>
                      <span className="font-medium text-slate-800">{g.id}</span>
                      <span className="text-slate-500">{g.explanation}</span>
                    </li>
                  ))}
                </ul>
                {canPublish && !eligibility.already_published && (
                  <button type="button" onClick={() => onConfirm({ kind: "bulk-publish", ids: [String(m.id)] })} className="mt-3 min-h-[44px] rounded-lg bg-slate-900 px-4 text-sm font-semibold text-white hover:bg-slate-700">
                    Publish… (gates re-checked server-side)
                  </button>
                )}
              </div>
            ) : (
              <p className="mt-1 text-sm text-slate-500">Eligibility unavailable.</p>
            )}
          </div>
        </div>
      </DetailSection>

      <DetailSection id="audit" title="Audit history">
        <h4 className="text-sm font-semibold text-slate-900">Medicine audit</h4>
        {detail.audit_history.medicine_audit_log.length === 0 ? (
          <p className="mt-1 text-sm text-slate-600">No medicine-level audit events yet.</p>
        ) : (
          <ul className="mt-1 divide-y divide-slate-100 text-sm">
            {detail.audit_history.medicine_audit_log.map((a, i) => (
              <li key={i} className="py-1.5">
                <span className="font-medium text-slate-800">{String(a.action)}</span> · {String(a.actor)} · {formatDateTime(a.created_at)}
              </li>
            ))}
          </ul>
        )}
        <h4 className="mt-4 text-sm font-semibold text-slate-900">Admin audit</h4>
        {detail.audit_history.admin_audit_logs.length === 0 ? (
          <p className="mt-1 text-sm text-slate-600">No admin audit events yet.</p>
        ) : (
          <ul className="mt-1 divide-y divide-slate-100 text-sm">
            {detail.audit_history.admin_audit_logs.map((a, i) => (
              <li key={i} className="py-1.5">
                <span className="font-medium text-slate-800">{String(a.event_type)}</span> ({String(a.outcome)}) · {String(a.actor_email ?? "system")} · {formatDateTime(a.created_at)}
                {a.reason ? <span className="block text-xs text-slate-500">{String(a.reason).slice(0, 200)}</span> : null}
              </li>
            ))}
          </ul>
        )}
        <p className="mt-3 text-xs text-slate-400">Signed in as {me.user.email}. Decisions are attributed to this session by the backend.</p>
      </DetailSection>
    </div>
  );
}
