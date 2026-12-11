"""Sweepr startup: PID file, background warm-up, and main(). Request
handling lives in lib/handlers.py."""

import atexit
import contextlib
import os
import signal
import sys
import threading
import webbrowser
from http.server import ThreadingHTTPServer

from lib.handlers import (
    BASE_DIR,
    PORT,
    RequestHandler,
    _warm_storage_roots,
    get_apps,
    get_brew,
    get_npm,
)
from lib.log import log

BIND_HOST = "localhost"
PID_FILE = "/tmp/sweepr.pid"


def write_pid():
    with open(PID_FILE, "w") as f:
        f.write(str(os.getpid()))


def cleanup_pid():
    with contextlib.suppress(OSError):
        os.unlink(PID_FILE)


def check_already_running():
    if not os.path.exists(PID_FILE):
        return False
    try:
        with open(PID_FILE) as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)
        return True
    except (ValueError, ProcessLookupError, PermissionError, OSError):
        return False


def main():
    if check_already_running():
        log.warning("Server already running on port %d", PORT)
        print(f"Server already running. Open http://{BIND_HOST}:{PORT}")
        sys.exit(0)

    write_pid()
    atexit.register(cleanup_pid)

    log.info("=" * 60)
    log.info(
        "Sweepr starting: Python %s, port %d, pid %d", sys.version.split()[0], PORT, os.getpid()
    )
    log.info("Log file: %s", (BASE_DIR / "sweepr.log"))

    server = ThreadingHTTPServer((BIND_HOST, PORT), RequestHandler)
    log.info("Server listening at http://%s:%d", BIND_HOST, PORT)
    print(f"Sweepr running at http://{BIND_HOST}:{PORT}")

    log.info("Starting background threads: apps, brew, npm, storage")
    threading.Thread(target=get_apps, daemon=True).start()
    threading.Thread(target=get_brew, daemon=True).start()
    threading.Thread(target=get_npm, daemon=True).start()
    threading.Thread(target=_warm_storage_roots, daemon=True).start()

    if "--no-browser" not in sys.argv:
        threading.Thread(
            target=lambda: webbrowser.open(f"http://{BIND_HOST}:{PORT}"), daemon=True
        ).start()

    def shutdown(signum, frame):
        log.info("Sweepr shutting down (signal %d)", signum)
        cleanup_pid()
        os._exit(0)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("Sweepr shutting down (KeyboardInterrupt)")
        cleanup_pid()
        os._exit(0)


if __name__ == "__main__":
    main()
