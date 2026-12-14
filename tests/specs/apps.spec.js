// Read-only checks of the Applications tab. No test clicks Remove: the removal
// guards are covered by the unit tests, not here.
const { test, expect } = require("../support/fixtures");
const { APPS } = require("../support/fake-home");

test("health endpoint answers", async ({ request }) => {
  const res = await request.get("/api/health");
  expect(res.ok()).toBeTruthy();
  expect((await res.json()).status).toBe("ok");
});

test("lists the fake apps", async ({ page }) => {
  await page.goto("/");
  const items = page.locator("#appList .app-item");
  await expect(items).toHaveCount(APPS.length);
  for (const app of APPS) {
    await expect(page.locator("#appList .app-name", { hasText: app.name })).toBeVisible();
  }
});

test("opening an app shows its details and files", async ({ page }) => {
  await page.goto("/");
  await page.locator("#appList .app-item", { hasText: "Pine Notes" }).click();
  await expect(page.locator(".detail-title")).toHaveText("Pine Notes");
  await expect(page.locator(".detail-version")).toContainText("2.4.1");
  await expect(page.locator(".section-title", { hasText: "Associated Files" })).toBeVisible();
  const files = page.locator(".file-item");
  await expect(files.first()).toBeVisible();
  await expect(page.locator(".file-path", { hasText: "com.example.pinenotes" }).first()).toBeVisible();
});

test("search filters the list", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("#appList .app-item")).toHaveCount(APPS.length);
  await page.locator("#searchBox").fill("lantern");
  await expect(page.locator("#appList .app-item")).toHaveCount(1);
  await expect(page.locator("#appList .app-name")).toContainText("Lantern Mail");
  await page.locator("#searchBox").fill("");
  await expect(page.locator("#appList .app-item")).toHaveCount(APPS.length);
});

test("sort by name orders the list", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("#appList .app-item")).toHaveCount(APPS.length);
  await page.locator("#sortSelect").selectOption("name");
  const names = await page.locator("#appList .app-name").allInnerTexts();
  expect(names).toEqual([...names].sort((a, b) => a.localeCompare(b)));
});

test("the Finder prompt note only applies to the system Applications folder", async ({ page }) => {
  await page.goto("/");
  const note = await page.evaluate(() => finderPromptNote("/Applications/Hand Mirror.app"));
  expect(note).toContain("control Finder");
  expect(note).toContain("terminal");
  expect(await page.evaluate(() => finderPromptNote("/Users/fake/Applications/Pine Notes.app"))).toBe("");
});

test("storage view opens and returns", async ({ page }) => {
  await page.goto("/");
  await page.locator("#analyzeStorageBtn").click();
  await expect(page.locator("#storageView")).toBeVisible();
  await expect(page.locator("#storageItems .app-item").first()).toBeVisible();
  await page.locator("#storageBack").click();
  await expect(page.locator("#storageView")).toBeHidden();
});
