// The History tab lists removals and offers restore only where it can work.
const { test, expect } = require("../support/fixtures");

test("history offers restore and reports a refusal", async ({ page }) => {
  const items = [
    { id: "a", path: "/tmp/demo/Pine Notes.app", removed_at: 1768478400, state: "restorable" },
    { id: "b", path: "/tmp/demo/helper", removed_at: 1768478400, state: "not_restorable" },
  ];
  await page.route("**/api/history", (route) => route.fulfill({ json: { items } }));
  await page.route("**/api/history/restore", (route) =>
    route.fulfill({ json: { ok: false, message: "Something is already at the original location" } }),
  );
  await page.goto("/");
  await page.locator('.tab[data-tab="history"]').click();
  await expect(page.locator(".app-item")).toHaveCount(2);
  await expect(page.getByRole("button", { name: "Restore" })).toHaveCount(1);
  await expect(page.locator(".app-item").nth(1)).toContainText("Can't be restored from Sweepr");
  await page.getByRole("button", { name: "Restore" }).click();
  await expect(page.locator("#toast")).toContainText("already at the original location");
});
