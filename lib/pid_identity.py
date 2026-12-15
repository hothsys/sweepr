"""Strict PID identity check shared by every Sweepr PID file consumer.

A PID file alone proves nothing: PIDs are reused after crashes and reboots.
Before any consumer treats a PID as Sweepr (or signals it), the process
command line must run this folder's server.py, and when the PID file recorded
a process start identifier, it must still match. Missing or uncertain
identity means stale: remove the file, never signal the process.

CLI for the shell consumers:
    python3 lib/pid_identity.py check PID_FILE SERVER_PATH [EXPECTED_PID [EXPECTED_START]]
        prints the verified PID and its start identifier, or exits 1 when
        stale or when the file/process no longer matches the expected
        identity (same PID with a different start identifier included)
    python3 lib/pid_identity.py matches PID_FILE PID [START]
        exits 0 only when the file still names that PID and, when it
        records a start identifier, that same identifier
    python3 lib/pid_identity.py start PID
        prints the process start identifier, if available
"""

import os
import re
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


_PYTHON = re.compile(r"[Pp]ython(\d+(\.\d+)?)?")
# Interpreter flags that take a separate value argument.
_VALUE_FLAGS = {"-W", "-X", "--check-hash-based-pycs"}


def _script_argument(rest):
    """First non-flag argument, or None for -c/-m/stdin and flag-only runs."""
    i = 0
    while i < len(rest):
        arg = rest[i]
        if arg == "--":
            return rest[i + 1] if i + 1 < len(rest) else None
        if arg in ("-c", "-m", "-"):
            return None
        i += 2 if arg in _VALUE_FLAGS else 1
        if not arg.startswith("-"):
            return arg
    return None


def command_runs_server(command, server_path, cwd=None):
    """True only for an actual Python invocation of exactly server_path.

    The interpreter must be Python and the first non-flag argument (the
    script) must resolve to server_path. The server path appearing later
    in the arguments, or under another program, does not count.
    """
    if not command:
        return False
    try:
        args = shlex.split(command)
    except ValueError:
        return False
    if not args or not _PYTHON.fullmatch(os.path.basename(args[0])):
        return False
    script = _script_argument(args[1:])
    if not script:
        return False
    target = os.path.realpath(server_path)
    if os.path.basename(script) != os.path.basename(target):
        return False
    candidate = script if os.path.isabs(script) else os.path.join(cwd or "", script)
    return bool(cwd or os.path.isabs(script)) and os.path.realpath(candidate) == target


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


def verified_identity(
    pid_file,
    server_path,
    expected_pid=None,
    expected_start=None,
    command_provider=process_command,
    start_provider=process_start,
    cwd_provider=process_cwd,
):
    """Return (pid, start_identifier) only when identity is established.

    The start identifier is the one recorded in the file, or the live
    process start when the file recorded none, so callers can keep the
    original identity and bind later escalation and cleanup to it
    instead of re-reading whatever the file names by then. When
    expected_start is given, both the file's recorded identifier (when
    present) and the live process start must still equal it: the same
    PID number with a different start identifier is a different process.
    """
    try:
        with open(pid_file) as f:
            pid, recorded_start = parse_pid_file(f.read())
    except OSError:
        return None
    if pid is None:
        return None
    if expected_pid is not None and pid != expected_pid:
        return None
    if expected_start is not None and recorded_start not in (None, expected_start):
        return None
    actual_start = start_provider(pid)
    if expected_start is not None and actual_start != expected_start:
        return None
    if is_sweepr_pid(
        pid,
        server_path,
        recorded_start,
        command_provider,
        start_provider,
        cwd_provider,
    ):
        return pid, recorded_start or actual_start
    return None


def verified_pid(
    pid_file,
    server_path,
    expected_pid=None,
    command_provider=process_command,
    start_provider=process_start,
    cwd_provider=process_cwd,
):
    """Return the PID only when identity is established, else None."""
    identity = verified_identity(
        pid_file,
        server_path,
        expected_pid=expected_pid,
        command_provider=command_provider,
        start_provider=start_provider,
        cwd_provider=cwd_provider,
    )
    return identity[0] if identity else None


def file_matches_identity(pid_file, pid, start=None):
    """True only when the file still names this exact process identity.

    A file recording a different start identifier for the same PID
    number names a different process and must not be cleaned up as
    this one. An incomplete identity (no start identifier obtained at
    the first check) never matches: cleanup fails closed rather than
    removing files on PID number alone.
    """
    if start is None:
        return False
    try:
        with open(pid_file) as f:
            file_pid, recorded_start = parse_pid_file(f.read())
    except OSError:
        return False
    if file_pid != pid:
        return False
    return recorded_start is None or recorded_start == start


def main(argv):
    if len(argv) in (4, 5, 6) and argv[1] == "check":
        try:
            expected = int(argv[4]) if len(argv) >= 5 else None
        except ValueError:
            return 2
        expected_start = argv[5] if len(argv) == 6 and argv[5] else None
        identity = verified_identity(
            argv[2], argv[3], expected_pid=expected, expected_start=expected_start
        )
        if identity is None:
            return 1
        pid, start = identity
        print(f"{pid} {start}" if start else pid)
        return 0
    if len(argv) in (4, 5) and argv[1] == "matches":
        try:
            pid = int(argv[3])
        except ValueError:
            return 2
        start = argv[4] if len(argv) == 5 and argv[4] else None
        return 0 if file_matches_identity(argv[2], pid, start) else 1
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
