// Read-only checks of the Agents tab, on seeded LaunchAgent plists. No test
// clicks Remove: the removal guards are covered by the unit tests, not here.
const fs = require("node:fs");
const { test, expect } = require("../support/fixtures");
const { AGENTS } = require("../support/fake-home");
const { STUB_CALL_LOG } = require("../support/server");

async function openAgentsTab(page) {
  await page.goto("/");
  await page.locator('.tab[data-tab="agents"]').click();
  await expect(page.locator("#appList .app-item").first()).toBeVisible();
}

test("lists the fake agents", async ({ page }) => {
  await openAgentsTab(page);
  const items = page.locator("#appList .app-item");
  await expect(items).toHaveCount(AGENTS.length);
  for (const agent of AGENTS) {
    await expect(page.locator("#appList .app-name", { hasText: agent.label })).toBeVisible();
  }
  await expect(page.locator("#tabCount")).toHaveText("2 agents · 1 stale");
});

test("opening an agent shows its details", async ({ page }) => {
  await openAgentsTab(page);
  await page.locator("#appList .app-item", { hasText: "zebra-agent" }).click();
  await expect(page.locator(".detail-title")).toHaveText("com.example.zebra-agent");
  await expect(page.locator(".detail-version")).toContainText("STALE");
  await expect(page.locator(".detail-dates")).toContainText("No (missing)");
  await page.locator("#appList .app-item", { hasText: "able-helper" }).click();
  await expect(page.locator(".detail-title")).toHaveText("com.example.able-helper");
  await expect(page.locator(".detail-dates")).toContainText("Exists: Yes");
  await expect(page.locator(".detail-dates")).toContainText("Runs at login: Yes");
});

test("search filters the list", async ({ page }) => {
  await openAgentsTab(page);
  await expect(page.locator("#appList .app-item")).toHaveCount(AGENTS.length);
  await page.locator("#searchBox").fill("zebra");
  await expect(page.locator("#appList .app-item")).toHaveCount(1);
  await expect(page.locator("#appList .app-name")).toContainText("zebra-agent");
  await page.locator("#searchBox").fill("");
  await expect(page.locator("#appList .app-item")).toHaveCount(AGENTS.length);
});

test("problems sort before name sort", async ({ page }) => {
  await openAgentsTab(page);
  await expect(page.locator("#appList .app-item")).toHaveCount(AGENTS.length);
  await page.locator("#sortSelect").selectOption("size");
  const problemsFirst = await page.locator("#appList .app-name").allInnerTexts();
  expect(problemsFirst[0]).toContain("zebra-agent");
  await page.locator("#sortSelect").selectOption("name");
  const names = await page.locator("#appList .app-name").allInnerTexts();
  expect(names).toEqual([...names].sort((a, b) => a.localeCompare(b)));
});

test("no non-read-only stub calls", async () => {
  expect(fs.readFileSync(STUB_CALL_LOG, "utf8")).toBe("");
});
