// Read-only checks of the storage drill-down and breadcrumb. The open and
// return of the storage view itself is already covered in apps.spec.js.
const fs = require("node:fs");
const { test, expect } = require("../support/fixtures");
const { STUB_CALL_LOG } = require("../support/server");

async function openStorage(page) {
  await page.goto("/");
  await page.locator("#analyzeStorageBtn").click();
  await expect(page.locator("#storageItems .app-item").first()).toBeVisible();
}

test("drill-down opens a folder, breadcrumb returns to the roots", async ({ page }) => {
  await openStorage(page);
  await page
    .locator("#storageItems .app-item.storage .app-name", { hasText: "Documents" })
    .click();
  await expect(page.locator("#storageBreadcrumb .breadcrumb-current")).toHaveText("Documents");
  await expect(
    page.locator("#storageItems .app-item.storage", { hasText: "notes.txt" }),
  ).toBeVisible();
  await page.locator("#storageBreadcrumb .breadcrumb-seg[data-home]").click();
  await expect(page.locator("#storageBreadcrumb .breadcrumb-current")).toHaveText("All locations");
  await expect(
    page.locator("#storageItems .app-item.storage .app-name", { hasText: "Home" }),
  ).toBeVisible();
});

test("back row returns to the roots", async ({ page }) => {
  await openStorage(page);
  await page
    .locator("#storageItems .app-item.storage .app-name", { hasText: "Library (User)" })
    .click();
  await expect(page.locator("#storageBreadcrumb .breadcrumb-current")).toHaveText("Library");
  await expect(
    page.locator("#storageItems .app-item.storage .app-name", { hasText: "LaunchAgents" }),
  ).toBeVisible();
  await page.locator("#storageItems .storage-back").click();
  await expect(page.locator("#storageBreadcrumb .breadcrumb-current")).toHaveText("Home");
  await expect(
    page.locator("#storageItems .app-item.storage .app-name", { hasText: "Library" }),
  ).toBeVisible();
  await page.locator("#storageItems .storage-back").click();
  await expect(page.locator("#storageBreadcrumb .breadcrumb-current")).toHaveText("All locations");
});

test("filter narrows the current folder", async ({ page }) => {
  await openStorage(page);
  await page
    .locator("#storageItems .app-item.storage .app-name", { hasText: "Documents" })
    .click();
  await expect(
    page.locator("#storageItems .app-item.storage", { hasText: "notes.txt" }),
  ).toHaveCount(1);
  await page.locator("#storageSearch").fill("zzz");
  await expect(
    page.locator("#storageItems .app-item.storage", { hasText: "notes.txt" }),
  ).toHaveCount(0);
  await page.locator("#storageSearch").fill("");
  await expect(
    page.locator("#storageItems .app-item.storage", { hasText: "notes.txt" }),
  ).toHaveCount(1);
});

test("no non-read-only stub calls", async () => {
  expect(fs.readFileSync(STUB_CALL_LOG, "utf8")).toBe("");
});
