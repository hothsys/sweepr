// Read-only checks of the Homebrew tab, on stub `brew` data. No test clicks
// Uninstall: the removal guards are covered by the unit tests, not here.
const fs = require("node:fs");
const { test, expect } = require("../support/fixtures");
const { BREW_FORMULAE, BREW_CASKS } = require("../support/fake-home");
const { STUB_CALL_LOG } = require("../support/server");

async function openBrewTab(page) {
  await page.goto("/");
  await page.locator('.tab[data-tab="brew"]').click();
  // The detailed pass replaces the quick list; wait for it before counting.
  await expect(page.locator("text=Loading Homebrew packages...")).toBeHidden();
}

test("lists the fake packages", async ({ page }) => {
  await openBrewTab(page);
  const items = page.locator("#appList .app-item");
  await expect(items).toHaveCount(BREW_FORMULAE.length + BREW_CASKS.length);
  for (const pkg of [...BREW_FORMULAE.map((f) => f.name), ...BREW_CASKS.map((c) => c.token)]) {
    await expect(page.locator("#appList .app-name", { hasText: pkg })).toBeVisible();
  }
  await expect(page.locator("#tabCount")).toHaveText("2 formulae, 1 cask");
});

test("opening a package shows its details", async ({ page }) => {
  await openBrewTab(page);
  await page.locator("#appList .app-item", { hasText: "quill" }).click();
  await expect(page.locator(".detail-title")).toHaveText("quill");
  await expect(page.locator(".detail-version")).toContainText("1.2.3");
  await expect(page.locator(".detail-desc")).toHaveText("A test formula");
  await expect(page.locator(".detail-dates")).toContainText("From tap: homebrew/core");
  await expect(page.locator(".detail-dates")).toContainText("Dependencies: 1");
  await page.locator("#appList .app-item", { hasText: "parchment" }).click();
  await expect(page.locator(".detail-version")).toContainText("0.9.0");
  await expect(page.locator(".detail-dates")).toContainText("Installed as a dependency");
  await expect(page.locator(".detail-dates")).toContainText("Required by: quill");
});

test("search filters the list", async ({ page }) => {
  await openBrewTab(page);
  await expect(page.locator("#appList .app-item")).toHaveCount(3);
  await page.locator("#searchBox").fill("seal");
  await expect(page.locator("#appList .app-item")).toHaveCount(1);
  await expect(page.locator("#appList .app-name")).toContainText("seal-wax");
  await page.locator("#searchBox").fill("");
  await expect(page.locator("#appList .app-item")).toHaveCount(3);
});

test("sort by name orders the list", async ({ page }) => {
  await openBrewTab(page);
  await expect(page.locator("#appList .app-item")).toHaveCount(3);
  await page.locator("#sortSelect").selectOption("name");
  const names = await page.locator("#appList .app-name").allInnerTexts();
  expect(names).toEqual([...names].sort((a, b) => a.localeCompare(b)));
});

test("no non-read-only stub calls", async () => {
  expect(fs.readFileSync(STUB_CALL_LOG, "utf8")).toBe("");
});
