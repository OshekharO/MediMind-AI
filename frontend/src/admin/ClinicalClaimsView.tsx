// Phase 4.23 hosted clinical evidence review.
//
// Lists staged medicine claims with their evidence chain and records
// reviewer decisions (verify / reject / defer / request correction).
// This client never decides authorization: reads need `records.view`
// and decisions need `review.claims.verify` on the server, and the
// backend derives reviewer identity from the HttpOnly session. No
// reviewer fields are ever sent in decision payloads.

import { useCallback, useEffect, useState } from "react";
import {
  fetchClinicalClaim,
  fetchClinicalClaims,
  formatDateTime,
  hasPermission,
  submitClinicalDecision,
  verifyClinicalSource,
  type AdminMe,
  type ClinicalClaimDetail,
  type ClinicalClaimRow,
} from "./api";

function text(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function Field({ label, value }: { label: string; value: unknown }) {
  return (
    <div>
      <dt className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</dt>
      <dd className="mt-0.5 break-words text-sm text-slate-800">{text(value)}</dd>
    </div>
  );
}

// Phase 4.26 explicit adjudication outcomes. Each maps to one backend
// clinical decision; the reviewer rationale is mandatory in this UI for
// every outcome. "Confirm existing" records a rejection of the *candidate*
// (the existing verified claim is never touched or replaced); "correct"
// records a correction request — the corrected claim itself is created by
// the correction workflow, superseding and preserving history.
const ADJUDICATION_OUTCOMES = [
  {
    id: "verify_new",
    label: "Verify new claim",
    decision: "verify",
    help: "Independent clinical assessment of this passage. Extraction correctness is not clinical correctness.",
  },
  {
    id: "confirm_existing",
    label: "Confirm existing verified claim (reject candidate)",
    decision: "reject",
    help: "Keeps the existing verified claim untouched and rejects this candidate, with your rationale recorded.",
  },
  {
    id: "reject_candidate",
    label: "Reject candidate",
    decision: "reject",
    help: "Rejects this candidate claim only; no other claim is changed.",
  },
  {
    id: "defer",
    label: "Defer for additional evidence",
    decision: "defer",
    help: "Keeps the candidate pending_review and records why more evidence is needed.",
  },
  {
    id: "correct",
    label: "Request correction",
    decision: "request_correction",
    help: "Records a correction request. Corrections supersede via the correction workflow; history is never rewritten.",
  },
] as const;

type AdjudicationOutcomeId = (typeof ADJUDICATION_OUTCOMES)[number]["id"];

// Phase 4.26 review queue buckets (backend `queue_bucket`).
const QUEUE_OPTIONS = [
  { id: "", label: "All claims" },
  { id: "conflicting_with_verified", label: "Conflicting with verified claim" },
  { id: "new_claim_type", label: "New claim types" },
] as const;

function queueBucketLabel(bucket: unknown): string {
  if (bucket === "conflicting_with_verified") return "Conflicting with verified claim";
  if (bucket === "new_claim_type") return "New claim type";
  return "";
}

// Phase 4.24: every licence scope is shown; a scope with no recorded
// decision is "pending (not assessed)", never silently permitted.
const LICENCE_SCOPES = [
  "store",
  "extract",
  "display",
  "reproduce",
  "publish",
  "clinical_claims",
  "identity_only",
] as const;

const RELATION_STYLES: Record<string, string> = {
  supporting: "bg-teal-100 text-teal-900",
  conflicting: "bg-red-100 text-red-900",
  other_claim_type: "bg-slate-200 text-slate-700",
};

function shortHash(value: unknown): string {
  const s = text(value);
  return s.length > 16 ? `${s.slice(0, 16)}…` : s;
}

export function ClinicalClaimsView({ me }: { me: AdminMe }) {
  const canDecide = hasPermission(me, "review.claims.verify");
  const canVerifySource = hasPermission(me, "sources.licence.review");
  const [items, setItems] = useState<ClinicalClaimRow[]>([]);
  const [total, setTotal] = useState(0);
  const [status, setStatus] = useState("pending_review");
  const [queue, setQueue] = useState("");
  const [jurisdiction, setJurisdiction] = useState("");
  const [search, setSearch] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ClinicalClaimDetail | null>(null);
  const [outcome, setOutcome] = useState<AdjudicationOutcomeId>("defer");
  const [reason, setReason] = useState("");
  const [sourceRationale, setSourceRationale] = useState("");
  const [sourceBusyId, setSourceBusyId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadList = useCallback(async () => {
    setError(null);
    try {
      const res = await fetchClinicalClaims({
        status: status || undefined,
        jurisdiction: jurisdiction || undefined,
        search: search.trim() || undefined,
        queue: queue || undefined,
        limit: 50,
      });
      setItems(res.items);
      setTotal(res.total);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load claims.");
    }
  }, [status, jurisdiction, search, queue]);

  useEffect(() => {
    void loadList();
  }, [loadList]);

  async function openClaim(id: string) {
    setError(null);
    setNotice(null);
    setSelectedId(id);
    setReason("");
    setSourceRationale("");
    setOutcome("defer");
    try {
      setDetail(await fetchClinicalClaim(id));
    } catch (err) {
      setDetail(null);
      setError(err instanceof Error ? err.message : "Failed to load claim.");
    }
  }

  async function submitDecision() {
    if (!detail) return;
    const selected = ADJUDICATION_OUTCOMES.find((o) => o.id === outcome) ?? ADJUDICATION_OUTCOMES[3];
    const rationale = reason.trim();
    if (!rationale) return;
    setBusy(true);
    setError(null);
    try {
      const result = await submitClinicalDecision(detail.claim.id, {
        decision: selected.decision,
        // "Confirm existing" is recorded as a candidate rejection whose
        // rationale states the existing verified claim is confirmed and
        // left untouched. The backend decision stays reject-on-candidate.
        reason:
          selected.id === "confirm_existing"
            ? `Confirmed existing verified claim; candidate rejected. ${rationale}`
            : rationale,
      });
      setNotice(
        `Decision recorded: ${text(result.decision)} -> ${text(result.status)} by ${text(result.reviewer)}.`,
      );
      setDetail(await fetchClinicalClaim(detail.claim.id));
      await loadList();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Decision failed.");
    } finally {
      setBusy(false);
    }
  }

  async function submitSourceVerification(sourceRowId: string) {
    if (!detail) return;
    const rationale = sourceRationale.trim();
    if (!rationale) return;
    setSourceBusyId(sourceRowId);
    setError(null);
    try {
      const result = await verifyClinicalSource(sourceRowId, rationale);
      setNotice(
        `Source verification recorded: ${text(result.previous_status)} -> ${text(result.status)} by ${text(result.reviewer)}. No claim was verified and nothing was published.`,
      );
      setSourceRationale("");
      setDetail(await fetchClinicalClaim(detail.claim.id));
      await loadList();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Source verification failed.");
    } finally {
      setSourceBusyId(null);
    }
  }

  const claim = detail?.claim;
  const selectedOutcome =
    ADJUDICATION_OUTCOMES.find((o) => o.id === outcome) ?? ADJUDICATION_OUTCOMES[3];
  const verifiedCounterparts = detail && claim
    ? detail.related_claims.filter(
        (r) => r.claim_type === claim.claim_type && r.verification_status === "verified",
      )
    : [];
  const otherRelated = detail && claim
    ? detail.related_claims.filter(
        (r) => !(r.claim_type === claim.claim_type && r.verification_status === "verified"),
      )
    : [];
  const hasVerifiedCounterpart = verifiedCounterparts.length > 0;

  function relatedItem(rel: Record<string, unknown>, key: string) {
    return (
      <li key={key} className="rounded bg-slate-50 px-3 py-2 text-sm text-slate-700">
        <span className="font-medium">
          {text(rel.claim_type)} · {text(rel.jurisdiction)} · {text(rel.verification_status)}
        </span>
        {rel.relation_to_selected ? (
          <span
            className={`ml-2 rounded px-1.5 py-0.5 text-xs font-medium ${
              RELATION_STYLES[String(rel.relation_to_selected)] ?? RELATION_STYLES.other_claim_type
            }`}
          >
            {String(rel.relation_to_selected)}
          </span>
        ) : rel.claim_type === claim?.claim_type ? (
          " · same type"
        ) : (
          ""
        )}
        <span className="block whitespace-pre-wrap">{text(rel.claim_text)}</span>
        <span className="block text-xs text-slate-500">
          locator: {text(rel.evidence_locator)} · doc SHA-256: {shortHash(rel.document_sha256)}
          {typeof rel.claim_text_length === "number" ? ` · ${rel.claim_text_length} chars` : ""}
          {rel.possibly_truncated ? " · possibly truncated (cap length)" : ""}
          {rel.reviewer ? ` · reviewer: ${text(rel.reviewer)}` : ""}
        </span>
      </li>
    );
  }

  return (
    <div className="space-y-4">
      <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
        <h2 className="text-base font-semibold text-slate-900">Clinical evidence review</h2>
        <p className="mt-1 text-sm text-slate-600">
          Staged claims with their full evidence chain (document, version, locator, parser,
          licence). Verification here never publishes anything; publication stays a separate
          publisher decision. Foreign-jurisdiction evidence keeps its own jurisdiction.
        </p>
        <div className="mt-3 flex flex-wrap items-end gap-3">
          <label className="text-sm text-slate-700">
            Status{" "}
            <select
              className="ml-1 rounded border border-slate-300 px-2 py-1"
              value={status}
              onChange={(e) => setStatus(e.target.value)}
            >
              <option value="">any</option>
              <option value="pending_review">pending_review</option>
              <option value="needs_correction">needs_correction</option>
              <option value="verified">verified</option>
              <option value="rejected">rejected</option>
              <option value="superseded">superseded</option>
            </select>
          </label>
          <label className="text-sm text-slate-700">
            Jurisdiction{" "}
            <select
              className="ml-1 rounded border border-slate-300 px-2 py-1"
              value={jurisdiction}
              onChange={(e) => setJurisdiction(e.target.value)}
            >
              <option value="">any</option>
              <option value="IN">IN</option>
              <option value="US">US</option>
              <option value="GB">GB</option>
              <option value="EU">EU</option>
              <option value="GLOBAL">GLOBAL</option>
            </select>
          </label>
          <label className="text-sm text-slate-700">
            Search{" "}
            <input
              className="ml-1 rounded border border-slate-300 px-2 py-1"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="medicine or claim text"
            />
          </label>
          <span className="text-sm text-slate-500">{total} claim(s)</span>
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-2" role="group" aria-label="Review queue">
          <span className="text-sm font-medium text-slate-700">Review queue:</span>
          {QUEUE_OPTIONS.map((option) => (
            <button
              key={option.id || "all"}
              type="button"
              onClick={() => {
                setQueue(option.id);
                if (option.id) setStatus("pending_review");
              }}
              className={`rounded px-2.5 py-1 text-sm font-medium ${
                queue === option.id
                  ? "bg-slate-900 text-white"
                  : "bg-slate-100 text-slate-700 hover:bg-slate-200"
              }`}
            >
              {option.label}
            </button>
          ))}
          <span className="text-xs text-slate-500">
            Conflicting candidates face an already-verified claim of the same type (nothing is
            auto-replaced); new claim types have no verified counterpart and need independent
            clinical assessment.
          </span>
        </div>
        {error && (
          <p role="alert" className="mt-3 rounded bg-red-50 px-3 py-2 text-sm text-red-800">
            {error}
          </p>
        )}
        {notice && (
          <p role="status" className="mt-3 rounded bg-teal-50 px-3 py-2 text-sm text-teal-900">
            {notice}
          </p>
        )}
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <div className="rounded-lg border border-slate-200 bg-white shadow-sm">
          <ul className="divide-y divide-slate-100">
            {items.map((item) => (
              <li key={item.id}>
                <button
                  type="button"
                  onClick={() => void openClaim(item.id)}
                  className={`block w-full px-4 py-3 text-left hover:bg-slate-50 ${
                    selectedId === item.id ? "bg-sky-50" : ""
                  }`}
                >
                  <span className="text-sm font-medium text-slate-900">
                    {text(item.medicine_generic_name)} · {text(item.claim_type)} ·{" "}
                    {text(item.jurisdiction)}
                  </span>
                  <span className="mt-0.5 block text-xs text-slate-500">
                    {text(item.verification_status)}
                    {item.medicine_country_code ? ` · medicine ${text(item.medicine_country_code)}` : ""}
                    {typeof item.claim_text_length === "number"
                      ? ` · ${item.claim_text_length} chars`
                      : ""}
                  </span>
                  {queueBucketLabel(item.queue_bucket) ? (
                    <span
                      className={`mt-0.5 inline-block rounded px-1.5 py-0.5 text-xs font-medium ${
                        item.queue_bucket === "conflicting_with_verified"
                          ? "bg-red-100 text-red-900"
                          : "bg-teal-100 text-teal-900"
                      }`}
                    >
                      {queueBucketLabel(item.queue_bucket)}
                    </span>
                  ) : null}
                  {item.possibly_truncated ? (
                    <span className="mt-0.5 block text-xs font-medium text-amber-800">
                      Possibly truncated: text length equals an extraction cap.
                    </span>
                  ) : null}
                  <span className="mt-1 block text-sm text-slate-600">
                    {text(item.claim_text_preview)}
                  </span>
                </button>
              </li>
            ))}
            {items.length === 0 && (
              <li className="px-4 py-6 text-sm text-slate-500">No claims match these filters.</li>
            )}
          </ul>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
          {!claim && <p className="text-sm text-slate-500">Select a claim to inspect its evidence chain.</p>}
          {claim && detail && (
            <div className="space-y-4">
              <div>
                <h3 className="text-sm font-semibold text-slate-900">Claim</h3>
                <p className="mt-1 whitespace-pre-wrap rounded bg-slate-50 px-3 py-2 text-sm text-slate-800">
                  {text(claim.claim_text)}
                </p>
                {claim.possibly_truncated ? (
                  <p className="mt-2 rounded bg-amber-50 px-3 py-2 text-sm text-amber-900">
                    Possibly truncated: this text is exactly {text(claim.claim_text_length)}{" "}
                    characters, the extraction cap in force when it was stored. Verify against
                    the source document, or supersede with a bounded re-extraction; do not
                    treat the cut text as the full passage.
                  </p>
                ) : null}
                <dl className="mt-3 grid grid-cols-2 gap-3">
                  <Field label="Claim type" value={claim.claim_type} />
                  <Field label="Text length" value={claim.claim_text_length} />
                  <Field label="Status" value={claim.verification_status} />
                  <Field label="Review queue" value={queueBucketLabel(claim.queue_bucket) || claim.queue_bucket} />
                  <Field label="Verified" value={claim.is_verified} />
                  <Field label="Medicine verification status" value={claim.medicine_verification_status} />
                  <Field label="Medicine published" value={claim.medicine_is_published} />
                  <Field label="Supersedes claim" value={claim.supersedes_claim_id} />
                  <Field label="Superseded by claim" value={claim.superseded_by_claim_id} />
                  <Field label="Jurisdiction" value={claim.jurisdiction} />
                  <Field label="Evidence locator" value={claim.evidence_locator} />
                  <Field label="Document SHA-256" value={claim.document_sha256} />
                  <Field label="Parser" value={`${text(claim.parser_name)} ${text(claim.parser_version)}`} />
                  <Field label="Extraction run" value={claim.extraction_run_id} />
                  <Field label="Evidence classification" value={claim.evidence_classification} />
                  <Field label="Reviewer" value={claim.reviewer} />
                  <Field label="Reviewed at" value={formatDateTime(claim.reviewed_at)} />
                  <Field label="Review notes" value={claim.review_notes} />
                </dl>
              </div>

              <div>
                <h3 className="text-sm font-semibold text-slate-900">Source document</h3>
                <dl className="mt-2 grid grid-cols-2 gap-3">
                  <Field label="Medicine" value={claim.medicine_generic_name} />
                  <Field label="Medicine country" value={claim.medicine_country_code} />
                  <Field label="Regulatory status" value={claim.medicine_regulatory_status} />
                  <Field label="Document title" value={claim.source_title} />
                  <Field label="Reference (setid)" value={claim.source_reference_identifier} />
                  <Field label="Document version" value={claim.source_data_version} />
                  <Field label="Effective at" value={formatDateTime(claim.source_effective_at)} />
                  <Field label="Source URL" value={claim.source_url} />
                  <Field label="Publisher" value={claim.source_publisher} />
                  <Field label="Registered source" value={claim.registered_source_id} />
                  <Field label="Source jurisdiction" value={claim.source_jurisdiction} />
                  <Field label="Licence status" value={claim.source_licence_status} />
                  <Field label="Source verification" value={claim.source_verification_status} />
                  <Field label="Document SHA-256 (source)" value={claim.source_hash} />
                  <Field label="Provenance status" value={claim.provenance_status} />
                  <Field label="Ingestion run" value={claim.source_ingestion_run_id} />
                  <Field label="Artifact" value={detail.artifact ? `${text(detail.artifact.original_filename)} (${text(detail.artifact.status)})` : claim.artifact_id} />
                </dl>
                {claim.source_original_text ? (
                  <p className="mt-2 text-xs text-slate-500">
                    Original text on source row: {text(claim.source_original_text)}
                  </p>
                ) : null}
              </div>

              <div>
                <h3 className="text-sm font-semibold text-slate-900">
                  All source documents on this medicine ({detail.medicine_sources.length})
                </h3>
                {detail.medicine_sources.length === 0 && (
                  <p className="mt-1 text-sm text-slate-500">No source documents recorded.</p>
                )}
                {canVerifySource && (
                  <div className="mt-2">
                    <label className="block text-sm text-slate-700">
                      Source-verification rationale (required)
                      <textarea
                        className="mt-1 block w-full rounded border border-slate-300 px-2 py-1"
                        rows={2}
                        maxLength={2000}
                        value={sourceRationale}
                        onChange={(e) => setSourceRationale(e.target.value)}
                        placeholder="Assessed identity/provenance, authenticity and version, jurisdiction, licence, and suitability for clinical use..."
                      />
                    </label>
                    <p className="mt-1 text-xs text-slate-500">
                      Assess identity and ownership, official provenance, authenticity and version,
                      jurisdiction, acquisition provenance, and licence before verifying. A permitted
                      licence or a matching hash alone never verifies a source. Source verification is
                      separate from claim verification and publisher approval.
                    </p>
                  </div>
                )}
                <ul className="mt-1 space-y-2">
                  {detail.medicine_sources.map((src, idx) => (
                    <li
                      key={text(src.id) || idx}
                      className={`rounded px-3 py-2 text-sm text-slate-700 ${
                        text(src.id) === text(claim.source_id) ? "bg-sky-50" : "bg-slate-50"
                      }`}
                    >
                      <span className="font-medium">
                        {text(src.title)} · v{text(src.data_version)} · {text(src.jurisdiction)}
                      </span>
                      <span className="block text-xs text-slate-500">
                        reference: {text(src.reference_identifier)} · doc SHA-256:{" "}
                        {shortHash(src.source_hash)} · licence: {text(src.licence_status)} ·
                        verification: {text(src.verification_status)}
                      </span>
                      <span className="block text-xs text-slate-500">
                        registered source: {text(src.source_id)} · publisher: {text(src.publisher)}
                      </span>
                      <span className="block text-xs text-slate-500">
                        submitted by: {text(src.submitted_by)}
                        {src.source_reviewer ? ` · verified by: ${text(src.source_reviewer)}` : ""}
                        {src.verified_at ? ` · verified at: ${formatDateTime(src.verified_at)}` : ""}
                      </span>
                      {src.verification_status === "verified" ? (
                        <span className="mt-0.5 block text-xs font-medium text-teal-900">
                          Source verified (does not by itself verify any claim or publish anything).
                        </span>
                      ) : src.verification_status === "rejected" ? (
                        <span className="mt-0.5 block text-xs font-medium text-red-800">
                          Source rejected; it cannot serve as verified evidence.
                        </span>
                      ) : null}
                      {src.version_metadata_complete === false && (
                        <span className="mt-0.5 block text-xs font-medium text-red-800">
                          Incomplete version metadata (hash/reference/version): registered-source
                          evidence blocks the publication gate until completed.
                        </span>
                      )}
                      {text(src.id) === text(claim.source_id) && (
                        <span className="mt-0.5 block text-xs text-sky-800">This claim&rsquo;s source.</span>
                      )}
                      {canVerifySource && src.verification_status !== "verified" && (
                        <span className="mt-1 block">
                          {text(src.submitted_by) === text(me.user.email) ? (
                            <span className="text-xs font-medium text-amber-800">
                              You submitted this source; self-verification is blocked.
                            </span>
                          ) : (
                            <button
                              type="button"
                              disabled={sourceBusyId === text(src.id) || !sourceRationale.trim()}
                              onClick={() => void submitSourceVerification(text(src.id))}
                              className="rounded bg-slate-900 px-2.5 py-1 text-xs font-medium text-white disabled:opacity-50"
                            >
                              {sourceBusyId === text(src.id) ? "Recording..." : "Verify this source"}
                            </button>
                          )}
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
              </div>

              <div>
                <h3 className="text-sm font-semibold text-slate-900">Licence by scope (latest per scope)</h3>
                <ul className="mt-1 space-y-1 text-sm text-slate-700">
                  {LICENCE_SCOPES.map((scope) => {
                    const row = detail.licence_by_scope[scope];
                    const decision = row ? text(row.decision) : "pending (not assessed)";
                    return (
                      <li key={scope}>
                        <span className="font-medium">{scope}</span>: {decision}
                        {row?.restrictions ? ` — ${text(row.restrictions)}` : ""}
                      </li>
                    );
                  })}
                </ul>
                {text(detail.licence_by_scope["publish"]?.decision) !== "permitted" && (
                  <p className="mt-2 rounded bg-amber-50 px-3 py-2 text-sm text-amber-900">
                    Publication blocked: the <span className="font-medium">publish</span> licence
                    scope is not permitted for this source. Verification alone never publishes.
                  </p>
                )}
              </div>

              <div>
                <h3 className="text-sm font-semibold text-slate-900">
                  Related claims on this medicine
                </h3>
                <p className="mt-1 text-xs text-slate-500">
                  Supporting = same type, same text (corroboration). Conflicting = same type,
                  different text. Other claim type = a different aspect. Counts:{" "}
                  {detail.related_claims.filter((r) => r.relation_to_selected === "supporting").length}{" "}
                  supporting ·{" "}
                  {detail.related_claims.filter((r) => r.relation_to_selected === "conflicting").length}{" "}
                  conflicting ·{" "}
                  {detail.related_claims.filter((r) => r.relation_to_selected === "other_claim_type").length}{" "}
                  other type.
                </p>
                {detail.related_claims.length === 0 && (
                  <p className="mt-1 text-sm text-slate-500">No other claims on this medicine.</p>
                )}
                {verifiedCounterparts.length > 0 && (
                  <div className="mt-2">
                    <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                      Existing verified claim(s) of the same type — preserved, never auto-replaced
                    </h4>
                    <ul className="mt-1 space-y-2">
                      {verifiedCounterparts.map((rel, idx) =>
                        relatedItem(rel, `verified-${text(rel.id) || idx}`),
                      )}
                    </ul>
                  </div>
                )}
                {otherRelated.length > 0 && (
                  <div className="mt-2">
                    <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                      Other claims on this medicine
                    </h4>
                    <ul className="mt-1 space-y-2">
                      {otherRelated.map((rel, idx) => relatedItem(rel, `other-${text(rel.id) || idx}`))}
                    </ul>
                  </div>
                )}
              </div>

              <div>
                <h3 className="text-sm font-semibold text-slate-900">Audit history (medicine)</h3>
                <ul className="mt-1 space-y-1 text-sm text-slate-700">
                  {detail.audit_history.map((row, idx) => (
                    <li key={text(row.id) || idx}>
                      {formatDateTime(row.created_at)} — {text(row.action)} by {text(row.actor)}
                    </li>
                  ))}
                  {detail.audit_history.length === 0 && (
                    <li className="text-slate-500">No audit rows.</li>
                  )}
                </ul>
              </div>

              {canDecide ? (
                <div className="rounded border border-slate-200 p-3">
                  <h3 className="text-sm font-semibold text-slate-900">Adjudicate this claim</h3>
                  <p className="mt-1 text-xs text-slate-500">
                    {hasVerifiedCounterpart
                      ? "This candidate conflicts with an existing verified claim. Both passages and their document versions are preserved; only your explicit decision resolves the queue item — the verified claim is never auto-replaced and this candidate is never auto-rejected."
                      : "No verified claim of this type exists yet. This needs independent clinical assessment: extraction correctness is not clinical correctness."}
                  </p>
                  <label className="mt-2 block text-sm text-slate-700">
                    Outcome{" "}
                    <select
                      className="ml-1 rounded border border-slate-300 px-2 py-1"
                      value={outcome}
                      onChange={(e) => setOutcome(e.target.value as AdjudicationOutcomeId)}
                    >
                      {ADJUDICATION_OUTCOMES.filter(
                        (o) => o.id !== "confirm_existing" || hasVerifiedCounterpart,
                      ).map((o) => (
                        <option key={o.id} value={o.id}>
                          {o.label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <p className="mt-1 text-xs text-slate-500">{selectedOutcome.help}</p>
                  <label className="mt-2 block text-sm text-slate-700">
                    Rationale (required)
                    <textarea
                      className="mt-1 block w-full rounded border border-slate-300 px-2 py-1"
                      rows={3}
                      maxLength={2000}
                      value={reason}
                      onChange={(e) => setReason(e.target.value)}
                      placeholder="Which evidence supports this decision, and why..."
                    />
                  </label>
                  <button
                    type="button"
                    disabled={busy || !reason.trim()}
                    onClick={() => void submitDecision()}
                    className="mt-2 rounded bg-slate-900 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50"
                  >
                    {busy ? "Recording..." : "Record adjudication"}
                  </button>
                  <p className="mt-2 text-xs text-slate-500">
                    Recorded under your signed-in account with previous/new state in the audit log.
                    Verification never publishes.
                  </p>
                </div>
              ) : (
                <p className="rounded bg-amber-50 px-3 py-2 text-sm text-amber-900">
                  Your account can view evidence but cannot record clinical decisions
                  (requires review.claims.verify).
                </p>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
