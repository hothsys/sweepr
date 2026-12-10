// Starts Sweepr for tests, on a fake home, and stops it afterwards.
const fs = require("node:fs");
const { spawn } = require("node:child_process");
const net = require("node:net");
const path = require("node:path");
const {
  createFakeHome,
  brewInfoJson,
  npmListJson,
  CELLAR,
  NPM_ROOT,
} = require("./fake-home");

const PORT = 47836; // must match PORT in server.py
const REPO = path.resolve(__dirname, "..", "..");

// A temp bin/ next to the fake home, first in PATH for the spawned server, so
// the server runs stub `brew` and `npm` instead of the real ones. The stubs
// answer only the read-only calls the scanners make, with the fixed fixture
// data; anything else exits non-zero and is written to the stub-call log, so a
// spec can assert the log is empty.
const STUB_BIN = "/tmp/sweepr-demo-bin";
const STUB_CALL_LOG = "/tmp/sweepr-demo-stub-calls.log";

function createStubs() {
  fs.rmSync(STUB_BIN, { recursive: true, force: true });
  fs.mkdirSync(STUB_BIN, { recursive: true });
  fs.writeFileSync(STUB_CALL_LOG, "");
  const brew = `#!/bin/sh
# Fake brew for e2e tests. Answers read-only calls with fixed data.
LOG="${STUB_CALL_LOG}"
case "$*" in
  "info --json=v2 --installed")
    cat <<'BREW_JSON_EOF'
${JSON.stringify(brewInfoJson(), null, 2)}
BREW_JSON_EOF
    ;;
  "--cellar")
    echo "${CELLAR}"
    ;;
  "list --full-name")
    printf 'homebrew/core/quill\\nhomebrew/core/parchment\\nhomebrew/cask/seal-wax\\n'
    ;;
  *)
    echo "brew $*" >> "$LOG"
    echo "stub brew: refusing non-read-only call: brew $*" >&2
    exit 1
    ;;
esac
`;
  const npm = `#!/bin/sh
# Fake npm for e2e tests. Answers read-only calls with fixed data.
LOG="${STUB_CALL_LOG}"
case "$*" in
  "list -g --json --depth=0")
    cat <<'NPM_JSON_EOF'
${JSON.stringify(npmListJson(), null, 2)}
NPM_JSON_EOF
    ;;
  "root -g")
    echo "${NPM_ROOT}"
    ;;
  *)
    echo "npm $*" >> "$LOG"
    echo "stub npm: refusing non-read-only call: npm $*" >&2
    exit 1
    ;;
esac
`;
  fs.writeFileSync(path.join(STUB_BIN, "brew"), brew, { mode: 0o755 });
  fs.writeFileSync(path.join(STUB_BIN, "npm"), npm, { mode: 0o755 });
}

function portInUse() {
  return new Promise((resolve) => {
    const socket = net.connect({ port: PORT, host: "127.0.0.1" });
    socket.once("connect", () => {
      socket.destroy();
      resolve(true);
    });
    socket.once("error", () => resolve(false));
  });
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function startServer() {
  if (await portInUse()) {
    throw new Error(
      `Port ${PORT} is already in use (a real Sweepr?). Quit it and run again. Aborting so the tests never run against the wrong server.`,
    );
  }
  const home = createFakeHome();
  createStubs();
  const startedAfter = Date.now() / 1000;
  const child = spawn(process.env.SWEEPR_PYTHON || "python3", ["server.py", "--no-browser"], {
    cwd: REPO,
    env: {
      ...process.env,
      HOME: home,
      TZ: "UTC",
      LANG: "en_US.UTF-8",
      PATH: `${STUB_BIN}:${process.env.PATH}`,
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let output = "";
  let exited = null;
  child.stdout.on("data", (d) => (output += d));
  child.stderr.on("data", (d) => (output += d));
  child.on("exit", (code) => (exited = code));

  for (let i = 0; i < 100; i++) {
    if (exited !== null) {
      throw new Error(`Sweepr exited with code ${exited} before it was ready. Output:\n${output}`);
    }
    try {
      const res = await fetch(`http://localhost:${PORT}/api/health`);
      const health = await res.json();
      // Only trust a server that started after we did, so it is ours.
      if (health.status === "ok" && health.started_at >= startedAfter) {
        return { child, home };
      }
      if (health.status === "ok") {
        throw new Error("A different Sweepr answered on the port. Aborting.");
      }
    } catch (e) {
      if (String(e.message).startsWith("A different")) {
        child.kill("SIGTERM");
        throw e;
      }
    }
    await sleep(100);
  }
  child.kill("SIGTERM");
  throw new Error(`Sweepr did not become ready in 10 s. Output:\n${output}`);
}

function stopServer(server) {
  if (server?.child && server.child.exitCode === null) server.child.kill("SIGTERM");
}

module.exports = { startServer, stopServer, PORT, STUB_BIN, STUB_CALL_LOG };
