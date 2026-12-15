// Phase 4.51 Medicine Inventory: the complete medicine identity dataset
// (all publication/verification states), browsed read-only over the same
// server-side queue endpoint as the Medicine Review workspace. Decisions
// stay in Medicine Review; this view only navigates there.

import { useEffect, useState } from "react";
import {
  fetchMedicineReviewDetail,
  fetchReviewOverview,
  fetchReviewQueue,
  fetchSources,
  formatDateTime,
  type AdminMe,
  type MedicineReviewDetail,
  type ReviewOverview,
  type ReviewQueueRow,
} from "./api";

const PAGE_SIZE = 25;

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

function tone(status: string | null | undefined): string {
  if (status === "verified" || status === "approved") return "green";
  if (status === "rejected" || status === "withdrawn" || status === "restricted") return "red";
  if (status === "pending_review" || status === "unknown") return "amber";
  return "slate";
}

export default function InventoryView({
  me,
  onOpenReview,
}: {
  me: AdminMe;
  onOpenReview: (medicineId?: string) => void;
}) {
  void me;
  const [overview, setOverview] = useState<ReviewOverview | null>(null);
  const [sources, setSources] = useState<Array<{ source_id: string; display_name: string }>>([]);
  const [rows, setRows] = useState<ReviewQueueRow[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [jurisdiction, setJurisdiction] = useState("");
  const [manufacturer, setManufacturer] = useState("");
  const [dosageForm, setDosageForm] = useState("");
  const [strength, setStrength] = useState("");
  const [identityStatus, setIdentityStatus] = useState("");
  const [regulatoryStatus, setRegulatoryStatus] = useState("");
  const [published, setPublished] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [reviewState, setReviewState] = useState("");
  const [sort, setSort] = useState("generic");
  const [detail, setDetail] = useState<MedicineReviewDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(search.trim()), 400);
    return () => clearTimeout(t);
  }, [search]);

  useEffect(() => {
    setOffset(0);
  }, [debouncedSearch, jurisdiction, manufacturer, dosageForm, strength, identityStatus, regulatoryStatus, published, sourceId, reviewState, sort]);

  useEffect(() => {
    fetchReviewOverview().then(setOverview).catch(() => setOverview(null));
    fetchSources()
      .then((r) => setSources(r.sources.map((s) => ({ source_id: s.source_id, display_name: s.display_name }))))
      .catch(() => setSources([]));
  }, []);

  useEffect(() => {
    setLoading(true);
    setError(null);
    fetchReviewQueue({
      jurisdiction: jurisdiction || undefined,
      source_id: sourceId || undefined,
      search: debouncedSearch || undefined,
      manufacturer: manufacturer.trim() || undefined,
      dosage_form: dosageForm.trim() || undefined,
      strength: strength.trim() || undefined,
      verification_status: identityStatus || undefined,
      regulatory_status: regulatoryStatus || undefined,
      published: published || undefined,
      review_state: reviewState || undefined,
      sort,
      limit: PAGE_SIZE,
      offset,
    })
      .then((r) => { setRows(r.items); setTotal(r.total); })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load the medicine inventory."))
      .finally(() => setLoading(false));
  }, [debouncedSearch, jurisdiction, manufacturer, dosageForm, strength, identityStatus, regulatoryStatus, published, sourceId, reviewState, sort, offset]);

  function openDetail(id: string) {
    setDetail(null);
    setDetailLoading(true);
    fetchMedicineReviewDetail(id)
      .then(setDetail)
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load the medicine detail."))
      .finally(() => setDetailLoading(false));
  }

  const page = Math.floor(offset / PAGE_SIZE) + 1;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const selectCtrl = "min-h-[44px] w-full rounded-lg border border-slate-300 px-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none";
  const textCtrl = "mt-1 min-h-[44px] w-full rounded-lg border border-slate-300 px-3 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none";
  const labelCls = "text-xs font-semibold tracking-wider text-slate-500 uppercase";

  return (
    <div>
      <h1 className="text-xl font-bold text-slate-900">Medicine Inventory</h1>
      <p className="mt-1 text-sm text-slate-600">
        Every medicine identity in the dataset — published and unpublished alike.
        Counts are live identity-table totals; decisions happen in the Medicine
        Review workspace.
      </p>

      {overview && (
        <div className="mt-5 grid grid-cols-2 gap-3 xl:grid-cols-4" aria-label="Inventory totals">
          {[
            ["Medicine identities", overview.totals.total, overview.by_jurisdiction.map((j) => `${j.country_code} ${j.total}`).join(" · ")],
            ["Published identities", overview.totals.published, `${overview.totals.identity_verified} identity-verified`],
            ["Pending identities", overview.totals.pending_identity, `${overview.totals.rejected} rejected`],
            ["Source observations", overview.by_source.reduce((a, s) => a + s.source_rows, 0), `across ${overview.by_source.length} source systems`],
          ].map(([label, value, detailText]) => (
            <div key={String(label)} className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
              <p className="text-xs font-semibold tracking-wider text-slate-500 uppercase">{label}</p>
              <p className="mt-1 text-2xl font-bold text-slate-900">{value}</p>
              <p className="mt-1 text-xs text-slate-500">{detailText}</p>
            </div>
          ))}
        </div>
      )}

      <section aria-label="Inventory filters" className="mt-6 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label htmlFor="inv-search" className={labelCls}>Search generic / brand / ingredient</label>
            <input id="inv-search" type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Name, brand or manufacturer" className={textCtrl} />
          </div>
          <div>
            <label htmlFor="inv-manufacturer" className={labelCls}>Manufacturer</label>
            <input id="inv-manufacturer" type="text" value={manufacturer} onChange={(e) => setManufacturer(e.target.value)} placeholder="Contains…" className={textCtrl} />
          </div>
          <div>
            <label htmlFor="inv-strength" className={labelCls}>Strength</label>
            <input id="inv-strength" type="text" value={strength} onChange={(e) => setStrength(e.target.value)} placeholder="e.g. 500 mg" className={textCtrl} />
          </div>
          <div>
            <label htmlFor="inv-form" className={labelCls}>Dosage form</label>
            <input id="inv-form" type="text" value={dosageForm} onChange={(e) => setDosageForm(e.target.value)} placeholder="Contains…" className={textCtrl} />
          </div>
          <div>
            <label htmlFor="inv-jurisdiction" className={labelCls}>Jurisdiction</label>
            <select id="inv-jurisdiction" value={jurisdiction} onChange={(e) => setJurisdiction(e.target.value)} className={`mt-1 ${selectCtrl}`}>
              <option value="">All</option><option value="IN">IN</option><option value="US">US</option><option value="GLOBAL">GLOBAL</option><option value="GB">GB</option><option value="EU">EU</option>
            </select>
          </div>
          <div>
            <label htmlFor="inv-published" className={labelCls}>Publication status</label>
            <select id="inv-published" value={published} onChange={(e) => setPublished(e.target.value)} className={`mt-1 ${selectCtrl}`}>
              <option value="">All</option><option value="false">Unpublished</option><option value="true">Published</option>
            </select>
          </div>
          <div>
            <label htmlFor="inv-identity" className={labelCls}>Identity verification</label>
            <select id="inv-identity" value={identityStatus} onChange={(e) => setIdentityStatus(e.target.value)} className={`mt-1 ${selectCtrl}`}>
              <option value="">Any</option><option value="pending_review">Pending review</option><option value="verified">Verified</option><option value="rejected">Rejected</option>
            </select>
          </div>
          <div>
            <label htmlFor="inv-regulatory" className={labelCls}>Regulatory status</label>
            <select id="inv-regulatory" value={regulatoryStatus} onChange={(e) => setRegulatoryStatus(e.target.value)} className={`mt-1 ${selectCtrl}`}>
              <option value="">Any</option><option value="approved">Approved</option><option value="unknown">Unknown</option><option value="withdrawn">Withdrawn</option><option value="restricted">Restricted</option>
            </select>
          </div>
          <div>
            <label htmlFor="inv-source" className={labelCls}>Source</label>
            <select id="inv-source" value={sourceId} onChange={(e) => setSourceId(e.target.value)} className={`mt-1 ${selectCtrl}`}>
              <option value="">All sources</option>
              {sources.map((s) => <option key={s.source_id} value={s.source_id}>{s.display_name}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor="inv-reviewstate" className={labelCls}>Review state</label>
            <select id="inv-reviewstate" value={reviewState} onChange={(e) => setReviewState(e.target.value)} className={`mt-1 ${selectCtrl}`}>
              <option value="">Any</option><option value="unassigned">Unassigned</option><option value="assigned">Assigned</option><option value="in_review">In review</option><option value="needs_evidence">Needs evidence</option><option value="blocked">Blocked</option>
            </select>
          </div>
          <div>
            <label htmlFor="inv-sort" className={labelCls}>Sort</label>
            <select id="inv-sort" value={sort} onChange={(e) => setSort(e.target.value)} className={`mt-1 ${selectCtrl}`}>
              <option value="generic">Name (A–Z)</option>
              <option value="updated">Recently updated</option>
              <option value="created">Recently created</option>
              <option value="priority">Review priority</option>
            </select>
          </div>
        </div>
      </section>

      {loading ? (
        <div className="mt-4"><StateBox kind="loading" message="Loading medicine inventory…" /></div>
      ) : error ? (
        <div className="mt-4"><StateBox kind="error" message={error} /></div>
      ) : rows.length === 0 ? (
        <div className="mt-4"><StateBox kind="empty" message="No medicine identities match these filters." /></div>
      ) : (
        <>
          <div className="mt-4 hidden max-w-full min-w-0 overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm md:block [&_td]:break-words [&_th]:break-words">
            <table className="w-full table-fixed text-left text-sm">
              <thead>
                <tr className="border-b border-slate-200 text-xs tracking-wider text-slate-500 uppercase">
                  <th className="px-3 py-3">Medicine</th>
                  <th className="px-3 py-3">Strength / form</th>
                  <th className="px-3 py-3">Manufacturer</th>
                  <th className="px-3 py-3">Sources</th>
                  <th className="px-3 py-3">Identity</th>
                  <th className="px-3 py-3">Regulatory</th>
                  <th className="px-3 py-3">Updated</th>
                  <th className="px-3 py-3"><span className="sr-only">Open</span></th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} className="border-b border-slate-100 last:border-0">
                    <td className="px-3 py-3">
                      <p className="font-medium text-slate-900">{r.generic_name}</p>
                      <p className="text-xs text-slate-500">{r.country_code ?? "—"}{r.brands.length ? ` · ${r.brands.slice(0, 3).join(", ")}` : ""}</p>
                    </td>
                    <td className="px-3 py-3 text-slate-700">{r.strength_text ?? "—"}<br /><span className="text-xs text-slate-500">{r.dosage_form ?? "—"}</span></td>
                    <td className="px-3 py-3 text-slate-700">{r.manufacturer ?? "—"}</td>
                    <td className="px-3 py-3 text-slate-700">{r.source_count} ({r.verified_source_count} verified)</td>
                    <td className="px-3 py-3"><Chip tone={tone(r.verification_status)}>{r.verification_status ?? "—"}</Chip>{r.is_published ? <span className="ml-1"><Chip tone="teal">published</Chip></span> : null}</td>
                    <td className="px-3 py-3"><Chip tone={tone(r.regulatory_status)}>{r.regulatory_status ?? "—"}</Chip></td>
                    <td className="px-3 py-3 text-xs text-slate-500">{formatDateTime(r.updated_at)}</td>
                    <td className="px-3 py-3">
                      <button type="button" onClick={() => openDetail(r.id)} className="min-h-[44px] rounded-lg border border-slate-300 px-3 text-sm font-medium text-slate-700 hover:bg-slate-100">Details</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="mt-4 grid gap-3 md:hidden">
            {rows.map((r) => (
              <article key={r.id} className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
                <h3 className="font-semibold text-slate-900">{r.generic_name}</h3>
                <p className="text-xs text-slate-500">{r.country_code ?? "—"} · {r.manufacturer ?? "manufacturer unknown"}</p>
                <p className="mt-2 text-sm text-slate-700">{r.strength_text ?? "strength —"} · {r.dosage_form ?? "form —"}</p>
                <div className="mt-3 flex flex-wrap gap-1">
                  <Chip tone={tone(r.verification_status)}>{r.verification_status ?? "—"}</Chip>
                  <Chip tone={tone(r.regulatory_status)}>{r.regulatory_status ?? "—"}</Chip>
                  <Chip>{r.source_count} source(s)</Chip>
                  {r.is_published && <Chip tone="teal">published</Chip>}
                </div>
                <button type="button" onClick={() => openDetail(r.id)} className="mt-3 min-h-[44px] w-full rounded-lg bg-teal-700 px-3 text-sm font-semibold text-white hover:bg-teal-800">View details</button>
              </article>
            ))}
          </div>
        </>
      )}

      {!loading && !error && total > 0 && (
        <nav aria-label="Inventory pagination" className="mt-4 flex items-center justify-between">
          <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))} className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-4 text-sm font-medium text-slate-700 disabled:opacity-50">Previous</button>
          <p className="text-sm text-slate-600">Page {page} of {pageCount} · {total} identities</p>
          <button type="button" disabled={offset + PAGE_SIZE >= total} onClick={() => setOffset(offset + PAGE_SIZE)} className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-4 text-sm font-medium text-slate-700 disabled:opacity-50">Next</button>
        </nav>
      )}

      {detailLoading && <div className="mt-6"><StateBox kind="loading" message="Loading medicine detail…" /></div>}
      {detail && (
        <section aria-label="Medicine detail (read-only)" className="mt-6 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 className="text-lg font-bold text-slate-900">{detail.medicine.generic_name}</h2>
              <p className="text-sm text-slate-500">
                {String(detail.medicine.country_code ?? "—")} · identity {String(detail.medicine.verification_status ?? "—")} ·
                regulatory {String(detail.medicine.regulatory_status ?? "—")}
                {detail.medicine.is_published ? " · published" : ""}
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <button type="button" onClick={() => onOpenReview(String(detail.medicine.id))} className="min-h-[44px] rounded-lg bg-teal-700 px-3 text-sm font-semibold text-white hover:bg-teal-800">Open in Medicine Review</button>
              <button type="button" onClick={() => setDetail(null)} className="min-h-[44px] rounded-lg border border-slate-300 px-3 text-sm font-medium text-slate-700 hover:bg-slate-100">Close</button>
            </div>
          </div>
          <dl className="mt-4 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
            {[
              ["Generic name", detail.medicine.generic_name, detail.medicine.normalized_name],
              ["Strength", detail.medicine.strength_text, detail.medicine.strength_normalized],
              ["Dosage form", detail.medicine.dosage_form, detail.medicine.dosage_form_normalized],
              ["Route", detail.medicine.route_of_admin, detail.medicine.route_normalized],
              ["Manufacturer", detail.medicine.manufacturer, null],
            ].map(([label, orig, norm]) => (
              <div key={String(label)} className="flex flex-wrap gap-x-2">
                <dt className="font-medium text-slate-500">{String(label)}:</dt>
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
            {detail.ingredients.length ? detail.ingredients.map((i) => String(i.name)).join(", ") : "none recorded"}
          </p>
          <h3 className="mt-4 text-sm font-semibold text-slate-900 uppercase">Source observations ({detail.sources.length})</h3>
          {detail.sources.length === 0 ? (
            <p className="mt-1 text-sm text-slate-600">No source observations linked.</p>
          ) : (
            <ul className="mt-1 divide-y divide-slate-100 text-sm">
              {detail.sources.map((s) => (
                <li key={String(s.id)} className="py-2">
                  <span className="font-medium text-slate-800">{String(s.title ?? "Untitled source")}</span>{" "}
                  <Chip>{String(s.source_id ?? "unregistered")}</Chip>{" "}
                  <Chip tone={tone(String(s.verification_status ?? ""))}>{String(s.verification_status ?? "—")}</Chip>{" "}
                  <Chip>{String(s.licence_status ?? "licence —")}</Chip>
                  <span className="block text-xs text-slate-500">
                    {String(s.publisher ?? "")} · {String(s.jurisdiction ?? "")}
                    {s.url ? <> · <a className="text-teal-700 underline" href={String(s.url)} target="_blank" rel="noreferrer">source URL</a></> : ""}
                  </span>
                </li>
              ))}
            </ul>
          )}
          <p className="mt-3 text-xs text-slate-400">Read-only inventory view. Verification and publication actions live in Medicine Review / Publication.</p>
        </section>
      )}
    </div>
  );
}
