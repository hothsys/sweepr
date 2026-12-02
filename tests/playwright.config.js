const { defineConfig } = require("@playwright/test");

// Sweepr listens on a fixed port (PORT in server.py). The harness starts its own
// server on it and aborts if it cannot, so a run never tests some other server.
module.exports = defineConfig({
  testDir: "./specs",
  timeout: 30000,
  expect: { timeout: 10000 },
  retries: 0,
  workers: 1,
  reporter: [["list"]],
  globalSetup: require.resolve("./support/global-setup.js"),
  use: {
    baseURL: "http://localhost:47836",
    headless: true,
    viewport: { width: 1280, height: 800 },
    deviceScaleFactor: 1,
    locale: "en-US",
    timezoneId: "UTC",
    reducedMotion: "reduce",
    serviceWorkers: "block",
  },
  projects: [{ name: "chromium", use: { browserName: "chromium" } }],
});
