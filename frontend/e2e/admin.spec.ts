// Phase 4.7 admin foundation smoke (hermetic backend has no admin DB,
// so sign-in must fail closed with an honest message — never a fake login).
import { expect, test } from "@playwright/test";

test("admin route renders sign-in and fails closed without admin backend", async ({ page }) => {
  await page.goto("/admin");
  await expect(page.getByRole("heading", { name: "Administrator sign in" })).toBeVisible();
  await expect(page.getByLabel("Email address")).toBeVisible();
  await page.getByLabel("Email address").fill("reviewer@example.org");
  await page.getByLabel("Password").fill("irrelevant-password-1");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toContainText(/not configured|Invalid email or password/);
  // Still on the sign-in screen: no authenticated shell leaked.
  await expect(page.getByRole("heading", { name: "Administrator sign in" })).toBeVisible();
});

test("public chatbot route is unaffected by the admin shell", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /MediMind/i }).first()).toBeVisible();
});

// Phase 4.13: deep admin routes render the same fail-closed sign-in when
// unauthenticated -- no dashboard shell leaks through path routing.
test("admin users deep route shows sign-in when unauthenticated", async ({ page }) => {
  await page.goto("/admin/users");
  await expect(page.getByRole("heading", { name: "Administrator sign in" })).toBeVisible();
  await expect(page.getByLabel("Email address")).toBeVisible();
});

test("admin artifacts deep route shows sign-in when unauthenticated", async ({ page }) => {
  await page.goto("/admin/artifacts");
  await expect(page.getByRole("heading", { name: "Administrator sign in" })).toBeVisible();
});

// Phase 4.14.1: manual invitation acceptance. The hermetic backend cannot
// accept invitations, so API responses are intercepted to exercise the
// frontend states deterministically; the backend matrix itself is covered
// by backend/tests/test_admin_invitation_acceptance_api.py.
const ACCEPT_GLOB = "**/api/admin/auth/accept-invitation";

async function fillAcceptForm(
  page: import("@playwright/test").Page,
  overrides: { token?: string; password?: string; confirm?: string } = {},
) {
  await page.getByLabel("Email address").fill("invitee@example.org");
  await page.getByLabel("Invitation token").fill(overrides.token ?? "one-time-token-xyz");
  await page.getByLabel("New password", { exact: true }).fill(overrides.password ?? "Reviewer-Horse-9!");
  await page.getByLabel("Confirm password", { exact: true }).fill(overrides.confirm ?? overrides.password ?? "Reviewer-Horse-9!");
}

test("login links to acceptance page and deep route renders it", async ({ page }) => {
  await page.goto("/admin");
  await page.getByRole("link", { name: /Accept an invitation/ }).click();
  await expect(page).toHaveURL(/\/admin\/accept-invitation$/);
  await expect(page.getByRole("heading", { name: "Accept Admin Invitation" })).toBeVisible();
  await expect(page.getByLabel("Invitation token")).toBeVisible();
  await expect(page.getByRole("link", { name: "Back to admin sign-in" })).toBeVisible();

  await page.goto("/admin/accept-invitation");
  await expect(page.getByRole("button", { name: "Accept Invitation" })).toBeVisible();
});

test("acceptance form validates confirm password and visibility toggles", async ({ page }) => {
  await page.goto("/admin/accept-invitation");
  await fillAcceptForm(page, { confirm: "Different-Horse-9!" });
  await page.getByRole("button", { name: "Accept Invitation" }).click();
  await expect(page.getByRole("alert")).toContainText("Passwords do not match.");

  const password = page.getByLabel("New password", { exact: true });
  await expect(password).toHaveAttribute("type", "password");
  await page.getByRole("button", { name: "Show new password" }).click();
  await expect(password).toHaveAttribute("type", "text");
  await page.getByRole("button", { name: "Hide new password" }).click();
  await expect(password).toHaveAttribute("type", "password");
});

test("acceptance surfaces backend failure classes without leaking the token", async ({ page }) => {
  await page.route(ACCEPT_GLOB, async (route) => {
    const payload = route.request().postDataJSON() as { email?: string };
    if (payload.email !== "invitee@example.org") {
      await route.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ detail: "The email address does not match this invitation." }) });
      return;
    }
    await route.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ detail: "This invitation has expired." }) });
  });
  await page.goto("/admin/accept-invitation");
  await fillAcceptForm(page);
  await page.getByRole("button", { name: "Accept Invitation" }).click();
  await expect(page.getByRole("alert")).toContainText("This invitation has expired.");
});

test("acceptance network failure shows a connection message", async ({ page }) => {
  await page.route(ACCEPT_GLOB, async (route) => {
    await route.abort();
  });
  await page.goto("/admin/accept-invitation");
  await fillAcceptForm(page);
  await page.getByRole("button", { name: "Accept Invitation" }).click();
  await expect(page.getByRole("alert")).toContainText("Could not reach the server");
});

test("successful acceptance shows role, clears token, and returns to sign-in", async ({ page }) => {
  const token = "one-time-token-success";
  await page.route(ACCEPT_GLOB, async (route) => {
    const payload = route.request().postDataJSON() as { token?: string };
    expect(payload.token).toBe(token);
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        user: { id: "00000000-0000-0000-0000-000000000001", email: "invitee@example.org", display_name: null },
        roles: ["Data Reviewer"],
        permissions: ["records.view"],
      }),
    });
  });
  await page.goto("/admin/accept-invitation");
  await fillAcceptForm(page, { token });
  await page.getByRole("button", { name: "Accept Invitation" }).click();
  await expect(page.getByText("Invitation accepted successfully")).toBeVisible();
  await expect(page.getByText(/Assigned role: Data Reviewer/)).toBeVisible();
  await expect(page.getByLabel("Invitation token")).toHaveCount(0);
  await expect(page.locator("body")).not.toContainText(token);
  await page.getByRole("link", { name: "Back to sign-in" }).click();
  await expect(page.getByRole("heading", { name: "Administrator sign in" })).toBeVisible();
});

// Phase 4.51 dataset visibility: authenticated shell exercised with
// intercepted API payloads (hermetic backend has no admin DB). The backend
// matrix is covered by backend/tests/test_phase451_admin_visibility.py.
const queueRow = {
  id: "11111111-1111-1111-1111-111111111111",
  generic_name: "Synthetic451mab",
  manufacturer: "Synthetic Labs",
  strength_text: "500 mg",
  dosage_form: "Tablet",
  route_of_admin: "Oral",
  country_code: "IN",
  regulatory_status: "unknown",
  verification_status: "pending_review",
  is_published: false,
  verified_by: null,
  verified_at: null,
  updated_at: "2026-12-15T00:00:00Z",
  brands: ["SYNTHBRAND451"],
  brand_count: 1,
  ingredients: ["synthetic451"],
  ingredient_count: 1,
  source_count: 1,
  verified_source_count: 0,
  distinct_source_systems: 1,
  claim_count: 0,
  verified_claim_count: 0,
  undecided_claim_count: 0,
  review_state: "unassigned",
  assignee_id: null,
  assignee_email: null,
  priority_score: 0,
  priority_reasons: [],
};

const detailPayload = {
  medicine: {
    id: queueRow.id,
    generic_name: queueRow.generic_name,
    normalized_name: "synthetic451mab",
    country_code: "IN",
    strength_text: "500 mg",
    strength_normalized: "500 mg",
    dosage_form: "Tablet",
    dosage_form_normalized: "tablet",
    route_of_admin: "Oral",
    route_normalized: "oral",
    manufacturer: "Synthetic Labs",
    verification_status: "pending_review",
    regulatory_status: "unknown",
    is_published: false,
  },
  brands: [{ brand_name: "SYNTHBRAND451" }],
  ingredients: [{ name: "synthetic451" }],
  sources: [{
    id: "22222222-2222-2222-2222-222222222222",
    title: "Synthetic451 source",
    source_id: "openfda_drugsfda",
    verification_status: "pending_review",
    licence_status: "permitted",
    publisher: "Synthetic Publisher",
    jurisdiction: "IN",
    url: "https://example.invalid/451",
  }],
  claims: [],
  review_state: { review_state: "unassigned", assignee_id: null, assignee_email: null, notes: null },
  regulatory_history: [],
  eligibility: null,
  audit_history: { medicine_audit_log: [], admin_audit_logs: [] },
  related: { same_normalized_name: [], same_name_other_jurisdictions: 0, note: "" },
};

async function mockDashboard(page: import("@playwright/test").Page) {
  const json = async (route: import("@playwright/test").Route, body: unknown) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });

  await page.route("**/api/admin/auth/me", async (route) => {
    await json(route, {
      user: { id: "33333333-3333-3333-3333-333333333333", email: "root@example.org", display_name: "Root" },
      roles: ["Super Admin"],
      permissions: ["records.view", "review.publish"],
      csrf_token: "test-csrf",
    });
  });
  await page.route("**/api/admin/review/summary", async (route) => {
    await json(route, {
      total_items: 596,
      pending_total: 596,
      by_type: {},
      by_type_decisions: {},
      decisions_by_value: {},
      conflicts_by_tier: {},
      unresolved_entry_count: 0,
      source_blockers: { total_sources: 33, by_usage: {}, permission_required: 0, manual_only: 0, excluded: 0 },
      recent_activity: [],
    });
  });
  await page.route("**/api/admin/review/overview", async (route) => {
    await json(route, {
      totals: { total: 15290, published: 1274, identity_verified: 1274, rejected: 0, pending_identity: 14016, regulatory_approved: 0, manufacturers: 0 },
      by_jurisdiction: [
        { country_code: "IN", total: 6301, published: 1274, pending: 5027, verified: 1274, rejected: 0, reg_approved: 0 },
        { country_code: "US", total: 8726, published: 0, pending: 8726, verified: 0, rejected: 0, reg_approved: 0 },
        { country_code: "GLOBAL", total: 963, published: 0, pending: 963, verified: 0, rejected: 0, reg_approved: 0 },
      ],
      by_source: [
        { source_key: "openfda_drugsfda", source_rows: 29511, medicines: 8726, verified_rows: 0 },
        { source_key: "who_eml_2025", source_rows: 963, medicines: 963, verified_rows: 0 },
      ],
      claims_by_status: [],
      brands: { medicines_with_brands: 1, brand_rows: 1 },
      review_workload: {},
      publication: { gate_prefilter_candidates: 0, evaluated: 0, eligible: 0, truncated: false, note: "test" },
      recent_activity: [],
    });
  });
  // Most specific routes first.
  await page.route("**/api/admin/sources/observations**", async (route) => {
    await json(route, {
      total: 1,
      limit: 25,
      offset: 0,
      items: [{
        id: "22222222-2222-2222-2222-222222222222",
        medicine_id: queueRow.id,
        source_id: "openfda_drugsfda",
        title: "Synthetic451 source",
        url: "https://example.invalid/451",
        source_type: "regulator",
        publisher: "Synthetic Publisher",
        jurisdiction: "IN",
        licence_status: "permitted",
        verification_status: "pending_review",
        is_verified: false,
        source_hash: "a".repeat(64),
        source_row_hash: "b".repeat(64),
        reference_identifier: "REF451-1",
        parser_name: "synthetic451-parser",
        parser_version: "1",
        extraction_run_id: "run451-1",
        ingestion_run_id: "ingest451-1",
        extraction_meta: { synthetic451: true },
        artifact_id: null,
        created_at: "2026-12-15T00:00:00Z",
        generic_name: queueRow.generic_name,
        country_code: "IN",
        medicine_manufacturer: "Synthetic Labs",
        medicine_verification_status: "pending_review",
        medicine_is_published: false,
      }],
    });
  });
  await page.route("**/api/admin/review/medicines**", async (route) => {
    const url = new URL(route.request().url());
    if (/\/medicines\/[^/]+$/.test(url.pathname)) {
      await json(route, detailPayload);
      return;
    }
    await json(route, { total: 15290, limit: 25, offset: 0, items: [queueRow] });
  });
  await page.route("**/api/admin/sources", async (route) => {
    await json(route, {
      sources: [{ source_id: "openfda_drugsfda", display_name: "OpenFDA Drugs@FDA" }],
      total: 1,
      eligibility_blockers: [],
      licence_blockers: [],
      unresolved_artifact_count: 0,
    });
  });
}

test("overview shows dataset totals separate from review operations", async ({ page }) => {
  await mockDashboard(page);
  await page.goto("/admin");
  await expect(page.getByRole("heading", { name: "Review overview" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Review Operations" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Dataset" })).toBeVisible();
  await expect(page.getByText("Medicine identities")).toBeVisible();
  await expect(page.locator("body")).toContainText("15290");
  await expect(page.locator("body")).toContainText("30474");
  await page.getByRole("button", { name: "Open Medicine Inventory" }).click();
  await expect(page.getByRole("heading", { name: "Medicine Inventory" })).toBeVisible();
});

test("inventory deep route, detail, and open-in-review at mobile width", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 740 });
  await mockDashboard(page);
  await page.goto("/admin/inventory");
  await expect(page.getByRole("heading", { name: "Medicine Inventory" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Synthetic451mab" })).toBeVisible();
  await page.getByRole("button", { name: "View details" }).first().click();
  await expect(page.getByRole("button", { name: "Open in Medicine Review" })).toBeVisible();
  await page.getByRole("button", { name: "Open in Medicine Review" }).click();
  await expect(page.getByRole("heading", { name: "Medicine review workspace" })).toBeVisible();
});

test("source data explorer provenance and medicine deep-link at desktop width", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await mockDashboard(page);
  await page.goto("/admin/source-data");
  await expect(page.getByRole("heading", { name: "Source Data Explorer" })).toBeVisible();
  await expect(page.getByText("Synthetic451 source").first()).toBeVisible();
  await page.getByRole("button", { name: "Provenance" }).first().click();
  await expect(page.locator("body")).toContainText("run451-1");
  await expect(page.locator("body")).toContainText("synthetic451-parser");
  await page.getByRole("button", { name: "Medicine" }).first().click();
  await expect(page.getByRole("heading", { name: "Medicine review workspace" })).toBeVisible();
});

test("inventory and source data have no horizontal overflow at 320/768/1280", async ({ page }) => {
  await mockDashboard(page);
  for (const width of [320, 768, 1280]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/admin/inventory");
    await expect(page.getByRole("heading", { name: "Medicine Inventory" })).toBeVisible();
    let overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow, `inventory overflow at ${width}px`).toBeLessThanOrEqual(1);

    await page.goto("/admin/source-data");
    await expect(page.getByRole("heading", { name: "Source Data Explorer" })).toBeVisible();
    overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow, `source-data overflow at ${width}px`).toBeLessThanOrEqual(1);
  }
});

test("admin inventory and source-data deep routes show sign-in when unauthenticated", async ({ page }) => {
  await page.goto("/admin/inventory");
  await expect(page.getByRole("heading", { name: "Administrator sign in" })).toBeVisible();
  await page.goto("/admin/source-data");
  await expect(page.getByRole("heading", { name: "Administrator sign in" })).toBeVisible();
  await page.goto("/admin/automation");
  await expect(page.getByRole("heading", { name: "Administrator sign in" })).toBeVisible();
});

// Phase 4.53: Super Admin-assigned automation view. Automation only
// assigns/prepares; the mocked triage response mirrors the audited API.
test("automation view runs Super Admin-assigned triage and lists candidates", async ({ page }) => {
  const json = async (route: import("@playwright/test").Route, body: unknown) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  let capturedQueue: string | null = null;

  await mockDashboard(page);
  await page.route("**/api/admin/automation/readiness", async (route) => {
    await json(route, {
      totals: { total: 15290, published: 1274, identity_verified: 1274, rejected: 0, pending_identity: 14016, regulatory_approved: 0, manufacturers: 0 },
      by_jurisdiction: [],
      regulatory_evidence: {
        by_jurisdiction_state: [{ country_code: "US", evidence_state: "official_approval_evidence", n: 1161 }],
        approval_evidence_candidates: 1161,
        note: "test",
      },
      publication: { gate_prefilter_candidates: 0, evaluated: 0, eligible: 0, truncated: false, note: "test" },
      claims_by_status: [{ verification_status: "pending_review", n: 35, verified_flagged: 0 }],
      review_workload: { unassigned: 14016 },
      queues: { us_approval: "US approval-evidence candidates", us_conflicting: "US conflicting-evidence candidates (adjudication first)" },
      note: "Super Admin-assigned automation; automation never verifies, approves or publishes.",
    });
  });
  await page.route("**/api/admin/automation/triage", async (route) => {
    const payload = route.request().postDataJSON() as { queue?: string };
    capturedQueue = payload.queue ?? null;
    await json(route, {
      run_id: "run453abc",
      queue: "us_approval",
      queue_label: "US approval-evidence candidates",
      initiated_by: "root@example.org",
      assignee: { id: "44444444-4444-4444-4444-444444444444", email: "data@example.org", assigned_now: 0 },
      candidate_total: 1161,
      scanned: 25,
      assigned_count: 2,
      skipped_count: 0,
      assigned_medicine_ids: ["11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"],
      skipped: [],
      note: "Super Admin-assigned automation; automation never verifies, approves or publishes.",
    });
  });
  await page.route("**/api/admin/automation/publish-candidates**", async (route) => {
    await json(route, {
      mode: "eligible",
      scanned: 1,
      returned: 1,
      items: [{
        medicine_id: "11111111-1111-1111-1111-111111111111",
        generic_name: "Synthetic453mab",
        jurisdiction: "GB",
        eligible: true,
        blocked_gate_ids: [],
        super_admin_bypass_required: false,
      }],
      note: "Super Admin-assigned automation; automation never verifies, approves or publishes.",
    });
  });

  await page.goto("/admin/automation");
  await expect(page.getByRole("heading", { name: "Review Automation" })).toBeVisible();
  await expect(page.locator("body")).toContainText("Super Admin-assigned automation");
  await expect(page.locator("body")).toContainText("official_approval_evidence");

  await page.getByRole("button", { name: "Run triage assignment" }).click();
  await expect(page.locator("body")).toContainText("run453abc");
  await expect(page.locator("body")).toContainText("data@example.org");
  expect(capturedQueue).toBe("us_approval");

  await page.getByRole("button", { name: "Load candidates" }).click();
  await expect(page.locator("body")).toContainText("Synthetic453mab");
  await expect(page.locator("body")).toContainText("gate-eligible");
  await expect(page.getByRole("button", { name: "Open Publication" })).toBeVisible();
});

// Phase 4.54: bulk-decide preview writes nothing; execution is stamped
// "Bulk automation requested by admin ..." with the initiating Super Admin.
test("bulk decide previews then executes with admin attribution", async ({ page }) => {
  const json = async (route: import("@playwright/test").Route, body: unknown) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  let capturedExecute: {
    queue?: string;
    max_records?: number;
    publish_identity_only?: boolean;
    rationale?: string;
  } | null = null;

  await mockDashboard(page);
  await page.route("**/api/admin/automation/readiness", async (route) => {
    await json(route, {
      totals: { total: 15290, published: 1274, identity_verified: 1274, rejected: 0, pending_identity: 14016, regulatory_approved: 0, manufacturers: 0 },
      by_jurisdiction: [],
      regulatory_evidence: null,
      publication: null,
      claims_by_status: [],
      review_workload: { unassigned: 14016 },
      queues: { us_approval: "US approval-evidence candidates" },
      note: "Super Admin-assigned automation.",
    });
  });
  await page.route("**/api/admin/automation/bulk-decide/preview", async (route) => {
    await json(route, {
      queue: "us_approval",
      queue_label: "US approval-evidence candidates",
      candidate_total: 1161,
      planned_records: 1,
      summary: {
        identity_verify: 1,
        identity_skip: 0,
        sources_to_verify: 1,
        regulatory_record: 1,
        records_with_pending_claims: 1,
      },
      skipped_human_state: 0,
      plans: [{
        medicine_id: "44444444-4444-4444-4444-444444444444",
        generic_name: "Synthetic454mab",
        jurisdiction: "US",
        identity: "verify",
        source_ids_to_verify: ["55555555-5555-5555-5555-555555555555"],
        regulatory: "record_approved:NDA454000",
        regulatory_reference: "NDA454000",
        regulatory_source_id: "55555555-5555-5555-5555-555555555555",
        pending_claims: 1,
      }],
      note: "Preview writes nothing.",
    });
  });
  await page.route("**/api/admin/automation/bulk-decide/execute", async (route) => {
    capturedExecute = route.request().postDataJSON() as typeof capturedExecute;
    await json(route, {
      run_id: "run454abc123",
      queue: "us_approval",
      queue_label: "US approval-evidence candidates",
      requested_by_admin: "root@example.org",
      initiated_by: "root@example.org",
      processed: 1,
      candidate_total: 1161,
      counts: { identity_verified: 1, sources_verified: 1, regulatory_recorded: 1, published: 1 },
      publish_identity_only: true,
      publish_summary: { published_count: 1, skipped_count: 0 },
      records: [{
        medicine_id: "44444444-4444-4444-4444-444444444444",
        generic_name: "Synthetic454mab",
        steps: {
          identity: "verified",
          sources_verified: ["55555555-5555-5555-5555-555555555555"],
          regulatory: "recorded_approved:NDA454000",
          pending_claims_untouched: "1",
          publish: "published_identity_only",
        },
      }],
      note: "Every executed decision records the initiating admin.",
    });
  });

  await page.goto("/admin/automation");
  await expect(page.getByRole("heading", { name: "Review Automation" })).toBeVisible();
  await expect(page.locator("body")).toContainText("Bulk decide (Super Admin-requested automation)");

  await page.getByLabel(/Queue/, { exact: false }).last().selectOption("us_approval");
  await page.getByLabel(/Rationale/).fill("Synthetic454 admin-requested automation validation run.");
  await page.getByRole("button", { name: "Preview plan (writes nothing)" }).click();
  await expect(page.locator("body")).toContainText("Preview · US approval-evidence candidates");
  await expect(page.locator("body")).toContainText("Synthetic454mab");
  await expect(page.locator("body")).toContainText("record_approved:NDA454000");

  await page.getByLabel(/also publish identity-only/).check();
  await page.getByRole("button", { name: "Execute bulk decide" }).click();
  await expect(page.locator("body")).toContainText("run454abc123");
  await expect(page.locator("body")).toContainText("requested by admin root@example.org");
  await expect(page.locator("body")).toContainText("published_identity_only");
  expect(capturedExecute?.queue).toBe("us_approval");
  expect(capturedExecute?.publish_identity_only).toBe(true);
  expect((capturedExecute?.rationale ?? "").length).toBeGreaterThanOrEqual(10);
});

// Role assignment uses a single-select dropdown (not a checkbox list);
// the submitted invitation still carries a one-element roles array.
test("invite role is a dropdown submitting a single role", async ({ page }) => {
  const json = async (route: import("@playwright/test").Route, body: unknown) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  const roleNames = [
    "Auditor", "Automation Acquisition", "Automation Evidence", "Automation Extraction",
    "Automation Matching", "Automation QA", "Clinical Reviewer", "Data Reviewer",
    "Publisher", "Super Admin",
  ];
  let captured: { email?: string; roles?: string[] } | null = null;

  await page.route("**/api/admin/auth/me", async (route) => {
    await json(route, {
      user: { id: "33333333-3333-3333-3333-333333333333", email: "root@example.org", display_name: "Root" },
      roles: ["Super Admin"],
      permissions: ["records.view", "admin.users.manage"],
      csrf_token: "test-csrf",
    });
  });
  await page.route("**/api/admin/auth/invitations", async (route) => {
    captured = route.request().postDataJSON() as { email?: string; roles?: string[] };
    await json(route, {
      invitation_token: "one-time-token-dropdown",
      expires_at: "2026-12-16T00:00:00Z",
      email: "invitee@example.org",
    });
  });
  await page.route("**/api/admin/roles", async (route) => {
    await json(route, { roles: roleNames.map((role) => ({ role, permissions: [] })) });
  });
  await page.route("**/api/admin/invitations**", async (route) => {
    await json(route, { invitations: [], total: 0 });
  });
  await page.route("**/api/admin/users**", async (route) => {
    await json(route, { users: [], total: 0, limit: 20, offset: 0 });
  });

  await page.goto("/admin/users");
  await expect(page.getByRole("heading", { name: "Invite administrator" })).toBeVisible();
  const roleSelect = page.getByLabel("Invite role");
  await expect(roleSelect).toBeVisible();
  await expect(roleSelect.locator("option")).toHaveCount(roleNames.length + 1);
  await expect(page.getByRole("checkbox", { name: "Data Reviewer" })).toHaveCount(0);
  // Create stays disabled until a role is chosen.
  await expect(page.getByRole("button", { name: "Create invitation" })).toBeDisabled();

  await page.getByLabel("Email", { exact: true }).fill("invitee@example.org");
  await roleSelect.selectOption("Data Reviewer");
  await expect(page.getByRole("button", { name: "Create invitation" })).toBeEnabled();
  await page.getByRole("button", { name: "Create invitation" }).click();

  await expect(page.locator("body")).toContainText("Assigned role: Data Reviewer");
  expect(captured).not.toBeNull();
  expect(captured!.roles).toEqual(["Data Reviewer"]);
  expect(captured!.email).toBe("invitee@example.org");
});
