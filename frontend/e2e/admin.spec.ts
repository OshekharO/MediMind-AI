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
