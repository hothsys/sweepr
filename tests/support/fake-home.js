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

// Homebrew fixtures. The Cellar receipts drive the quick list; the stub `brew`
// answers `brew info --json=v2 --installed` with the same packages for the
// detailed pass. Names and ids are invented.
const BREW_FORMULAE = [
  {
    name: "quill",
    version: "1.2.3",
    tap: "homebrew/core",
    desc: "A test formula",
    installed_on_request: true,
    runtime_deps: ["parchment"],
  },
  {
    name: "parchment",
    version: "0.9.0",
    tap: "homebrew/core",
    desc: "A test dependency",
    installed_on_request: false,
    runtime_deps: [],
  },
];
const BREW_CASKS = [
  {
    token: "seal-wax",
    version: "2.0.0",
    tap: "homebrew/cask",
    desc: "A test cask",
    apps: ["Seal Wax.app"],
    zap: true,
  },
];

// npm fixtures. The stub `npm` answers `npm list -g --json --depth=0` with
// these, and `npm root -g` with the seeded global folder.
const NPM_PACKAGES = [
  { name: "quill-cli", version: "3.1.0", description: "A test command line tool" },
  { name: "parchment-utils", version: "0.5.2", description: "A test utility package" },
];

// LaunchAgent fixtures. Able Helper runs a program that exists; Zebra Agent
// points at a program that does not, so it shows as stale. Labels are
// invented, and the programs live under the fake home, never under
// Applications, so the app scan does not pick them up.
const AGENTS = [
  { label: "com.example.able-helper", run_at_load: true, keep_alive: false, exists: true },
  { label: "com.example.zebra-agent", run_at_load: true, keep_alive: true, exists: false },
];

// Orphan fixture: an app that is not installed, so its leftover files show in
// the Orphans tab. The vendor is deliberately not com.example: the orphan
// scanner treats any shared bundle-id part as a match for an installed app.
const ORPHAN_APP = { name: "Inkwell", id: "com.foxglove.inkwell" };

// Where the brew Cellar, Caskroom and npm global folder live inside the fake
// home. The stub `brew --cellar` and `npm root -g` print these paths.
const CELLAR = path.join(FAKE_HOME, "Cellar");
const CASKROOM = path.join(FAKE_HOME, "Caskroom");
const NPM_ROOT = path.join(FAKE_HOME, "npm-global");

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

function agentPlist(agent, program) {
  return `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>${agent.label}</string>
  <key>Program</key><string>${program}</string>
  <key>RunAtLoad</key><${agent.run_at_load}/>
  <key>KeepAlive</key><${agent.keep_alive}/>
</dict>
</plist>
`;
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
  // Homebrew: Cellar receipts for the quick list, Caskroom metadata for the
  // cask. The stub `brew info` answers with the same packages, so the quick
  // and detailed lists agree.
  const epoch = Math.floor(FIXED_DATE.getTime() / 1000);
  for (const f of BREW_FORMULAE) {
    write(
      path.join(CELLAR, f.name, f.version, "INSTALL_RECEIPT.json"),
      JSON.stringify(
        {
          installed_on_request: f.installed_on_request,
          source: { tap: f.tap },
          time: epoch,
          runtime_dependencies: f.runtime_deps.map((d) => ({ full_name: `homebrew/core/${d}` })),
        },
        null,
        2,
      ) + "\n",
    );
  }
  for (const c of BREW_CASKS) {
    write(
      path.join(
        CASKROOM,
        c.token,
        ".metadata",
        c.version,
        "20260115T120000Z",
        "Casks",
        `${c.token}.json`,
      ),
      JSON.stringify(
        {
          token: c.token,
          artifacts: [{ app: c.apps }, ...(c.zap ? [{ zap: { trash: [] } }] : [])],
        },
        null,
        2,
      ) + "\n",
    );
  }
  // npm: one folder per package under the global root, with a package.json
  // carrying the description the scanner reads.
  for (const p of NPM_PACKAGES) {
    write(
      path.join(NPM_ROOT, p.name, "package.json"),
      JSON.stringify({ name: p.name, version: p.version, description: p.description }, null, 2) +
        "\n",
    );
  }
  // LaunchAgents: one agent whose program exists, one whose program is
  // missing (its parent folder exists, so the scanner calls it stale rather
  // than unknown).
  for (const agent of AGENTS) {
    const short = agent.label.replace("com.example.", "");
    const dir = path.join(FAKE_HOME, "Library", "Application Support", short);
    const program = path.join(dir, "helper");
    if (agent.exists) write(program, "stub\n");
    else fs.mkdirSync(dir, { recursive: true });
    write(
      path.join(FAKE_HOME, "Library", "LaunchAgents", `${agent.label}.plist`),
      agentPlist(agent, program),
    );
  }
  // Orphans: leftover files for an app that is not installed, in three
  // categories. The app name and bundle id are invented and share nothing
  // with the installed apps, so the scanner does not match them as known.
  const orphan = ORPHAN_APP;
  write(
    path.join(FAKE_HOME, "Library", "Preferences", `${orphan.id}.plist`),
    `<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0">\n<dict>\n  <key>Theme</key><string>ink</string>\n</dict>\n</plist>\n`,
  );
  write(
    path.join(FAKE_HOME, "Library", "Application Support", orphan.id, "data.db"),
    orphan.name.repeat(500),
  );
  write(
    path.join(FAKE_HOME, "Library", "Caches", orphan.id, "cache.bin"),
    orphan.id.repeat(200),
  );
  // One known developer cache, offered as its own category in the Orphans tab.
  write(path.join(FAKE_HOME, ".npm", "_cacache", "blob.bin"), "cache".repeat(2000));
  write(path.join(FAKE_HOME, "Documents", "notes.txt"), "demo\n".repeat(2000));
  write(path.join(FAKE_HOME, "Downloads", "installer.dmg"), "demo".repeat(40000));
  pin(FAKE_HOME);
  return FAKE_HOME;
}

// Fixed JSON the stub `brew` prints for `brew info --json=v2 --installed`,
// built from the same fixtures as the Cellar above.
function brewInfoJson() {
  return {
    formulae: BREW_FORMULAE.map((f) => ({
      name: f.name,
      tap: f.tap,
      desc: f.desc,
      installed: [
        {
          version: f.version,
          time: Math.floor(FIXED_DATE.getTime() / 1000),
          installed_on_request: f.installed_on_request,
        },
      ],
      linked_keg: f.version,
      outdated: false,
      pinned: false,
      dependencies: f.runtime_deps,
      oldnames: [],
      aliases: [],
    })),
    casks: BREW_CASKS.map((c) => ({
      token: c.token,
      tap: c.tap,
      artifacts: [{ app: c.apps }, ...(c.zap ? [{ zap: { trash: [] } }] : [])],
      installed: c.version,
      installed_time: Math.floor(FIXED_DATE.getTime() / 1000),
      desc: c.desc,
      outdated: false,
      depends_on: { formula: [] },
    })),
  };
}

// Fixed JSON the stub `npm` prints for `npm list -g --json --depth=0`.
function npmListJson() {
  const dependencies = {};
  for (const p of NPM_PACKAGES) dependencies[p.name] = { version: p.version };
  return { dependencies };
}

module.exports = {
  FAKE_HOME,
  APPS,
  BREW_FORMULAE,
  BREW_CASKS,
  NPM_PACKAGES,
  AGENTS,
  ORPHAN_APP,
  CELLAR,
  CASKROOM,
  NPM_ROOT,
  brewInfoJson,
  npmListJson,
  createFakeHome,
};
