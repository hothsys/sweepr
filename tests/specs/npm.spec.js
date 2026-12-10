// Read-only checks of the npm tab, on stub `npm` data. No test clicks
// Uninstall: the removal guards are covered by the unit tests, not here.
const fs = require("node:fs");
const { test, expect } = require("../support/fixtures");
const { NPM_PACKAGES } = require("../support/fake-home");
const { STUB_CALL_LOG } = require("../support/server");

async function openNpmTab(page) {
  await page.goto("/");
  await page.locator('.tab[data-tab="npm"]').click();
  await expect(page.locator("#appList .app-item").first()).toBeVisible();
}

test("lists the fake packages", async ({ page }) => {
  await openNpmTab(page);
  const items = page.locator("#appList .app-item");
  await expect(items).toHaveCount(NPM_PACKAGES.length);
  for (const pkg of NPM_PACKAGES) {
    await expect(page.locator("#appList .app-name", { hasText: pkg.name })).toBeVisible();
  }
  await expect(page.locator("#tabCount")).toHaveText("2 packages");
});

test("opening a package shows its details", async ({ page }) => {
  await openNpmTab(page);
  await page.locator("#appList .app-item", { hasText: "quill-cli" }).click();
  await expect(page.locator(".detail-title")).toHaveText("quill-cli");
  await expect(page.locator(".detail-version")).toContainText("3.1.0");
  await expect(page.locator(".detail-desc")).toHaveText("A test command line tool");
});

test("search filters the list", async ({ page }) => {
  await openNpmTab(page);
  await expect(page.locator("#appList .app-item")).toHaveCount(NPM_PACKAGES.length);
  await page.locator("#searchBox").fill("parchment");
  await expect(page.locator("#appList .app-item")).toHaveCount(1);
  await expect(page.locator("#appList .app-name")).toContainText("parchment-utils");
  await page.locator("#searchBox").fill("");
  await expect(page.locator("#appList .app-item")).toHaveCount(NPM_PACKAGES.length);
});

test("sort by name orders the list", async ({ page }) => {
  await openNpmTab(page);
  await expect(page.locator("#appList .app-item")).toHaveCount(NPM_PACKAGES.length);
  await page.locator("#sortSelect").selectOption("name");
  const names = await page.locator("#appList .app-name").allInnerTexts();
  expect(names).toEqual([...names].sort((a, b) => a.localeCompare(b)));
});

test("no non-read-only stub calls", async () => {
  expect(fs.readFileSync(STUB_CALL_LOG, "utf8")).toBe("");
});
