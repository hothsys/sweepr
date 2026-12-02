// Builds a throwaway home folder with made-up apps and leftovers.
// Nothing here is real: names, bundle ids and paths are all invented.
const fs = require("node:fs");
const path = require("node:path");

// A short path, since paths show in the UI. Fixed so every run looks the same.
const FAKE_HOME = "/tmp/sweepr-demo";

// Fixed modified date, so lists show the same times on every run.
const FIXED_DATE = new Date("2026-01-15T12:00:00Z");

const APPS = [
  { name: "Pine Notes", id: "com.example.pinenotes", version: "2.4.1" },
  { name: "Lantern Mail", id: "com.example.lanternmail", version: "5.0.3" },
  { name: "Orbit Timer", id: "com.example.orbittimer", version: "1.8.0" },
];

function plist(app) {
  return `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>${app.name}</string>
  <key>CFBundleIdentifier</key><string>${app.id}</string>
  <key>CFBundleShortVersionString</key><string>${app.version}</string>
  <key>CFBundleExecutable</key><string>${app.name.replace(/ /g, "")}</string>
</dict>
</plist>
`;
}

function write(file, content) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, content);
}

function pin(dir) {
  // Fix the modified date of every file and folder under dir.
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) pin(full);
    fs.utimesSync(full, FIXED_DATE, FIXED_DATE);
  }
  fs.utimesSync(dir, FIXED_DATE, FIXED_DATE);
}

function createFakeHome() {
  fs.rmSync(FAKE_HOME, { recursive: true, force: true });
  for (const app of APPS) {
    const bundle = path.join(FAKE_HOME, "Applications", `${app.name}.app`, "Contents");
    write(path.join(bundle, "Info.plist"), plist(app));
    write(path.join(bundle, "MacOS", app.name.replace(/ /g, "")), "stub\n");
    write(path.join(bundle, "Resources", "data.bin"), app.name.repeat(2000));
    const lib = path.join(FAKE_HOME, "Library");
    write(path.join(lib, "Preferences", `${app.id}.plist`), "<plist/>\n");
    write(path.join(lib, "Application Support", app.name, "settings.json"), "{}\n");
    write(path.join(lib, "Application Support", app.name, "data.db"), app.id.repeat(3000));
    write(path.join(lib, "Caches", app.id, "cache.bin"), app.name.repeat(5000));
  }
  write(path.join(FAKE_HOME, "Documents", "notes.txt"), "demo\n".repeat(2000));
  write(path.join(FAKE_HOME, "Downloads", "installer.dmg"), "demo".repeat(40000));
  pin(FAKE_HOME);
  return FAKE_HOME;
}

module.exports = { FAKE_HOME, APPS, createFakeHome };
