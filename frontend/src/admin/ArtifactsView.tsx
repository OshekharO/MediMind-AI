// Phase 4.13 Evidence & Storage view.
//
// Overview numbers are DATABASE metadata (recorded file sizes and
// counts), explicitly not provider-reported bucket usage. Uploads go
// through the backend only; the browser never sees storage credentials,
// bucket names, or object keys. Replacement creates a new immutable
// artifact and never redirects links. Removal follows the backend's
// two-step inspect/confirm flow with its server-returned phrase.
import { useCallback, useEffect, useRef, useState } from "react";
import {
  assignArtifactSource,
  confirmArtifactRemoval,
  fetchArtifact,
  fetchArtifactBlob,
  fetchArtifactEvents,
  fetchArtifactOverview,
  fetchArtifactVersions,
  fetchArtifacts,
  hasPermission,
  inspectArtifactRemoval,
  replaceArtifact,
  uploadArtifact,
  verifyArtifact,
  type AdminMe,
  type ArtifactEntry,
  type ArtifactEvent,
  type ArtifactOverview,
} from "./api";

const PAGE_SIZE = 20;

const STATUS_LABEL: Record<string, { text: string; cls: string }> = {
  verified: { text: "Hash verified", cls: "bg-teal-50 text-teal-800 border-teal-200" },
  stored: { text: "Stored — not yet verified", cls: "bg-slate-50 text-slate-700 border-slate-300" },
  hash_mismatch: { text: "Hash mismatch", cls: "bg-red-50 text-red-800 border-red-200" },
  missing: { text: "Document missing", cls: "bg-amber-50 text-amber-800 border-amber-200" },
  rejected: { text: "Rejected at upload", cls: "bg-red-50 text-red-800 border-red-200" },
};

function formatBytes(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}

function mimeLabel(mime: string): string {
  switch (mime) {
    case "application/pdf":
      return "PDF";
    case "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet":
      return "XLSX";
    case "text/csv":
      return "CSV";
    case "application/json":
      return "JSON";
    case "text/plain":
      return "Text";
    default:
      return mime;
  }
}

function Stat({ label, value, detail, small = false, title }: { label: string; value: string | number; detail?: string; small?: boolean; title?: string }) {
  return (
    <div className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
      <p className="text-xs font-semibold tracking-wider text-slate-500 uppercase">{label}</p>
      <p
        title={title}
        className={
          small
            ? "mt-1 text-sm leading-snug font-semibold text-slate-900 [overflow-wrap:anywhere]"
            : "mt-1 text-xl font-bold text-slate-900"
        }
      >
        {value}
      </p>
      {detail && <p className="mt-1 text-[11px] leading-snug text-slate-500 [overflow-wrap:anywhere]">{detail}</p>}
    </div>
  );
}

const inputCls =
  "mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none";

export default function ArtifactsView({ me }: { me: AdminMe }) {
  const canUpload = hasPermission(me, "sources.manage");
  const canReplace = hasPermission(me, "artifacts.replace");
  const canRemove = hasPermission(me, "artifacts.lifecycle.remove");
  const canEvidence = hasPermission(me, "evidence.view");

  const [overview, setOverview] = useState<ArtifactOverview | null>(null);
  const [artifacts, setArtifacts] = useState<ArtifactEntry[] | null>(null);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [purposeFilter, setPurposeFilter] = useState("");
  const [lifecycleFilter, setLifecycleFilter] = useState("");
  const [jurisdictionFilter, setJurisdictionFilter] = useState("");

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ArtifactEntry | null>(null);
  const [events, setEvents] = useState<ArtifactEvent[]>([]);
  const [chain, setChain] = useState<ArtifactEntry[]>([]);

  // Upload form
  const uploadFileRef = useRef<HTMLInputElement>(null);
  const [uploadPct, setUploadPct] = useState<number | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const [uploadSelection, setUploadSelection] = useState<{ name: string; size: number } | null>(null);

  // Replace form
  const replaceFileRef = useRef<HTMLInputElement>(null);
  const [replaceReason, setReplaceReason] = useState("");
  const [replacePct, setReplacePct] = useState<number | null>(null);

  // Source assignment
  const [assignSourceId, setAssignSourceId] = useState("");
  const [assignReason, setAssignReason] = useState("");

  // Removal two-step
  const [removalInspect, setRemovalInspect] = useState<Record<string, unknown> | null>(null);
  const [removalReason, setRemovalReason] = useState("");
  const [removalPhrase, setRemovalPhrase] = useState("");
  const [removalSha, setRemovalSha] = useState("");
  const [removalOp, setRemovalOp] = useState("");

  const loadOverview = useCallback(() => {
    fetchArtifactOverview().then(setOverview).catch(() => setOverview(null));
  }, []);

  const loadList = useCallback(() => {
    setError(null);
    fetchArtifacts({
      ...(search ? { search } : {}),
      ...(statusFilter ? { status: statusFilter } : {}),
      ...(purposeFilter ? { purpose: purposeFilter } : {}),
      ...(lifecycleFilter ? { lifecycle_status: lifecycleFilter } : {}),
      ...(jurisdictionFilter ? { jurisdiction: jurisdictionFilter } : {}),
      limit: PAGE_SIZE,
      offset,
    })
      .then((res) => {
        setArtifacts(res.artifacts);
        setTotal(res.total);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load artifacts."));
  }, [search, statusFilter, purposeFilter, lifecycleFilter, jurisdictionFilter, offset]);

  useEffect(() => { loadOverview(); }, [loadOverview]);
  useEffect(() => { loadList(); }, [loadList]);

  const loadDetail = useCallback((id: string) => {
    fetchArtifact(id).then(setDetail).catch((e) => setError(e instanceof Error ? e.message : "Could not load artifact."));
    if (canEvidence) {
      fetchArtifactEvents(id).then((r) => setEvents(r.events)).catch(() => setEvents([]));
      fetchArtifactVersions(id).then((r) => setChain(r.chain)).catch(() => setChain([]));
    }
  }, [canEvidence]);

  useEffect(() => {
    if (selectedId) {
      loadDetail(selectedId);
      setRemovalInspect(null);
      setRemovalPhrase("");
      setRemovalReason("");
      setReplaceReason("");
    } else {
      setDetail(null);
      setEvents([]);
      setChain([]);
    }
  }, [selectedId, loadDetail]);

  function refreshAll() {
    loadOverview();
    loadList();
    if (selectedId) loadDetail(selectedId);
  }

  async function act(label: string, fn: () => Promise<unknown>) {
    setBusy(true);
    setNotice(null);
    setError(null);
    try {
      await fn();
      setNotice(`${label} completed.`);
      refreshAll();
    } catch (e) {
      setError(e instanceof Error ? e.message : `${label} failed.`);
    } finally {
      setBusy(false);
    }
  }

  // Transfer a dropped/selected file onto the uncontrolled upload input so
  // submitUpload remains the single read path.
  function setUploadFiles(files: FileList | null) {
    const input = uploadFileRef.current;
    const file = files?.[0] ?? null;
    if (input && file) {
      const dt = new DataTransfer();
      dt.items.add(file);
      input.files = dt.files;
    }
    setUploadSelection(file ? { name: file.name, size: file.size } : null);
  }

  async function submitUpload(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formEl = event.currentTarget;
    const fileInput = uploadFileRef.current;
    const file = fileInput?.files?.[0];
    if (!file) {
      setError("Choose a file to upload.");
      return;
    }
    const data = new FormData(formEl);
    data.set("file", file);
    setBusy(true);
    setError(null);
    setNotice(null);
    setUploadPct(0);
    try {
      const res = await uploadArtifact(data, setUploadPct);
      setNotice(`Uploaded: ${String(res.original_filename ?? file.name)} (${String(res.status ?? "")}).`);
      formEl.reset();
      if (fileInput) fileInput.value = "";
      setUploadSelection(null);
      if (typeof res.id === "string") setSelectedId(res.id);
      refreshAll();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Upload failed.");
    } finally {
      setBusy(false);
      setUploadPct(null);
    }
  }

  async function submitReplace(event: React.FormEvent) {
    event.preventDefault();
    if (!selectedId || !detail) return;
    const file = replaceFileRef.current?.files?.[0];
    if (!file) {
      setError("Choose the replacement file.");
      return;
    }
    if (!replaceReason.trim()) {
      setError("A replacement reason is required.");
      return;
    }
    const data = new FormData();
    data.set("file", file);
    data.set("reason", replaceReason.trim());
    setBusy(true);
    setError(null);
    setNotice(null);
    setReplacePct(0);
    try {
      const res = await replaceArtifact(detail.id, data, setReplacePct);
      setNotice(`Replacement created as a new artifact (${String(res.sha256 ?? "").slice(0, 12)}…). The original and its links are unchanged.`);
      if (replaceFileRef.current) replaceFileRef.current.value = "";
      setReplaceReason("");
      if (typeof res.id === "string") setSelectedId(res.id);
      refreshAll();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Replacement failed.");
    } finally {
      setBusy(false);
      setReplacePct(null);
    }
  }

  async function actBlob(kind: "view" | "download") {
    if (!detail) return;
    setError(null);
    try {
      const blob = await fetchArtifactBlob(detail.id, kind === "download" ? "attachment" : "inline");
      const url = URL.createObjectURL(blob);
      if (kind === "view") {
        window.open(url, "_blank", "noopener,noreferrer");
        window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
      } else {
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = detail.original_filename;
        anchor.click();
        window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Document request failed.");
    }
  }

  return (
    <div>
      <h1 className="text-xl font-bold text-slate-900">Evidence &amp; Storage</h1>
      <p className="mt-1 text-sm text-slate-600">
        Hosted original documents in private storage, delivered only through the
        authenticated backend. A verified hash proves the stored bytes match the
        upload record — it never proves licence permission or clinical accuracy.
      </p>

      {notice && <p role="status" className="mt-3 rounded-lg border border-teal-200 bg-teal-50 px-4 py-3 text-sm text-teal-900">{notice}</p>}
      {error && <p role="alert" className="mt-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">{error}</p>}

      {overview && (
        <div className="mt-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <Stat label="Artifacts (total)" value={overview.total} detail={`provider: ${overview.storage_provider} · ${overview.access_model.replace(/_/g, " ")}`} />
          <Stat label="Active artifacts" value={overview.active_count} detail={`${formatBytes(overview.active_bytes)} recorded bytes`} />
          <Stat label="Recorded bytes (all rows)" value={formatBytes(overview.total_bytes)} detail="database file sizes — not provider usage" />
          <Stat label="Pending verification" value={overview.pending_verification} detail={`${overview.failed_verification} failed verification`} />
          <Stat label="Pending removal" value={overview.pending_removal} detail={`${overview.removal_failed} removal failed · ${overview.tombstones} tombstone(s)`} />
          <Stat label="Unresolved source" value={overview.unresolved_source_count} detail="active artifacts with no source association" />
          <Stat label="Review links" value={overview.link_count} detail={`${overview.linked_artifact_count} artifact(s) linked`} />
          <Stat label="Replacements" value={overview.replacements.replaced_events} detail={`${overview.replacements.replaced_by_events} predecessor event(s)`} />
          <Stat label="By status" small title={Object.entries(overview.by_status).map(([k, v]) => `${k}: ${v}`).join(" · ")} value={Object.entries(overview.by_status).map(([k, v]) => `${k}: ${v}`).join(" · ") || "—"} />
          <Stat label="By lifecycle" small title={Object.entries(overview.by_lifecycle).map(([k, v]) => `${k}: ${v}`).join(" · ")} value={Object.entries(overview.by_lifecycle).map(([k, v]) => `${k}: ${v}`).join(" · ") || "—"} />
          <Stat label="By jurisdiction" small title={Object.entries(overview.by_jurisdiction).map(([k, v]) => `${k}: ${v}`).join(" · ")} value={Object.entries(overview.by_jurisdiction).map(([k, v]) => `${k}: ${v}`).join(" · ") || "—"} />
          <Stat label="By MIME type" small title={Object.entries(overview.by_mime_type).map(([k, v]) => `${k}: ${v}`).join(" · ")} value={Object.entries(overview.by_mime_type).map(([k, v]) => `${mimeLabel(k)}: ${v}`).join(" · ") || "—"} />
        </div>
      )}

      {canUpload && (
        <section className="mt-5 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-sm font-semibold text-slate-900">Upload evidence document</h2>
          <p className="mt-1 text-xs text-slate-500">
            Private storage only — no public URL is created. Identical bytes return the
            existing record instead of a duplicate.
          </p>
          <form onSubmit={submitUpload} className="mt-3 grid gap-3 sm:grid-cols-2">
            <div className="sm:col-span-2">
              <span className="text-xs font-medium text-slate-600">File (PDF, XLSX, JSON, CSV, TXT)</span>
              <div
                role="button"
                tabIndex={0}
                aria-label="Upload evidence document: drag and drop a file here, or activate to choose a file"
                onClick={() => uploadFileRef.current?.click()}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    uploadFileRef.current?.click();
                  }
                }}
                onDragEnter={(e) => { e.preventDefault(); setDragActive(true); }}
                onDragOver={(e) => { e.preventDefault(); setDragActive(true); }}
                onDragLeave={(e) => { e.preventDefault(); setDragActive(false); }}
                onDrop={(e) => { e.preventDefault(); setDragActive(false); setUploadFiles(e.dataTransfer.files); }}
                className={`mt-1 flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-4 py-8 text-center transition focus:ring-2 focus:ring-teal-200 focus:outline-none ${
                  dragActive
                    ? "border-teal-600 bg-teal-50"
                    : "border-slate-300 bg-slate-50 hover:border-teal-500 hover:bg-teal-50/50"
                }`}
              >
                <svg aria-hidden="true" className="h-8 w-8 text-teal-700" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.8}>
                  <path strokeLinecap="round" strokeLinejoin="round" d="M7 16.5v2.25A2.25 2.25 0 0 0 9.25 21h5.5A2.25 2.25 0 0 0 17 18.75V16.5m-10-9 3-3m0 0 3 3m-3-3v12" />
                </svg>
                <p className="mt-2 max-w-full text-sm font-medium text-slate-800 [overflow-wrap:anywhere]">
                  {uploadSelection ? uploadSelection.name : "Drag and drop your file here"}
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  {uploadSelection
                    ? `${formatBytes(uploadSelection.size)} — click to choose a different file`
                    : "or click to choose a file"}
                </p>
              </div>
              <input
                ref={uploadFileRef}
                type="file"
                aria-label="File (PDF, XLSX, JSON, CSV, TXT)"
                className="sr-only"
                onChange={(e) => setUploadFiles(e.target.files)}
              />
            </div>
            <label className="block">
              <span className="text-xs font-medium text-slate-600">Source ID (optional, explicit only)</span>
              <input name="source_id" placeholder="e.g. pib_pmbjp" className={inputCls} />
            </label>
            <label className="block">
              <span className="text-xs font-medium text-slate-600">Jurisdiction</span>
              <select name="jurisdiction" defaultValue="IN" className={inputCls}>
                {["IN", "US", "GB", "EU", "GLOBAL"].map((j) => <option key={j} value={j}>{j}</option>)}
              </select>
            </label>
            <label className="block">
              <span className="text-xs font-medium text-slate-600">Purpose</span>
              <select name="purpose" defaultValue="evidence" className={inputCls}>
                <option value="evidence">evidence</option>
                <option value="synthetic_test">synthetic_test</option>
              </select>
            </label>
            <label className="block">
              <span className="text-xs font-medium text-slate-600">Document title</span>
              <input name="document_title" className={inputCls} />
            </label>
            <label className="block">
              <span className="text-xs font-medium text-slate-600">Source organisation</span>
              <input name="source_organisation" className={inputCls} />
            </label>
            <label className="block sm:col-span-2">
              <span className="text-xs font-medium text-slate-600">Source URL (preserved provenance, never fetched)</span>
              <input name="source_url" className={inputCls} />
            </label>
            <label className="block">
              <span className="text-xs font-medium text-slate-600">Expected SHA-256 (optional)</span>
              <input name="expected_sha256" placeholder="64 hex characters" className={inputCls} />
            </label>
            <label className="block">
              <span className="text-xs font-medium text-slate-600">Publication date (optional)</span>
              <input name="publication_date" type="date" className={inputCls} />
            </label>
            <div className="sm:col-span-2">
              <button type="submit" disabled={busy}
                className="rounded-lg bg-teal-700 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-800 disabled:opacity-50">
                {uploadPct !== null ? `Uploading… ${uploadPct}%` : busy ? "Working…" : "Upload"}
              </button>
              {uploadPct !== null && (
                <div className="mt-2 h-2 w-full max-w-md overflow-hidden rounded-full bg-slate-200" role="progressbar" aria-valuenow={uploadPct} aria-valuemin={0} aria-valuemax={100}>
                  <div className="h-full bg-teal-600 transition-all" style={{ width: `${uploadPct}%` }} />
                </div>
              )}
            </div>
          </form>
        </section>
      )}

      <form
        className="mt-5 flex flex-wrap gap-2"
        onSubmit={(e) => { e.preventDefault(); setOffset(0); setSearch(searchInput.trim()); if (search === searchInput.trim()) loadList(); }}
      >
        <label className="sr-only" htmlFor="artifact-search">Search artifacts</label>
        <input id="artifact-search" value={searchInput} onChange={(e) => setSearchInput(e.target.value)}
          placeholder="Search filename, title, organisation, SHA…"
          className="min-w-56 flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-teal-600 focus:ring-2 focus:ring-teal-100 focus:outline-none" />
        <select aria-label="Integrity status filter" value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setOffset(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm">
          <option value="">All integrity statuses</option>
          {["verified", "stored", "hash_mismatch", "missing", "rejected"].map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
        <select aria-label="Purpose filter" value={purposeFilter} onChange={(e) => { setPurposeFilter(e.target.value); setOffset(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm">
          <option value="">All purposes</option>
          <option value="evidence">evidence</option>
          <option value="synthetic_test">synthetic_test</option>
        </select>
        <select aria-label="Lifecycle filter" value={lifecycleFilter} onChange={(e) => { setLifecycleFilter(e.target.value); setOffset(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm">
          <option value="">All lifecycle states</option>
          {["active", "pending_removal", "removal_failed", "removed"].map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
        <select aria-label="Jurisdiction filter" value={jurisdictionFilter} onChange={(e) => { setJurisdictionFilter(e.target.value); setOffset(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm">
          <option value="">All jurisdictions</option>
          {["IN", "US", "GB", "EU", "GLOBAL"].map((j) => <option key={j} value={j}>{j}</option>)}
        </select>
        <button type="submit" className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700">Search</button>
      </form>

      <div className="mt-4">
        {artifacts === null && <p className="rounded-lg border border-slate-200 bg-white px-4 py-6 text-sm text-slate-600">Loading artifacts…</p>}
        {artifacts !== null && artifacts.length === 0 && <p className="rounded-lg border border-slate-200 bg-white px-4 py-6 text-sm text-slate-600">No artifacts match.</p>}
        {artifacts !== null && artifacts.length > 0 && (
          <>
            <p className="mb-2 text-xs text-slate-500">{total} artifact(s) · showing {artifacts.length}</p>
            <ul className="divide-y divide-slate-200 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
              {artifacts.map((a) => {
                const label = STATUS_LABEL[a.status] ?? STATUS_LABEL.stored;
                return (
                  <li key={a.id}>
                    <button type="button" onClick={() => setSelectedId(a.id)}
                      aria-current={selectedId === a.id ? "true" : undefined}
                      className="flex w-full flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3 text-left hover:bg-teal-50">
                      <span className="text-sm font-medium text-slate-900">{a.original_filename}</span>
                      <span className={`rounded-full border px-2 py-0.5 text-xs font-medium ${label.cls}`}>{label.text}</span>
                      {a.lifecycle_status && a.lifecycle_status !== "active" && (
                        <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600">{a.lifecycle_status}</span>
                      )}
                      <span className="text-xs text-slate-500">
                        {a.jurisdiction} · {formatBytes(a.file_size_bytes)} · {a.mime_type}
                      </span>
                      <span className="ml-auto text-xs text-slate-400">
                        {a.source_id ?? "source unresolved"}
                        {a.replaces_artifact_id ? " · replacement" : ""}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
            <div className="mt-3 flex gap-2">
              <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 disabled:opacity-40">Previous</button>
              <button type="button" disabled={offset + artifacts.length >= total} onClick={() => setOffset(offset + PAGE_SIZE)}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 disabled:opacity-40">Next</button>
            </div>
          </>
        )}
      </div>

      {detail && (
        <section className="mt-5 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-sm font-semibold text-slate-900">{detail.original_filename}</h2>
          <dl className="mt-3 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
            <div><dt className="text-slate-500">Status</dt><dd className="text-slate-900">{detail.status} · {detail.lifecycle_status ?? "active"} · purpose {detail.artifact_purpose ?? "evidence"}</dd></div>
            <div><dt className="text-slate-500">SHA-256</dt><dd className="font-mono text-xs break-all text-slate-900">{detail.sha256}</dd></div>
            <div><dt className="text-slate-500">Size / MIME</dt><dd className="text-slate-900">{formatBytes(detail.file_size_bytes)} · {detail.mime_type}</dd></div>
            <div><dt className="text-slate-500">Jurisdiction</dt><dd className="text-slate-900">{detail.jurisdiction}</dd></div>
            <div><dt className="text-slate-500">Source</dt><dd className="text-slate-900">{detail.source_id ?? "unresolved"}</dd></div>
            <div><dt className="text-slate-500">Replaces</dt><dd className="font-mono text-xs break-all text-slate-900">{detail.replaces_artifact_id ?? "—"}</dd></div>
            <div><dt className="text-slate-500">Document</dt><dd className="text-slate-900">{detail.document_title || "—"}</dd></div>
            <div><dt className="text-slate-500">Organisation</dt><dd className="text-slate-900">{detail.source_organisation || "—"}</dd></div>
            <div><dt className="text-slate-500">Published / retrieved</dt><dd className="text-slate-900">{detail.publication_date ?? "—"} · {detail.retrieved_at?.slice(0, 10) ?? "—"}</dd></div>
            <div><dt className="text-slate-500">Verified</dt><dd className="text-slate-900">{detail.verified_at?.slice(0, 16).replace("T", " ") ?? "—"}</dd></div>
            {detail.source_url && (
              <div className="sm:col-span-2">
                <dt className="text-slate-500">Source URL (preserved record)</dt>
                <dd><a href={detail.source_url} target="_blank" rel="noreferrer" className="break-all text-teal-700 underline">{detail.source_url}</a></dd>
              </div>
            )}
          </dl>

          {canEvidence && detail.lifecycle_status !== "removed" && (
            <div className="mt-4 flex flex-wrap gap-2">
              <button type="button" onClick={() => void actBlob("view")}
                className="rounded-lg bg-teal-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-800">
                View document
              </button>
              <button type="button" onClick={() => void actBlob("download")}
                className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50">
                Download original
              </button>
              <button type="button" disabled={busy}
                onClick={() => void act("Integrity re-verification", () => verifyArtifact(detail.id))}
                className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50">
                Re-verify integrity
              </button>
            </div>
          )}

          {chain.length > 1 && (
            <div className="mt-5">
              <h3 className="text-sm font-semibold text-slate-900">Replacement lineage</h3>
              <ol className="mt-2 space-y-1 text-sm">
                {chain.map((v, i) => (
                  <li key={v.id} className="flex flex-wrap gap-x-3 gap-y-1 rounded-lg bg-slate-50 px-3 py-2">
                    <span className="text-slate-500">{i + 1}.</span>
                    <button type="button" onClick={() => setSelectedId(v.id)}
                      className="font-medium text-teal-800 underline">
                      {v.original_filename}
                    </button>
                    <span className="font-mono text-xs text-slate-500">{v.sha256.slice(0, 12)}…</span>
                    <span className="text-xs text-slate-500">{v.status} · {v.lifecycle_status ?? "active"}</span>
                    {v.id === detail.id && <span className="rounded-full bg-teal-100 px-2 py-0.5 text-xs font-medium text-teal-900">selected</span>}
                  </li>
                ))}
              </ol>
              <p className="mt-1 text-xs text-slate-500">Replacement never redirects review-item links; links stay with their original artifact until explicitly re-linked.</p>
            </div>
          )}

          {canUpload && detail.lifecycle_status !== "removed" && (
            <form
              className="mt-5 grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end"
              onSubmit={(e) => {
                e.preventDefault();
                void act("Source assignment", () => assignArtifactSource(detail.id, { source_id: assignSourceId.trim(), reason: assignReason.trim() }));
              }}
            >
              <label className="block">
                <span className="text-xs font-medium text-slate-600">Assign source ID</span>
                <input value={assignSourceId} onChange={(e) => setAssignSourceId(e.target.value)} required className={inputCls} />
              </label>
              <label className="block">
                <span className="text-xs font-medium text-slate-600">Reason (required for changes)</span>
                <input value={assignReason} onChange={(e) => setAssignReason(e.target.value)} required className={inputCls} />
              </label>
              <button type="submit" disabled={busy}
                className="rounded-lg border border-slate-300 px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50">
                Assign source
              </button>
            </form>
          )}

          {canReplace && detail.lifecycle_status !== "removed" && (
            <form onSubmit={submitReplace} className="mt-5 rounded-lg border border-slate-200 bg-slate-50 p-4">
              <h3 className="text-sm font-semibold text-slate-900">Replace with new version</h3>
              <p className="mt-1 text-xs text-slate-600">
                Upload corrected bytes as a NEW artifact. This original, its metadata and its
                links stay untouched; no licence or identity eligibility is granted.
                Identical bytes are refused.
              </p>
              <div className="mt-3 grid gap-3 sm:grid-cols-2">
                <label className="block">
                  <span className="text-xs font-medium text-slate-600">Replacement file</span>
                  <input ref={replaceFileRef} type="file" required className="mt-1 block w-full text-sm" />
                </label>
                <label className="block">
                  <span className="text-xs font-medium text-slate-600">Reason (required)</span>
                  <input value={replaceReason} onChange={(e) => setReplaceReason(e.target.value)} required maxLength={1000} className={inputCls} />
                </label>
              </div>
              <button type="submit" disabled={busy}
                className="mt-3 rounded-lg bg-teal-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-teal-800 disabled:opacity-50">
                {replacePct !== null ? `Uploading… ${replacePct}%` : "Create replacement"}
              </button>
            </form>
          )}

          {canRemove && detail.lifecycle_status !== "removed" && (
            <div className="mt-5 rounded-lg border border-red-200 bg-red-50 p-4">
              <h3 className="text-sm font-semibold text-red-900">Remove synthetic test artifact</h3>
              <p className="mt-1 text-xs text-red-800">
                Only synthetic-test artifacts with zero links (and one narrow legacy
                exception) can be removed. Evidence artifacts are never removable.
              </p>
              <button type="button" disabled={busy}
                onClick={() => void act("Removal inspection", async () => {
                  const res = await inspectArtifactRemoval(detail.id);
                  setRemovalInspect(res);
                  setRemovalSha(String(res.sha256 ?? ""));
                  setRemovalOp(String(res.removal_operation_id ?? ""));
                  setRemovalPhrase("");
                })}
                className="mt-3 rounded-lg border border-red-300 bg-white px-3 py-1.5 text-xs font-medium text-red-800 hover:bg-red-100 disabled:opacity-50">
                Inspect removal eligibility
              </button>
              {removalInspect && (
                <div className="mt-3 text-sm text-red-950">
                  <p>
                    Eligible: <strong>{String(removalInspect.eligible)}</strong>
                    {Array.isArray(removalInspect.blockers) && (removalInspect.blockers as unknown[]).length > 0
                      ? ` · blockers: ${(removalInspect.blockers as unknown[]).map(String).join(", ")}`
                      : ""}
                  </p>
                  {removalInspect.eligible === true && (
                    <form
                      className="mt-3 grid gap-3 sm:grid-cols-2"
                      onSubmit={(e) => {
                        e.preventDefault();
                        void act("Artifact removal", () => confirmArtifactRemoval(detail.id, {
                          expected_sha256: removalSha,
                          removal_operation_id: removalOp,
                          reason: removalReason.trim(),
                          confirmation_phrase: removalPhrase.trim(),
                        }));
                      }}
                    >
                      <label className="block">
                        <span className="text-xs font-medium text-red-800">Expected SHA-256 (from inspection)</span>
                        <input value={removalSha} readOnly className={inputCls} />
                      </label>
                      <label className="block">
                        <span className="text-xs font-medium text-red-800">Removal operation ID</span>
                        <input value={removalOp} readOnly className={inputCls} />
                      </label>
                      <label className="block">
                        <span className="text-xs font-medium text-red-800">Reason (required)</span>
                        <input value={removalReason} onChange={(e) => setRemovalReason(e.target.value)} required className={inputCls} />
                      </label>
                      <label className="block">
                        <span className="text-xs font-medium text-red-800">
                          Confirmation phrase{typeof removalInspect.confirmation_phrase === "string" ? ` — type: ${removalInspect.confirmation_phrase}` : ""}
                        </span>
                        <input value={removalPhrase} onChange={(e) => setRemovalPhrase(e.target.value)} required className={inputCls} />
                      </label>
                      <button type="submit" disabled={busy}
                        className="rounded-lg bg-red-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-red-800 disabled:opacity-50 sm:col-span-2">
                        Confirm removal
                      </button>
                    </form>
                  )}
                </div>
              )}
            </div>
          )}

          {events.length > 0 && (
            <div className="mt-5">
              <h3 className="text-sm font-semibold text-slate-900">Event history</h3>
              <ul className="mt-2 space-y-1 text-sm text-slate-700">
                {events.map((ev) => (
                  <li key={ev.id} className="rounded-lg bg-slate-50 px-3 py-2">
                    <span className="font-medium text-slate-900">{ev.event_type}</span>{" "}
                    <span className="text-slate-400">{ev.created_at.slice(0, 16).replace("T", " ")}</span>
                    {Object.keys(ev.detail ?? {}).length > 0 && (
                      <span className="block font-mono text-xs break-words text-slate-600">{JSON.stringify(ev.detail)}</span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
