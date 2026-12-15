// Phase 4.49 medicine review workspace (hermetic frontend states).
// The hermetic backend has no admin DB, so the authenticated Super Admin
// session and workspace payloads are intercepted deterministically — the
// same pattern as the invitation-acceptance specs. Backend authorization,
// gates and audit behaviour are covered by backend/tests/
// test_phase449_review_workspace.py. Nothing here touches real data.
import { expect, test } from "@playwright/test";

const ME = {
  user: { id: "00000000-0000-0000-0000-0000000000aa", email: "owner@example.org", display_name: "Owner" },
  roles: ["Super Admin"],
  permissions: [
    "records.view", "evidence.view", "review.identity.decide",
    "review.regulatory.verify", "review.publish", "sources.licence.review",
  ],
  csrf_token: "csrf-test-token",
};

const OVERVIEW = {
  totals: { total: 3, published: 1, identity_verified: 1, rejected: 0, pending_identity: 2, regulatory_approved: 0, manufacturers: 2 },
  by_jurisdiction: [],
  by_source: [],
  claims_by_status: [],
  brands: { medicines_with_brands: 1, brand_rows: 2 },
  review_workload: { unassigned: 2, in_review: 0, needs_evidence: 0 },
  publication: { gate_prefilter_candidates: 0, evaluated: 0, eligible: 0, truncated: false, note: "test" },
  recent_activity: [],
};

const ROW = {
  id: "00000000-0000-0000-0000-0000000000bb",
  generic_name: "Syntheticcillin",
  manufacturer: "Synthetic Labs",
  strength_text: "500 mg",
  dosage_form: "Tablet",
  route_of_admin: "oral",
  country_code: "IN",
  regulatory_status: "unknown",
  verification_status: "pending_review",
  is_published: false,
  verified_by: null,
  verified_at: null,
  updated_at: "2026-12-15T00:00:00Z",
  brands: ["SYNTHBRAND"],
  brand_count: 1,
  ingredients: ["syntheticcillin"],
  ingredient_count: 1,
  source_count: 2,
  verified_source_count: 0,
  distinct_source_systems: 1,
  distinct_source_types: 1,
  claim_count: 0,
  verified_claim_count: 0,
  undecided_claim_count: 0,
  review_state: "unassigned",
  assignee_id: null,
  assignee_email: null,
  priority_score: 7,
  priority_reasons: ["strength recorded"],
};

const DETAIL = {
  medicine: {
    id: ROW.id, generic_name: "Syntheticcillin", normalized_name: "syntheticcillin",
    manufacturer: "Synthetic Labs", strength_text: "500 mg", strength_normalized: "500 mg",
    dosage_form: "Tablet", dosage_form_normalized: "tablet", route_of_admin: "oral",
    route_normalized: "oral", country_code: "IN", regulatory_status: "unknown",
    verification_status: "pending_review", is_published: false, verified_by: null, verified_at: null,
  },
  brands: [{ brand_name: "SYNTHBRAND" }],
  ingredients: [{ name: "syntheticcillin", strength_text: "500 mg" }],
  sources: [],
  claims: [],
  review_state: { review_state: "unassigned", assignee_id: null, assignee_email: null, notes: null },
  regulatory_history: [],
  eligibility: {
    medicine: { id: ROW.id }, jurisdiction: "IN", eligible: false, already_published: false,
    super_admin_bypass: true, blocked_gate_ids: ["medicine_identity"],
    outstanding_items: ["medicine verification_status is pending_review, not verified"],
    gates: [{
      id: "medicine_identity", status: "blocked",
      explanation: "Medicine identity is not verified.",
      outstanding: [], references: [],
    }],
    sources: [], claims: [], claims_summary: {}, licence_by_source: {},
  },
  audit_history: { medicine_audit_log: [], admin_audit_logs: [] },
  related: { same_normalized_name: [], same_name_other_jurisdictions: 0, note: "candidates only" },
};

async function mockSession(page: import("@playwright/test").Page) {
  await page.route("**/api/admin/auth/me", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(ME) }));
  await page.route("**/api/admin/review/overview", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(OVERVIEW) }));
  await page.route("**/api/admin/sources", (route) =>
    route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify({ sources: [], total: 0, eligibility_blockers: [], licence_blockers: [], unresolved_artifact_count: 0 }),
    }));
  await page.route("**/api/admin/review/medicines**", (route) => {
    const url = route.request().url();
    if (url.includes(`/medicines/${ROW.id}`)) {
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(DETAIL) });
    }
    return route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify({ total: 1, limit: 25, offset: 0, items: [ROW] }),
    });
  });
}

test("medicine review deep route shows sign-in when unauthenticated", async ({ page }) => {
  await page.goto("/admin/review");
  await expect(page.getByRole("heading", { name: "Administrator sign in" })).toBeVisible();
});

test("workspace renders queue, filters and detail for a Super Admin session", async ({ page }) => {
  await mockSession(page);
  await page.goto("/admin/review");
  await expect(page.getByRole("heading", { name: "Medicine review workspace" })).toBeVisible();
  await expect(page.getByText("Medicine identities")).toBeVisible();
  await expect(page.getByLabel("Jurisdiction")).toBeVisible();
  await expect(page.getByLabel("Missing evidence")).toBeVisible();
  await expect(page.getByText("Syntheticcillin").first()).toBeVisible();

  await page.getByRole("button", { name: "Review", exact: true }).first().click();
  await expect(page.getByText("A · Medicine identity (original vs normalized)")).toBeVisible();
  await expect(page.getByText("4 · Publication eligibility")).toBeVisible();
  await expect(page.getByText("blocked: medicine_identity")).toBeVisible();
  await expect(page.getByRole("button", { name: "Record regulatory decision" })).toBeVisible();
});

test("bulk selection opens a confirmation dialog and Escape cancels it", async ({ page }) => {
  await mockSession(page);
  await page.goto("/admin/review");
  await expect(page.getByRole("heading", { name: "Medicine review workspace" })).toBeVisible();
  await page.getByLabel("Select Syntheticcillin").first().check();
  await expect(page.getByText("1 selected")).toBeVisible();
  await page.getByRole("button", { name: "Bulk publish…" }).click();
  await expect(page.getByRole("dialog", { name: "Bulk publish selected records" })).toBeVisible();
  await expect(page.getByText(/re-checked against every publication gate/)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("mobile viewport shows record cards with 44px review targets", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockSession(page);
  await page.goto("/admin/review");
  await expect(page.getByRole("heading", { name: "Medicine review workspace" })).toBeVisible();
  const reviewButton = page.getByRole("button", { name: "Review record" });
  await expect(reviewButton).toBeVisible();
  const box = await reviewButton.boundingBox();
  expect(box).not.toBeNull();
  expect(box!.height).toBeGreaterThanOrEqual(44);
  await expect(page.locator("body")).not.toHaveCSS("overflow-x", "hidden");
});

// Phase 4.50: tablet and desktop widths use the table layout, not cards.
test("tablet and desktop widths show the queue table, not mobile cards", async ({ page }) => {
  await mockSession(page);
  for (const width of [768, 1280]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/admin/review");
    await expect(page.getByRole("heading", { name: "Medicine review workspace" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Review", exact: true }).first()).toBeVisible();
    await expect(page.getByRole("button", { name: "Review record" })).toHaveCount(0);
    await expect(page.getByLabel("Regulatory evidence")).toBeVisible();
  }
});
