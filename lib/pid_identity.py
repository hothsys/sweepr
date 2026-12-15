"""Strict PID identity check shared by every Sweepr PID file consumer.

A PID file alone proves nothing: PIDs are reused after crashes and reboots.
Before any consumer treats a PID as Sweepr (or signals it), the process
command line must run this folder's server.py, and when the PID file recorded
a process start identifier, it must still match. Missing or uncertain
identity means stale: remove the file, never signal the process.

CLI for the shell consumers:
    python3 lib/pid_identity.py check PID_FILE SERVER_PATH
        prints the verified PID and exits 0, or exits 1 when stale
    python3 lib/pid_identity.py start PID
        prints the process start identifier, if available
"""

import os
import shlex
import subprocess
import sys


def _ps(pid, field):
    try:
        out = subprocess.run(
            ["ps", "-ww", "-o", f"{field}=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    value = out.stdout.strip()
    return value or None


def process_command(pid):
    return _ps(pid, "command")


def process_start(pid):
    return _ps(pid, "lstart")


def process_cwd(pid):
    proc_cwd = f"/proc/{pid}/cwd"
    if os.path.isdir("/proc"):
        try:
            return os.readlink(proc_cwd)
        except OSError:
            return None
    try:
        out = subprocess.run(
            ["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.stdout.splitlines():
        if line.startswith("n"):
            return line[1:]
    return None


def command_runs_server(command, server_path, cwd=None):
    """True only when a command argument resolves to exactly server_path."""
    if not command:
        return False
    try:
        args = shlex.split(command)
    except ValueError:
        return False
    target = os.path.realpath(server_path)
    for arg in args[1:]:
        if os.path.basename(arg) != os.path.basename(target):
            continue
        candidate = arg if os.path.isabs(arg) else os.path.join(cwd or "", arg)
        if (cwd or os.path.isabs(arg)) and os.path.realpath(candidate) == target:
            return True
    return False


def parse_pid_file(text):
    """Return (pid, start_identifier or None), or (None, None) if unusable."""
    parts = text.strip().split(None, 1)
    if not parts:
        return None, None
    try:
        pid = int(parts[0])
    except ValueError:
        return None, None
    if pid <= 0:
        return None, None
    start = parts[1].strip() if len(parts) > 1 else None
    return pid, start or None


def is_sweepr_pid(
    pid,
    server_path,
    recorded_start=None,
    command_provider=process_command,
    start_provider=process_start,
    cwd_provider=process_cwd,
):
    if recorded_start is not None and start_provider(pid) != recorded_start:
        return False
    return command_runs_server(command_provider(pid), server_path, cwd_provider(pid))


def verified_pid(
    pid_file,
    server_path,
    command_provider=process_command,
    start_provider=process_start,
    cwd_provider=process_cwd,
):
    """Return the PID only when identity is established, else None."""
    try:
        with open(pid_file) as f:
            pid, recorded_start = parse_pid_file(f.read())
    except OSError:
        return None
    if pid is None:
        return None
    if is_sweepr_pid(
        pid,
        server_path,
        recorded_start,
        command_provider,
        start_provider,
        cwd_provider,
    ):
        return pid
    return None


def main(argv):
    if len(argv) == 4 and argv[1] == "check":
        pid = verified_pid(argv[2], argv[3])
        if pid is None:
            return 1
        print(pid)
        return 0
    if len(argv) == 3 and argv[1] == "start":
        try:
            start = process_start(int(argv[2]))
        except ValueError:
            return 1
        if start is None:
            return 1
        print(start)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
