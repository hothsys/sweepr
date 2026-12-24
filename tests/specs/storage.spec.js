// Read-only checks of the storage drill-down and breadcrumb. The open and
// return of the storage view itself is already covered in apps.spec.js.
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const { test, expect } = require("../support/fixtures");
const { FAKE_HOME } = require("../support/fake-home");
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

test("explicit Refresh updates live folder and root sizes", async ({ page }) => {
  const documents = path.join(FAKE_HOME, "Documents");
  const folder = fs.mkdtempSync(path.join(documents, "refresh-fixture-"));
  const nested = path.join(folder, "Nested");
  const file = path.join(nested, "data.bin");
  const removed = path.join(folder, "remove-after-scan.bin");
  const kept = path.join(folder, "keep.bin");
  const onDisk = (dir) =>
    Number(execFileSync("du", ["-sk", dir], { encoding: "utf8" }).split(/\s/)[0]) * 1024;
  const asShown = (bytes) => page.evaluate((value) => window.formatBytes(value), bytes);
  const storage = page.locator("#storageItems");
  const root = storage.locator(".app-item.storage", { hasText: "Documents" });
  const directorySize = storage.locator(".app-item.storage", { hasText: "Nested" }).locator(".app-size");
  const summary = storage.locator(".storage-summary");
  const refresh = page.locator("#storageRefresh");
  const requests = [];
  page.on("request", (request) => {
    if (request.method() === "POST") requests.push(new URL(request.url()).pathname);
  });
  try {
    fs.mkdirSync(nested);
    fs.writeFileSync(file, Buffer.alloc(2 * 1024 * 1024, 65));
    fs.writeFileSync(removed, Buffer.alloc(256 * 1024, 65));
    fs.writeFileSync(kept, Buffer.alloc(64 * 1024, 65));
    await openStorage(page);
    await root.locator(".app-name").click();
    await storage.getByText(path.basename(folder), { exact: true }).click();
    const firstSize = await asShown(onDisk(nested));
    await expect(directorySize).toHaveText(firstSize);
    await expect(summary).not.toContainText("scanning...");

    fs.rmSync(removed);
    fs.writeFileSync(file, Buffer.alloc(4 * 1024 * 1024, 66));
    fs.writeFileSync(path.join(nested, "added.bin"), Buffer.alloc(1024 * 1024, 68));
    const nextSize = await asShown(onDisk(nested));
    expect(nextSize).not.toBe(firstSize);
    requests.length = 0;
    await refresh.evaluate((button) => {
      button.click();
      button.click();
    });
    await expect(storage.getByText("remove-after-scan.bin")).toHaveCount(0);
    await expect(directorySize).toHaveText(nextSize);
    await expect(summary).toHaveText(`2 items · ${await asShown(onDisk(nested) + fs.statSync(kept).size)}`);
    expect(requests.filter((url) => url === "/api/storage/list")).toHaveLength(1);
    expect(requests).not.toContain("/api/storage/roots");

    await page.locator("#storageBreadcrumb .breadcrumb-seg[data-home]").click();
    await expect(root).toBeVisible();
    fs.writeFileSync(file, Buffer.alloc(6 * 1024 * 1024, 67));
    requests.length = 0;
    await refresh.evaluate((button) => {
      button.click();
      button.click();
    });
    await expect(root.locator(".app-size")).toHaveText(await asShown(onDisk(documents)));
    expect(requests.filter((url) => url === "/api/storage/roots")).toHaveLength(1);
    expect(requests).not.toContain("/api/storage/list");
  } finally {
    fs.rmSync(folder, { recursive: true, force: true });
  }
});

test("no non-read-only stub calls", async () => {
  expect(fs.readFileSync(STUB_CALL_LOG, "utf8")).toBe("");
});
