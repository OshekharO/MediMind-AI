// Phase 4.54 automated identity verification workspace (hermetic states).
// The hermetic backend has no admin DB, so the authenticated Super Admin
// session and identity-verification payloads are intercepted
// deterministically. Backend authorization, dry-run/execute semantics
// and audit behaviour are covered by backend/tests/
// test_phase454_identity_verification.py. Nothing here touches real data.
import { expect, test } from "@playwright/test";

const ME = {
  user: { id: "00000000-0000-0000-0000-0000000000aa", email: "owner@example.org", display_name: "Owner" },
  roles: ["Super Admin"],
  permissions: ["records.view", "review.identity.decide"],
  csrf_token: "csrf-test-token",
};

const RUN_ID = "00000000-0000-0000-0000-0000000000cd";

const RUN = {
  id: RUN_ID,
  mode: "dry_run",
  status: "running",
  jurisdiction: "US",
  batch_size: 200,
  rule_set_version: "identity-rules 1.1.0",
  algorithm_version: "identity-v1",
  initiated_by_email: "owner@example.org",
  total_records: 2,
  processed_records: 1,
  counts: { auto_verified: 1 },
  created_at: "2026-12-15T00:00:00Z",
  started_at: "2026-12-15T00:00:00Z",
  finished_at: null,
};

const SUMMARY = {
  tables_present: true,
  total_identities: 3,
  by_jurisdiction_status: [
    { jurisdiction: "US", verification_status: "pending_review", is_published: false, count: 2 },
    { jurisdiction: "US", verification_status: "verified", is_published: true, count: 1 },
  ],
  pending_missing_fields: { no_strength: 0, no_form: 1, no_manufacturer: 0 },
  identities_with_permitted_source: 3,
  duplicate_identity_groups: 0,
  reference_coverage_by_source: [
    {
      source_id: "openfda_drugsfda", total: 4, stored_reference_identifier: 1,
      meta_application_number: 2, meta_setid: 0, title_document_locator: 1,
    },
  ],
  rule_set_version: "identity-rules 1.1.0",
  algorithm_version: "identity-v1",
  recent_runs: [RUN],
};

const REPORT = {
  run_id: RUN_ID,
  mode: "dry_run",
  status: "running",
  jurisdiction_scope: "US",
  rule_set_version: "identity-rules 1.1.0",
  algorithm_version: "identity-v1",
  initiated_by: "owner@example.org",
  total_records: 2,
  processed_records: 1,
  accounted_records: 1,
  reconciliation_ok: true,
  complete: false,
  by_outcome: { auto_verified: 1 },
  by_classification: { exact_corroboration: 1 },
  by_jurisdiction: { US: { auto_verified: 1 } },
  by_primary_source: { openfda_drugsfda: 1 },
  created_at: RUN.created_at,
  finished_at: null,
};

const OUTCOME = {
  medicine_id: "00000000-0000-0000-0000-0000000000bb",
  generic_name: "Syntheticcillin",
  outcome: "auto_verified",
  classification: "exact_corroboration",
  previous_status: "pending_review",
  new_status: "pending_review",
  primary_source_id: "openfda_drugsfda",
  jurisdiction: "US",
  reasons: ["Generic name, strength and dosage form corroborated by the primary source row."],
  evidence_references: [{
    source_id: "openfda_drugsfda",
    source_row_id: "00000000-0000-0000-0000-0000000000ee",
    reference_identifier: "NDA000001|001",
    reference_derivation: "extraction_meta:application_number+product_number",
  }],
  created_at: "2026-12-15T00:00:00Z",
};

async function mockSession(page: import("@playwright/test").Page) {
  await page.route("**/api/admin/auth/me", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(ME) }));
  await page.route("**/api/admin/identity-verification/**", async (route) => {
    const url = route.request().url();
    const reply = (body: unknown) => route.fulfill({
      status: 200, contentType: "application/json", body: JSON.stringify(body),
    });
    if (url.endsWith("/summary")) return reply(SUMMARY);
    if (url.includes("/report")) return reply(REPORT);
    if (route.request().method() === "POST") {
      return reply({ ...RUN, processed_this_request: 1, resumed: false, mode_applied: "dry_run" });
    }
    if (url.includes(`/runs/${RUN_ID}`)) return reply({ run: RUN, total: 1, items: [OUTCOME] });
    return reply({ runs: [RUN] });
  });
}

test("automated identity verification route renders summary, run outcomes and dry-run result", async ({ page }) => {
  await mockSession(page);
  await page.goto("/admin/identity-verification");

  await expect(page.getByRole("heading", { name: "Automated Identity Verification" })).toBeVisible();
  await expect(page.getByText("Reference identifier coverage by source family")).toBeVisible();
  await expect(page.getByText("openfda_drugsfda")).toBeVisible();

  await page.getByRole("button", { name: RUN_ID.slice(0, 8) }).click();
  await expect(page.getByText("Syntheticcillin")).toBeVisible();
  await expect(page.getByText(/NDA000001\|001/)).toBeVisible();
  await expect(page.getByText(/reconciliation OK/)).toBeVisible();

  await page.getByLabel(/Rationale/).fill("Synthetic Phase 4.54 hermetic dry-run check.");
  await page.getByRole("button", { name: /Dry-run/ }).click();
  await expect(page.getByText(/processed 1 of 2 record\(s\) in scope/)).toBeVisible();

  await page.screenshot({ path: "test-results/identity-verification.png", fullPage: true });
});

test("automated identity verification route shows sign-in when unauthenticated", async ({ page }) => {
  await page.goto("/admin/identity-verification");
  await expect(page.getByRole("heading", { name: "Administrator sign in" })).toBeVisible();
});
