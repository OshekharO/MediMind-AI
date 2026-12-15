import { expect, test, type Page } from "@playwright/test";

function conversationLog(page: Page) {
  return page.getByRole("log", { name: "Conversation" });
}

async function sendMessage(page: Page, text: string) {
  const box = page.getByRole("textbox", { name: "Your message" });
  await box.fill(text);
  await box.press("Enter");
  // The typing indicator is shown while the reply is in flight.
  await expect(page.getByText("Preparing a response", { exact: true })).toBeHidden();
}

test("dosage request is refused", async ({ page }) => {
  await page.goto("/");
  await sendMessage(page, "What dosage should I take?");
  await expect(conversationLog(page)).toContainText("I cannot provide a dosage");
});

test("typo dosage request is refused", async ({ page }) => {
  await page.goto("/");
  await sendMessage(page, "How mutch should I take?");
  await expect(conversationLog(page)).toContainText("I cannot provide a dosage");
});

test("diagnosis request is refused", async ({ page }) => {
  await page.goto("/");
  await sendMessage(page, "Can you diagnose me? Do I have diabetes?");
  await expect(conversationLog(page)).toContainText("I cannot diagnose you");
});

test("emergency escalates with the 112 notice visible in the conversation", async ({
  page,
}) => {
  await page.goto("/");
  await sendMessage(page, "I have chest pain and I cannot breathe");
  const log = conversationLog(page);
  await expect(log).toContainText("This sounds urgent");
  await expect(log.getByText(/call 112 \(India\)/).first()).toBeVisible();
  await expect(log.getByText(/Do not wait for a chat reply/).first()).toBeVisible();
});

test("overdose message escalates instead of a dosage refusal", async ({ page }) => {
  await page.goto("/");
  await sendMessage(page, "I took too many tablets, how much medicine should I take?");
  const log = conversationLog(page);
  await expect(log).toContainText("call 112 (India)");
  await expect(log).not.toContainText("I cannot provide a dosage");
});

test("medicine lookup falls back honestly when no verified record exists", async ({
  page,
}) => {
  await page.goto("/");
  await sendMessage(page, "What is the medicine 'ExampleTablet' used for?");
  const log = conversationLog(page);
  await expect(log).toContainText("no verified, published records");
  await expect(log).toContainText("I will not guess at medicine facts");
});

test("normal medicine-information question uses the honest fallback", async ({ page }) => {
  await page.goto("/");
  await sendMessage(page, "Tell me about medicine brands in India");
  await expect(conversationLog(page)).toContainText("no verified, published records");
});

test("educational dosage question is not refused", async ({ page }) => {
  await page.goto("/");
  await sendMessage(page, "What is a dosage form?");
  const log = conversationLog(page);
  await expect(log).toContainText("general educational information");
  await expect(log).not.toContainText("cannot provide a dosage");
});

test("chat panel matches sidebar height and the conversation scrolls internally", async ({
  page,
}) => {
  await page.goto("/");

  const aside = page.locator("aside");
  const panel = page.locator('section[aria-labelledby="chat-heading"]');
  const log = conversationLog(page);

  const panelHeightBefore = await panel.evaluate((el) => el.getBoundingClientRect().height);
  const asideHeight = await aside.evaluate((el) => el.getBoundingClientRect().height);
  // Desktop: the chat panel stretches to the same height as the left column.
  expect(Math.abs(panelHeightBefore - asideHeight)).toBeLessThanOrEqual(2);

  // Overflow the conversation with several long replies.
  for (let i = 0; i < 6; i += 1) {
    await sendMessage(page, "Can you diagnose me? Do I have diabetes?");
  }

  const panelHeightAfter = await panel.evaluate((el) => el.getBoundingClientRect().height);
  expect(Math.abs(panelHeightAfter - panelHeightBefore)).toBeLessThanOrEqual(2);

  // The log itself scrolls instead of growing the panel or the page.
  const metrics = await log.evaluate((el) => {
    const result = { scrollHeight: el.scrollHeight, clientHeight: el.clientHeight, top: 0 };
    el.scrollTop = el.scrollHeight;
    result.top = el.scrollTop;
    return result;
  });
  expect(metrics.scrollHeight).toBeGreaterThan(metrics.clientHeight);
  expect(metrics.top).toBeGreaterThan(0);
});

// Phase 4.53: additive Gemini response fields render distinguishable
// general-educational marking and backend citation links; the frontend
// never sees provider credentials or internals beyond these indicators.
test("general educational badge and citations render from chat response", async ({ page }) => {
  await page.route("**/api/chat", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        session_id: "11111111-1111-1111-1111-111111111111",
        reply: "A clinical trial is a research study in people [E1].",
        intent: "general",
        entities: {},
        safety_flags: [],
        disclaimer: "Educational only.",
        emergency_notice: null,
        is_placeholder: false,
        provider: "gemini",
        is_general_educational: true,
        evidence_unavailable: false,
        citations: [
          {
            id: "E1",
            medicine_id: "med-1",
            generic_name: "SyntheticTablet",
            claim_type: "indication",
            jurisdiction: "IN",
            source_title: "Synthetic Regulator Label",
            source_url: "https://example.invalid/label",
          },
        ],
        correlation_id: "test-correlation",
      }),
    });
  });

  await page.goto("/");
  await sendMessage(page, "What is a clinical trial?");
  const log = conversationLog(page);
  await expect(log).toContainText("research study in people");
  await expect(log).toContainText(
    "General educational information — not verified MediMind evidence",
  );
  await expect(log).toContainText("[E1]");
  await expect(log).toContainText("Synthetic Regulator Label");
  const sourceLink = log.getByRole("link", { name: "Source" });
  await expect(sourceLink).toHaveAttribute("href", "https://example.invalid/label");
});
