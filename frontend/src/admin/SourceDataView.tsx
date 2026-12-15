// Phase 4.51 Source Data Explorer: paginated medicine_sources observation
// rows (the raw source evidence layer), distinct from the registered-source
// registry in SourcesView and from medicine identities in InventoryView.
// Read-only: provenance, licence stamp, verification stamp, hashes and
// extraction metadata are displayed exactly as stored; nothing is edited.

import { useEffect, useState } from "react";
import {
  fetchReviewOverview,
  fetchSourceObservations,
  fetchSources,
  formatDateTime,
  type AdminMe,
  type ReviewOverview,
  type SourceObservationRow,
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
  if (status === "verified" || status === "permitted") return "green";
  if (status === "rejected") return "red";
  if (status === "pending_review" || status === "restricted") return "amber";
  return "slate";
}

function shortHash(value: string | null): string {
  if (!value) return "—";
  return value.length > 16 ? `${value.slice(0, 16)}…` : value;
}

export default function SourceDataView({
  me,
  onOpenMedicine,
  onOpenArtifacts,
}: {
  me: AdminMe;
  onOpenMedicine: (medicineId: string) => void;
  onOpenArtifacts: () => void;
}) {
  void me;
  const [overview, setOverview] = useState<ReviewOverview | null>(null);
  const [sources, setSources] = useState<Array<{ source_id: string; display_name: string }>>([]);
  const [rows, setRows] = useState<SourceObservationRow[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [offset, setOffset] = useState(0);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());

  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [jurisdiction, setJurisdiction] = useState("");
  const [manufacturer, setManufacturer] = useState("");
  const [licenceStatus, setLicenceStatus] = useState("");
  const [verificationStatus, setVerificationStatus] = useState("");
  const [extractionRunId, setExtractionRunId] = useState("");
  const [evidence, setEvidence] = useState("");
  const [sort, setSort] = useState("created_desc");

  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(search.trim()), 400);
    return () => clearTimeout(t);
  }, [search]);

  useEffect(() => {
    setOffset(0);
  }, [debouncedSearch, sourceId, jurisdiction, manufacturer, licenceStatus, verificationStatus, extractionRunId, evidence, sort]);

  useEffect(() => {
    fetchReviewOverview().then(setOverview).catch(() => setOverview(null));
    fetchSources()
      .then((r) => setSources(r.sources.map((s) => ({ source_id: s.source_id, display_name: s.display_name }))))
      .catch(() => setSources([]));
  }, []);

  useEffect(() => {
    setLoading(true);
    setError(null);
    fetchSourceObservations({
      source_id: sourceId || undefined,
      jurisdiction: jurisdiction || undefined,
      search: debouncedSearch || undefined,
      manufacturer: manufacturer.trim() || undefined,
      licence_status: licenceStatus || undefined,
      verification_status: verificationStatus || undefined,
      extraction_run_id: extractionRunId.trim() || undefined,
      evidence: evidence || undefined,
      sort,
      limit: PAGE_SIZE,
      offset,
    })
      .then((r) => { setRows(r.items); setTotal(r.total); })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load source data."))
      .finally(() => setLoading(false));
  }, [debouncedSearch, sourceId, jurisdiction, manufacturer, licenceStatus, verificationStatus, extractionRunId, evidence, sort, offset]);

  function toggle(id: string) {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  const totalObservations = overview?.by_source.reduce((a, s) => a + s.source_rows, 0);
  const page = Math.floor(offset / PAGE_SIZE) + 1;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const selectCtrl = "mt-1 min-h-[44px] w-full rounded-lg border border-slate-300 px-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none";
  const textCtrl = "mt-1 min-h-[44px] w-full rounded-lg border border-slate-300 px-3 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none";
  const labelCls = "text-xs font-semibold tracking-wider text-slate-500 uppercase";

  function provenance(row: SourceObservationRow) {
    return (
      <div className="overflow-x-auto rounded-xl bg-slate-50 p-3 text-xs text-slate-700">
        <dl className="grid gap-x-6 gap-y-1 sm:grid-cols-2">
          {[
            ["Source system", row.source_id],
            ["Title", row.title],
            ["Publisher", row.publisher],
            ["Jurisdiction", row.jurisdiction],
            ["Source type", row.source_type],
            ["Parser", row.parser_name ? `${row.parser_name}${row.parser_version ? ` ${row.parser_version}` : ""}` : null],
            ["Reference identifier", row.reference_identifier],
            ["Source hash", shortHash(row.source_hash)],
            ["Row hash", shortHash(row.source_row_hash)],
            ["Extraction run", row.extraction_run_id],
            ["Ingestion run", row.ingestion_run_id],
            ["Evidence artifact", row.artifact_id],
            ["Recorded", formatDateTime(row.created_at)],
          ].map(([label, value]) => (
            <div key={String(label)} className="flex flex-wrap gap-x-2">
              <dt className="font-medium text-slate-500">{label}:</dt>
              <dd className="break-all">{value ? String(value) : "—"}</dd>
            </div>
          ))}
        </dl>
        {row.url && (
          <p className="mt-2 break-all">
            <span className="font-medium text-slate-500">URL: </span>
            <a className="text-teal-700 underline" href={row.url} target="_blank" rel="noreferrer">{row.url}</a>
          </p>
        )}
        {row.extraction_meta && (
          <details className="mt-2">
            <summary className="cursor-pointer font-medium text-slate-600">Extraction metadata (as stored)</summary>
            <pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-white p-2">{JSON.stringify(row.extraction_meta, null, 2)}</pre>
          </details>
        )}
        {!row.extraction_meta && <p className="mt-2 text-slate-400">No extraction metadata stored for this observation.</p>}
      </div>
    );
  }

  return (
    <div>
      <h1 className="text-xl font-bold text-slate-900">Source Data Explorer</h1>
      <p className="mt-1 text-sm text-slate-600">
        Individual source observations as stored — one row per source record
        behind a medicine identity. Provenance and licence stamps are shown
        exactly as recorded; this view changes nothing.
      </p>

      {overview && totalObservations !== undefined && (
        <div className="mt-5 grid grid-cols-2 gap-3 xl:grid-cols-3" aria-label="Source data totals">
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
            <p className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Source observations</p>
            <p className="mt-1 text-2xl font-bold text-slate-900">{totalObservations}</p>
            <p className="mt-1 text-xs text-slate-500">across {overview.by_source.length} source systems</p>
          </div>
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
            <p className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Verified observations</p>
            <p className="mt-1 text-2xl font-bold text-slate-900">{overview.by_source.reduce((a, s) => a + s.verified_rows, 0)}</p>
            <p className="mt-1 text-xs text-slate-500">identity-verified at source level</p>
          </div>
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
            <p className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Medicines with sources</p>
            <p className="mt-1 text-2xl font-bold text-slate-900">{new Set(overview.by_source.map((s) => s.source_key)).size} systems</p>
            <p className="mt-1 text-xs text-slate-500">see Inventory for the {overview.totals.total} identities</p>
          </div>
        </div>
      )}

      <section aria-label="Source data filters" className="mt-6 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label htmlFor="sd-search" className={labelCls}>Search generic / manufacturer / title</label>
            <input id="sd-search" type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Name, manufacturer or source title" className={textCtrl} />
          </div>
          <div>
            <label htmlFor="sd-source" className={labelCls}>Source system</label>
            <select id="sd-source" value={sourceId} onChange={(e) => setSourceId(e.target.value)} className={selectCtrl}>
              <option value="">All sources</option>
              {sources.map((s) => <option key={s.source_id} value={s.source_id}>{s.display_name}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor="sd-jurisdiction" className={labelCls}>Jurisdiction</label>
            <select id="sd-jurisdiction" value={jurisdiction} onChange={(e) => setJurisdiction(e.target.value)} className={selectCtrl}>
              <option value="">All</option><option value="IN">IN</option><option value="US">US</option><option value="GLOBAL">GLOBAL</option><option value="GB">GB</option><option value="EU">EU</option>
            </select>
          </div>
          <div>
            <label htmlFor="sd-manufacturer" className={labelCls}>Manufacturer</label>
            <input id="sd-manufacturer" type="text" value={manufacturer} onChange={(e) => setManufacturer(e.target.value)} placeholder="Contains…" className={textCtrl} />
          </div>
          <div>
            <label htmlFor="sd-licence" className={labelCls}>Licence status</label>
            <select id="sd-licence" value={licenceStatus} onChange={(e) => setLicenceStatus(e.target.value)} className={selectCtrl}>
              <option value="">Any</option>
              <option value="permitted">Permitted</option>
              <option value="restricted">Restricted</option>
              <option value="unknown">Unknown</option>
            </select>
          </div>
          <div>
            <label htmlFor="sd-verification" className={labelCls}>Verification status</label>
            <select id="sd-verification" value={verificationStatus} onChange={(e) => setVerificationStatus(e.target.value)} className={selectCtrl}>
              <option value="">Any</option><option value="pending_review">Pending review</option><option value="verified">Verified</option><option value="rejected">Rejected</option>
            </select>
          </div>
          <div>
            <label htmlFor="sd-extraction" className={labelCls}>Extraction run</label>
            <input id="sd-extraction" type="text" value={extractionRunId} onChange={(e) => setExtractionRunId(e.target.value)} placeholder="Contains run id…" className={textCtrl} />
          </div>
          <div>
            <label htmlFor="sd-evidence" className={labelCls}>Evidence availability</label>
            <select id="sd-evidence" value={evidence} onChange={(e) => setEvidence(e.target.value)} className={selectCtrl}>
              <option value="">Any</option>
              <option value="with_artifact">With evidence artifact</option>
              <option value="without_artifact">Without artifact</option>
              <option value="with_extraction_meta">With extraction metadata</option>
            </select>
          </div>
          <div>
            <label htmlFor="sd-sort" className={labelCls}>Sort</label>
            <select id="sd-sort" value={sort} onChange={(e) => setSort(e.target.value)} className={selectCtrl}>
              <option value="created_desc">Newest recorded</option>
              <option value="created_asc">Oldest recorded</option>
              <option value="medicine_asc">Medicine (A–Z)</option>
            </select>
          </div>
        </div>
      </section>

      {loading ? (
        <div className="mt-4"><StateBox kind="loading" message="Loading source observations…" /></div>
      ) : error ? (
        <div className="mt-4"><StateBox kind="error" message={error} /></div>
      ) : rows.length === 0 ? (
        <div className="mt-4"><StateBox kind="empty" message="No source observations match these filters." /></div>
      ) : (
        <>
          <div className="mt-4 hidden overflow-x-auto rounded-2xl border border-slate-200 bg-white shadow-sm md:block">
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="border-b border-slate-200 text-xs tracking-wider text-slate-500 uppercase">
                  <th className="px-3 py-3">Medicine</th>
                  <th className="px-3 py-3">Source observation</th>
                  <th className="px-3 py-3">Licence</th>
                  <th className="px-3 py-3">Verification</th>
                  <th className="px-3 py-3">Evidence</th>
                  <th className="px-3 py-3">Recorded</th>
                  <th className="px-3 py-3"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} className="border-b border-slate-100 align-top last:border-0">
                    <td className="px-3 py-3">
                      <p className="font-medium text-slate-900">{r.generic_name}</p>
                      <p className="text-xs text-slate-500">{r.country_code ?? "—"} · {r.medicine_manufacturer ?? "manufacturer unknown"}</p>
                      <p className="text-xs text-slate-400">medicine {r.medicine_verification_status ?? "—"}{r.medicine_is_published ? " · published" : ""}</p>
                    </td>
                    <td className="px-3 py-3 text-slate-700">
                      <p className="font-medium">{r.title ?? "Untitled source"}</p>
                      <p className="text-xs text-slate-500">{r.source_id ?? "unregistered"} · {r.publisher ?? "publisher unknown"}</p>
                      {expanded.has(r.id) && <div className="mt-2">{provenance(r)}</div>}
                    </td>
                    <td className="px-3 py-3"><Chip tone={tone(r.licence_status)}>{r.licence_status ?? "—"}</Chip></td>
                    <td className="px-3 py-3"><Chip tone={tone(r.verification_status)}>{r.verification_status ?? "—"}</Chip></td>
                    <td className="px-3 py-3">
                      {r.artifact_id ? <Chip tone="teal">artifact</Chip> : <Chip>no artifact</Chip>}
                      {r.extraction_meta ? <span className="ml-1"><Chip>meta</Chip></span> : null}
                    </td>
                    <td className="px-3 py-3 text-xs whitespace-nowrap text-slate-500">{formatDateTime(r.created_at)}</td>
                    <td className="px-3 py-3 whitespace-nowrap">
                      <button type="button" onClick={() => toggle(r.id)} className="min-h-[44px] rounded-lg border border-slate-300 px-3 text-sm font-medium text-slate-700 hover:bg-slate-100">{expanded.has(r.id) ? "Hide" : "Provenance"}</button>{" "}
                      <button type="button" onClick={() => onOpenMedicine(r.medicine_id)} className="min-h-[44px] rounded-lg bg-teal-700 px-3 text-sm font-semibold text-white hover:bg-teal-800">Medicine</button>
                      {r.artifact_id && (
                        <button type="button" onClick={onOpenArtifacts} className="ml-1 min-h-[44px] rounded-lg border border-teal-300 px-3 text-sm font-medium text-teal-800 hover:bg-teal-50">Evidence &amp; Storage</button>
                      )}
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
                <p className="text-xs text-slate-500">{r.country_code ?? "—"} · {r.medicine_manufacturer ?? "manufacturer unknown"}</p>
                <p className="mt-2 text-sm text-slate-700">{r.title ?? "Untitled source"}</p>
                <p className="text-xs text-slate-500">{r.source_id ?? "unregistered"} · {r.publisher ?? "publisher unknown"}</p>
                <div className="mt-3 flex flex-wrap gap-1">
                  <Chip tone={tone(r.licence_status)}>{r.licence_status ?? "—"}</Chip>
                  <Chip tone={tone(r.verification_status)}>{r.verification_status ?? "—"}</Chip>
                  {r.artifact_id ? <Chip tone="teal">artifact</Chip> : <Chip>no artifact</Chip>}
                </div>
                {expanded.has(r.id) && <div className="mt-3">{provenance(r)}</div>}
                <div className="mt-3 flex flex-wrap gap-2">
                  <button type="button" onClick={() => toggle(r.id)} className="min-h-[44px] flex-1 rounded-lg border border-slate-300 px-3 text-sm font-medium text-slate-700">{expanded.has(r.id) ? "Hide provenance" : "Provenance"}</button>
                  <button type="button" onClick={() => onOpenMedicine(r.medicine_id)} className="min-h-[44px] flex-1 rounded-lg bg-teal-700 px-3 text-sm font-semibold text-white">Medicine</button>
                  {r.artifact_id && (
                    <button type="button" onClick={onOpenArtifacts} className="min-h-[44px] flex-1 rounded-lg border border-teal-300 px-3 text-sm font-medium text-teal-800">Evidence &amp; Storage</button>
                  )}
                </div>
              </article>
            ))}
          </div>
        </>
      )}

      {!loading && !error && total > 0 && (
        <nav aria-label="Source data pagination" className="mt-4 flex items-center justify-between">
          <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))} className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-4 text-sm font-medium text-slate-700 disabled:opacity-50">Previous</button>
          <p className="text-sm text-slate-600">Page {page} of {pageCount} · {total} observations</p>
          <button type="button" disabled={offset + PAGE_SIZE >= total} onClick={() => setOffset(offset + PAGE_SIZE)} className="min-h-[44px] rounded-lg border border-slate-300 bg-white px-4 text-sm font-medium text-slate-700 disabled:opacity-50">Next</button>
        </nav>
      )}
    </div>
  );
}
