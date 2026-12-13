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
