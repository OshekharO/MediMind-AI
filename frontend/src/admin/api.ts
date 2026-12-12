// Phase 4.7 admin API client.
//
// Security contract:
// - The session lives ONLY in the HttpOnly cookie set by the backend.
//   Nothing about the session is stored in localStorage/sessionStorage.
// - The CSRF synchronizer token is kept in module memory only (refreshed
//   from GET /api/admin/auth/me) and sent as the X-CSRF-Token header on
//   state-changing requests.
// - Permissions returned here are display hints for navigation only. The
//   backend re-checks every permission on every request; this client
//   never treats frontend state as an authorization boundary.

import { API_BASE, API_CONFIG_ERROR, apiConfigured } from "../api";

export interface AdminMe {
  user: { id: string; email: string; display_name: string | null };
  roles: string[];
  permissions: string[];
  csrf_token: string | null;
}

let csrfToken: string | null = null;

function rememberCsrf(me: AdminMe): AdminMe {
  if (me.csrf_token) csrfToken = me.csrf_token;
  return me;
}

async function adminFetch(path: string, init: RequestInit = {}): Promise<Response> {
  if (!apiConfigured) {
    throw new Error(API_CONFIG_ERROR);
  }
  return fetch(`${API_BASE}${path}`, { ...init, credentials: "include" });
}

function genericError(status: number, fallback: string): Error {
  return new Error(
    status === 503
      ? "Administrator sign-in is not configured on the server yet."
      : fallback,
  );
}

export async function adminLogin(email: string, password: string): Promise<AdminMe> {
  const response = await adminFetch("/api/admin/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!response.ok) {
    throw genericError(response.status, "Invalid email or password.");
  }
  return rememberCsrf((await response.json()) as AdminMe);
}

export async function fetchAdminMe(): Promise<AdminMe> {
  const response = await adminFetch("/api/admin/auth/me", { method: "GET" });
  if (!response.ok) {
    throw genericError(response.status, "Your admin session is not active.");
  }
  return rememberCsrf((await response.json()) as AdminMe);
}

export async function adminLogout(): Promise<void> {
  const headers: Record<string, string> = {};
  if (csrfToken) headers["X-CSRF-Token"] = csrfToken;
  const response = await adminFetch("/api/admin/auth/logout", {
    method: "POST",
    headers,
  });
  csrfToken = null;
  if (!response.ok) {
    throw genericError(response.status, "Logout could not be completed.");
  }
}

export function hasPermission(me: AdminMe | null, permission: string): boolean {
  return Boolean(me && me.permissions.includes(permission));
}

// --- Phase 4.8 hosted identity-review API -------------------------------------
// All calls are credentialed (session cookie) and permission-checked by the
// backend. This client never decides authorization; it only renders what
// the server returns. Decision payloads carry NO reviewer identity -- the
// server derives it from the session.

export interface ReviewSummary {
  total_items: number;
  pending_total: number;
  by_type: Record<string, { total: number; decided: number; pending: number }>;
  decisions_by_value: Record<string, number>;
  conflicts_by_tier: Record<string, number>;
  unresolved_entry_count: number;
  source_blockers: {
    total_sources: number; by_usage: Record<string, number>;
    permission_required: number; manual_only: number; excluded: number;
  };
  recent_activity: Array<{
    item_id: string; item_type: string; decision: string;
    actor_email: string; decided_at: string | null;
  }>;
}

export interface ReviewItemSummary {
  item_id: string;
  item_type: string;
  priority: number;
  tier_label: string | null;
  reference_identifier: string | null;
  display: Record<string, unknown>;
  allowed_decisions: string[];
  current_version: number;
  latest_decision: { decision: string; version: number; decided_at: string | null } | null;
}

export interface ReviewItemDetail {
  item: Record<string, unknown> & { item_id: string; item_type: string; display?: Record<string, unknown> };
  allowed_decisions: string[];
  current_version: number;
  decisions: Array<{
    id: string; decision: string; reason: string; version: number;
    actor_email: string; decided_at: string | null;
  }>;
}

export interface ReviewEvidence {
  item_id: string;
  item_type: string;
  reference_identifier: string | null;
  display: Record<string, unknown>;
  source?: {
    organisation: string | null; title: string | null; url: string | null;
    locator: string | null; jurisdiction: string | null;
    publication_date: string | null; retrieved_at: string | null; sha256: string | null;
    sha_status: { status: string; detail: string };
  };
  proposal?: { field: string; original_value: unknown; proposed_value: unknown; evidence_class: string; reason: string };
  conflicting_evidence?: Array<Record<string, unknown>>;
  conflicts?: Array<Record<string, unknown>>;
  note?: string;
}

export interface SourceEntry {
  source_id: string; display_name: string; publisher: string; jurisdiction: string;
  source_type: string; usage: string; licence_basis: string; formats: string[];
  homepage: string; notes: string;
}

async function jget<T>(path: string): Promise<T> {
  const response = await adminFetch(path, { method: "GET" });
  if (!response.ok) {
    throw genericError(response.status, `Request failed (${response.status}).`);
  }
  return (await response.json()) as T;
}

async function jpost<T>(path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (csrfToken) headers["X-CSRF-Token"] = csrfToken;
  const response = await adminFetch(path, {
    method: "POST",
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    let detail: unknown = null;
    try { detail = (await response.json())?.detail; } catch { detail = null; }
    const err = new Error(
      typeof detail === "string" ? detail : `Request failed (${response.status}).`,
    ) as Error & { status?: number; detail?: unknown };
    err.status = response.status;
    err.detail = detail;
    throw err;
  }
  return (await response.json()) as T;
}

export function fetchReviewSummary(): Promise<ReviewSummary> {
  return jget<ReviewSummary>("/api/admin/review/summary");
}

export function fetchReviewItems(params: {
  item_type?: string; status?: string; search?: string; limit?: number; offset?: number;
}): Promise<{ total: number; items: ReviewItemSummary[] }> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) query.set(key, String(value));
  }
  return jget(`/api/admin/review/items?${query.toString()}`);
}

export function fetchReviewItem(itemId: string): Promise<ReviewItemDetail> {
  return jget<ReviewItemDetail>(`/api/admin/review/items/${encodeURIComponent(itemId)}`);
}

export function fetchReviewEvidence(itemId: string): Promise<ReviewEvidence> {
  return jget<ReviewEvidence>(`/api/admin/review/items/${encodeURIComponent(itemId)}/evidence`);
}

export function submitReviewDecision(
  itemId: string,
  payload: { decision: string; reason: string; expected_version: number; idempotency_key: string },
): Promise<Record<string, unknown>> {
  return jpost(`/api/admin/review/items/${encodeURIComponent(itemId)}/decision`, payload);
}

export function fetchReviewHistory(limit = 50): Promise<{
  total: number;
  decisions: Array<Record<string, unknown>>;
}> {
  return jget(`/api/admin/review/history?limit=${limit}`);
}

export function fetchReviewQa(): Promise<Record<string, unknown>> {
  return jget<Record<string, unknown>>("/api/admin/review/qa");
}

export function runApplyPreview(): Promise<Record<string, unknown>> {
  return jpost<Record<string, unknown>>("/api/admin/review/apply-preview");
}

export function fetchSources(): Promise<{ sources: SourceEntry[]; eligibility_blockers: SourceEntry[] }> {
  return jget("/api/admin/sources");
}

// --- Phase 4.9 hosted evidence artifacts (backend-mediated only) ---

export interface ArtifactEntry {
  id: string;
  sha256: string;
  original_filename: string;
  storage_provider: string;
  mime_type: string;
  file_size_bytes: number;
  source_url: string;
  source_organisation: string;
  document_title: string;
  publication_date: string | null;
  retrieved_at: string | null;
  jurisdiction: string;
  status: "stored" | "verified" | "hash_mismatch" | "missing" | "rejected";
  expected_sha256: string | null;
  verified_at: string | null;
  created_at: string;
  locator?: string;
}

export function fetchItemArtifacts(itemId: string): Promise<{ item_id: string; artifacts: ArtifactEntry[] }> {
  return jget(`/api/admin/review/items/${encodeURIComponent(itemId)}/artifacts`);
}

export function verifyArtifact(artifactId: string): Promise<ArtifactEntry> {
  return jpost<ArtifactEntry>(`/api/admin/artifacts/${encodeURIComponent(artifactId)}/verify`);
}

export async function fetchArtifactBlob(
  artifactId: string,
  disposition: "inline" | "attachment",
): Promise<Blob> {
  const resp = await adminFetch(
    `/api/admin/artifacts/${encodeURIComponent(artifactId)}/content?disposition=${disposition}`,
  );
  if (!resp.ok) {
    throw new Error(`Document request failed (${resp.status}). It may be missing or fail integrity checks.`);
  }
  return resp.blob();
}
