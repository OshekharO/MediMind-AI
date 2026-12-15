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

export interface AcceptInvitationResult {
  user: { id: string; email: string; display_name: string | null };
  roles: string[];
  permissions: string[];
}

// Phase 4.14.1: manual invitation acceptance. The backend re-validates the
// email/token pair, expiry, revocation, and password policy; its safe
// failure-class messages (401/422 detail) are surfaced verbatim. Neither
// the token nor the password is stored anywhere by this client.
export async function acceptInvitation(
  email: string,
  token: string,
  password: string,
): Promise<AcceptInvitationResult> {
  const response = await adminFetch("/api/admin/auth/accept-invitation", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, token, password }),
  });
  if (!response.ok) {
    let detail: string | null = null;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (body && typeof body.detail === "string") detail = body.detail;
    } catch {
      detail = null;
    }
    throw genericError(response.status, detail ?? "Invitation could not be accepted.");
  }
  return (await response.json()) as AcceptInvitationResult;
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

// Human-readable date/time for admin displays (Phase 4.27): backend
// timestamps arrive as ISO-8601 UTC strings; render them in the viewer's
// locale/timezone instead of raw `2026-12-13T12:50:11.588218+00:00`.
// Date-only values render as dates without a time component.
export function formatDateTime(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  const s = String(value);
  try {
    if (/^\d{4}-\d{2}-\d{2}$/.test(s)) {
      const [y, m, d] = s.split("-").map(Number);
      return new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(new Date(y, m - 1, d));
    }
    const date = new Date(s);
    if (Number.isNaN(date.getTime())) return s;
    // Explicit components, not dateStyle/timeStyle: combining timeZoneName
    // with dateStyle/timeStyle throws "Invalid option : option" in current
    // V8/WebKit engines, which unmounted admin views (white page) wherever
    // timestamps rendered. The catch below guarantees this formatter can
    // never throw into a render pass.
    return new Intl.DateTimeFormat(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
      timeZoneName: "short",
    }).format(date);
  } catch {
    return s;
  }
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
  // Phase 4.15: latest-decision counts per item type, e.g.
  // by_type_decisions.proposal = { approve: 3, reject: 1, defer: 20 }.
  by_type_decisions?: Record<string, Record<string, number>>;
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
  // Phase 4.12 R5: read-only sync status (GETs never write). Present
  // when the backend reports queue reconciliation state.
  queue_sync?: {
    file_available: boolean; file_total: number; db_total: number;
    new_items: number; existing_unchanged: number; conflicts: string[];
    file_error?: string;
  };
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

export interface LicenceScopeStatus {
  decision: string; // permitted | permitted_with_restrictions | not_permitted | deferred | pending
  evidence_reference?: string;
  reason?: string;
  restrictions?: string | null;
  reviewer_email?: string | null;
  decided_at?: string | null;
}

// Phase 4.16: one active artifact behind a source, for source review.
export interface SourceArtifactEntry {
  id: string; original_filename: string; mime_type: string; sha256: string;
  file_size_bytes: number; publication_date?: string | null;
  document_title?: string | null; source_url?: string | null;
  status: string; lifecycle_status: string;
}

export interface SourceEntry {
  source_id: string; display_name: string; publisher: string; jurisdiction: string;
  source_type: string; usage: string; licence_basis: string; formats: string[];
  homepage: string; notes: string;
  // Phase 4.12 enriched fields (optional for backward compatibility).
  canonical_url?: string;
  publication_date?: string | null;
  artifact_count?: number;
  artifacts?: SourceArtifactEntry[];
  // Phase 4.16: true when the calling admin registered this source or
  // uploaded its artifacts, so licence decisions are self-approval
  // blocked server-side. null when unknown (backend not yet exposing it).
  licence_self_approval_blocked?: boolean | null;
  identity_licence_status?: string;
  licence_by_scope?: Record<string, LicenceScopeStatus>;
}

export interface SourcesResponse {
  sources: SourceEntry[];
  total: number;
  eligibility_blockers: SourceEntry[];
  licence_blockers: SourceEntry[];
  unresolved_artifact_count: number;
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
  item_type?: string; status?: string; decision?: string; sort?: string;
  search?: string; limit?: number; offset?: number;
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

// Phase 4.30: explicit medicine identity verification (identity only).
export function verifyMedicineIdentity(
  medicineId: string,
  rationale: string,
  evidenceReference?: string,
): Promise<Record<string, unknown>> {
  return jpost<Record<string, unknown>>(
    `/api/admin/review/medicines/${encodeURIComponent(medicineId)}/identity-verification`,
    { rationale, ...(evidenceReference ? { evidence_reference: evidenceReference } : {}) },
  );
}

// Phase 4.32: deterministic identity-match candidates + batch verification.
// Readiness/classification are always computed server-side; the client
// only selects medicine ids for the reviewer-confirmed batch.
export interface IdentityCandidateSummary {
  medicine_id: string;
  generic_name: string | null;
  strength_text: string | null;
  dosage_form: string | null;
  jurisdiction: string | null;
  verification_status: string | null;
  classification: string;
  ready_for_batch: boolean;
  reasons: string[];
  reference_identifier: string | null;
  source_hash: string | null;
}

export interface IdentityCandidatesResponse {
  jurisdiction: string;
  algorithm: string;
  population_total: number;
  ready_total: number;
  counts_by_classification: Record<string, number>;
  filtered_total: number;
  items: IdentityCandidateSummary[];
}

export interface IdentityCandidateDetail {
  medicine_id: string;
  generic_name: string | null;
  strength_text: string | null;
  dosage_form: string | null;
  classification: string;
  ready_for_batch: boolean;
  evidence_basis?: string;
  evidence_basis_note?: string;
  proposed_normalized_identity?: Record<string, unknown>;
  ingredients?: Array<{ name: string; strength_text: string | null; name_in_generic: boolean }>;
  audit_history?: {
    medicine_audit_log: Array<Record<string, unknown>>;
    admin_audit_logs: Array<Record<string, unknown>>;
  };
  reasons: string[];
  comparison: Record<string, unknown>;
  evidence: Record<string, unknown>;
  algorithm: string;
  medicine: Record<string, unknown>;
  sources: Array<Record<string, unknown>>;
  linked_items: Array<{
    item_id: string;
    item_type: string;
    latest_decision: string | null;
    display: Record<string, unknown> | null;
  }>;
}

export interface IdentityBatchResult {
  verified_count: number;
  skipped_count: number;
  verified: Array<{ medicine_id: string; classification: string; evidence_reference: string }>;
  skipped: Array<{ medicine_id: string; classification: string | null; reason: string }>;
  algorithm: string;
}

export function fetchIdentityCandidates(params: {
  jurisdiction?: string;
  readiness?: string;
  classification?: string;
  search?: string;
  limit?: number;
  offset?: number;
}): Promise<IdentityCandidatesResponse> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") query.set(key, String(value));
  }
  return jget(`/api/admin/review/identity-candidates?${query.toString()}`);
}

export function fetchIdentityCandidateDetail(
  medicineId: string,
): Promise<IdentityCandidateDetail> {
  return jget(`/api/admin/review/identity-candidates/${encodeURIComponent(medicineId)}`);
}

export function verifyIdentityBatch(
  medicineIds: string[],
  rationale: string,
): Promise<IdentityBatchResult> {
  return jpost("/api/admin/review/identity-verifications/batch", {
    medicine_ids: medicineIds,
    rationale,
  });
}

export function fetchSources(): Promise<SourcesResponse> {
  return jget("/api/admin/sources");
}

// Phase 4.12 R5: explicit queue sync (the ONLY sync path). dry_run
// writes nothing; backend permission `review.queue.sync` is enforced
// server-side regardless of what this client shows.
export function syncReviewQueue(payload: { dry_run: boolean; expected_count?: number }): Promise<Record<string, unknown>> {
  return jpost("/api/admin/review/sync", payload);
}

// Phase 4.12 R3: append-only licence decisions. No reviewer identity in
// the payload -- the backend derives it from the session.
export function recordLicenceDecision(
  sourceId: string,
  payload: { scope: string; decision: string; evidence_reference: string; reason: string; restrictions?: string },
): Promise<Record<string, unknown>> {
  return jpost(`/api/admin/sources/${encodeURIComponent(sourceId)}/licence-decisions`, payload);
}

// Phase 4.16: append-only licence decision history for one source
// (newest first; reviewer email + timestamp come from the server rows).
export interface LicenceDecisionEntry {
  id: string; scope: string; decision: string;
  evidence_reference: string; reason: string; restrictions?: string | null;
  reviewer_email?: string | null; decided_at?: string | null;
}

export function fetchLicenceHistory(sourceId: string): Promise<{ source_id: string; decisions: LicenceDecisionEntry[] }> {
  return jget(`/api/admin/sources/${encodeURIComponent(sourceId)}/licence-decisions`);
}

// Phase 4.12 R7: read-only staging-gate report (blockers listed).
export function fetchStagingReadiness(
  sourceId: string,
  artifactId?: string,
): Promise<Record<string, unknown>> {
  const query = artifactId ? `?artifact_id=${encodeURIComponent(artifactId)}` : "";
  return jget(`/api/admin/sources/${encodeURIComponent(sourceId)}/staging-readiness${query}`);
}

// Phase 4.12 R1: explicit artifact-to-source assignment (audited).
export function assignArtifactSource(
  artifactId: string,
  payload: { source_id: string; reason: string },
): Promise<Record<string, unknown>> {
  return jpost(`/api/admin/artifacts/${encodeURIComponent(artifactId)}/source`, payload);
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
  // Phase 4.12 R1: durable artifact-to-source association (null = unresolved).
  source_id?: string | null;
  lifecycle_status?: string;
  // Phase 4.13: replacement lineage + purpose (optional for older backends).
  replaces_artifact_id?: string | null;
  artifact_purpose?: string;
  uploaded_by?: string | null;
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

// --- Phase 4.13 user & invitation administration -------------------------------
// Invitation/resend tokens are returned by the backend exactly once for
// operator-controlled delivery. This client keeps them in component state
// only -- never localStorage, never URLs, never logs -- and never claims
// an email was sent (no mail integration exists).

export interface AdminUser {
  id: string;
  email: string;
  display_name: string | null;
  is_active: boolean;
  deactivated_at: string | null;
  last_login_at: string | null;
  password_changed_at?: string | null;
  created_at: string;
  updated_at?: string | null;
  roles: string[];
  active_session_count: number;
  last_activity_at: string | null;
}

export interface AdminUserDetail extends AdminUser {
  invitations: InvitationEntry[];
  recent_audit: AuditEntry[];
  recent_audit_total: number;
  recent_audit_limit: number;
  recent_audit_offset: number;
}

export interface InvitationEntry {
  id: string;
  email: string;
  role_names: string[];
  invited_by: string | null;
  created_at: string;
  expires_at: string;
  consumed_at: string | null;
  consumed_by: string | null;
  revoked_at: string | null;
  status: "pending" | "consumed" | "revoked" | "expired";
}

export interface AuditEntry {
  id: string;
  actor_id: string | null;
  event_type: string;
  outcome: string;
  target_type: string | null;
  target_id: string | null;
  reason: string | null;
  created_at: string;
}

async function jpatch<T>(path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (csrfToken) headers["X-CSRF-Token"] = csrfToken;
  const response = await adminFetch(path, {
    method: "PATCH",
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

export function fetchUsers(params: {
  search?: string; role?: string; status?: string; limit?: number; offset?: number;
}): Promise<{ users: AdminUser[]; total: number; limit: number; offset: number }> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) query.set(key, String(value));
  }
  return jget(`/api/admin/users?${query.toString()}`);
}

export function fetchUserDetail(
  userId: string,
  opts?: { auditLimit?: number; auditOffset?: number },
): Promise<AdminUserDetail> {
  const query = new URLSearchParams();
  if (opts?.auditLimit !== undefined) query.set("audit_limit", String(opts.auditLimit));
  if (opts?.auditOffset !== undefined) query.set("audit_offset", String(opts.auditOffset));
  const qs = query.toString();
  return jget(`/api/admin/users/${encodeURIComponent(userId)}${qs ? `?${qs}` : ""}`);
}

export function fetchRoles(): Promise<{ roles: Array<{ role: string; permissions: string[] }> }> {
  return jget("/api/admin/roles");
}

export function createInvitation(payload: { email: string; roles: string[] }): Promise<{
  invitation_token: string; expires_at: string; email: string;
}> {
  return jpost("/api/admin/auth/invitations", payload);
}

export function setUserRoles(userId: string, roles: string[]): Promise<Record<string, unknown>> {
  return jpatch(`/api/admin/users/${encodeURIComponent(userId)}/roles`, { roles });
}

export function deactivateUser(userId: string): Promise<Record<string, unknown>> {
  return jpost(`/api/admin/users/${encodeURIComponent(userId)}/deactivate`);
}

export function reactivateUser(userId: string, reason?: string): Promise<Record<string, unknown>> {
  return jpost(`/api/admin/users/${encodeURIComponent(userId)}/reactivate`, { reason: reason ?? null });
}

export function revokeUserSessions(userId: string, reason?: string): Promise<Record<string, unknown>> {
  return jpost(`/api/admin/users/${encodeURIComponent(userId)}/revoke-sessions`, { reason: reason ?? null });
}

export function updateUserProfile(userId: string, displayName: string | null): Promise<Record<string, unknown>> {
  return jpatch(`/api/admin/users/${encodeURIComponent(userId)}/profile`, { display_name: displayName });
}

export function fetchInvitations(params: {
  status?: string; limit?: number; offset?: number;
}): Promise<{ invitations: InvitationEntry[]; total: number }> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) query.set(key, String(value));
  }
  return jget(`/api/admin/invitations?${query.toString()}`);
}

export function revokeInvitation(invitationId: string): Promise<Record<string, unknown>> {
  return jpost(`/api/admin/invitations/${encodeURIComponent(invitationId)}/revoke`);
}

export function resendInvitation(invitationId: string): Promise<{
  invitation_token: string; expires_at: string; invitation_id: string; email: string;
}> {
  return jpost(`/api/admin/invitations/${encodeURIComponent(invitationId)}/resend`);
}

export function fetchAuditLogs(params: {
  event_type?: string; limit?: number; offset?: number;
}): Promise<{ audit_logs: AuditEntry[] }> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) query.set(key, String(value));
  }
  return jget(`/api/admin/audit-logs?${query.toString()}`);
}

// --- Phase 4.13 evidence & storage management ----------------------------------

export interface ArtifactOverview {
  storage_provider: string;
  access_model: string;
  bytes_basis: string;
  total: number;
  active_count: number;
  total_bytes: number;
  active_bytes: number;
  by_status: Record<string, number>;
  by_lifecycle: Record<string, number>;
  by_mime_type: Record<string, number>;
  by_jurisdiction: Record<string, number>;
  by_purpose: Record<string, number>;
  by_source: Record<string, number>;
  unresolved_source_count: number;
  pending_verification: number;
  failed_verification: number;
  pending_removal: number;
  removal_failed: number;
  tombstones: number;
  link_count: number;
  linked_artifact_count: number;
  replacements: { replaced_events: number; replaced_by_events: number };
}

export interface ArtifactEvent {
  id: string;
  artifact_id: string | null;
  actor_id: string | null;
  event_type: string;
  detail: Record<string, unknown>;
  created_at: string;
}

export function fetchArtifacts(params: {
  status?: string; source_id?: string; search?: string; jurisdiction?: string;
  mime_type?: string; purpose?: string; lifecycle_status?: string;
  limit?: number; offset?: number;
}): Promise<{ total: number; artifacts: ArtifactEntry[] }> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) query.set(key, String(value));
  }
  return jget(`/api/admin/artifacts?${query.toString()}`);
}

export function fetchArtifactOverview(): Promise<ArtifactOverview> {
  return jget("/api/admin/artifacts/overview");
}

export function fetchArtifact(artifactId: string): Promise<ArtifactEntry> {
  return jget(`/api/admin/artifacts/${encodeURIComponent(artifactId)}`);
}

export function fetchArtifactVersions(artifactId: string): Promise<{
  artifact_id: string; chain: ArtifactEntry[];
  predecessors: ArtifactEntry[]; successors: ArtifactEntry[];
}> {
  return jget(`/api/admin/artifacts/${encodeURIComponent(artifactId)}/versions`);
}

export function fetchArtifactEvents(artifactId: string): Promise<{
  artifact_id: string; events: ArtifactEvent[];
}> {
  return jget(`/api/admin/artifacts/${encodeURIComponent(artifactId)}/events?limit=100`);
}

export function inspectArtifactRemoval(artifactId: string): Promise<Record<string, unknown>> {
  return jpost(`/api/admin/artifacts/${encodeURIComponent(artifactId)}/removal/inspect`);
}

export function confirmArtifactRemoval(
  artifactId: string,
  payload: { expected_sha256: string; removal_operation_id: string; reason: string; confirmation_phrase: string },
): Promise<Record<string, unknown>> {
  return jpost(`/api/admin/artifacts/${encodeURIComponent(artifactId)}/removal/confirm`, payload);
}

// Multipart uploads go through XMLHttpRequest so progress can be shown;
// credentials + CSRF follow the same contract as fetch calls above.
function xhrUpload(
  path: string,
  form: FormData,
  onProgress?: (percent: number) => void,
): Promise<Record<string, unknown>> {
  return new Promise((resolve, reject) => {
    if (!apiConfigured) {
      reject(new Error(API_CONFIG_ERROR));
      return;
    }
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_BASE}${path}`);
    xhr.withCredentials = true;
    if (csrfToken) xhr.setRequestHeader("X-CSRF-Token", csrfToken);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) {
        onProgress(Math.round((event.loaded / event.total) * 100));
      }
    };
    xhr.onerror = () => reject(new Error("Upload failed: network error."));
    xhr.onload = () => {
      let parsed: Record<string, unknown> = {};
      try { parsed = JSON.parse(xhr.responseText) as Record<string, unknown>; } catch { parsed = {}; }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(parsed);
      } else {
        const detail = typeof parsed.detail === "string" ? parsed.detail : `Request failed (${xhr.status}).`;
        const err = new Error(detail) as Error & { status?: number };
        err.status = xhr.status;
        reject(err);
      }
    };
    xhr.send(form);
  });
}

export function uploadArtifact(
  form: FormData,
  onProgress?: (percent: number) => void,
): Promise<Record<string, unknown>> {
  return xhrUpload("/api/admin/artifacts/upload", form, onProgress);
}

export function replaceArtifact(
  artifactId: string,
  form: FormData,
  onProgress?: (percent: number) => void,
): Promise<Record<string, unknown>> {
  return xhrUpload(
    `/api/admin/artifacts/${encodeURIComponent(artifactId)}/replace`, form, onProgress,
  );
}

// --- Phase 4.23 hosted clinical evidence review --------------------------------

export interface ClinicalClaimRow {
  [key: string]: unknown;
  id: string;
  claim_type: string;
  jurisdiction: string | null;
  verification_status: string;
  claim_text_preview?: string;
  // Phase 4.24: exact-cap truncation warning flags from the backend.
  claim_text_length?: number;
  possibly_truncated?: boolean;
  // Phase 4.26 review queue: conflicting_with_verified | new_claim_type.
  queue_bucket?: string;
  has_verified_same_type?: boolean;
  medicine_generic_name?: string | null;
  medicine_country_code?: string | null;
}

export interface ClinicalClaimDetail {
  claim: Record<string, unknown> & { id: string };
  medicine_id: string;
  same_type_claims: Array<Record<string, unknown>>;
  related_claims: Array<Record<string, unknown>>;
  medicine_sources: Array<Record<string, unknown>>;
  artifact: Record<string, unknown> | null;
  licence_by_scope: Record<string, Record<string, unknown>>;
  audit_history: Array<Record<string, unknown>>;
}

export function fetchClinicalClaims(params: {
  status?: string; jurisdiction?: string; search?: string; queue?: string; limit?: number; offset?: number;
}): Promise<{ total: number; limit: number; offset: number; items: ClinicalClaimRow[] }> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) query.set(key, String(value));
  }
  return jget(`/api/admin/clinical/claims?${query.toString()}`);
}

export function fetchClinicalClaim(claimId: string): Promise<ClinicalClaimDetail> {
  return jget(`/api/admin/clinical/claims/${encodeURIComponent(claimId)}`);
}

// Phase 4.23: decision payload carries NO reviewer identity -- the
// backend derives it from the session (`review.claims.verify`).
export function submitClinicalDecision(
  claimId: string,
  payload: { decision: string; reason?: string },
): Promise<Record<string, unknown>> {
  return jpost(`/api/admin/clinical/claims/${encodeURIComponent(claimId)}/decision`, payload);
}

// Phase 4.26: hosted medicine-source verification. Separate from claim
// decisions and publisher approval; requires `sources.licence.review` +
// CSRF on the backend, and a mandatory rationale. Verifying a source
// verifies no claim and publishes nothing.
export function verifyClinicalSource(
  sourceRowId: string,
  rationale: string,
): Promise<Record<string, unknown>> {
  return jpost(`/api/admin/clinical/sources/${encodeURIComponent(sourceRowId)}/verify`, { rationale });
}

// --- Phase 4.28 hosted publication governance -----------------------------------
// Reads require `records.view`; publishing requires `review.publish` + CSRF
// on the backend. The publish payload carries NO gate state and NO publisher
// identity -- eligibility is re-derived server-side from stored rows, and
// the publisher is the session actor. This client only renders server gates.

export interface PublicationGate {
  id: string;
  status: "passed" | "blocked" | "not_applicable";
  explanation: string;
  outstanding: string[];
  references: string[];
}

export interface PublicationMedicineRow {
  [key: string]: unknown;
  id: string;
  generic_name: string;
  country_code: string | null;
  jurisdiction: string | null;
  regulatory_status: string | null;
  verification_status: string | null;
  is_published: boolean;
  eligible: boolean;
  already_published: boolean;
  super_admin_bypass: boolean;
  blocked_gate_ids: string[];
}

export interface PublicationClaimPreview {
  id: string;
  claim_type: string | null;
  jurisdiction: string | null;
  verification_status: string | null;
  is_verified: boolean;
  claim_text_preview: string;
}

export interface PublicationEligibility {
  medicine: Record<string, unknown> & { id: string };
  jurisdiction: string | null;
  eligible: boolean;
  already_published: boolean;
  super_admin_bypass: boolean;
  blocked_gate_ids: string[];
  outstanding_items: string[];
  gates: PublicationGate[];
  sources: Array<Record<string, unknown>>;
  claims: PublicationClaimPreview[];
  claims_summary: Record<string, Record<string, number>>;
  licence_by_source: Record<string, Record<string, unknown>>;
}

export function fetchPublicationMedicines(params: {
  jurisdiction?: string; verification_status?: string; published?: string;
  source_id?: string; search?: string; limit?: number; offset?: number;
}): Promise<{ total: number; limit: number; offset: number; items: PublicationMedicineRow[] }> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") query.set(key, String(value));
  }
  return jget(`/api/admin/publication/medicines?${query.toString()}`);
}

export function fetchPublicationEligibility(medicineId: string): Promise<PublicationEligibility> {
  return jget(`/api/admin/publication/medicines/${encodeURIComponent(medicineId)}/eligibility`);
}

export function publishMedicine(
  medicineId: string,
  payload: { rationale: string; jurisdiction?: string },
): Promise<Record<string, unknown>> {
  return jpost(`/api/admin/publication/medicines/${encodeURIComponent(medicineId)}/publish`, payload);
}

// --- Phase 4.49 medicine review workspace --------------------------------------
// Queue/detail/decisions over the existing domain. Read endpoints need
// records.view; writes need their named permissions + CSRF (enforced by the
// backend). Payloads carry NO reviewer identity -- the session actor is used.

export interface ReviewOverview {
  totals: {
    total: number; published: number; identity_verified: number; rejected: number;
    pending_identity: number; regulatory_approved: number; manufacturers: number;
  };
  by_jurisdiction: Array<{
    country_code: string; total: number; published: number; pending: number;
    verified: number; rejected: number; reg_approved: number;
  }>;
  by_source: Array<{ source_key: string; source_rows: number; medicines: number; verified_rows: number }>;
  claims_by_status: Array<{ verification_status: string; n: number; verified_flagged: number }>;
  brands: { medicines_with_brands: number; brand_rows: number };
  review_workload: Record<string, number>;
  regulatory_evidence?: {
    by_jurisdiction_state: Array<{ country_code: string; evidence_state: string; n: number }>;
    approval_evidence_candidates: number;
    note: string;
  };
  publication: {
    gate_prefilter_candidates: number; evaluated: number; eligible: number;
    truncated: boolean; note: string;
  };
  recent_activity: Array<Record<string, unknown>>;
}

export interface ReviewQueueRow {
  id: string;
  generic_name: string;
  manufacturer: string | null;
  strength_text: string | null;
  dosage_form: string | null;
  route_of_admin: string | null;
  country_code: string | null;
  regulatory_status: string | null;
  regulatory_evidence_state?: string | null;
  verification_status: string | null;
  is_published: boolean;
  verified_by: string | null;
  verified_at: string | null;
  updated_at: string | null;
  brands: string[];
  brand_count: number;
  ingredients: string[];
  ingredient_count: number;
  source_count: number;
  verified_source_count: number;
  distinct_source_systems: number;
  claim_count: number;
  verified_claim_count: number;
  undecided_claim_count: number;
  review_state: string;
  assignee_id: string | null;
  assignee_email: string | null;
  priority_score: number;
  priority_reasons: string[];
}

export interface MedicineReviewDetail {
  medicine: Record<string, unknown> & { id: string; generic_name: string };
  brands: Array<Record<string, unknown>>;
  ingredients: Array<Record<string, unknown>>;
  sources: Array<Record<string, unknown>>;
  claims: Array<Record<string, unknown>>;
  review_state: {
    review_state: string; assignee_id: string | null; assignee_email: string | null;
    notes: string | null; updated_by_email?: string | null;
  };
  regulatory_history: Array<Record<string, unknown>>;
  regulatory_evidence?: { state: string; signals: string[]; reasons: string[] };
  eligibility: PublicationEligibility | null;
  audit_history: {
    medicine_audit_log: Array<Record<string, unknown>>;
    admin_audit_logs: Array<Record<string, unknown>>;
  };
  related: {
    same_normalized_name: Array<Record<string, unknown>>;
    same_name_other_jurisdictions: number;
    note: string;
  };
}

export function fetchReviewOverview(): Promise<ReviewOverview> {
  return jget<ReviewOverview>("/api/admin/review/overview");
}

export function fetchReviewQueue(params: {
  jurisdiction?: string; source_id?: string; manufacturer?: string; search?: string;
  dosage_form?: string; strength?: string; verification_status?: string; regulatory_status?: string;
  published?: string; review_state?: string; assignee_id?: string; missing?: string;
  clinical?: string; has_verified_source?: string; regulatory_evidence?: string; sort?: string;
  limit?: number; offset?: number;
}): Promise<{ total: number; limit: number; offset: number; items: ReviewQueueRow[] }> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") query.set(key, String(value));
  }
  return jget(`/api/admin/review/medicines?${query.toString()}`);
}

export function fetchMedicineReviewDetail(medicineId: string): Promise<MedicineReviewDetail> {
  return jget<MedicineReviewDetail>(`/api/admin/review/medicines/${encodeURIComponent(medicineId)}`);
}

export function rejectMedicineIdentity(
  medicineId: string,
  rationale: string,
): Promise<Record<string, unknown>> {
  return jpost(`/api/admin/review/medicines/${encodeURIComponent(medicineId)}/identity-rejection`, { rationale });
}

export function setMedicineReviewState(
  medicineId: string,
  payload: { state: string; rationale?: string; assignee_id?: string },
): Promise<Record<string, unknown>> {
  return jpost(`/api/admin/review/medicines/${encodeURIComponent(medicineId)}/review-state`, payload);
}

export function bulkAssignReview(
  medicineIds: string[],
  assigneeId: string | null,
  rationale?: string,
): Promise<{
  updated_count: number; skipped_count: number; assignee_id: string | null;
  updated: Array<Record<string, unknown>>; skipped: Array<{ medicine_id: string; reason: string }>;
}> {
  return jpost("/api/admin/review/review-assignments/bulk", {
    medicine_ids: medicineIds,
    assignee_id: assigneeId,
    ...(rationale ? { rationale } : {}),
  });
}

export function recordRegulatoryVerification(
  medicineId: string,
  payload: {
    decision: string; rationale: string; authority?: string | null;
    reference_identifier?: string | null; effective_on?: string | null;
    expires_on?: string | null; evidence_reference?: string | null;
  },
): Promise<Record<string, unknown>> {
  return jpost(`/api/admin/review/medicines/${encodeURIComponent(medicineId)}/regulatory-verification`, payload);
}

export function decideMedicineSource(
  sourceRowId: string,
  payload: { decision: string; rationale: string },
): Promise<Record<string, unknown>> {
  return jpost(`/api/admin/clinical/sources/${encodeURIComponent(sourceRowId)}/decision`, payload);
}

export function bulkPublishMedicines(
  medicineIds: string[],
  rationale: string,
): Promise<{
  published_count: number; skipped_count: number;
  published: Array<Record<string, unknown>>;
  skipped: Array<{ medicine_id: string; reason: string }>;
}> {
  return jpost("/api/admin/publication/publish/batch", {
    medicine_ids: medicineIds,
    rationale,
  });
}

// --- Phase 4.51 source-data explorer -------------------------------------------
// Paginated medicine_sources observation rows (distinct from the registered
// source registry served by fetchSources). Read-only, records.view.

export interface SourceObservationRow {
  id: string;
  medicine_id: string;
  source_id: string | null;
  title: string | null;
  url: string | null;
  source_type: string | null;
  publisher: string | null;
  jurisdiction: string | null;
  licence_status: string | null;
  verification_status: string | null;
  is_verified: boolean;
  source_hash: string | null;
  source_row_hash: string | null;
  reference_identifier: string | null;
  parser_name: string | null;
  parser_version: string | null;
  extraction_run_id: string | null;
  ingestion_run_id: string | null;
  extraction_meta: Record<string, unknown> | null;
  artifact_id: string | null;
  created_at: string | null;
  generic_name: string;
  country_code: string | null;
  medicine_manufacturer: string | null;
  medicine_verification_status: string | null;
  medicine_is_published: boolean;
}

export function fetchSourceObservations(params: {
  source_id?: string; jurisdiction?: string; search?: string; manufacturer?: string;
  licence_status?: string; verification_status?: string; extraction_run_id?: string;
  evidence?: string; sort?: string; limit?: number; offset?: number;
}): Promise<{ total: number; limit: number; offset: number; items: SourceObservationRow[] }> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") query.set(key, String(value));
  }
  return jget(`/api/admin/sources/observations?${query.toString()}`);
}

// --- Phase 4.53/4.54 review automation (Super Admin-assigned) --------------------
// Triage prepares/assigns work. Bulk-decide (4.54) executes identity +
// source-evidence verification and a recorded FDA approval (US approval
// queue only) under the initiating Super Admin only.

export interface AutomationReadiness {
  totals: ReviewOverview["totals"];
  by_jurisdiction: ReviewOverview["by_jurisdiction"];
  regulatory_evidence: ReviewOverview["regulatory_evidence"];
  publication: ReviewOverview["publication"];
  claims_by_status: ReviewOverview["claims_by_status"];
  review_workload: ReviewOverview["review_workload"];
  queues: Record<string, string>;
  note: string;
}

export interface TriageResult {
  run_id: string;
  queue: string;
  queue_label: string;
  initiated_by: string;
  assignee: { id: string; email: string; assigned_now: number };
  candidate_total: number;
  scanned: number;
  assigned_count: number;
  skipped_count: number;
  assigned_medicine_ids: string[];
  skipped: Array<{ medicine_id: string; reason: string }>;
  note: string;
}

export interface PublishCandidate {
  medicine_id: string;
  generic_name: string;
  jurisdiction: string;
  eligible: boolean;
  blocked_gate_ids: string[];
  super_admin_bypass_required: boolean;
}

export interface MedicinePacket {
  medicine_id: string;
  identity: {
    generic_name: string | null;
    jurisdiction: string | null;
    verification_status: string | null;
    regulatory_status: string | null;
    is_published: boolean;
    manufacturer: string | null;
    strength_text: string | null;
    dosage_form: string | null;
  };
  regulatory_evidence: { state?: string; reasons?: string[] } | null;
  sources: Array<{ source_id: string | null; licence_status: string | null; verification_status: string | null }>;
  claims_summary: Record<string, Record<string, number>> | null;
  eligibility: { eligible: boolean; blocked_gate_ids: string[]; super_admin_bypass: boolean };
  suggested_next_steps: string[];
  note: string;
}

export function fetchAutomationReadiness(): Promise<AutomationReadiness> {
  return jget("/api/admin/automation/readiness");
}

export function runAutomationTriage(payload: {
  queue: string;
  max_assignments: number;
}): Promise<TriageResult> {
  return jpost("/api/admin/automation/triage", payload);
}

export function fetchPublishCandidates(params: {
  mode: "eligible" | "identity_only";
  limit?: number;
}): Promise<{ mode: string; scanned: number; returned: number; items: PublishCandidate[]; note: string }> {
  const query = new URLSearchParams({ mode: params.mode });
  if (params.limit) query.set("limit", String(params.limit));
  return jget(`/api/admin/automation/publish-candidates?${query.toString()}`);
}

export function fetchMedicinePacket(medicineId: string): Promise<MedicinePacket> {
  return jget(`/api/admin/automation/medicines/${encodeURIComponent(medicineId)}/packet`);
}

// --- Phase 4.54 bulk decide (Super Admin-assigned, admin-requested) --------------

export interface BulkDecidePlan {
  medicine_id: string;
  generic_name: string | null;
  jurisdiction: string | null;
  identity: string;
  source_ids_to_verify: string[];
  regulatory: string;
  regulatory_reference: string | null;
  regulatory_source_id: string | null;
  pending_claims: number;
}

export interface BulkDecidePreview {
  queue: string;
  queue_label: string;
  candidate_total: number;
  planned_records: number;
  summary: {
    identity_verify: number;
    identity_skip: number;
    sources_to_verify: number;
    regulatory_record: number;
    records_with_pending_claims: number;
  };
  skipped_human_state: number;
  plans: BulkDecidePlan[];
  note: string;
}

export interface BulkDecideRecordOutcome {
  medicine_id: string;
  generic_name: string | null;
  steps: Record<string, string | string[]>;
  source_failures?: Array<{ source_id: string; reason: string }>;
}

export interface BulkDecideResult {
  run_id: string;
  queue: string;
  queue_label: string;
  requested_by_admin: string;
  initiated_by: string;
  processed: number;
  candidate_total: number;
  counts: {
    identity_verified: number;
    sources_verified: number;
    regulatory_recorded: number;
    published: number;
  };
  publish_identity_only: boolean;
  publish_summary: { published_count?: number; skipped_count?: number; error?: string } | null;
  records: BulkDecideRecordOutcome[];
  note: string;
}

export function previewBulkDecide(payload: {
  queue: string;
  max_records: number;
}): Promise<BulkDecidePreview> {
  return jpost("/api/admin/automation/bulk-decide/preview", payload);
}

export function executeBulkDecide(payload: {
  queue: string;
  max_records: number;
  publish_identity_only: boolean;
  rationale: string;
}): Promise<BulkDecideResult> {
  return jpost("/api/admin/automation/bulk-decide/execute", payload);
}

// --- Phase 4.54 automated identity verification (Super Admin-assigned) ----------
// Deterministic batch identity verification. Reads need records.view;
// dry-run/execute/resume need review.identity.decide, CSRF and the Super
// Admin role (backend-enforced). Execute verifies identity only: it never
// verifies clinical claims, records regulatory approvals, or publishes.

export interface IdentityVerificationRun {
  id: string;
  mode: string;
  status: string;
  jurisdiction: string | null;
  batch_size: number;
  rule_set_version: string;
  algorithm_version: string;
  initiated_by_email: string;
  total_records: number;
  processed_records: number;
  counts: Record<string, number>;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface IdentityRunResult extends IdentityVerificationRun {
  processed_this_request?: number;
  resumed?: boolean;
  mode_applied?: string;
  already_completed?: boolean;
}

export interface IdentityVerificationSummary {
  tables_present: boolean;
  total_identities: number;
  by_jurisdiction_status: Array<{
    jurisdiction: string | null;
    verification_status: string;
    is_published: boolean;
    count: number;
  }>;
  pending_missing_fields: Record<string, number>;
  identities_with_permitted_source: number;
  duplicate_identity_groups: number;
  reference_coverage_by_source: Array<{
    source_id: string;
    total: number;
    stored_reference_identifier: number;
    meta_application_number: number;
    meta_setid: number;
    title_document_locator: number;
  }>;
  rule_set_version: string;
  algorithm_version: string;
  recent_runs: IdentityVerificationRun[];
}

export interface IdentityOutcomeItem {
  medicine_id: string;
  generic_name: string | null;
  outcome: string;
  classification: string | null;
  previous_status: string | null;
  new_status: string | null;
  primary_source_id: string | null;
  jurisdiction: string | null;
  reasons: string[];
  evidence_references: Array<{
    source_id?: string | null;
    source_row_id?: string | null;
    reference_identifier?: string | null;
    reference_derivation?: string | null;
  }>;
  created_at: string | null;
}

export interface IdentityRunReport {
  run_id: string;
  mode: string | null;
  status: string | null;
  jurisdiction_scope: string | null;
  rule_set_version: string | null;
  algorithm_version: string | null;
  initiated_by: string | null;
  total_records: number;
  processed_records: number;
  accounted_records: number;
  reconciliation_ok: boolean;
  complete: boolean;
  by_outcome: Record<string, number>;
  by_classification: Record<string, number>;
  by_jurisdiction: Record<string, Record<string, number>>;
  by_primary_source: Record<string, number>;
  created_at: string | null;
  finished_at: string | null;
}

export function fetchIdentityVerificationSummary(): Promise<IdentityVerificationSummary> {
  return jget("/api/admin/identity-verification/summary");
}

export function fetchIdentityVerificationRuns(limit = 10): Promise<{ runs: IdentityVerificationRun[] }> {
  return jget(`/api/admin/identity-verification/runs?limit=${limit}`);
}

export function runIdentityDryRun(payload: {
  jurisdiction?: string | null;
  batch_size: number;
  max_records: number;
  rationale: string;
}): Promise<IdentityRunResult> {
  return jpost("/api/admin/identity-verification/dry-run", payload);
}

export function runIdentityExecute(payload: {
  jurisdiction?: string | null;
  batch_size: number;
  max_records: number;
  rationale: string;
}): Promise<IdentityRunResult> {
  return jpost("/api/admin/identity-verification/execute", payload);
}

export function resumeIdentityRun(runId: string, payload: {
  batch_size: number;
  max_records: number;
  rationale: string;
}): Promise<IdentityRunResult> {
  return jpost(`/api/admin/identity-verification/runs/${encodeURIComponent(runId)}/resume`, payload);
}

export function fetchIdentityRunOutcomes(runId: string, params: {
  outcome?: string;
  classification?: string;
  jurisdiction?: string;
  search?: string;
  limit?: number;
  offset?: number;
}): Promise<{ run: IdentityVerificationRun; total: number; items: IdentityOutcomeItem[] }> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") query.set(key, String(value));
  }
  return jget(`/api/admin/identity-verification/runs/${encodeURIComponent(runId)}?${query.toString()}`);
}

export function fetchIdentityRunReport(runId: string): Promise<IdentityRunReport> {
  return jget(`/api/admin/identity-verification/runs/${encodeURIComponent(runId)}/report`);
}
