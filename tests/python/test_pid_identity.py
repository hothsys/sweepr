"""Tests for the strict PID identity check (sweepr #85).

All process metadata is mocked: no real unrelated process is ever named,
checked, or signaled. Standard library only. Run from the repo root:
    python3 -m unittest discover -s tests/python -v
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lib import pid_identity

SERVER = "/opt/sweepr/server.py"
START = "Mon Dec 14 10:00:00 2026"


def providers(command, start=START, cwd="/opt/sweepr"):
    return {
        "command_provider": lambda pid: command,
        "start_provider": lambda pid: start,
        "cwd_provider": lambda pid: cwd,
    }


class CommandMatchTest(unittest.TestCase):
    def test_absolute_server_path_matches(self):
        self.assertTrue(
            pid_identity.command_runs_server("python3 -u /opt/sweepr/server.py", SERVER)
        )

    def test_relative_server_path_resolves_against_cwd(self):
        self.assertTrue(
            pid_identity.command_runs_server("python3 server.py", SERVER, cwd="/opt/sweepr")
        )

    def test_other_folder_server_does_not_match(self):
        self.assertFalse(pid_identity.command_runs_server("python3 /elsewhere/server.py", SERVER))

    def test_unrelated_process_does_not_match(self):
        self.assertFalse(pid_identity.command_runs_server("sleep 100", SERVER))

    def test_missing_command_does_not_match(self):
        self.assertFalse(pid_identity.command_runs_server(None, SERVER))
        self.assertFalse(pid_identity.command_runs_server("", SERVER))


class VerifiedPidTest(unittest.TestCase):
    def pid_file(self, text):
        fd, path = tempfile.mkstemp()
        with os.fdopen(fd, "w") as f:
            f.write(text)
        self.addCleanup(os.unlink, path)
        return path

    def test_real_server_pid_verifies(self):
        path = self.pid_file(f"4242 {START}")
        pid = pid_identity.verified_pid(
            path, SERVER, **providers("python3 -u /opt/sweepr/server.py")
        )
        self.assertEqual(pid, 4242)

    def test_unrelated_live_pid_is_stale(self):
        path = self.pid_file("4242")
        pid = pid_identity.verified_pid(path, SERVER, **providers("sleep 100"))
        self.assertIsNone(pid)

    def test_start_identifier_mismatch_is_stale(self):
        path = self.pid_file(f"4242 {START}")
        pid = pid_identity.verified_pid(
            path,
            SERVER,
            **providers("python3 -u /opt/sweepr/server.py", start="Tue Dec 15 10:00:00 2026"),
        )
        self.assertIsNone(pid)

    def test_uncertain_identity_is_stale(self):
        path = self.pid_file("4242")
        pid = pid_identity.verified_pid(path, SERVER, **providers(None, start=None, cwd=None))
        self.assertIsNone(pid)

    def test_garbage_pid_file_is_stale(self):
        for text in ("", "not-a-pid", "-1", "0"):
            path = self.pid_file(text)
            pid = pid_identity.verified_pid(
                path, SERVER, **providers("python3 -u /opt/sweepr/server.py")
            )
            self.assertIsNone(pid, text)


if __name__ == "__main__":
    unittest.main()
