import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { fetchPublicMedicine, fetchPublicMedicines } from "./api";
import type {
  PublicMedicineDetail,
  PublicMedicineSummary,
} from "./types";

const PAGE_SIZE = 25;

const JURISDICTION_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "All jurisdictions" },
  { value: "IN", label: "India (IN)" },
  { value: "US", label: "United States (US)" },
  { value: "GB", label: "United Kingdom (GB)" },
  { value: "EU", label: "European Union (EU)" },
  { value: "GLOBAL", label: "International (GLOBAL)" },
];

const JURISDICTION_LABELS: Record<string, string> = {
  IN: "India",
  US: "United States",
  GB: "United Kingdom",
  EU: "European Union",
  GLOBAL: "International",
};

const CLAIM_TYPE_LABELS: Record<string, string> = {
  indication: "Indication",
  contraindication: "Contraindication",
  warning: "Warning",
  interaction: "Interaction",
  storage: "Storage",
  side_effect: "Side effect",
};

type IconProps = { className?: string };

function CrossIcon({ className }: IconProps) {
  return (
    <svg viewBox="0 0 24 24" className={className} fill="currentColor" aria-hidden="true">
      <path d="M9 2h6v7h7v6h-7v7H9v-7H2V9h7z" />
    </svg>
  );
}

function SearchIcon({ className }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <circle cx="11" cy="11" r="7" />
      <path d="M21 21l-4.3-4.3" />
    </svg>
  );
}

function InfoIcon({ className }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11v5" />
      <circle cx="12" cy="8" r="1" fill="currentColor" stroke="none" />
    </svg>
  );
}

function AlertIcon({ className }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      className={className}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M10.3 3.9L2.6 17a2 2 0 001.7 3h15.4a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z" />
      <path d="M12 9v4" />
      <circle cx="12" cy="17" r="0.5" fill="currentColor" stroke="none" />
    </svg>
  );
}

function jurisdictionLabel(code: string): string {
  return JURISDICTION_LABELS[code] ?? code;
}

function humanizeStatus(status: string): string {
  const text = status.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function identityLine(medicine: PublicMedicineSummary): string {
  const parts = [
    medicine.strength_text,
    medicine.dosage_form,
    medicine.route_of_admin,
    jurisdictionLabel(medicine.jurisdiction),
  ].filter((part): part is string => Boolean(part && part.trim()));
  return parts.join(" · ");
}

export default function MedicineDirectory() {
  const [inputQuery, setInputQuery] = useState("");
  const [jurisdiction, setJurisdiction] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [appliedJurisdiction, setAppliedJurisdiction] = useState("");
  const [offset, setOffset] = useState(0);
  const [items, setItems] = useState<PublicMedicineSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [selectedId, setSelectedId] = useState<string | null>(() => {
    if (typeof window === "undefined") return null;
    return new URLSearchParams(window.location.search).get("medicine");
  });
  const [detail, setDetail] = useState<PublicMedicineDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const listRequestRef = useRef(0);
  const detailRequestRef = useRef(0);

  const loadList = useCallback(async (q: string, jur: string, off: number) => {
    const requestId = ++listRequestRef.current;
    setLoading(true);
    setError(null);
    setAppliedQuery(q);
    setAppliedJurisdiction(jur);
    setOffset(off);
    try {
      const page = await fetchPublicMedicines({
        q,
        jurisdiction: jur || null,
        limit: PAGE_SIZE,
        offset: off,
      });
      if (listRequestRef.current !== requestId) return;
      setItems(page.items);
      setTotal(page.total);
    } catch (err) {
      if (listRequestRef.current !== requestId) return;
      setItems([]);
      setTotal(0);
      setError(
        err instanceof Error
          ? err.message
          : "The medicine directory could not be loaded. Please try again.",
      );
    } finally {
      if (listRequestRef.current === requestId) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadList("", "", 0);
  }, [loadList]);

  const selectMedicine = useCallback(async (medicineId: string) => {
    const requestId = ++detailRequestRef.current;
    setSelectedId(medicineId);
    setDetail(null);
    setDetailError(null);
    setDetailLoading(true);
    // Deep link: keep the selected medicine in the URL so the detail view
    // survives refresh, direct links, and browser back/forward navigation.
    if (typeof window !== "undefined" && window.history?.pushState) {
      const url = new URL(window.location.href);
      url.searchParams.set("medicine", medicineId);
      window.history.pushState({ medicine: medicineId }, "", url.toString());
    }
    try {
      const record = await fetchPublicMedicine(medicineId);
      if (detailRequestRef.current !== requestId) return;
      setDetail(record);
    } catch (err) {
      if (detailRequestRef.current !== requestId) return;
      setDetailError(
        err instanceof Error
          ? err.message
          : "This medicine record could not be loaded. Please try again.",
      );
    } finally {
      if (detailRequestRef.current === requestId) setDetailLoading(false);
    }
  }, []);

  useEffect(() => {
    if (selectedId && !detail && !detailLoading && !detailError) {
      void selectMedicine(selectedId);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId]);

  function handleSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSelectedId(null);
    setDetail(null);
    setDetailError(null);
    void loadList(inputQuery, jurisdiction, 0);
  }

  function handleJurisdictionChange(value: string) {
    setJurisdiction(value);
    setSelectedId(null);
    setDetail(null);
    setDetailError(null);
    void loadList(inputQuery, value, 0);
  }

  function handleClearSearch() {
    setInputQuery("");
    setJurisdiction("");
    setSelectedId(null);
    setDetail(null);
    setDetailError(null);
    void loadList("", "", 0);
  }

  function handleCloseDetail() {
    detailRequestRef.current += 1;
    setSelectedId(null);
    setDetail(null);
    setDetailError(null);
    setDetailLoading(false);
    if (typeof window !== "undefined" && window.history?.pushState) {
      const url = new URL(window.location.href);
      url.searchParams.delete("medicine");
      window.history.pushState({}, "", url.toString());
    }
  }

  const hasFilter = appliedQuery.trim() !== "" || appliedJurisdiction !== "";
  const rangeStart = total === 0 ? 0 : offset + 1;
  const rangeEnd = Math.min(offset + items.length, total);
  const canGoPrevious = !loading && offset > 0;
  const canGoNext = !loading && offset + items.length < total;

  return (
    <section
      aria-labelledby="directory-heading"
      className="order-1 flex h-[calc(100dvh-168px)] min-h-[480px] flex-col overflow-hidden rounded-[28px] border border-slate-200/80 bg-white shadow-panel lg:order-2 lg:h-full lg:min-h-0"
    >
      <div className="h-1.5 bg-brand-600" aria-hidden="true" />

      <div className="flex items-center gap-3 px-4 py-4 sm:px-6">
        <span className="grid h-11 w-11 shrink-0 place-items-center rounded-2xl bg-brand-600 text-white ring-4 ring-brand-50">
          <CrossIcon className="h-6 w-6" />
        </span>
        <div>
          <h2 id="directory-heading" className="font-display leading-tight font-bold text-ink">
            Medicine directory
          </h2>
          <p className="text-xs text-slate-500">
            Identity-verified medicines from reviewed sources
          </p>
        </div>
      </div>

      <p className="flex items-start gap-2 border-y border-brand-100 bg-brand-50 px-4 py-2.5 text-[13px] leading-snug text-brand-950 sm:px-6">
        <InfoIcon className="mt-px h-4 w-4 shrink-0 text-brand-700" />
        Educational information only. The directory gives no dosage advice
        and cannot replace your doctor, prescription label, or pharmacist.
      </p>

      <form
        onSubmit={handleSearch}
        className="grid gap-3 border-b border-slate-100 px-4 py-4 sm:grid-cols-[minmax(0,1fr)_190px_auto] sm:items-end sm:px-6"
      >
        <div>
          <label htmlFor="directory-search" className="mb-1.5 block text-sm font-bold text-ink">
            Medicine name
          </label>
          <div className="flex min-h-11 items-center gap-2 rounded-full border border-slate-300 bg-[#f2f7f5] px-4 transition focus-within:border-brand-500 focus-within:bg-white focus-within:ring-4 focus-within:ring-brand-100">
            <SearchIcon className="h-5 w-5 shrink-0 text-brand-700" />
            <input
              id="directory-search"
              type="search"
              value={inputQuery}
              onChange={(event) => setInputQuery(event.target.value)}
              placeholder="Search by generic name"
              maxLength={200}
              autoComplete="off"
              className="min-w-0 flex-1 bg-transparent text-[15px] text-slate-900 outline-none placeholder:text-slate-400 focus:outline-none"
            />
          </div>
        </div>
        <div>
          <label htmlFor="directory-jurisdiction" className="mb-1.5 block text-sm font-bold text-ink">
            Jurisdiction
          </label>
          <select
            id="directory-jurisdiction"
            value={jurisdiction}
            onChange={(event) => handleJurisdictionChange(event.target.value)}
            className="min-h-11 w-full rounded-full border border-slate-300 bg-white px-3.5 text-[15px] text-slate-900 transition focus:border-brand-500 focus:ring-4 focus:ring-brand-100 focus:outline-none"
          >
            {JURISDICTION_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
        <button
          type="submit"
          disabled={loading}
          className="min-h-11 rounded-full bg-brand-700 px-5 text-sm font-semibold text-white shadow-lift transition hover:bg-brand-800 disabled:opacity-50"
        >
          Search
        </button>
      </form>

      <div className="chat-scroll min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6">
        <p className="mb-3 text-xs tabular-nums text-slate-500" role="status" aria-live="polite">
          {loading
            ? "Loading verified medicines"
            : error
              ? "Directory unavailable"
              : total > 0
                ? `Showing ${rangeStart} to ${rangeEnd} of ${total} verified medicines`
                : "No verified medicines found"}
        </p>

        {loading ? (
          <p className="py-10 text-center text-sm text-slate-600" role="status">
            Loading verified medicines from reviewed sources.
          </p>
        ) : error ? (
          <div
            role="alert"
            className="flex flex-wrap items-center gap-3 rounded-2xl border border-red-200 bg-red-50 px-4 py-3"
          >
            <AlertIcon className="h-5 w-5 shrink-0 text-red-600" />
            <p className="min-w-0 flex-1 text-sm leading-relaxed text-red-950">{error}</p>
            <button
              type="button"
              onClick={() => void loadList(appliedQuery, appliedJurisdiction, offset)}
              className="min-h-11 rounded-full bg-red-700 px-4 text-sm font-semibold text-white transition hover:bg-red-800"
            >
              Try again
            </button>
          </div>
        ) : items.length === 0 ? (
          <div className="py-10 text-center">
            <h3 className="font-display text-lg font-bold text-ink">
              {hasFilter ? "No verified medicines match your search" : "No verified medicines listed yet"}
            </h3>
            <p className="mx-auto mt-2 max-w-md text-sm leading-relaxed text-slate-600">
              {hasFilter
                ? "Only identity-verified medicines appear here. Try a different spelling, or clear the search and jurisdiction filter."
                : "MediMind lists a medicine here only after its identity has been verified from a reviewed source. Nothing is listed yet."}
            </p>
            {hasFilter ? (
              <button
                type="button"
                onClick={handleClearSearch}
                className="mt-5 min-h-11 rounded-full border border-slate-300 bg-white px-4 text-sm font-semibold text-slate-800 transition hover:border-brand-300 hover:bg-brand-50"
              >
                Clear search and filter
              </button>
            ) : null}
          </div>
        ) : (
          <>
            <ul className="space-y-2.5">
              {items.map((medicine) => {
                const selected = medicine.id === selectedId;
                const identity = identityLine(medicine);
                return (
                  <li key={medicine.id}>
                    <button
                      type="button"
                      onClick={() => void selectMedicine(medicine.id)}
                      aria-current={selected ? "true" : undefined}
                      className={`min-h-11 w-full rounded-2xl border px-4 py-3.5 text-left transition ${
                        selected
                          ? "border-brand-500 bg-brand-50 ring-2 ring-brand-100"
                          : "border-slate-200 bg-white shadow-sm hover:border-brand-300 hover:bg-brand-50"
                      }`}
                    >
                      <span className="block leading-snug font-bold break-words text-slate-900">
                        {medicine.generic_name}
                        {identity ? (
                          <span className="font-semibold text-slate-600"> · {identity}</span>
                        ) : null}
                      </span>
                      {medicine.ingredients.length > 0 ? (
                        <span className="mt-1 block text-sm break-words text-slate-600">
                          {medicine.ingredients
                            .map((ingredient) =>
                              ingredient.strength_text
                                ? `${ingredient.name} ${ingredient.strength_text}`
                                : ingredient.name,
                            )
                            .join(", ")}
                        </span>
                      ) : null}
                      {medicine.brands.length > 0 ? (
                        <span className="mt-1 block text-sm break-words text-slate-600">
                          {medicine.brands.length === 1 ? "Brand: " : "Brands: "}
                          {medicine.brands.join(", ")}
                        </span>
                      ) : null}
                      {medicine.manufacturer ? (
                        <span className="mt-1 block text-sm break-words text-slate-600">
                          Manufacturer: {medicine.manufacturer}
                        </span>
                      ) : null}
                      <span className="mt-1 block text-sm leading-relaxed text-slate-600">
                        {medicine.clinical_status === "available"
                          ? `Published clinical information available (${medicine.published_claims_count} verified claim${medicine.published_claims_count === 1 ? "" : "s"}).`
                          : "Identity verified. Clinical information has not been published for this medicine yet."}
                      </span>
                      {medicine.source?.publisher ? (
                        <span className="mt-1 block text-xs text-slate-500">
                          Source: {medicine.source.publisher}
                        </span>
                      ) : null}
                    </button>
                  </li>
                );
              })}
            </ul>

            <div className="mt-4 flex items-center justify-between gap-3">
              <button
                type="button"
                disabled={!canGoPrevious}
                onClick={() => void loadList(appliedQuery, appliedJurisdiction, Math.max(0, offset - PAGE_SIZE))}
                className="min-h-11 rounded-full border border-slate-300 bg-white px-4 text-sm font-semibold text-slate-800 transition hover:border-brand-300 hover:bg-brand-50 disabled:opacity-45"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={!canGoNext}
                onClick={() => void loadList(appliedQuery, appliedJurisdiction, offset + PAGE_SIZE)}
                className="min-h-11 rounded-full border border-slate-300 bg-white px-4 text-sm font-semibold text-slate-800 transition hover:border-brand-300 hover:bg-brand-50 disabled:opacity-45"
              >
                Next
              </button>
            </div>
          </>
        )}

        {selectedId ? (
          <div className="mt-6 border-t border-brand-100 pt-5">
            {detailLoading ? (
              <p className="py-6 text-center text-sm text-slate-600" role="status">
                Loading medicine details.
              </p>
            ) : detailError ? (
              <div
                role="alert"
                className="flex flex-wrap items-center gap-3 rounded-2xl border border-red-200 bg-red-50 px-4 py-3"
              >
                <AlertIcon className="h-5 w-5 shrink-0 text-red-600" />
                <p className="min-w-0 flex-1 text-sm leading-relaxed text-red-950">{detailError}</p>
                <button
                  type="button"
                  onClick={() => void selectMedicine(selectedId)}
                  className="min-h-11 rounded-full bg-red-700 px-4 text-sm font-semibold text-white transition hover:bg-red-800"
                >
                  Try again
                </button>
              </div>
            ) : detail ? (
              <article aria-labelledby="directory-detail-heading">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <h3
                    id="directory-detail-heading"
                    className="font-display min-w-0 text-xl leading-tight font-bold break-words text-ink"
                  >
                    {detail.generic_name}
                  </h3>
                  <button
                    type="button"
                    onClick={handleCloseDetail}
                    className="min-h-11 rounded-full border border-slate-300 bg-white px-4 text-sm font-semibold text-slate-800 transition hover:border-brand-300 hover:bg-brand-50"
                  >
                    Close details
                  </button>
                </div>

                <dl className="mt-4 grid gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
                  <div>
                    <dt className="font-bold text-slate-900">Strength</dt>
                    <dd className="mt-0.5 text-slate-600">
                      {detail.strength_text ?? "Not recorded in the verified identity"}
                    </dd>
                  </div>
                  <div>
                    <dt className="font-bold text-slate-900">Dosage form</dt>
                    <dd className="mt-0.5 text-slate-600">
                      {detail.dosage_form ?? "Not recorded in the verified identity"}
                    </dd>
                  </div>
                  <div>
                    <dt className="font-bold text-slate-900">Route</dt>
                    <dd className="mt-0.5 text-slate-600">
                      {detail.route_of_admin ?? "Not recorded in the verified identity"}
                    </dd>
                  </div>
                  <div>
                    <dt className="font-bold text-slate-900">Jurisdiction</dt>
                    <dd className="mt-0.5 text-slate-600">
                      {jurisdictionLabel(detail.jurisdiction)} ({detail.jurisdiction})
                    </dd>
                  </div>
                  <div>
                    <dt className="font-bold text-slate-900">Regulatory status</dt>
                    <dd className="mt-0.5 text-slate-600">
                      {humanizeStatus(detail.regulatory_status)}
                    </dd>
                  </div>
                  <div>
                    <dt className="font-bold text-slate-900">Manufacturer</dt>
                    <dd className="mt-0.5 text-slate-600">
                      {detail.manufacturer ?? "Not recorded in the verified identity"}
                    </dd>
                  </div>
                </dl>

                <div className="mt-5">
                  <h4 className="font-display text-base font-bold text-ink">Ingredients</h4>
                  {detail.ingredients.length > 0 ? (
                    <ul className="mt-2 list-disc space-y-1 pl-5 text-sm leading-relaxed text-slate-700">
                      {detail.ingredients.map((ingredient, index) => (
                        <li key={`${ingredient.name}-${index}`} className="break-words">
                          {ingredient.name}
                          {ingredient.strength_text ? `, ${ingredient.strength_text}` : ""}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="mt-2 text-sm leading-relaxed text-slate-600">
                      No ingredients are recorded for this verified identity yet.
                    </p>
                  )}
                </div>

                <div className="mt-5">
                  <h4 className="font-display text-base font-bold text-ink">Brands</h4>
                  {detail.brands.length > 0 ? (
                    <ul className="mt-2 list-disc space-y-1 pl-5 text-sm leading-relaxed text-slate-700">
                      {detail.brands.map((brand, index) => (
                        <li key={`${brand}-${index}`} className="break-words">
                          {brand}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="mt-2 text-sm leading-relaxed text-slate-600">
                      No brand names are recorded for this verified identity yet.
                    </p>
                  )}
                </div>

                <div className="mt-5">
                  <h4 className="font-display text-base font-bold text-ink">Source</h4>
                  {detail.source ? (
                    <div className="mt-2 space-y-1 text-sm leading-relaxed text-slate-700">
                      {detail.source.title ? (
                        <p className="break-words">{detail.source.title}</p>
                      ) : null}
                      {detail.source.publisher ? (
                        <p className="break-words">Publisher: {detail.source.publisher}</p>
                      ) : null}
                      {detail.source.reference_identifier ? (
                        <p className="break-words">
                          Reference: {detail.source.reference_identifier}
                        </p>
                      ) : null}
                      {!detail.source.title &&
                      !detail.source.publisher &&
                      !detail.source.reference_identifier ? (
                        <p>Source attribution is limited for this record.</p>
                      ) : null}
                    </div>
                  ) : (
                    <p className="mt-2 text-sm leading-relaxed text-slate-600">
                      No source attribution is recorded for this medicine yet.
                    </p>
                  )}
                </div>

                <div className="mt-5">
                  <h4 className="font-display text-base font-bold text-ink">
                    Clinical information
                  </h4>
                  {detail.clinical_status === "available" && detail.claims.length > 0 ? (
                    <ul className="mt-3 space-y-3">
                      {detail.claims.map((claim, index) => (
                        <li
                          key={`${claim.claim_type}-${index}`}
                          className="rounded-2xl border border-brand-100 bg-brand-50 px-4 py-3"
                        >
                          <p className="text-xs font-bold tracking-wide text-brand-800 uppercase">
                            {CLAIM_TYPE_LABELS[claim.claim_type] ?? claim.claim_type}
                          </p>
                          <p className="mt-1 text-sm leading-relaxed break-words text-brand-950">
                            {claim.claim_text}
                          </p>
                          {claim.source_reference ? (
                            <p className="mt-1 text-xs break-words text-brand-900">
                              Source reference: {claim.source_reference}
                            </p>
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="mt-2 rounded-2xl border border-brand-100 bg-brand-50 px-4 py-3 text-sm leading-relaxed text-brand-950">
                      No published clinical information is available for this medicine
                      in MediMind yet. This listing confirms the medicine identity
                      only. It does not provide indications, dosage, or usage advice.
                      Ask a pharmacist or clinician about use.
                    </p>
                  )}
                </div>
              </article>
            ) : null}
          </div>
        ) : null}
      </div>
    </section>
  );
}
