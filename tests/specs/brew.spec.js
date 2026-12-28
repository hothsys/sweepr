// Read-only Homebrew checks on stub data; the handoff test intercepts the
// uninstall request before it can reach the server.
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

test("admin-required failure leaves the selection and offers a manual handoff", async ({ page }) => {
  const requests = [];
  const command = "HOMEBREW_NO_AUTOREMOVE=1 brew uninstall --cask seal-wax";
  // Intercept the request before it can reach the server or run any uninstall.
  await page.route("**/api/brew/seal-wax/uninstall", async (route) => {
    requests.push(route.request().postDataJSON());
    await route.fulfill({
      status: 409,
      json: {
        success: false,
        code: "brew_admin_required",
        error: "Homebrew needs administrator approval to uninstall this package.",
        terminal_command: command,
      },
    });
  });
  const states = ["installed", "not_listed", "unknown"];
  let checks = 0;
  await page.route("**/api/brew/install-status?*", async (route) => {
    const { searchParams } = new URL(route.request().url());
    expect(searchParams.get("name")).toBe("seal-wax");
    expect(searchParams.get("type")).toBe("cask");
    expect(route.request().method()).toBe("GET");
    await route.fulfill({ json: { state: states[checks++] } });
  });
  await openBrewTab(page);
  await page.locator("#appList .app-item", { hasText: "seal-wax" }).click();
  await page.locator(".btn-uninstall").click();
  await page.locator(".modal .btn-confirm").click();
  await expect(page.getByRole("heading", { name: "Administrator approval needed" })).toBeVisible();
  await expect(page.locator(".modal code")).toHaveText(command);
  await expect(page.getByText("Sweepr couldn't finish the uninstall.", { exact: false })).toBeVisible();
  await expect(page.locator(".detail-title")).toHaveText("seal-wax cask");
  await expect(page.locator(".btn-uninstall")).toBeEnabled();
  expect(requests).toHaveLength(1);
  expect(requests[0].type).toBe("cask");
  expect(fs.readFileSync(STUB_CALL_LOG, "utf8")).toBe("");
  for (const message of [
    "Homebrew still lists this package.",
    "Homebrew no longer lists this package. System files may remain.",
    "Couldn't verify whether Homebrew still lists this package.",
  ]) {
    await page.getByRole("button", { name: "Check status" }).click();
    await expect(page.getByRole("status")).toHaveText(message);
  }
  expect(requests).toHaveLength(1);
  if (process.env.BREW_HANDOFF_SCREENSHOT) {
    await page.screenshot({ path: process.env.BREW_HANDOFF_SCREENSHOT });
  }
});

test("a stale selection refreshes the list and asks for a new confirmation", async ({ page }) => {
  const requests = [];
  await page.route("**/api/brew/seal-wax/uninstall", async (route) => {
    requests.push(route.request().postDataJSON());
    await route.fulfill({
      status: 409,
      json: {
        success: false,
        code: "brew_selection_stale",
        listed: true,
        error: "The package list changed; nothing was uninstalled",
      },
    });
  });
  await openBrewTab(page);
  await page.locator("#appList .app-item", { hasText: "seal-wax" }).click();
  await page.locator(".btn-uninstall").click();
  await page.locator(".modal .btn-confirm").click();
  await expect(page.getByRole("heading", { name: "Package list changed" })).toBeVisible();
  await expect(page.getByText("Review it, then confirm the uninstall again.")).toBeVisible();
  if (process.env.BREW_STALE_SCREENSHOT) {
    await page.screenshot({ path: process.env.BREW_STALE_SCREENSHOT });
  }
  await page.locator(".modal .btn-confirm").click();
  await expect(page.locator(".modal-overlay")).toHaveCount(0);
  // Still listed, so the selection survives; the user re-confirms deliberately.
  await expect(page.locator(".detail-title")).toHaveText("seal-wax cask");
  expect(requests).toHaveLength(1); // no automatic retry
  expect(fs.readFileSync(STUB_CALL_LOG, "utf8")).toBe("");
});

test("a package gone from a fresh scan is cleared, not retried", async ({ page }) => {
  await openBrewTab(page);
  const data = await (await page.request.get("/api/brew")).json();
  const trimmed = { packages: data.packages.filter((p) => p.name !== "seal-wax") };
  await page.route("**/api/brew/refresh", (route) => route.fulfill({ json: trimmed }));
  await page.route("**/api/brew/status", (route) =>
    route.fulfill({ json: { detailed: true, error: null, fix_command: null } }),
  );
  await page.route("**/api/brew", (route) => route.fulfill({ json: trimmed }));
  const requests = [];
  await page.route("**/api/brew/seal-wax/uninstall", async (route) => {
    requests.push(route.request().postDataJSON());
    await route.fulfill({
      status: 409,
      json: {
        success: false,
        code: "brew_selection_stale",
        listed: false,
        error: "Package is not in the current Homebrew list",
      },
    });
  });
  await page.locator("#appList .app-item", { hasText: "seal-wax" }).click();
  await expect(page.locator(".detail-title")).toHaveText("seal-wax cask");
  await page.locator(".btn-uninstall").click();
  await page.locator(".modal .btn-confirm").click();
  await expect(page.getByRole("heading", { name: "No longer listed" })).toBeVisible();
  await page.locator(".modal .btn-confirm").click();
  // The stale entry is gone from the list and the detail panel is cleared.
  await expect(page.locator("#appList .app-item", { hasText: "seal-wax" })).toHaveCount(0);
  await expect(page.locator(".detail-empty")).toHaveText("Select a package to view details");
  expect(requests).toHaveLength(1);
  expect(fs.readFileSync(STUB_CALL_LOG, "utf8")).toBe("");
});

for (const keep of [true, false]) {
  test(`autoremove checkbox ${keep ? "on by default" : "unchecked"} is sent`, async ({ page }) => {
    let body;
    // Intercept the request before it can reach the server or run any uninstall.
    await page.route("**/api/brew/seal-wax/uninstall", async (route) => {
      body = route.request().postDataJSON();
      await route.fulfill({ json: { success: true, autoremoved: [] } });
    });
    await openBrewTab(page);
    await page.locator("#appList .app-item", { hasText: "seal-wax" }).click();
    await page.locator(".btn-uninstall").click();
    const box = page.locator("#brewAutoremove");
    await expect(box).toBeChecked();
    if (!keep) await box.uncheck();
    await page.locator(".modal .btn-confirm").click();
    await expect.poll(() => body?.autoremove).toBe(keep);
  });
}
