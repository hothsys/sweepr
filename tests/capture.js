// Captures the README screenshots against the fake home.
//
//   node capture.js --write [dir]   capture scenes into dir (default ../docs/images)
//   node capture.js --check         re-capture to a temp dir and compare SHA-256
//                                   against the committed images in ../docs/images
//
// Thin driver over the shared capture core (hothsys/.github#408): this file
// owns the scenes and the app hooks; the core owns the browser context, the
// PNG compare and the --write/--check command line. It resolves the core from
// HOTHSYS_CAPTURE_CORE (set by the shared CI workflow), falling back to a
// sibling checkout of hothsys/.github.
const { chromium } = require("@playwright/test");
const fs = require("node:fs");
const path = require("node:path");
const { startServer, stopServer, PORT } = require("./support/server");
const { routeFonts, bodyFontLoaded } = require("./support/fonts");

const REPO = path.resolve(__dirname, "..");

const corePath =
  process.env.HOTHSYS_CAPTURE_CORE ||
  path.resolve(REPO, "..", ".github", ".github", "scripts", "screenshots", "capture-core.js");
if (!fs.existsSync(corePath)) {
  console.error(`shared capture core not found at ${corePath}`);
  console.error("Set HOTHSYS_CAPTURE_CORE to hothsys/.github's .github/scripts/screenshots/capture-core.js (CI sets it).");
  process.exit(2);
}
const core = require(corePath);

// One entry per screenshot. Each scene navigates fresh so captures do not
// depend on one another.
const SCENES = [
  {
    name: "apps-list",
    alt: "Sweepr listing the installed applications with sizes",
    async prepare(page) {
      await page.goto(`http://localhost:${PORT}/`);
      await page.locator("#appList .app-item").first().waitFor();
    },
  },
  {
    name: "app-files",
    alt: "Sweepr showing the associated files for one application",
    async prepare(page) {
      await page.goto(`http://localhost:${PORT}/`);
      await page.locator("#appList .app-item", { hasText: "Pine Notes" }).click();
      await page.locator(".file-item").first().waitFor();
    },
  },
  {
    name: "storage-view",
    alt: "Sweepr storage view ranking applications by disk usage",
    async prepare(page) {
      await page.goto(`http://localhost:${PORT}/`);
      await page.locator("#analyzeStorageBtn").click();
      await page.locator("#storageItems .app-item").first().waitFor();
    },
  },
];

core
  .runCli({
    appName: "sweepr",
    repoRoot: REPO,
    updateHint: "npm run screenshots",
    hooks: {
      chromium,
      scenes: SCENES,
      startServer,
      stopServer,
      configureContext: routeFonts,
      settle: async (page) => {
        if (!(await bodyFontLoaded(page)))
          throw new Error("Josefin Sans did not load; refusing to capture a fallback font");
      },
    },
  })
  .catch((err) => {
    console.error(err.message || err);
    process.exitCode = 1;
  });
