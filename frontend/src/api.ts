import type {
  ChatResponse,
  HealthResponse,
  PublicMedicineDetail,
  PublicMedicineList,
} from "./types";

// Browser-safe configuration only: VITE_ variables are public by design.
// The service role key and database URL must never be added here.
// VITE_API_BASE_URL is inlined at build time. Development builds fall back
// to the local backend when it is unset. Production builds (Cloudflare
// Pages) serve a different origin than the API (Render), so a missing
// value is a build configuration error, not a silent same-origin
// fallback: requests must fail loudly with guidance instead of hitting
// the static host and failing obscurely. The DEV-only branch is
// eliminated from production bundles, so no localhost URL ever ships.
const rawBase = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim();
export const apiConfigured: boolean = import.meta.env.DEV || Boolean(rawBase);
export const API_CONFIG_ERROR =
  "MediMind AI is not configured: the backend address (VITE_API_BASE_URL) was missing when this site was built, so it cannot reach the backend. If this is an emergency, call 112 (India) or go to the nearest hospital now. Do not wait for a chat reply.";
export const API_BASE = (rawBase || (import.meta.env.DEV ? "http://127.0.0.1:8000" : "")).replace(
  /\/+$/,
  "",
);

async function fetchWithTimeout(
  path: string,
  init: RequestInit,
  timeoutMs: number,
): Promise<Response> {
  if (!apiConfigured) {
    throw new Error(API_CONFIG_ERROR);
  }
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(`${API_BASE}${path}`, { ...init, signal: controller.signal });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new Error("The request timed out. Please check the backend and try again.");
    }
    throw new Error(
      import.meta.env.DEV
        ? "Cannot reach the MediMind AI backend. Start it on http://127.0.0.1:8000 and try again."
        : "Cannot reach the MediMind AI backend. Please try again later.",
    );
  } finally {
    window.clearTimeout(timer);
  }
}

export async function sendChatMessage(
  message: string,
  sessionId: string | null,
): Promise<ChatResponse> {
  const response = await fetchWithTimeout(
    "/api/chat",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, session_id: sessionId }),
    },
    15000,
  );

  if (!response.ok) {
    throw new Error(
      response.status === 422
        ? "Your message was empty or too long. Please shorten it and try again."
        : `The server returned an error (${response.status}). Please try again.`,
    );
  }
  return (await response.json()) as ChatResponse;
}

export async function fetchHealth(): Promise<HealthResponse> {
  const response = await fetchWithTimeout("/health", { method: "GET" }, 5000);
  if (!response.ok) {
    throw new Error(`Health check failed (${response.status})`);
  }
  return (await response.json()) as HealthResponse;
}

export async function fetchPublicMedicines(params: {
  q?: string;
  jurisdiction?: string | null;
  limit?: number;
  offset?: number;
}): Promise<PublicMedicineList> {
  const search = new URLSearchParams();
  if (params.q && params.q.trim()) search.set("q", params.q.trim());
  if (params.jurisdiction) search.set("jurisdiction", params.jurisdiction);
  search.set("limit", String(params.limit ?? 25));
  search.set("offset", String(params.offset ?? 0));
  const response = await fetchWithTimeout(
    `/api/public/medicines?${search.toString()}`,
    { method: "GET" },
    15000,
  );
  if (!response.ok) {
    throw new Error(
      `The medicine directory returned an error (${response.status}). Please try again.`,
    );
  }
  return (await response.json()) as PublicMedicineList;
}

export async function fetchPublicMedicine(
  medicineId: string,
): Promise<PublicMedicineDetail> {
  const response = await fetchWithTimeout(
    `/api/public/medicines/${encodeURIComponent(medicineId)}`,
    { method: "GET" },
    15000,
  );
  if (response.status === 404) {
    throw new Error("This medicine is not in the public directory.");
  }
  if (!response.ok) {
    throw new Error(
      `The medicine directory returned an error (${response.status}). Please try again.`,
    );
  }
  return (await response.json()) as PublicMedicineDetail;
}
