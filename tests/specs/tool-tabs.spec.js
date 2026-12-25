// The Homebrew and npm tabs show only when the tool is installed.
const { test, expect } = require("../support/fixtures");

test("a missing tool has no tab", async ({ page }) => {
  await page.route("**/api/tools", (route) => route.fulfill({ json: { brew: false, npm: false } }));
  await page.goto("/");
  await expect(page.locator('.tab[data-tab="brew"]')).toBeHidden();
  await expect(page.locator('.tab[data-tab="npm"]')).toBeHidden();
  await expect(page.locator('.tab[data-tab="orphans"]')).toBeVisible();
});

test("installed tools keep their tabs", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator('.tab[data-tab="brew"]')).toBeVisible();
  await expect(page.locator('.tab[data-tab="npm"]')).toBeVisible();
});
