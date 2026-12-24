"""Read listener evidence and apply a confirmed, identity-bound restart."""

import ctypes
import hashlib
import http.client
import json
import os
import re
import signal
import subprocess
import sys
from pathlib import Path

from .pid_identity import process_cwd, verified_identity

ROOT = Path(__file__).resolve().parents[1]
REVISION = re.compile(r"[0-9a-f]{64}")


def checkout_revision(root):
    """Identify the actual server code, including in a checkout without .git."""
    digest = hashlib.sha256()
    paths = [root / "server.py", *(root / "lib").glob("*.py")]
    for path in sorted(paths):
        content = hashlib.sha256(path.read_bytes()).digest()
        digest.update(str(path.relative_to(root)).encode() + b"\0" + content)
    return digest.hexdigest()


def listener_pids(port):
    try:
        result = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fp"],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    if result.returncode != 0:
        return set()
    return {int(line[1:]) for line in result.stdout.splitlines() if re.fullmatch(r"p[0-9]+", line)}


def executable_path(pid):
    try:
        if sys.platform == "darwin":
            buf = ctypes.create_string_buffer(4096)
            lib = ctypes.CDLL("/usr/lib/libproc.dylib")
            if lib.proc_pidpath(pid, buf, len(buf)) <= 0:
                return None
            return os.path.realpath(os.fsdecode(buf.value))
        return os.path.realpath(os.readlink(f"/proc/{pid}/exe"))
    except (OSError, AttributeError):
        return None


def listener_health(port):
    # Direct, loopback-only connection. Never follow a redirect or use a proxy.
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        client.request("GET", "/api/health")
        response = client.getresponse()
        if response.status != 200:
            return None
        data = json.loads(response.read(4097))
        return data if isinstance(data, dict) else None
    except (OSError, http.client.HTTPException, ValueError):
        return None
    finally:
        client.close()


def inspect_listener(root, pid_file, port):
    """Require the shell's PID file, OS listener, process and health to agree."""
    server = root / "server.py"
    identity = verified_identity(pid_file, server)
    if not identity:
        return None
    pid, started = identity
    expected_exe = executable_path(os.getpid())
    if not started or not expected_exe or executable_path(pid) != expected_exe:
        return None
    if process_cwd(pid) != str(root) or listener_pids(port) != {pid}:
        return None
    health = listener_health(port)
    revision = health.get("revision") if health else None
    if (
        not health
        or health.get("status") != "ok"
        or health.get("pid") != pid
        or not isinstance(revision, str)
        or not REVISION.fullmatch(revision)
    ):
        return None
    if (
        listener_pids(port) != {pid}
        or verified_identity(pid_file, server, pid, started) != identity
    ):
        return None
    return f"{pid} {revision} {started}"


def stop_confirmed(root, pid_file, port, expected, revision):
    """Signal once and only after all prompted evidence is still current."""
    if checkout_revision(root) != revision or inspect_listener(root, pid_file, port) != expected:
        return False
    pid, previous, _ = expected.split(" ", 2)
    if previous == revision:
        return False
    try:
        os.kill(int(pid), signal.SIGTERM)
    except OSError:
        return False
    return True


def main(args):
    try:
        if args == ["revision"]:
            print(checkout_revision(ROOT))
            return 0
        mode, raw_port, *rest = args
        port = int(raw_port)
        if not 0 < port < 65536:
            return 1
        pid_file = ROOT / ".server.pid"
        if mode == "inspect" and not rest:
            identity = inspect_listener(ROOT, pid_file, port)
            if identity:
                print(identity)
                return 0
        elif mode == "stop-confirmed" and len(rest) == 2:
            return 0 if stop_confirmed(ROOT, pid_file, port, *rest) else 1
    except (OSError, ValueError):
        return 1
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
