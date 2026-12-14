"""Tests for the cask uninstall app-quit (sweepr #55).

_handle_brew_uninstall quits a cask's apps before removing them, but only
looked in /Applications, so an app installed in ~/Applications was removed
while still running. It now looks in both APP_DIRS folders, quits every copy
that exists, and keeps the 409 abort when a quit fails. Everything runs on
temporary folders; quit_app and brew itself are replaced, so nothing real is
quit or uninstalled.

Standard library only. Run from the repo root:
    python3 -m unittest discover -s tests/python -v
"""

import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lib import handlers as server


class FakeHandler(server.RequestHandler):
    """The real _handle_brew_uninstall, with the socket and request parsing left out."""

    def __init__(self, body):
        self._body = body
        self.sent = []

    def _send_json(self, data, status=200):
        self.sent.append((status, data))


class BrewUninstallQuitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.user_apps = self.home / "Applications"
        self.user_apps.mkdir(parents=True)
        self.system_apps = Path(self.tmp.name) / "Applications"
        self.system_apps.mkdir()
        self.quit_calls = []
        self.quit_ok = True

        def fake_quit(path):
            self.quit_calls.append(path)
            return {"ok": self.quit_ok, "error": "could not quit"}

        patches = {
            "quit_app": fake_quit,
            "brew_uninstall": lambda *a, **k: {"success": True},
            "_invalidate_brew": lambda: None,
            "_invalidate_apps": lambda: None,
            "home_folders_for_app": lambda name: [],
        }
        for name, value in patches.items():
            p = mock.patch.object(server, name, value)
            p.start()
            self.addCleanup(p.stop)
        # APP_DIRS expands ~ at call time, so HOME decides the user folder.
        env = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        # The system folder is patched too: the real /Applications must not be touched.
        dirs = (str(self.system_apps), "~/Applications")
        p = mock.patch.object(server, "APP_DIRS", dirs)
        p.start()
        self.addCleanup(p.stop)
        cache = mock.patch.object(
            server,
            "_brew_cache",
            [{"name": "firefox", "type": "cask", "apps": ["Firefox.app"], "tap": None}],
        )
        cache.start()
        self.addCleanup(cache.stop)

    def uninstall(self, name="firefox", pkg_type="cask"):
        handler = FakeHandler({"name": name, "type": pkg_type})
        handler._handle_brew_uninstall(name)
        self.assertEqual(len(handler.sent), 1)
        return handler.sent[0]

    def test_an_app_in_user_applications_is_quit(self):
        (self.user_apps / "Firefox.app").mkdir()
        status, _ = self.uninstall()
        self.assertEqual(status, 200)
        self.assertEqual(self.quit_calls, [str(self.user_apps / "Firefox.app")])

    def test_an_app_in_both_folders_is_quit_in_both(self):
        (self.user_apps / "Firefox.app").mkdir()
        (self.system_apps / "Firefox.app").mkdir()
        status, _ = self.uninstall()
        self.assertEqual(status, 200)
        self.assertEqual(
            sorted(self.quit_calls),
            [str(self.system_apps / "Firefox.app"), str(self.user_apps / "Firefox.app")],
        )

    def test_a_failed_quit_aborts_with_409(self):
        (self.user_apps / "Firefox.app").mkdir()
        self.quit_ok = False
        status, data = self.uninstall()
        self.assertEqual(status, 409)
        self.assertIn("could not quit", data["error"])

    def test_an_odd_receipt_value_cannot_point_outside(self):
        # A crafted apps entry escapes nowhere: only its base name is joined.
        server._brew_cache[0]["apps"] = ["../../Firefox.app"]
        (self.user_apps / "Firefox.app").mkdir()
        status, _ = self.uninstall()
        self.assertEqual(status, 200)
        self.assertEqual(self.quit_calls, [str(self.user_apps / "Firefox.app")])

    def test_a_package_gone_from_a_fresh_scan_asks_for_a_new_confirmation(self):
        removed = mock.Mock(return_value={"success": True})
        with ExitStack() as stack:
            rescan = stack.enter_context(mock.patch.object(server, "get_brew", return_value=[]))
            stack.enter_context(mock.patch.object(server, "brew_uninstall", removed))
            handler = FakeHandler({"name": "notepad", "type": "cask"})
            handler._handle_brew_uninstall("notepad")
        self.assertEqual(len(handler.sent), 1)
        status, data = handler.sent[0]
        self.assertEqual(status, 409)
        self.assertEqual(data["code"], "brew_selection_stale")
        self.assertFalse(data["listed"])
        rescan.assert_called_once_with(force_refresh=True)
        removed.assert_not_called()
        self.assertEqual(self.quit_calls, [])

    def test_a_still_listed_package_is_not_retried_without_a_new_confirmation(self):
        # The cache can be empty right after another uninstall attempt while the
        # package is really still installed. The fresh scan sees it, but the
        # user re-confirms against the refreshed list: no automatic retry.
        fresh = [{"name": "firefox", "type": "cask", "apps": [], "tap": None}]
        removed = mock.Mock(return_value={"success": True})
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(server, "_brew_cache", []))
            stack.enter_context(mock.patch.object(server, "get_brew", return_value=fresh))
            stack.enter_context(mock.patch.object(server, "brew_uninstall", removed))
            handler = FakeHandler({"name": "firefox", "type": "cask"})
            handler._handle_brew_uninstall("firefox")
        status, data = handler.sent[0]
        self.assertEqual(status, 409)
        self.assertEqual(data["code"], "brew_selection_stale")
        self.assertTrue(data["listed"])
        removed.assert_not_called()


if __name__ == "__main__":
    unittest.main()
