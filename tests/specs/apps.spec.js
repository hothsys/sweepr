// Applications tab integration. Trash requests in these specs are always
// intercepted; nothing is moved. Server-side guards have separate unit tests.
const { test, expect } = require("../support/fixtures");
const fs = require("node:fs");
const path = require("node:path");
const { APPS, FAKE_HOME } = require("../support/fake-home");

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

test("opt-in discovery candidate starts unchecked and out of the total", async ({ page }) => {
  // A bundle-id folder in Documents, created for this test only so the
  // shared fake home (and its screenshots) stay unchanged.
  const candidateDir = path.join(FAKE_HOME, "Documents", "com.example.pinenotes");
  fs.mkdirSync(candidateDir, { recursive: true });
  fs.writeFileSync(path.join(candidateDir, "export.txt"), "candidate\n".repeat(2000));
  try {
    await page.goto("/");
    await page.locator("#appList .app-item", { hasText: "Pine Notes" }).click();
    await expect(page.locator(".detail-title")).toHaveText("Pine Notes");
    // Default scan does not run discovery.
    await expect(page.locator(".file-path", { hasText: "possible user work" })).toHaveCount(0);
    const totalBefore = await page.locator(".total-size span").innerText();
    await page.locator("#discoverToggle").check();
    const candidate = page.locator(".file-item", { hasText: "possible user work" });
    await expect(candidate).toHaveCount(1);
    await expect(candidate.locator('input[type="checkbox"]')).not.toBeChecked();
    await expect(page.locator(".total-size span")).toHaveText(totalBefore);
  } finally {
    fs.rmSync(candidateDir, { recursive: true, force: true });
  }
});

for (const outcome of ["mixed", "all failed", "all moved"]) {
  test(`trash ${outcome} reports the actual result`, async ({ page }) => {
    const requests = [];
    const app = APPS.find((entry) => entry.name === "Pine Notes");
    const appPath = path.join(FAKE_HOME, "Applications", `${app.name}.app`);
    await page.route("**/api/apps/*/trash", async (route) => {
      const payload = route.request().postDataJSON();
      requests.push(payload);
      if (requests.length > 1) {
        await route.fulfill({
          json: {
            success: outcome === "all failed" ? [appPath, ...payload.file_paths] : [requests[0].file_paths[0]],
            failed: [],
          },
        });
        return;
      }
      const first = payload.file_paths[0];
      const failed = outcome === "all moved" ? [] : [{ path: first, error: "Modeled failure" }];
      if (outcome === "all failed") failed.push({ path: appPath, error: "App stayed" });
      await route.fulfill({
        json: {
          success: outcome === "all failed"
            ? []
            : [appPath, ...payload.file_paths.filter((file) => !failed.some((item) => item.path === file))],
          failed,
          ...(outcome === "mixed" ? { retry_token: "fixture-token", retry_paths: [first] } : {}),
        },
      });
    });
    await page.goto("/");
    const row = page.locator("#appList .app-item", { hasText: app.name });
    await row.click();
    await expect(page.locator('#detailPanel input[type="checkbox"]:checked').first()).toBeVisible();
    await page.locator("#detailPanel .btn-trash").click();
    await page.locator(".modal-overlay .btn-confirm").click();
    if (outcome === "all moved") {
      await expect(row).toHaveCount(0);
      await expect(page.locator("#toast")).toHaveClass(/success/);
      return;
    }
    await expect(row).toBeVisible();
    await expect(page.locator("#detailPanel")).toContainText("Modeled failure");
    await expect(page.locator("#toast")).toHaveClass(outcome === "mixed" ? /partial/ : /error/);
    if (outcome === "all failed") {
      await expect(page.locator("#detailPanel")).toContainText("App stayed");
    } else {
      await expect(page.locator("#detailPanel")).toContainText("Partly moved to Trash");
      await page.route("**/api/apps/refresh", async (route) => {
        const reply = await route.fetch();
        const result = await reply.json();
        result.apps = result.apps.filter((item) => item.path !== appPath);
        await route.fulfill({ response: reply, json: result });
      });
      await Promise.all([
        page.waitForResponse((res) => res.url().endsWith("/api/apps/refresh")),
        page.getByRole("button", { name: "Refresh", exact: true }).click(),
      ]);
      await expect(row).toContainText("App moved");
      await expect(page.locator("#detailPanel")).toContainText("Modeled failure");
    }
    await page.locator("#detailPanel .btn-trash").click();
    await page.locator(".modal-overlay .btn-confirm").click();
    await expect(row).toHaveCount(0);
    expect(requests[1]).toEqual(outcome === "mixed"
      ? { retry_token: "fixture-token" }
      : { include_app: true, file_paths: [requests[0].file_paths[0]] });
  });
}
