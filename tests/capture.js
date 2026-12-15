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
    name: "startup-items",
    alt: "Sweepr showing the read-only Startup Items inventory grouped by source",
    async prepare(page) {
      // Deterministic fixture: the capture runner has no macOS login items,
      // and the screenshot should show a populated source, not runner errors.
      const item = (id, name, source, kind, extra = {}) => ({
        id,
        name,
        label: name,
        source,
        source_label: source,
        kind,
        target: "/Applications/Pine Notes.app/Contents/MacOS/PineNotes",
        target_exists: true,
        missing_target: false,
        is_system: false,
        configured: true,
        enabled: true,
        running: false,
        pid: null,
        attributed_app: "Pine Notes",
        also_seen_in: [],
        config_path: null,
        note: null,
        parse_error: null,
        ...extra,
      });
      await page.route("**/api/startup-items", (route) =>
        route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            sources: [
              { id: "user_launch_agents", label: "User LaunchAgents", status: "ok" },
              {
                id: "login_background_items",
                label: "macOS login and background items",
                status: "partial",
                note:
                  "Background items could not be read without administrator access. " +
                  "Sweepr does not request administrator access to read them.",
              },
            ],
            items: [
              item("a", "com.example.pine-notes-helper", "user_launch_agents", "User LaunchAgent", {
                config_path: "~/Library/LaunchAgents/com.example.pine-notes-helper.plist",
              }),
              item("b", "com.example.zebra-agent", "user_launch_agents", "User LaunchAgent", {
                target: "/Applications/Zebra.app/Contents/MacOS/Zebra",
                target_exists: false,
                missing_target: true,
                attributed_app: "unknown",
                config_path: "~/Library/LaunchAgents/com.example.zebra-agent.plist",
              }),
              item("c", "Pine Notes", "login_background_items", "Login item", { running: true }),
            ],
          }),
        }),
      );
      await page.goto(`http://localhost:${PORT}/`);
      await page.locator('.tab[data-tab="startup"]').click();
      await page.locator("#appList .startup-source").first().waitFor();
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
