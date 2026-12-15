// Phase 4.8 hosted admin dashboard (identity review over live backend data).
//
// Every number here comes from the Phase 4.8 review API at runtime --
// nothing is hardcoded from Phase 4.6 statistics. Navigation items are
// shown only when the signed-in administrator holds the permission that
// gates the area; the backend re-checks every permission regardless.

import { useCallback, useEffect, useRef, useState } from "react";
import ArtifactsView from "./ArtifactsView";
import AuditLogsView from "./AuditLogsView";
import { ClinicalClaimsView } from "./ClinicalClaimsView";
import { PublicationView } from "./PublicationView";
import MedicineReviewView from "./MedicineReviewView";
import { IdentityCandidatesView } from "./IdentityCandidatesView";
import InventoryView from "./InventoryView";
import SourceDataView from "./SourceDataView";
import AutomationView from "./AutomationView";
import IdentityVerificationView from "./IdentityVerificationView";
import UsersView from "./UsersView";
import {
  fetchArtifactBlob,
  fetchItemArtifacts,
  fetchLicenceHistory,
  fetchReviewEvidence,
  fetchReviewHistory,
  fetchReviewItem,
  fetchReviewItems,
  fetchReviewQa,
  fetchReviewOverview,
  fetchReviewSummary,
  fetchSources,
  formatDateTime,
  hasPermission,
  recordLicenceDecision,
  runApplyPreview,
  submitReviewDecision,
  syncReviewQueue,
  verifyArtifact,
  type AdminMe,
  type ArtifactEntry,
  type LicenceDecisionEntry,
  type ReviewEvidence,
  type ReviewItemDetail,
  type ReviewItemSummary,
  type ReviewOverview,
  type ReviewSummary,
  type SourceEntry,
} from "./api";

type ViewId =
  | "overview" | "medicine-review" | "inventory" | "source-data" | "automation" | "identity-verification" | "users" | "sources" | "artifacts" | "clinical" | "publication" | "identity-candidates" | "proposals" | "conflicts"
  | "duplicates" | "nonmedicine" | "unresolved" | "history" | "qa" | "audit";

const NAV: Array<{ id: ViewId; label: string; permissions: string[] }> = [
  { id: "overview", label: "Overview", permissions: ["records.view"] },
  { id: "medicine-review", label: "Medicine Review", permissions: ["records.view"] },
  { id: "inventory", label: "Medicine Inventory", permissions: ["records.view"] },
  { id: "source-data", label: "Source Data Explorer", permissions: ["records.view"] },
  { id: "automation", label: "Review Automation", permissions: ["review.identity.decide", "review.publish"] },
  { id: "identity-verification", label: "Automated Identity Verification", permissions: ["records.view"] },
  { id: "users", label: "Users & Admins", permissions: ["admin.users.manage"] },
  { id: "sources", label: "Sources", permissions: ["records.view"] },
  { id: "artifacts", label: "Evidence & Storage", permissions: ["records.view"] },
  { id: "clinical", label: "Clinical Review", permissions: ["records.view"] },
  { id: "publication", label: "Publication", permissions: ["review.publish"] },
  { id: "identity-candidates", label: "Identity Verification", permissions: ["review.identity.decide", "records.view"] },
  { id: "proposals", label: "Identity Proposals", permissions: ["records.view"] },
  { id: "conflicts", label: "Conflict Review", permissions: ["records.view"] },
  { id: "duplicates", label: "Duplicate Review", permissions: ["records.view"] },
  { id: "nonmedicine", label: "Non-Medicine Review", permissions: ["records.view"] },
  { id: "unresolved", label: "Unresolved Records", permissions: ["records.view"] },
  { id: "history", label: "Review History", permissions: ["audit.view", "review.identity.decide"] },
  { id: "qa", label: "QA & Readiness", permissions: ["records.view"] },
  { id: "audit", label: "Audit Logs", permissions: ["audit.view"] },
];

const TYPE_BY_VIEW: Partial<Record<ViewId, string>> = {
  proposals: "proposal",
  conflicts: "conflict",
  duplicates: "duplicate_group",
  nonmedicine: "non_medicine",
  unresolved: "unresolved_group",
};

function valueText(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (Array.isArray(value)) return value.map((v) => valueText(v)).join(", ");
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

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

function StatCard({ label, value, detail }: { label: string; value: string | number; detail?: string }) {
  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <p className="text-xs font-semibold tracking-wider text-slate-500 uppercase">{label}</p>
      <p className="mt-1 text-2xl font-bold text-slate-900">{value}</p>
      {detail && <p className="mt-1 text-xs text-slate-500">{detail}</p>}
    </div>
  );
}

interface DashboardProps {
  me: AdminMe;
  onLogout: () => void;
  onRefreshSession: () => void;
  initialView?: ViewId;
}

export default function Dashboard({ me, onLogout, onRefreshSession, initialView }: DashboardProps) {
  const visibleNav = NAV.filter((item) =>
    item.permissions.some((p) => hasPermission(me, p)),
  );
  const [view, setView] = useState<ViewId>(() =>
    initialView && visibleNav.some((n) => n.id === initialView) ? initialView : "overview",
  );
  const [selectedId, setSelectedId] = useState<string | null>(null);
  // Phase 4.16: item ids of the list page the reviewer opened from, in
  // display order, enabling previous/next navigation within that page.
  // Navigation only changes which item is shown; it records nothing.
  const [siblingIds, setSiblingIds] = useState<string[]>([]);
  // Phase 4.51: medicine deep-link target from Inventory / Source Data.
  const [reviewDetailId, setReviewDetailId] = useState<string | null>(null);

  // If the permitted nav changed (e.g. session refresh), an unreachable
  // view falls back to overview rather than rendering a hidden area.
  const effectiveView: ViewId = visibleNav.some((n) => n.id === view) ? view : "overview";

  function go(next: ViewId, detailId?: string | null) {
    setView(next);
    setSelectedId(null);
    setSiblingIds([]);
    setReviewDetailId(detailId ?? null);
  }

  return (
    <main className="min-h-screen bg-slate-50">
      <div className="mx-auto flex w-full max-w-7xl flex-col gap-6 px-4 py-6 lg:flex-row">
        <aside className="lg:w-64 lg:shrink-0">
          <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
            <p className="text-xs font-semibold tracking-widest text-teal-700 uppercase">MediMind AI · Admin</p>
            <p className="mt-2 text-sm font-semibold text-slate-900">{me.user.display_name ?? me.user.email}</p>
            <p className="text-xs break-all text-slate-500">{me.user.email}</p>
            <p className="mt-1 text-xs text-slate-500">
              {me.roles.length > 0 ? me.roles.join(", ") : "No role assigned"}
            </p>
            <div className="mt-4 flex flex-wrap gap-2">
              <button
                type="button"
                onClick={onRefreshSession}
                className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
              >
                Refresh session
              </button>
              <button
                type="button"
                onClick={onLogout}
                className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-700"
              >
                Sign out
              </button>
            </div>
          </div>
          <nav aria-label="Admin" className="mt-4 flex flex-col gap-1">
            {visibleNav.map((item) => (
              <button
                key={item.id}
                type="button"
                aria-current={effectiveView === item.id ? "page" : undefined}
                onClick={() => go(item.id)}
                className={
                  effectiveView === item.id
                    ? "rounded-lg bg-teal-700 px-3 py-2 text-left text-sm font-semibold text-white"
                    : "rounded-lg px-3 py-2 text-left text-sm font-medium text-slate-700 hover:bg-slate-200"
                }
              >
                {item.label}
              </button>
            ))}
          </nav>
        </aside>

        <section className="min-w-0 flex-1">
          {effectiveView === "overview" && <OverviewView onOpen={(v) => go(v)} />}
          {effectiveView === "medicine-review" && <MedicineReviewView me={me} initialDetailId={reviewDetailId} />}
          {effectiveView === "inventory" && (
            <InventoryView me={me} onOpenReview={(medicineId) => go("medicine-review", medicineId ?? null)} />
          )}
          {effectiveView === "source-data" && (
            <SourceDataView me={me} onOpenMedicine={(medicineId) => go("medicine-review", medicineId)} onOpenArtifacts={() => go("artifacts")} />
          )}
          {effectiveView === "automation" && (
            <AutomationView me={me} onOpenPublication={() => go("publication")} />
          )}
          {effectiveView === "identity-verification" && <IdentityVerificationView me={me} />}
          {effectiveView === "users" && <UsersView me={me} />}
          {effectiveView === "artifacts" && <ArtifactsView me={me} />}
          {effectiveView === "clinical" && <ClinicalClaimsView me={me} />}
          {effectiveView === "publication" && <PublicationView me={me} />}
          {effectiveView === "identity-candidates" && <IdentityCandidatesView me={me} />}
          {effectiveView === "audit" && <AuditLogsView />}
          {TYPE_BY_VIEW[effectiveView] && !selectedId && (
            <ReviewListView
              key={effectiveView}
              itemType={TYPE_BY_VIEW[effectiveView] as string}
              title={NAV.find((n) => n.id === effectiveView)?.label ?? "Review"}
              onOpen={(id, ids) => { setSelectedId(id); setSiblingIds(ids); }}
            />
          )}
          {TYPE_BY_VIEW[effectiveView] && selectedId && (
            <ReviewDetailView
              key={selectedId}
              itemId={selectedId}
              me={me}
              onBack={() => setSelectedId(null)}
              prevId={(() => {
                const i = siblingIds.indexOf(selectedId);
                return i > 0 ? siblingIds[i - 1] : null;
              })()}
              nextId={(() => {
                const i = siblingIds.indexOf(selectedId);
                return i >= 0 && i < siblingIds.length - 1 ? siblingIds[i + 1] : null;
              })()}
              onNavigate={setSelectedId}
            />
          )}
          {effectiveView === "sources" && <SourcesView me={me} />}
          {effectiveView === "history" && <HistoryView />}
          {effectiveView === "qa" && <QaView me={me} />}
        </section>
      </div>
    </main>
  );
}

function OverviewView({ onOpen }: { onOpen: (v: ViewId) => void }) {
  const [summary, setSummary] = useState<ReviewSummary | null>(null);
  const [overview, setOverview] = useState<ReviewOverview | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchReviewSummary()
      .then(setSummary)
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load the review summary."));
    // Phase 4.51: dataset totals are live medicine/source identity counts,
    // independent of the review-work queue below (596 items).
    fetchReviewOverview().then(setOverview).catch(() => setOverview(null));
  }, []);

  if (error) return <StateBox kind="error" message={error} />;
  if (!summary) return <StateBox kind="loading" message="Loading review summary…" />;

  const byType = (t: string) => summary.by_type[t]?.total ?? 0;
  const decisions = summary.decisions_by_value;
  // Phase 4.15 per-category readiness: total is the card value; the detail
  // line shows pending/decided plus the latest-decision breakdown
  // (approve/reject/defer/...) for that category only.
  const typeDetail = (t: string): string | undefined => {
    const info = summary.by_type[t];
    if (!info) return undefined;
    const parts = [`${info.pending} pending`, `${info.decided} decided`];
    const bd = summary.by_type_decisions?.[t] ?? {};
    for (const [k, v] of Object.entries(bd)) parts.push(`${v} ${k}`);
    return parts.join(" · ");
  };
  return (
    <div>
      <h1 className="text-xl font-bold text-slate-900">Review overview</h1>
      <p className="mt-1 text-sm text-slate-600">
        Live counts from the hosted review queue. Decisions are recorded against
        the signed-in administrator; publication happens only from the Publication
        area after every server-side gate passes.
      </p>
      <h2 className="mt-6 text-sm font-semibold tracking-wider text-slate-500 uppercase">Review Operations</h2>
      <div className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        <StatCard label="Total review items" value={summary.total_items} />
        <StatCard label="Pending decisions" value={summary.pending_total} />
        <StatCard label="Approved proposals" value={decisions["approve"] ?? 0} />
        <StatCard label="Rejected proposals" value={decisions["reject"] ?? 0} />
        <StatCard label="Deferred" value={decisions["defer"] ?? 0} />
        <StatCard label="Identity proposals" value={byType("proposal")} detail={typeDetail("proposal")} />
        <StatCard
          label="Conflicts"
          value={byType("conflict")}
          detail={[typeDetail("conflict"),
            Object.entries(summary.conflicts_by_tier).map(([k, v]) => `${k}: ${v}`).join(" · ")]
            .filter(Boolean).join(" · ") || "none tiered"}
        />
        <StatCard label="Duplicate groups" value={byType("duplicate_group")} detail={typeDetail("duplicate_group")} />
        <StatCard label="Non-medicine candidates" value={byType("non_medicine")} detail={typeDetail("non_medicine")} />
        <StatCard
          label="Unresolved records"
          value={byType("unresolved_group")}
          detail={[`${summary.unresolved_entry_count} underlying entries`, typeDetail("unresolved_group")]
            .filter(Boolean).join(" · ")}
        />
        <StatCard
          label="Source eligibility blockers"
          value={summary.source_blockers.permission_required + summary.source_blockers.manual_only + summary.source_blockers.excluded}
          detail={`${summary.source_blockers.total_sources} registered sources`}
        />
      </div>

      <div className="mt-8">
        <h2 className="text-sm font-semibold tracking-wider text-slate-500 uppercase">Dataset</h2>
        <p className="mt-1 text-sm text-slate-600">
          Live totals for the full medicine dataset. These are independent of the
          review work queue above: most identities are pending and unpublished,
          and pending identities need no review-work item to exist.
        </p>
        {overview ? (
          <div className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            <StatCard
              label="Medicine identities"
              value={overview.totals.total}
              detail={overview.by_jurisdiction.map((j) => `${j.country_code} ${j.total}`).join(" · ")}
            />
            <StatCard label="Published identities" value={overview.totals.published} detail={`${overview.totals.identity_verified} identity-verified`} />
            <StatCard label="Pending identities" value={overview.totals.pending_identity} detail={`${overview.totals.rejected} rejected`} />
            <StatCard
              label="Source observations"
              value={overview.by_source.reduce((a, s) => a + s.source_rows, 0)}
              detail={`across ${overview.by_source.length} source systems`}
            />
            <StatCard
              label="Verified source observations"
              value={overview.by_source.reduce((a, s) => a + s.verified_rows, 0)}
              detail="identity-verified at source level"
            />
            <StatCard label="Review work items" value={summary.total_items} detail={`${summary.pending_total} pending decisions`} />
          </div>
        ) : (
          <p className="mt-3 text-sm text-slate-500">Dataset totals unavailable — the review queue above is unaffected.</p>
        )}
        <div className="mt-3 flex flex-wrap gap-2">
          <button type="button" onClick={() => onOpen("inventory")}
            className="min-h-[44px] rounded-lg bg-teal-700 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-800">
            Open Medicine Inventory
          </button>
          <button type="button" onClick={() => onOpen("source-data")}
            className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100">
            Open Source Data Explorer
          </button>
        </div>
      </div>

      <div className="mt-6 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="text-sm font-semibold text-slate-900">Recent reviewer activity</h2>
        {summary.recent_activity.length === 0 ? (
          <p className="mt-2 text-sm text-slate-600">No decisions recorded yet.</p>
        ) : (
          <ul className="mt-3 divide-y divide-slate-100 text-sm">
            {summary.recent_activity.map((row, i) => (
              <li key={`${row.item_id}-${i}`} className="flex flex-wrap gap-x-3 gap-y-1 py-2">
                <span className="font-mono text-slate-500">{row.item_id}</span>
                <span className="font-medium text-slate-800">{row.decision}</span>
                <span className="text-slate-600">{row.actor_email}</span>
                <span className="text-slate-400">{row.decided_at ?? ""}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="mt-4 flex flex-wrap gap-2">
        <button type="button" onClick={() => onOpen("proposals")}
          className="rounded-lg bg-teal-700 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-800">
          Open identity proposals
        </button>
        <button type="button" onClick={() => onOpen("medicine-review")}
          className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100">
          Open medicine review queue
        </button>
        <button type="button" onClick={() => onOpen("qa")}
          className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100">
          QA &amp; apply preview
        </button>
      </div>
    </div>
  );
}

function itemHeadline(item: ReviewItemSummary): string {
  const d = item.display;
  const name = typeof d.generic_name === "string" ? d.generic_name : null;
  const reason = typeof d.reason === "string" ? d.reason : null;
  const label = typeof d.label === "string" ? d.label : null;
  const proposed = typeof d.proposed_value === "string" ? d.proposed_value : null;
  if (name) return proposed ? `${name} → ${proposed}` : name;
  if (reason) return reason;
  if (label) return label;
  return item.item_type;
}

const DECISION_FILTER_OPTIONS = [
  "approve", "reject", "defer", "acknowledge", "request_more_evidence",
  "exact_duplicate", "same_ingredient_different_strength",
  "different_formulation", "combination_mismatch",
  "spelling_or_salt_variant", "insufficient_evidence", "exclude", "include",
];

// Phase 4.18 Part A: human-readable labels + precise operational definitions
// for the seven stored licence scopes. Database keys and historical
// decisions are unchanged; labels are presentation only. Scopes are
// decided independently and are never merged.
const LICENCE_SCOPES = [
  {
    key: "store",
    label: "Evidence storage",
    description:
      "Storing the original source artifact privately as evidence. Storage alone grants no right to extract, display internal review, reproduce, or publish.",
  },
  {
    key: "extract",
    label: "General extraction",
    description:
      "Extracting structured data from the source into working records. Extraction alone does not permit publication; identity staging additionally requires identity_only = permitted.",
  },
  {
    key: "reproduce",
    label: "Reproduction",
    description:
      "Copying or redistributing the source content itself, in whole or in part, subject to any recorded restrictions (for example accuracy and acknowledgement conditions).",
  },
  {
    key: "display",
    label: "Internal review display",
    description:
      "Showing source content or derived records to authorized internal reviewers in this dashboard. This is not public display or publication.",
  },
  {
    key: "publish",
    label: "Publication / redistribution",
    description:
      "Publishing derived or source-based medicine information (for example in public responses) relying on this source.",
  },
  {
    key: "identity_only",
    label: "Identity extraction",
    description:
      "Extracting medicine identity fields only (generic name, strength, dosage form, combination) — no clinical claims. The identity-staging gate requires this scope to be exactly 'permitted'.",
  },
  {
    key: "clinical_claims",
    label: "Clinical claim extraction",
    description:
      "Extracting clinical claims (indications, contraindications, warnings, interactions, side effects, storage) from the source. This system has no dosage claim type. Identity approval never implies clinical-claim approval.",
  },
];

const LICENCE_SCOPES_LIST = LICENCE_SCOPES.map((s) => s.key);

function ReviewListView({ itemType, title, onOpen }: {
  itemType: string; title: string; onOpen: (id: string, pageIds: string[]) => void;
}) {
  const PAGE_SIZE = 50;
  const [items, setItems] = useState<ReviewItemSummary[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [decisionFilter, setDecisionFilter] = useState("");
  const [sort, setSort] = useState("priority");
  const [offset, setOffset] = useState(0);

  const load = useCallback(() => {
    setItems(null);
    setError(null);
    fetchReviewItems({
      item_type: itemType,
      ...(status ? { status } : {}),
      ...(decisionFilter ? { decision: decisionFilter } : {}),
      ...(sort !== "priority" ? { sort } : {}),
      ...(search.trim() ? { search: search.trim() } : {}),
      limit: PAGE_SIZE,
      offset,
    })
      .then((res) => {
        setItems(res.items);
        setTotal(res.total);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load items."));
  }, [itemType, status, decisionFilter, sort, search, offset, PAGE_SIZE]);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div>
      <h1 className="text-xl font-bold text-slate-900">{title}</h1>
      <form
        className="mt-4 flex flex-wrap gap-2"
        onSubmit={(e) => { e.preventDefault(); load(); }}
      >
        <label className="sr-only" htmlFor="review-search">Search</label>
        <input
          id="review-search"
          value={search}
          onChange={(e) => { setSearch(e.target.value); setOffset(0); }}
          placeholder="Search records…"
          className="min-w-48 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none"
        />
        <label className="sr-only" htmlFor="review-status">Status</label>
        <select
          id="review-status"
          value={status}
          onChange={(e) => { setStatus(e.target.value); setOffset(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">All statuses</option>
          <option value="pending">Pending</option>
          <option value="decided">Decided</option>
        </select>
        <label className="sr-only" htmlFor="review-decision-filter">Latest decision</label>
        <select
          id="review-decision-filter"
          value={decisionFilter}
          onChange={(e) => { setDecisionFilter(e.target.value); setOffset(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">All latest decisions</option>
          {DECISION_FILTER_OPTIONS.map((d) => (
            <option key={d} value={d}>{d}</option>
          ))}
        </select>
        <label className="sr-only" htmlFor="review-sort">Sort by</label>
        <select
          id="review-sort"
          value={sort}
          onChange={(e) => { setSort(e.target.value); setOffset(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="priority">Review priority</option>
          <option value="item_id">Item ID</option>
          <option value="recent">Recently decided</option>
        </select>
        <button type="submit" className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700">
          Search
        </button>
      </form>

      <div className="mt-4">
        {error && <StateBox kind="error" message={error} />}
        {!error && items === null && <StateBox kind="loading" message="Loading review items…" />}
        {!error && items !== null && items.length === 0 && (
          <StateBox kind="empty" message="No items match. Unresolved and pending states are valid outcomes — nothing is auto-filled." />
        )}
        {!error && items !== null && items.length > 0 && (
          <>
            <p className="mb-2 text-xs text-slate-500">
              {total} item(s) · showing {total === 0 ? 0 : offset + 1}–{offset + items.length} of {total}
            </p>
            <ul className="divide-y divide-slate-200 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
              {items.map((item) => (
                <li key={item.item_id}>
                  <button
                    type="button"
                    onClick={() => onOpen(item.item_id, items.map((i) => i.item_id))}
                    className="flex w-full flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3 text-left hover:bg-teal-50"
                  >
                    <span className="font-mono text-xs text-slate-500">{item.item_id}</span>
                    <span className="text-sm font-medium text-slate-900">{itemHeadline(item)}</span>
                    {item.tier_label && (
                      <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-600">{item.tier_label}</span>
                    )}
                    <span className="ml-auto text-xs text-slate-500">
                      {item.latest_decision
                        ? `${item.latest_decision.decision} (v${item.latest_decision.version})`
                        : "pending"}
                    </span>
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
    </div>
  );
}

function EvidencePanel({ evidence }: { evidence: ReviewEvidence }) {
  const source = evidence.source;
  const conflicts = evidence.conflicting_evidence ?? evidence.conflicts ?? [];
  const sha = source?.sha_status;
  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 className="text-sm font-semibold text-slate-900">Evidence</h2>
      {source ? (
        <dl className="mt-3 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
          <div><dt className="text-slate-500">Organisation</dt><dd className="text-slate-900">{valueText(source.organisation)}</dd></div>
          <div><dt className="text-slate-500">Document</dt><dd className="text-slate-900">{valueText(source.title)}</dd></div>
          <div><dt className="text-slate-500">Locator (page / section / item)</dt><dd className="font-mono text-slate-900">{valueText(source.locator)}</dd></div>
          <div><dt className="text-slate-500">Jurisdiction</dt><dd className="text-slate-900">{valueText(source.jurisdiction)}</dd></div>
          <div><dt className="text-slate-500">SHA-256 (recorded)</dt><dd className="font-mono text-xs break-all text-slate-900">{valueText(source.sha256)}</dd></div>
          <div>
            <dt className="text-slate-500">Hash verification</dt>
            <dd>
              <span className={
                sha?.status === "verified"
                  ? "rounded-full bg-teal-100 px-2 py-0.5 text-xs font-medium text-teal-900"
                  : sha?.status === "mismatch"
                    ? "rounded-full bg-red-100 px-2 py-0.5 text-xs font-medium text-red-900"
                    : "rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-900"
              }>
                {sha?.status ?? "unavailable"}
              </span>
              <span className="mt-1 block text-xs text-slate-500">{sha?.detail ?? ""}</span>
            </dd>
          </div>
          <div className="sm:col-span-2">
            <dt className="text-slate-500">Source URL (preserved record — opened in your browser, never fetched by the server)</dt>
            <dd>
              {source.url ? (
                <a href={source.url} target="_blank" rel="noreferrer" className="text-teal-700 underline">
                  {source.url}
                </a>
              ) : "—"}
            </dd>
          </div>
        </dl>
      ) : (
        <p className="mt-2 text-sm text-slate-600">No single source document attached to this item; see competing values below.</p>
      )}

      {conflicts.length > 0 && (
        <div className="mt-4">
          <h3 className="text-sm font-semibold text-slate-900">Conflicting evidence</h3>
          <ul className="mt-2 space-y-2 text-sm">
            {conflicts.map((c, i) => {
              const candidates = c.candidates ?? c.candidate_values;
              return (
                <li key={i} className="rounded-lg bg-slate-50 px-3 py-2">
                  <span className="font-medium text-slate-800">{valueText(c.field)}:</span>{" "}
                  <span className="text-slate-600">{valueText(c.reason)}</span>
                  <span className="mt-1 block text-slate-800">
                    Candidates:{" "}
                    {Array.isArray(candidates)
                      ? candidates.map((v) => valueText(v)).join("  ·  ")
                      : valueText(candidates)}
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
      )}
      {evidence.note && <p className="mt-3 text-xs text-slate-500">{evidence.note}</p>}
    </div>
  );
}

// Phase 4.9: hosted original documents linked to this item. Status wording
// is deliberate: availability, hash verification, and source eligibility
// are three different things and are never conflated into one badge.
const ARTIFACT_STATUS_LABEL: Record<ArtifactEntry["status"], { text: string; cls: string }> = {
  verified: { text: "Hash verified", cls: "bg-teal-50 text-teal-800 border-teal-200" },
  stored: { text: "Stored — not yet verified", cls: "bg-slate-50 text-slate-700 border-slate-300" },
  hash_mismatch: { text: "Hash mismatch", cls: "bg-red-50 text-red-800 border-red-200" },
  missing: { text: "Document missing", cls: "bg-amber-50 text-amber-800 border-amber-200" },
  rejected: { text: "Rejected at upload", cls: "bg-red-50 text-red-800 border-red-200" },
};

function ArtifactsPanel({ itemId }: { itemId: string }) {
  const [artifacts, setArtifacts] = useState<ArtifactEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(() => {
    fetchItemArtifacts(itemId)
      .then((r) => setArtifacts(r.artifacts))
      .catch(() => setArtifacts([]));
  }, [itemId]);

  useEffect(() => {
    load();
  }, [load]);

  async function act(id: string, kind: "view" | "download" | "verify") {
    setError(null);
    setBusyId(id);
    try {
      if (kind === "verify") {
        await verifyArtifact(id);
        load();
        return;
      }
      const blob = await fetchArtifactBlob(id, kind === "download" ? "attachment" : "inline");
      const url = URL.createObjectURL(blob);
      if (kind === "view") {
        window.open(url, "_blank", "noopener,noreferrer");
        window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
      } else {
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = artifacts?.find((a) => a.id === id)?.original_filename ?? "document";
        anchor.click();
        window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Document request failed.");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <h2 className="text-base font-semibold text-slate-900">Original documents (hosted evidence)</h2>
      <p className="mt-1 text-xs text-slate-500">
        Delivered through the authenticated backend from private storage. A verified hash proves
        the bytes match what was recorded at upload — it says nothing about reuse permission,
        which stays unresolved until the source licence decision is made.
      </p>
      {error && <div className="mt-3"><StateBox kind="error" message={error} /></div>}
      {artifacts === null && <div className="mt-3"><StateBox kind="loading" message="Loading hosted documents…" /></div>}
      {artifacts !== null && artifacts.length === 0 && (
        <div className="mt-3">
          <StateBox kind="empty" message="No hosted artifact linked to this item yet (document not yet uploaded). Local extracts remain visible above." />
        </div>
      )}
      {artifacts !== null && artifacts.length > 0 && (
        <ul className="mt-4 space-y-3">
          {artifacts.map((a) => {
            const label = ARTIFACT_STATUS_LABEL[a.status];
            return (
              <li key={a.id} className="rounded-lg border border-slate-200 px-4 py-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-medium text-slate-900">{a.original_filename}</span>
                  <span className={`rounded-full border px-2 py-0.5 text-xs font-medium ${label.cls}`}>{label.text}</span>
                </div>
                <p className="mt-1 text-xs break-all text-slate-600">
                  {a.document_title || a.source_organisation || "Untitled source document"}
                  {a.source_organisation ? ` · ${a.source_organisation}` : ""}
                  {` · ${a.jurisdiction}`}
                  {a.publication_date ? ` · published ${a.publication_date}` : ""}
                  {a.retrieved_at ? ` · retrieved ${formatDateTime(a.retrieved_at)}` : ""}
                  {` · ${(a.file_size_bytes / 1024 / 1024).toFixed(2)} MB · ${a.mime_type}`}
                </p>
                <p className="mt-1 text-xs break-all text-slate-500">
                  SHA-256 {a.sha256.slice(0, 16)}…{a.sha256.slice(-8)}
                  {a.locator ? ` · locator ${a.locator}` : ""}
                  {a.verified_at ? ` · verified ${formatDateTime(a.verified_at)}` : ""}
                  {` · Source: ${a.source_id ?? "unresolved"}`}
                </p>
                {a.source_url && (
                  <a href={a.source_url} target="_blank" rel="noreferrer" className="mt-1 inline-block text-xs text-teal-700 underline">
                    Original source URL
                  </a>
                )}
                <div className="mt-2 flex flex-wrap gap-2">
                  <button type="button" disabled={busyId === a.id || a.status === "missing"} onClick={() => act(a.id, "view")} className="rounded-lg bg-teal-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-800 disabled:opacity-50">
                    {busyId === a.id ? "Working…" : "View document"}
                  </button>
                  <button type="button" disabled={busyId === a.id || a.status === "missing"} onClick={() => act(a.id, "download")} className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50">
                    Download original
                  </button>
                  <button type="button" disabled={busyId === a.id} onClick={() => act(a.id, "verify")} className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50">
                    Re-verify integrity
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function ReviewDetailView({ itemId, me, onBack, prevId, nextId, onNavigate }: {
  itemId: string; me: AdminMe; onBack: () => void;
  prevId?: string | null; nextId?: string | null;
  onNavigate?: (id: string) => void;
}) {
  const [detail, setDetail] = useState<ReviewItemDetail | null>(null);
  const [evidence, setEvidence] = useState<ReviewEvidence | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [decision, setDecision] = useState("");
  const [reason, setReason] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const idempotencyKey = useRef<string>("");

  const canDecide = hasPermission(me, "review.identity.decide");
  const canEvidence = hasPermission(me, "evidence.view");

  const load = useCallback(() => {
    setError(null);
    fetchReviewItem(itemId)
      .then((fresh) => {
        setDetail(fresh);
        setDecision("");
        setReason("");
        idempotencyKey.current =
          typeof crypto !== "undefined" && "randomUUID" in crypto
            ? crypto.randomUUID()
            : `${Date.now()}-${Math.random()}`;
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load this item."));
    if (canEvidence) {
      fetchReviewEvidence(itemId).then(setEvidence).catch(() => setEvidence(null));
    }
  }, [itemId, canEvidence]);

  useEffect(() => {
    load();
  }, [load]);

  async function onSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (!detail) return;
    setNotice(null);
    setSubmitting(true);
    try {
      await submitReviewDecision(itemId, {
        decision,
        reason: reason.trim(),
        expected_version: detail.current_version,
        idempotency_key: idempotencyKey.current,
      });
      setNotice("Decision recorded against your administrator account.");
      load();
    } catch (err) {
      const e = err as Error & { status?: number };
      setNotice(
        e.status === 409
          ? "This item changed since you loaded it (another reviewer decided first). Reload to see the current version before deciding."
          : e.message || "Decision could not be recorded.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  if (error) {
    return (
      <div>
        <button type="button" onClick={onBack} className="mb-4 text-sm font-medium text-teal-700 hover:underline">← Back to list</button>
        <StateBox kind="error" message={error} />
      </div>
    );
  }
  if (!detail) return <StateBox kind="loading" message="Loading review item…" />;

  const display = detail.item.display ?? {};
  const proposal = (detail.item as Record<string, unknown>).proposal as
    | Record<string, unknown> | undefined;

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <button type="button" onClick={onBack} className="text-sm font-medium text-teal-700 hover:underline">
          ← Back to list
        </button>
        {onNavigate && (
          <>
            <button
              type="button"
              disabled={!prevId}
              onClick={() => prevId && onNavigate(prevId)}
              className="ml-auto rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              ← Previous item
            </button>
            <button
              type="button"
              disabled={!nextId}
              onClick={() => nextId && onNavigate(nextId)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              Next item →
            </button>
          </>
        )}
      </div>
      <h1 className="font-mono text-lg font-bold text-slate-900">{itemId}</h1>
      <p className="text-sm text-slate-500">
        Version {detail.current_version} · {detail.allowed_decisions.length} decision(s) available
        {" · "}{detail.item.item_type}
        {typeof detail.item.tier_label === "string" && detail.item.tier_label
          ? ` · ${detail.item.tier_label}` : ""}
        {typeof detail.item.reference_identifier === "string" && detail.item.reference_identifier
          ? ` · ${detail.item.reference_identifier}` : ""}
      </p>
      <p className="mt-1 text-xs text-slate-400">
        Decision text is never autosaved: navigating to another item discards an unsubmitted
        decision/reason, so nothing is recorded accidentally.
      </p>
      {(detail.item.item_type === "duplicate_group" || detail.item.item_type === "unresolved_group") && (
        <div className="mt-4">
          <StateBox
            kind="empty"
            message="Group item: a decision here records the group outcome only. Member records are not individually approved, merged, or corrected by this decision; exceptional members keep their own queue items and need their own decisions."
          />
        </div>
      )}

      {proposal && (
        <section className="mt-5 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-sm font-semibold text-slate-900">Proposed correction</h2>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <div className="rounded-lg bg-slate-50 px-3 py-2">
              <p className="text-xs text-slate-500">Original ({valueText(proposal.field)})</p>
              <p className="text-sm font-medium text-slate-900">{valueText(proposal.original_value)}</p>
            </div>
            <div className="rounded-lg bg-teal-50 px-3 py-2">
              <p className="text-xs text-slate-500">Proposed</p>
              <p className="text-sm font-medium text-slate-900">{valueText(proposal.proposed_value)}</p>
            </div>
          </div>
          <p className="mt-2 text-xs text-slate-500">
            Evidence class: {valueText(proposal.evidence_class)} · Reason: {valueText(proposal.reason)}
          </p>
        </section>
      )}

      <section className="mt-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h2 className="text-sm font-semibold text-slate-900">Record as extracted</h2>
        <dl className="mt-3 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
          {Object.entries(display).filter(([k]) => k !== "conflicting_evidence").map(([k, v]) => (
            <div key={k}>
              <dt className="text-slate-500">{k}</dt>
              <dd className="break-words text-slate-900">{valueText(v)}</dd>
            </div>
          ))}
        </dl>
      </section>

      {canEvidence && evidence && <div className="mt-4"><EvidencePanel evidence={evidence} /></div>}
      {canEvidence && <div className="mt-4"><ArtifactsPanel itemId={itemId} /></div>}
      {canEvidence && !evidence && (
        <div className="mt-4"><StateBox kind="loading" message="Loading evidence…" /></div>
      )}
      {!canEvidence && (
        <div className="mt-4"><StateBox kind="empty" message="Your roles do not include evidence.view, so source evidence is hidden. The backend enforces this regardless of the UI." /></div>
      )}

      {detail.decisions.length > 0 && (
        <section className="mt-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-sm font-semibold text-slate-900">Decision history (append-only)</h2>
          <ul className="mt-3 space-y-2 text-sm">
            {detail.decisions.map((d) => (
              <li key={d.id} className="rounded-lg bg-slate-50 px-3 py-2">
                <span className="font-medium text-slate-900">{d.decision}</span> by{" "}
                <span className="text-slate-800">{d.actor_email}</span>{" "}
                <span className="text-slate-400">v{d.version} · {d.decided_at ?? ""}</span>
                <span className="block text-slate-600">“{d.reason}”</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {canDecide ? (
        <form onSubmit={onSubmit} className="mt-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-sm font-semibold text-slate-900">Record a decision</h2>
          <p className="mt-1 text-xs text-slate-500">
            Recorded as {me.user.email} from your server-side session. A reason is mandatory
            and decisions are append-only — submit a new version to change course.
          </p>
          {notice && (
            <p role="status" className="mt-3 rounded-lg border border-teal-200 bg-teal-50 px-3 py-2 text-sm text-teal-900">
              {notice}
            </p>
          )}
          <div className="mt-3 grid gap-3 sm:grid-cols-[220px_1fr]">
            <label className="block">
              <span className="text-sm font-medium text-slate-800">Decision</span>
              <select
                required
                value={decision}
                onChange={(e) => setDecision(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              >
                <option value="" disabled>Choose…</option>
                {detail.allowed_decisions.map((d) => (
                  <option key={d} value={d}>{d}</option>
                ))}
              </select>
            </label>
            <label className="block">
              <span className="text-sm font-medium text-slate-800">Reason (required)</span>
              <textarea
                required
                minLength={3}
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                rows={3}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none"
              />
            </label>
          </div>
          <button
            type="submit"
            disabled={submitting || !decision}
            className="mt-3 rounded-lg bg-teal-700 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-800 disabled:opacity-60"
          >
            {submitting ? "Recording…" : "Record decision"}
          </button>
          <button
            type="button"
            onClick={load}
            className="ml-2 rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
          >
            Reload latest version
          </button>
        </form>
      ) : (
        <div className="mt-4">
          <StateBox kind="empty" message="Your roles cannot submit review decisions (review.identity.decide required). You can inspect items and evidence within your permissions." />
        </div>
      )}
    </div>
  );
}

function SourcesView({ me }: { me: AdminMe }) {
  const [sources, setSources] = useState<SourceEntry[] | null>(null);
  const [unresolvedArtifacts, setUnresolvedArtifacts] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [syncBusy, setSyncBusy] = useState(false);
  const [syncResult, setSyncResult] = useState<string | null>(null);
  const [syncError, setSyncError] = useState<string | null>(null);
  const [licenceFor, setLicenceFor] = useState<string | null>(null);
  const [licScope, setLicScope] = useState("identity_only");
  const [licDecision, setLicDecision] = useState("permitted");
  const [licEvidence, setLicEvidence] = useState("");
  const [licReason, setLicReason] = useState("");
  const [licRestrictions, setLicRestrictions] = useState("");
  const [licBusy, setLicBusy] = useState(false);
  const [licError, setLicError] = useState<string | null>(null);
  // Phase 4.16: expanded per-source review panel + append-only history.
  const [expandedSource, setExpandedSource] = useState<string | null>(null);
  const [historyBySource, setHistoryBySource] = useState<
    Record<string, LicenceDecisionEntry[] | "loading" | string>
  >({});

  const canSync = hasPermission(me, "review.queue.sync");
  const canDecideLicence = hasPermission(me, "sources.licence.review");

  const load = useCallback(() => {
    fetchSources()
      .then((res) => {
        setSources(res.sources);
        setUnresolvedArtifacts(res.unresolved_artifact_count ?? null);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load the source registry."));
  }, []);
  useEffect(() => { load(); }, [load]);

  async function runSync(dryRun: boolean) {
    setSyncBusy(true);
    setSyncError(null);
    setSyncResult(null);
    try {
      const res = await syncReviewQueue({ dry_run: dryRun });
      setSyncResult(
        dryRun
          ? `Dry run (nothing written): file ${String(res.file_total ?? 0)} items, database ${String(res.db_total ?? 0)}, ${String(res.new_items ?? 0)} would be inserted, ${String((res.conflicts as unknown[] | undefined)?.length ?? 0)} conflicts.`
          : `Sync complete: ${String(res.inserted ?? 0)} inserted, ${String(res.file_total ?? 0)} in file, ${String(res.db_total ?? 0)} in database. Existing decisions untouched.`,
      );
    } catch (e) {
      setSyncError(e instanceof Error ? e.message : "Queue sync failed.");
    } finally {
      setSyncBusy(false);
    }
  }

  async function submitLicence(sourceId: string) {
    setLicBusy(true);
    setLicError(null);
    try {
      await recordLicenceDecision(sourceId, {
        scope: licScope, decision: licDecision,
        evidence_reference: licEvidence.trim(), reason: licReason.trim(),
        ...(licDecision === "permitted_with_restrictions"
          ? { restrictions: licRestrictions.trim() } : {}),
      });
      setLicenceFor(null);
      setLicEvidence("");
      setLicReason("");
      setLicRestrictions("");
      load();
    } catch (e) {
      setLicError(e instanceof Error ? e.message : "Licence decision could not be recorded.");
    } finally {
      setLicBusy(false);
    }
  }

  function licenceBadgeClass(decision: string | undefined): string {
    switch (decision) {
      case "permitted": return "bg-teal-100 text-teal-900";
      case "permitted_with_restrictions": return "bg-sky-100 text-sky-900";
      case "not_permitted": return "bg-red-100 text-red-900";
      case "deferred": return "bg-slate-200 text-slate-700";
      default: return "bg-amber-100 text-amber-900";
    }
  }

  function toggleExpand(sourceId: string) {
    const opening = expandedSource !== sourceId;
    setExpandedSource(opening ? sourceId : null);
    if (opening && !(sourceId in historyBySource)) {
      setHistoryBySource((h) => ({ ...h, [sourceId]: "loading" }));
      fetchLicenceHistory(sourceId)
        .then((res) => setHistoryBySource((h) => ({ ...h, [sourceId]: res.decisions })))
        .catch((e) => setHistoryBySource((h) => ({
          ...h, [sourceId]: e instanceof Error ? e.message : "History could not be loaded.",
        })));
    }
  }

  // Phase 4.16 per-source review panel: official URL, registry notes /
  // known restrictions, associated artifacts with provenance, latest
  // licence status per scope, and the append-only decision history.
  function renderSourcePanel(s: SourceEntry) {
    const history = historyBySource[s.source_id];
    const officialUrl = s.canonical_url || s.homepage || "";
    const decidedScopes = LICENCE_SCOPES_LIST.filter(
      (scope) => s.licence_by_scope?.[scope]?.decision && s.licence_by_scope[scope].decision !== "pending",
    ).length;
    return (
      <span className="mt-2 block space-y-3 rounded-lg border border-slate-200 bg-white p-3 text-xs text-slate-600 shadow-sm">
        <span className="block">
          <strong className="text-slate-800">Official URL:</strong>{" "}
          {officialUrl ? (
            <a href={officialUrl} target="_blank" rel="noreferrer" className="break-all text-teal-700 underline">{officialUrl}</a>
          ) : "not recorded"}
          {s.publication_date ? <span className="block">Publication date: {s.publication_date}</span> : null}
          <span className="block">Formats: {(s.formats ?? []).join(", ") || "—"} · Type: {s.source_type} · Jurisdiction: {s.jurisdiction}</span>
        </span>
        {s.notes && (
          <span className="block">
            <strong className="text-slate-800">Registry notes / known restrictions:</strong> {s.notes}
          </span>
        )}
        <span className="block">
          <strong className="text-slate-800">Associated evidence artifacts ({s.artifacts?.length ?? 0}):</strong>
          {(s.artifacts ?? []).length === 0 ? (
            <span className="block">No active artifact associated with this source.</span>
          ) : (
            <span className="mt-1 block space-y-1">
              {(s.artifacts ?? []).map((a) => (
                <span key={a.id} className="block rounded bg-slate-50 px-2 py-1 break-words">
                  <span className="font-mono text-slate-800">{a.original_filename}</span>
                  {` · ${a.mime_type} · ${(a.file_size_bytes / 1048576).toFixed(2)} MB · ${a.status}/${a.lifecycle_status}`}
                  {a.publication_date ? ` · published ${a.publication_date}` : ""}
                  <span className="block font-mono break-all" title={a.sha256}>
                    SHA-256 {a.sha256.slice(0, 16)}…{a.sha256.slice(-8)}
                  </span>
                  {a.document_title ? <span className="block">{a.document_title}</span> : null}
                </span>
              ))}
            </span>
          )}
        </span>
        <span className="block">
          <strong className="text-slate-800">Licence status by scope (latest decision) — {decidedScopes} of 7 scopes decided:</strong>
          <span className="block">Scopes are decided independently: identity approval never implies clinical-claim approval, and storage/display never imply extraction, reproduction, or publication rights.</span>
          <span className="mt-1 block space-y-1">
            {LICENCE_SCOPES_LIST.map((scope) => {
              const st = s.licence_by_scope?.[scope];
              const dec = st?.decision ?? "pending";
              const scopeDef = LICENCE_SCOPES.find((x) => x.key === scope);
              return (
                <span key={scope} className="flex flex-wrap items-center gap-1">
                  <span>{scopeDef?.label ?? scope} <span className="font-mono text-slate-400">({scope})</span></span>
                  <span className={`rounded-full px-2 py-0.5 font-medium ${licenceBadgeClass(dec)}`}>{dec}</span>
                  {st?.reviewer_email ? <span>by {st.reviewer_email} · {st.decided_at ?? ""}</span> : null}
                  {st?.restrictions ? <span className="block w-full">Restrictions: {st.restrictions}</span> : null}
                </span>
              );
            })}
          </span>
        </span>
        <span className="block">
          <strong className="text-slate-800">Decision history (append-only):</strong>
          {history === "loading" && <span className="block">Loading history…</span>}
          {typeof history === "string" && history !== "loading" && (
            <span className="block text-red-700">{history}</span>
          )}
          {Array.isArray(history) && history.length === 0 && (
            <span className="block">No licence decisions recorded yet — every scope is pending.</span>
          )}
          {Array.isArray(history) && history.map((d) => (
            <span key={d.id} className="mt-1 block rounded bg-slate-50 px-2 py-1">
              <span className="font-mono">{d.scope}</span>{" "}
              <span className={`rounded-full px-2 py-0.5 font-medium ${licenceBadgeClass(d.decision)}`}>{d.decision}</span>{" "}
              by {d.reviewer_email ?? "—"} · {d.decided_at ?? ""}
              <span className="block">Evidence: {d.evidence_reference}</span>
              {d.restrictions ? <span className="block">Restrictions: {d.restrictions}</span> : null}
              <span className="block">“{d.reason}”</span>
            </span>
          ))}
        </span>
      </span>
    );
  }

  if (error) return <StateBox kind="error" message={error} />;
  if (!sources) return <StateBox kind="loading" message="Loading source registry…" />;
  return (
    <div>
      <h1 className="text-xl font-bold text-slate-900">Source registry</h1>
      <p className="mt-1 text-sm text-slate-600">
        Public accessibility never implies eligibility. Permission-required and excluded
        sources are blockers until licence evidence is recorded. Licence status below is
        the latest human decision per scope (pending = no decision recorded yet); private
        storage of a document never implies any usage right.
      </p>
      {unresolvedArtifacts !== null && unresolvedArtifacts > 0 && (
        <div className="mt-3"><StateBox kind="empty" message={`${unresolvedArtifacts} active artifact(s) have no resolved source association yet. Assignments are explicit and audited; they are never inferred.`} /></div>
      )}
      {canSync && (
        <div className="mt-4 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
          <h2 className="text-sm font-semibold text-slate-900">Review queue sync</h2>
          <p className="mt-1 text-xs text-slate-600">
            Reading the dashboard never writes. Sync is an explicit action: insert-if-missing
            only, recorded decisions are never overwritten. Run a dry run first.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <button type="button" disabled={syncBusy} onClick={() => runSync(true)} className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50">
              {syncBusy ? "Working…" : "Dry-run sync preview"}
            </button>
            <button type="button" disabled={syncBusy} onClick={() => runSync(false)} className="rounded-lg bg-teal-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-800 disabled:opacity-50">
              Sync queue now
            </button>
          </div>
          {syncResult && <p className="mt-2 text-xs text-teal-900">{syncResult}</p>}
          {syncError && <p className="mt-2 text-xs text-red-700">{syncError}</p>}
        </div>
      )}
      <div className="mt-5 overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm">
        <table className="min-w-full text-left text-sm">
          <thead className="bg-slate-50 text-xs text-slate-500 uppercase">
            <tr>
              <th className="px-4 py-3">Source</th><th className="px-4 py-3">Publisher</th>
              <th className="px-4 py-3">Jurisdiction</th><th className="px-4 py-3">Usage</th>
              <th className="px-4 py-3">Identity licence</th><th className="px-4 py-3">Artifacts</th>
              <th className="px-4 py-3">Licence basis</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {sources.map((s) => (
              <tr key={s.source_id}>
                <td className="px-4 py-3 font-medium text-slate-900">
                  {s.homepage ? (
                    <a href={s.homepage} target="_blank" rel="noreferrer" className="text-teal-700 underline">{s.display_name}</a>
                  ) : s.display_name}
                  <span className="block font-mono text-xs font-normal text-slate-400">{s.source_id}</span>
                  <button type="button" onClick={() => toggleExpand(s.source_id)} className="mt-1 text-xs font-medium text-teal-700 underline">
                    {expandedSource === s.source_id ? "Hide source review" : "Review source"}
                  </button>
                  {s.licence_self_approval_blocked === true && (
                    <span className="mt-1 block rounded border border-amber-200 bg-amber-50 px-2 py-1 text-xs text-amber-900">
                      You registered this source or uploaded its artifacts, so your licence
                      decisions for it are blocked server-side (self-approval). An independent
                      reviewer must decide.
                    </span>
                  )}
                  {canDecideLicence && s.licence_self_approval_blocked !== true && (
                    <button type="button" onClick={() => { setLicenceFor(licenceFor === s.source_id ? null : s.source_id); setLicError(null); }} className="mt-1 block text-xs font-medium text-teal-700 underline">
                      {licenceFor === s.source_id ? "Close licence form" : "Record licence decision"}
                    </button>
                  )}
                  {licenceFor === s.source_id && (
                    <span className="mt-2 block space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
                      <label className="block text-xs text-slate-600">Scope
                        <select value={licScope} onChange={(e) => setLicScope(e.target.value)} className="mt-1 block w-full rounded border border-slate-300 px-2 py-1 text-sm">
                          {LICENCE_SCOPES.map((sc) => (
                            <option key={sc.key} value={sc.key}>{sc.label} ({sc.key})</option>
                          ))}
                        </select>
                        <span className="mt-1 block text-slate-500">{LICENCE_SCOPES.find((x) => x.key === licScope)?.description}</span>
                      </label>
                      <label className="block text-xs text-slate-600">Decision
                        <select value={licDecision} onChange={(e) => setLicDecision(e.target.value)} className="mt-1 block w-full rounded border border-slate-300 px-2 py-1 text-sm">
                          <option value="permitted">Approved — permitted (defined scope)</option>
                          <option value="permitted_with_restrictions">Approved with restrictions</option>
                          <option value="not_permitted">Rejected — not_permitted</option>
                          <option value="deferred">Deferred pending further evidence</option>
                        </select>
                      </label>
                      {licDecision === "permitted_with_restrictions" && (
                        <input value={licRestrictions} onChange={(e) => setLicRestrictions(e.target.value)} placeholder="Restrictions (required for restricted approval)" className="block w-full rounded border border-slate-300 px-2 py-1 text-sm" />
                      )}
                      <input value={licEvidence} onChange={(e) => setLicEvidence(e.target.value)} placeholder="Evidence reference (policy/letter id)" className="block w-full rounded border border-slate-300 px-2 py-1 text-sm" />
                      <input value={licReason} onChange={(e) => setLicReason(e.target.value)} placeholder="Reason (required)" className="block w-full rounded border border-slate-300 px-2 py-1 text-sm" />
                      <button type="button" disabled={licBusy || !licEvidence.trim() || !licReason.trim() || (licDecision === "permitted_with_restrictions" && !licRestrictions.trim())} onClick={() => submitLicence(s.source_id)} className="rounded-lg bg-teal-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-800 disabled:opacity-50">
                        {licBusy ? "Recording…" : "Record decision"}
                      </button>
                      <span className="block text-xs text-slate-500">Recorded under your session identity. Uploaders of this source&apos;s artifacts cannot decide (self-approval is blocked server-side).</span>
                      {licError && <span className="block text-xs text-red-700">{licError}</span>}
                    </span>
                  )}
                  {expandedSource === s.source_id && renderSourcePanel(s)}
                </td>
                <td className="px-4 py-3 text-slate-700">{s.publisher}</td>
                <td className="px-4 py-3 text-slate-700">{s.jurisdiction}</td>
                <td className="px-4 py-3">
                  <span className={
                    s.usage === "supported"
                      ? "rounded-full bg-teal-100 px-2 py-0.5 text-xs font-medium text-teal-900"
                      : "rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-900"
                  }>{s.usage}</span>
                </td>
                <td className="px-4 py-3">
                  <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${licenceBadgeClass(s.identity_licence_status)}`}>
                    {s.identity_licence_status ?? "pending"}
                  </span>
                </td>
                <td className="px-4 py-3 text-slate-700">{s.artifact_count ?? 0}</td>
                <td className="max-w-md px-4 py-3 text-slate-600">{s.licence_basis}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function HistoryView() {
  const [rows, setRows] = useState<Array<Record<string, unknown>> | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    fetchReviewHistory(100)
      .then((res) => setRows(res.decisions))
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load review history."));
  }, []);
  if (error) return <StateBox kind="error" message={error} />;
  if (!rows) return <StateBox kind="loading" message="Loading review history…" />;
  if (rows.length === 0) return <StateBox kind="empty" message="No decisions recorded yet." />;
  return (
    <div>
      <h1 className="text-xl font-bold text-slate-900">Review history</h1>
      <ul className="mt-5 divide-y divide-slate-200 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
        {rows.map((r) => (
          <li key={String(r.id)} className="px-4 py-3 text-sm">
            <span className="font-mono text-xs text-slate-500">{String(r.item_id)}</span>{" "}
            <span className="font-medium text-slate-900">{String(r.decision)}</span>{" "}
            <span className="text-slate-600">by {String(r.actor_email)}</span>{" "}
            <span className="text-slate-400">{String(r.decided_at ?? "")}</span>
            <span className="block text-slate-600">“{String(r.reason)}”</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function QaView({ me }: { me: AdminMe }) {
  const [qa, setQa] = useState<Record<string, unknown> | null>(null);
  const [preview, setPreview] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function loadQa() {
    setError(null);
    fetchReviewQa()
      .then(setQa)
      .catch((e) => setError(e instanceof Error ? e.message : "QA could not run."));
  }
  useEffect(() => {
    loadQa();
  }, []);

  async function runPreview() {
    setBusy(true);
    setError(null);
    try {
      setPreview(await runApplyPreview());
    } catch (e) {
      setError(e instanceof Error ? e.message : "Apply preview failed.");
    } finally {
      setBusy(false);
    }
  }

  const qaReport = (qa?.automated_qa ?? null) as Record<string, unknown> | null;
  const report = (preview?.report ?? null) as Record<string, unknown> | null;
  const canPreview = hasPermission(me, "review.identity.decide");

  return (
    <div>
      <h1 className="text-xl font-bold text-slate-900">QA &amp; apply preview</h1>
      <p className="mt-1 text-sm text-slate-600">
        Read-only. QA checks evidence integrity (not human approval). Apply preview
        computes what approved proposals <em>would</em> change — it never writes records.
      </p>
      {error && <div className="mt-4"><StateBox kind="error" message={error} /></div>}

      <section className="mt-5 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-sm font-semibold text-slate-900">Evidence QA</h2>
          <button type="button" onClick={loadQa}
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100">
            Re-run QA
          </button>
        </div>
        {!qa && !error && <p className="mt-3 text-sm text-slate-600">Running QA…</p>}
        {qa && qa.available === false && (
          <p className="mt-3 text-sm text-slate-600">QA unavailable on this server: {String(qa.reason ?? "")}</p>
        )}
        {qa && qa.available === true && qaReport && (
          <>
            <dl className="mt-3 grid gap-2 text-sm sm:grid-cols-4">
              <div><dt className="text-slate-500">Checks</dt><dd className="text-slate-900">{valueText(qaReport.total)}</dd></div>
              <div><dt className="text-slate-500">Passed</dt><dd className="text-slate-900">{valueText(qaReport.passed)}</dd></div>
              <div><dt className="text-slate-500">Failed</dt><dd className="text-slate-900">{valueText(qaReport.failed)}</dd></div>
              <div><dt className="text-slate-500">Already applied</dt><dd className="text-slate-900">{valueText(qaReport.already_applied ?? 0)}</dd></div>
              <p className="text-xs text-slate-500 sm:col-span-4">
                Automated QA verifies hashes, jurisdiction and locators. It is not human approval.
                “Already applied” means the record already carries the proposal’s corrected value —
                classified separately, never counted as a failure, and never a verification.
              </p>
            </dl>
            {Array.isArray(qaReport.failures) && (qaReport.failures as Array<Record<string, unknown>>).length > 0 && (
              <div className="mt-4">
                <h3 className="text-sm font-semibold text-red-900">
                  Failed checks ({String(qaReport.failed)})
                </h3>
                <ul className="mt-2 space-y-2">
                  {(qaReport.failures as Array<Record<string, unknown>>).map((f, i) => (
                    <li key={i} className="rounded-lg bg-red-50 px-3 py-2 text-sm">
                      <span className="font-mono text-xs text-red-800">{String(f.check ?? "")}</span>{" "}
                      <span className="font-medium text-slate-900">{String(f.reference ?? "")}</span>
                      <span className="text-slate-700"> — {String(f.detail ?? "")}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {Array.isArray(qaReport.already_applied_items) && (qaReport.already_applied_items as Array<Record<string, unknown>>).length > 0 && (
              <div className="mt-4">
                <h3 className="text-sm font-semibold text-slate-900">
                  Already applied — correction reflected in record ({String(qaReport.already_applied ?? 0)})
                </h3>
                <p className="mt-1 text-xs text-slate-500">
                  These proposals still await their human decision record; the QA classification only
                  says the current record value already matches the proposed correction.
                </p>
                <ul className="mt-2 space-y-2">
                  {(qaReport.already_applied_items as Array<Record<string, unknown>>).map((f, i) => (
                    <li key={i} className="rounded-lg bg-slate-50 px-3 py-2 text-sm">
                      <span className="font-mono text-xs text-slate-600">{String(f.check ?? "")}</span>{" "}
                      <span className="font-medium text-slate-900">{String(f.reference ?? "")}</span>
                      <span className="text-slate-700"> — {String(f.detail ?? "")}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </>
        )}
      </section>

      <section className="mt-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-sm font-semibold text-slate-900">Apply preview (read-only)</h2>
          {canPreview ? (
            <button
              type="button"
              disabled={busy}
              onClick={runPreview}
              className="rounded-lg bg-teal-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-800 disabled:opacity-60"
            >
              {busy ? "Computing…" : "Run apply preview"}
            </button>
          ) : (
            <span className="text-xs text-slate-500">Requires review.identity.decide to run.</span>
          )}
        </div>
        {!preview && (
          <p className="mt-3 text-sm text-slate-600">
            No preview run yet. Approved proposals will be listed here with the records
            that would remain unchanged; nothing is written either way.
          </p>
        )}
        {preview && preview.available === false && (
          <p className="mt-3 text-sm text-slate-600">Preview unavailable: {String(preview.reason ?? "")}</p>
        )}
        {preview && preview.available === true && report && (
          <div className="mt-3 text-sm">
            <p className="text-slate-800">
              Status: <span className="font-medium">{valueText(report.status)}</span> · Records loaded:{" "}
              {valueText(preview.records_loaded)} · Would remain unchanged: {valueText(preview.records_unchanged)}
            </p>
            {Array.isArray(preview.would_change) && preview.would_change.length > 0 ? (
              <ul className="mt-3 space-y-2">
                {(preview.would_change as Array<Record<string, unknown>>).map((c, i) => (
                  <li key={i} className="rounded-lg bg-teal-50 px-3 py-2">
                    <span className="font-mono text-xs text-slate-600">{String(c.item_id)}</span>{" "}
                    <span className="font-medium text-slate-900">{valueText(c.field)}</span>:{" "}
                    <span className="text-slate-600 line-through">{valueText(c.original_value)}</span> →{" "}
                    <span className="text-slate-900">{valueText(c.proposed_value)}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-2 text-slate-600">No approved proposal would change a record right now.</p>
            )}
            {typeof report.error === "string" && (
              <p className="mt-2 text-red-700">{report.error}</p>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
