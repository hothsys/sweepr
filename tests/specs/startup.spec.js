// Read-only checks of the Startup Items tab, on the seeded LaunchAgents.
// The tab must offer no remove or disable action, and each source must
// report its own state instead of failing the whole list.
const { test, expect } = require("../support/fixtures");
const { AGENTS } = require("../support/fake-home");

async function openStartupTab(page) {
  await page.goto("/");
  await page.locator('.tab[data-tab="startup"]').click();
  await expect(page.locator("#appList .app-item").first()).toBeVisible();
}

test("lists sources separately with a read-only note", async ({ page }) => {
  await openStartupTab(page);
  await expect(page.locator("#appList .startup-note").first()).toContainText(
    "Read-only inventory of the startup sources Sweepr can read",
  );
  for (const source of [
    /^User LaunchAgents/,
    /^Shared LaunchAgents/,
    /^LaunchDaemons/,
    /^macOS login and background items/,
  ]) {
    await expect(page.locator("#appList .startup-source", { hasText: source })).toBeVisible();
  }
  for (const agent of AGENTS) {
    await expect(page.locator("#appList .app-name", { hasText: agent.label })).toBeVisible();
  }
  await expect(page.locator("#tabCount")).toContainText("missing target");
});

test("open and refresh show the missing background coverage without dropping agents", async ({
  page,
}) => {
  await openStartupTab(page);
  const note = page.getByText("Background items are not checked", { exact: false });
  await expect(note).toBeVisible();
  const refreshed = page.waitForResponse((response) =>
    response.url().endsWith("/api/startup-items"),
  );
  await page.locator("#refreshBtn").click();
  await refreshed;
  await expect(note).toBeVisible();
  await expect(page.locator("#appList .app-name", { hasText: AGENTS[0].label })).toBeVisible();
});

test("flags the confirmed missing target and stays read-only", async ({ page }) => {
  await openStartupTab(page);
  await page.locator("#appList .app-item", { hasText: "zebra-agent" }).click();
  await expect(page.locator(".detail-title")).toHaveText("com.example.zebra-agent");
  await expect(page.locator(".detail-dates")).toContainText("Target exists: No (confirmed missing)");
  await expect(page.locator(".detail-dates")).toContainText("Attributed app: unknown");
  await expect(page.locator(".detail-dates")).toContainText("Configured: Yes");
  await expect(page.locator("#detailPanel .btn-trash")).toHaveCount(0);
  await expect(page.locator("#detailPanel")).toContainText("This tab is read-only");
  await page.locator("#appList .app-item", { hasText: "able-helper" }).click();
  await expect(page.locator(".detail-dates")).toContainText("Target exists: Yes");
});

test("tab count does not overlap the Startup Items tab at 1280px", async ({ page }) => {
  await page.goto("/");
  await page.locator("#appList .app-item").first().waitFor();
  const tab = await page.locator('.tab[data-tab="startup"]').boundingBox();
  const count = await page.locator("#tabCount").boundingBox();
  expect(tab).not.toBeNull();
  expect(count).not.toBeNull();
  expect(count.x).toBeGreaterThanOrEqual(tab.x + tab.width);
});

test("search filters the list", async ({ page }) => {
  await openStartupTab(page);
  await page.locator("#searchBox").fill("zebra");
  await expect(page.locator("#appList .app-item")).toHaveCount(1);
  await expect(page.locator("#appList .app-name")).toContainText("zebra-agent");
});
