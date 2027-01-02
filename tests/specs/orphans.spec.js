// Read-only checks of the Orphans tab, on seeded leftover files for an app
// that is not installed. The confirm dialog is opened and cancelled, never
// confirmed: the removal guards are covered by the unit tests, not here.
const fs = require("node:fs");
const { test, expect } = require("../support/fixtures");
const { ORPHAN_APP } = require("../support/fake-home");
const { STUB_CALL_LOG } = require("../support/server");

async function openOrphansTab(page) {
  await page.goto("/");
  await page.locator('.tab[data-tab="orphans"]').click();
  await expect(page.locator("#appList .orphan-group").first()).toBeVisible();
}

test("lists the orphan categories", async ({ page }) => {
  await openOrphansTab(page);
  const groups = page.locator("#appList .orphan-group");
  await expect(groups).toHaveCount(4);
  for (const category of ["Caches", "Application Support", "Preferences", "npm Cache"]) {
    await expect(
      page.locator("#appList .orphan-group-name", { hasText: category }),
    ).toBeVisible();
  }
  await expect(page.locator("#tabCount")).toContainText("4 categories · 4 files");
});

test("opening a category shows its files", async ({ page }) => {
  await openOrphansTab(page);
  await page.locator(".orphan-group", { hasText: "Caches" }).click();
  await expect(page.locator(".detail-title")).toHaveText("Caches");
  await expect(page.locator(".category-info")).toContainText(
    "downloads or rebuilds them",
  );
  await expect(page.locator(".detail-version")).toContainText("1 orphaned file");
  await expect(page.locator(".file-path", { hasText: ORPHAN_APP.id }).first()).toBeVisible();
});

test("opening a developer cache shows its plain line", async ({ page }) => {
  await openOrphansTab(page);
  await page.locator(".orphan-group", { hasText: "npm Cache" }).click();
  await expect(page.locator(".detail-title")).toHaveText("npm Cache");
  await expect(page.locator(".category-info")).toContainText(
    "npm downloads them again",
  );
  await expect(page.locator(".detail-version")).toContainText(
    "known developer cache",
  );
  await page.locator(".btn-cleanup").click();
  const modal = page.locator(".modal-overlay");
  await expect(modal.locator("h3")).toHaveText("Clean up developer cache?");
  await expect(modal).toContainText("move 1 item from npm Cache to the Trash");
  await expect(modal).not.toContainText("orphaned");
  await modal.locator(".btn-cancel").click();
  await expect(modal).toHaveCount(0);
});

test("search filters the categories", async ({ page }) => {
  await openOrphansTab(page);
  await expect(page.locator("#appList .orphan-group")).toHaveCount(4);
  await page.locator("#searchBox").fill("preferences");
  await expect(page.locator("#appList .orphan-group")).toHaveCount(1);
  await expect(page.locator("#appList .orphan-group-name")).toHaveText("Preferences");
  await page.locator("#searchBox").fill("");
  await expect(page.locator("#appList .orphan-group")).toHaveCount(4);
});

test("no non-read-only stub calls", async () => {
  expect(fs.readFileSync(STUB_CALL_LOG, "utf8")).toBe("");
});
