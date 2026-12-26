"""Launcher ownership checks without probing or signaling real processes."""

import os
import signal
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lib import launch_identity as launch

ROOT = Path("/sweepr")
PID_FILE = ROOT / ".server.pid"
PORT = 47836
PID = 421
START = "test process start"
OLD_REVISION = "a" * 64
NEW_REVISION = "b" * 64
OLD_IDENTITY = f"{PID} {OLD_REVISION} {START}"


class LaunchIdentityTest(unittest.TestCase):
    def setUp(self):
        self.patch_value("verified_identity", (PID, START))
        self.patch_value("executable_path", "/usr/bin/python3")
        self.patch_value("process_cwd", str(ROOT))
        self.patch_value("listener_pids", {PID})
        self.patch_value("listener_health", {"status": "ok", "pid": PID, "revision": OLD_REVISION})
        self.patch_value("checkout_revision", NEW_REVISION)
        self.signal = self.patch_value("os.kill", None)

    def patch_value(self, name, value):
        patcher = patch(f"lib.launch_identity.{name}", return_value=value)
        self.addCleanup(patcher.stop)
        mocked = patcher.start()
        setattr(self, name.replace(".", "_"), mocked)
        return mocked

    def test_current_listener_verifies_and_is_not_stopped(self):
        self.checkout_revision.return_value = OLD_REVISION
        self.assertEqual(launch.inspect_listener(ROOT, PID_FILE, PORT), OLD_IDENTITY)
        self.assertFalse(launch.stop_confirmed(ROOT, PID_FILE, PORT, OLD_IDENTITY, OLD_REVISION))
        self.signal.assert_not_called()

    def test_confirmed_stale_listener_is_signaled_once(self):
        self.assertEqual(launch.inspect_listener(ROOT, PID_FILE, PORT), OLD_IDENTITY)
        self.assertTrue(launch.stop_confirmed(ROOT, PID_FILE, PORT, OLD_IDENTITY, NEW_REVISION))
        self.signal.assert_called_once_with(PID, signal.SIGTERM)

    def test_other_checkout_is_left_alone(self):
        self.process_cwd.return_value = "/another/sweepr"
        self.assertIsNone(launch.inspect_listener(ROOT, PID_FILE, PORT))
        self.assertFalse(launch.stop_confirmed(ROOT, PID_FILE, PORT, OLD_IDENTITY, NEW_REVISION))
        self.signal.assert_not_called()

    def test_missing_or_conflicting_listener_is_left_alone(self):
        self.listener_pids.side_effect = [{PID + 1}, {PID, PID + 1}, set()]
        for _ in range(3):
            self.assertFalse(
                launch.stop_confirmed(ROOT, PID_FILE, PORT, OLD_IDENTITY, NEW_REVISION)
            )
        self.signal.assert_not_called()

    def test_wrong_executable_is_left_alone(self):
        self.executable_path.side_effect = lambda pid: (
            "/known/python3" if pid == os.getpid() else None
        )
        self.assertIsNone(launch.inspect_listener(ROOT, PID_FILE, PORT))
        self.signal.assert_not_called()

    def test_missing_revision_or_mismatched_pid_is_left_alone(self):
        self.listener_health.side_effect = [
            {"status": "ok", "pid": PID},
            {"status": "ok", "pid": PID + 1, "revision": OLD_REVISION},
        ]
        for _ in range(2):
            self.assertIsNone(launch.inspect_listener(ROOT, PID_FILE, PORT))
        self.signal.assert_not_called()

    def test_recheck_refuses_listener_changed_in_the_meantime(self):
        self.listener_pids.side_effect = [{PID}, set()]
        self.assertFalse(launch.stop_confirmed(ROOT, PID_FILE, PORT, OLD_IDENTITY, NEW_REVISION))
        self.signal.assert_not_called()

    def test_recheck_refuses_a_different_checkout_revision_after_prompt(self):
        self.checkout_revision.return_value = "c" * 64
        self.assertFalse(launch.stop_confirmed(ROOT, PID_FILE, PORT, OLD_IDENTITY, NEW_REVISION))
        self.signal.assert_not_called()


class RuntimeRevisionTest(unittest.TestCase):
    def test_revision_needs_no_git_and_tracks_code_instead_of_mtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            server = root / "server.py"
            server.write_text("VERSION = 1\n")
            first = launch.checkout_revision(root)
            original = server.stat()
            server.write_text("VERSION = 2\n")
            os.utime(server, ns=(original.st_atime_ns, original.st_mtime_ns))
            self.assertNotEqual(first, launch.checkout_revision(root))


if __name__ == "__main__":
    unittest.main()
