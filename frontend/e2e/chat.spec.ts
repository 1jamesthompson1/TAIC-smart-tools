import { expect, test } from "@playwright/test";

test("chat sends a message and renders the streamed response", async ({ page }) => {
  const errors: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(message.text());
  });
  page.on("pageerror", (error) => errors.push(String(error)));

  await page.goto("/chat");
  const composer = page.locator("textarea").first();
  await composer.fill("Hello from the E2E test");
  await page.getByRole("button", { name: /send/i }).first().click();

  await expect(page.locator(".chat-message.assistant").last()).toContainText("Mock response");
  expect(errors).toEqual([]);
});

test("composer remains usable while the agent is running", async ({ page }) => {
  await page.goto("/chat");
  const composer = page.locator("textarea").first();
  await composer.fill("SLOW request");
  await page.getByRole("button", { name: /send/i }).first().click();

  await expect(page.getByRole("button", { name: /steer/i })).toBeVisible();
  await expect(page.getByRole("button", { name: /stop/i })).toBeVisible();
  await expect(composer).toBeEnabled();
  await expect(page.getByText("Assistant is working…")).toBeVisible();

  await page.getByRole("button", { name: /stop/i }).click();
  await expect(page.getByRole("button", { name: /stop/i })).toBeHidden();
});

test("user messages expose the edit/undo control", async ({ page }) => {
  await page.goto("/chat");
  const composer = page.locator("textarea").first();
  await composer.fill("A message to edit");
  await page.getByRole("button", { name: /send/i }).first().click();
  await expect(page.locator(".chat-message.assistant").last()).toContainText("Mock response");

  await expect(page.getByRole("button", { name: /edit \/ undo/i })).toBeVisible();
  await page.getByRole("button", { name: /edit \/ undo/i }).click();
  await expect(page.getByRole("button", { name: /save/i })).toBeVisible();
});

test("docs link opens the normal documentation site", async ({ page }) => {
  await page.goto("/chat");
  const docs = page.getByRole("link", { name: /docs/i }).first();
  await expect(docs).toHaveAttribute("href", "/documentation/");
  await expect(docs).toHaveAttribute("target", "_blank");

  const docsPage = await page.context().newPage();
  await docsPage.goto("/documentation/");
  await expect(docsPage).toHaveTitle(/TAIC Smart Tools Documentation/);
});


test("steering sends a new message while the agent is running", async ({ page, request }) => {
  await page.goto("/chat");
  const composer = page.locator("textarea").first();
  await composer.fill("SLOW request");
  await page.getByRole("button", { name: /^send$/i }).first().click();

  await page.getByRole("button", { name: /steer/i }).waitFor({ state: "visible" });
  await composer.fill("Steer correction");
  await page.getByRole("button", { name: /steer/i }).click();

  await expect(page.locator(".chat-message.user.pending")).toContainText(
    "Steer correction",
  );

  await expect
    .poll(async () => {
      const response = await request.get("/api/test-state");
      const body = (await response.json()) as {
        requests: Array<{ text: string }>;
      };
      return body.requests.some((item) => item.text.includes("Steer correction"));
    })
    .toBe(true);
});


test("knowledge search renders results and summary cards", async ({ page, request }) => {
  await page.goto("/search");
  await page.locator(".search-query").fill("engine failure");
  await page.getByLabel("Location").fill("Wellington");
  await page.getByLabel("Occurrence type").fill("engine failure");
  await page.getByLabel("Fatalities min").fill("1");
  await page.getByLabel("Fatalities max").fill("3");
  await page.getByLabel("Entire reports").check();
  await page.getByRole("button", { name: /^search$/i }).click();

  await expect(page.locator(".results-table")).toContainText("TAIC_a_2024_001");
  await expect(
    page.locator(".results-table a", { hasText: "TAIC_a_2024_001" }),
  ).toHaveAttribute("href", "https://www.taic.org.nz/inquiry/ao-2024-001");
  await expect(page.locator(".summary-card").first()).toContainText("Document type");

  const stateResponse = await request.get("/api/test-state");
  const stateBody = (await stateResponse.json()) as {
    searchRequests: Array<Record<string, unknown>>;
  };
  expect(stateBody.searchRequests.at(-1)).toMatchObject({
    location: "Wellington",
    occurrence_types: ["engine failure"],
    fatalities_min: 1,
    fatalities_max: 3,
    entire_reports: true,
  });
});

test("admin overview renders for an allowlisted admin", async ({ page }) => {
  await page.goto("/admin");
  await expect(page.getByText("Operations console")).toBeVisible();
  await expect(page.getByRole("link", { name: /conversations/i })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Recent searches" })).toBeVisible();
  await expect(page.getByText("engine failure").first()).toBeVisible();
  await expect(page.getByLabel("Include dev account")).not.toBeChecked();
  await page.goto("/admin/conversations");
  const table = page.locator("table");
  await expect(table).toContainText("Helicopter engine failures");
  await expect(table).toContainText("test");
  await expect(table).toContainText("e2e");
  await expect(table).toContainText("production");
  await expect(table).toContainText("1.0.0");
  await expect(
    table.getByRole("link", { name: "1.0.0" }),
  ).toHaveAttribute(
    "href",
    "https://github.com/1jamesthompson1/TAIC-smart-tools/releases/tag/v1.0.0",
  );
  await expect(page.getByLabel("Include dev account")).not.toBeChecked();
});

test("editing a user message replaces it instead of appending", async ({ page, request }) => {
  await page.goto("/chat");
  const composer = page.locator("textarea").first();
  await composer.fill("Original message");
  await page.getByRole("button", { name: /^send$/i }).first().click();
  await expect(page.locator(".chat-message.assistant").last()).toContainText("Mock response");

  await page.getByRole("button", { name: /edit \/ undo/i }).click();
  const editComposer = page.locator(".taic-composer.edit textarea");
  await editComposer.fill("Edited message");
  await editComposer.press("Enter");

  await expect(page.locator(".chat-message.user")).toHaveCount(1);
  await expect(page.locator(".chat-message.user").first()).toContainText("Edited message");
  await expect(page.locator(".chat-message.user").first()).not.toContainText("Original message");

  const stateResponse = await request.get("/api/test-state");
  const stateBody = (await stateResponse.json()) as { resets: number };
  expect(stateBody.resets).toBeGreaterThan(0);
});

test("editing a message with the Save button also replaces it", async ({ page }) => {
  await page.goto("/chat");
  const composer = page.locator("textarea").first();
  await composer.fill("Button original");
  await page.getByRole("button", { name: /^send$/i }).first().click();
  await expect(page.locator(".chat-message.assistant").last()).toContainText("Mock response");

  await page.getByRole("button", { name: /edit \/ undo/i }).click();
  const editComposer = page.locator(".taic-composer.edit textarea");
  await editComposer.fill("Button edited");
  await page.getByRole("button", { name: /^save$/i }).click();

  await expect(page.locator(".chat-message.user")).toHaveCount(1);
  await expect(page.locator(".chat-message.user").first()).toContainText("Button edited");
  await expect(page.locator(".chat-message.user").first()).not.toContainText("Button original");
});

test("assistant activity and consecutive reasoning are grouped in one block", async ({ page }) => {
  await page.goto("/chat");
  const composer = page.locator("textarea").first();
  await composer.fill("GROUP ACTIVITY");
  await page.getByRole("button", { name: /^send$/i }).first().click();

  await expect(page.locator(".chat-message.assistant")).toHaveCount(1);
  await expect(page.locator(".chat-message.assistant")).toContainText("Grouped response");

  const activity = page.locator(".activity-group");
  await expect(activity).toHaveCount(1);
  await expect(activity).toContainText("2 steps");

  await activity.locator(".activity-summary").click();
  await expect(activity.locator(".reasoning-step")).toHaveCount(1);
  await expect(activity.locator(".reasoning-step")).toContainText("First thought");
  await expect(activity.locator(".reasoning-step")).toContainText("Second thought");
  await expect(page.getByRole("button", { name: /regenerate/i })).toHaveCount(0);
});

test("an existing conversation loads its transcript", async ({ page }) => {
  await page.goto("/chat/e2e-loaded");
  await expect(page.locator(".chat-message.user")).toContainText("Loaded question");
  await expect(page.locator(".chat-message.assistant")).toContainText("Loaded answer");
  await expect(page.locator(".chat-header")).not.toContainText("e2e-loaded");
});

test("a loaded conversation copies share details to the clipboard", async ({
  page,
  context,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/chat/e2e-loaded");
  const share = page.getByRole("button", { name: /share id/i });
  await expect(share).toBeVisible();
  await share.click();

  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied).toContain("Conversation: E2E conversation");
  expect(copied).toContain("ID: e2e-loaded");
  expect(copied).toContain("Last message date: 2026-01-01 00:00:00");
});

test("conversation sidebar searches old conversations", async ({ page }) => {
  await page.goto("/chat");
  const search = page.getByLabel("Search conversations");
  await search.fill("helicoptr");

  await expect(page.locator(".conversation-item")).toHaveCount(1);
  await expect(page.locator(".conversation-item")).toContainText(
    "Helicopter engine failures",
  );

  await search.fill("rail saftey");
  await expect(page.locator(".conversation-item")).toHaveCount(1);
  await expect(page.locator(".conversation-item")).toContainText(
    "Rail safety recommendations",
  );

  await search.fill("no-such-conversation");
  await expect(page.getByText("No matching conversations.")).toBeVisible();
});

test("a loaded conversation exposes a PDF transcript download", async ({ page }) => {
  await page.goto("/chat/e2e-loaded");
  await expect(page.locator(".chat-message.assistant")).toContainText("Loaded answer");

  const download = page.getByRole("link", { name: /pdf/i });
  await expect(download).toHaveAttribute(
    "href",
    "/api/conversations/e2e-loaded/transcript.pdf",
  );
  await expect(download).toHaveAttribute("download", "");
});

test("search results are sortable and columns can be hidden", async ({ page }) => {
  await page.goto("/search");
  await page.locator(".search-query").fill("engine failure");
  await page.getByRole("button", { name: /^search$/i }).click();

  await expect(page.locator(".results-table tbody tr")).toHaveCount(3);
  const headers = await page.locator(".results-table thead").innerText();
  expect(headers).not.toContain("Location");
  expect(headers).not.toContain("Occurrence");

  await page.getByRole("button", { name: /^report id$/i }).click();
  await expect(page.locator("th[aria-sort='ascending']")).toContainText("Report ID");
  await expect(page.locator(".results-table tbody tr").first()).toContainText(
    "ATSB_a_2022_002",
  );

  await page.getByRole("button", { name: /^columns$/i }).click();
  await page.getByLabel("Document", { exact: true }).uncheck();
  await expect(page.locator(".results-table thead")).not.toContainText("Document");
});
