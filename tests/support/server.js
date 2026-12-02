// Starts Sweepr for tests, on a fake home, and stops it afterwards.
const { spawn } = require("node:child_process");
const net = require("node:net");
const path = require("node:path");
const { createFakeHome } = require("./fake-home");

const PORT = 47836; // must match PORT in server.py
const REPO = path.resolve(__dirname, "..", "..");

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
  const startedAfter = Date.now() / 1000;
  const child = spawn(process.env.SWEEPR_PYTHON || "python3", ["server.py", "--no-browser"], {
    cwd: REPO,
    env: { ...process.env, HOME: home, TZ: "UTC", LANG: "en_US.UTF-8" },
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

module.exports = { startServer, stopServer, PORT };
