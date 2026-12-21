const path = require("node:path");
const { test, expect } = require("@playwright/test");

for (const outcome of ["success", "error"]) {
  test(`older startup refresh ${outcome} cannot replace the current inventory`, async ({ page }) => {
    await page.setContent(`
      <input id="searchBox"><select id="sortSelect"><option value="name">Name</option></select>
      <div id="tabCount"></div><div id="appList"></div>
    `);
    await page.evaluate(() => {
      window.fetchGeneration = 0;
      window.currentTab = "startup";
      window.startupItems = [];
      window.startupSources = [];
      window.selectedStartupItem = null;
      window.appListEl = document.getElementById("appList");
      window.escHtml = (value) => String(value ?? "");
      window.pending = [];
      window.fetchJson = () => new Promise((resolve, reject) => pending.push({ resolve, reject }));
    });
    await page.addScriptTag({ path: path.resolve(__dirname, "../../static/js/startup.js") });
    await page.evaluate(async () => {
      window.firstRefresh = fetchStartupItems();
      const latest = fetchStartupItems();
      pending[1].resolve({
        sources: [{ id: "source", label: "Latest source", status: "partial", note: "Latest source note" }],
        items: [{ id: "latest", source: "source", name: "Latest app" }],
      });
      await latest;
    });
    const list = page.locator("#appList");
    await expect(list).toContainText("Latest app");
    await expect(list).toContainText("Latest source note");
    await page.evaluate(async (result) => {
      if (result === "error") pending[0].reject(new Error("Stale failure"));
      else pending[0].resolve({
        sources: [{ id: "source", label: "Stale source", status: "could_not_read", error: "Stale source error" }],
        items: [{ id: "stale", source: "source", name: "Stale app" }],
      });
      await window.firstRefresh;
    }, outcome);
    await expect(list).not.toContainText("Stale failure");
    await page.locator("#searchBox").fill("latest");
    await page.evaluate(() => renderStartupList());
    await expect(list).toContainText("Latest app");
    await expect(list).toContainText("Latest source note");
    await expect(list).not.toContainText("Stale source error");
    await expect(page.locator("#tabCount")).toHaveText("1 startup item");
  });
}
