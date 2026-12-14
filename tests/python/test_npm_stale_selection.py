"""npm stale-selection handling, without running npm.

A cache miss on uninstall triggers a fresh read-only scan and a structured 409
instead of the old bare 403; a still-listed package is never retried without a
new confirmation. npm itself is replaced, so nothing real is uninstalled.
"""

import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lib import handlers as server


class FakeHandler(server.RequestHandler):
    """The real _handle_npm_uninstall, with the socket and request parsing left out."""

    def __init__(self, body):
        self._body = body
        self.sent = []

    def _send_json(self, data, status=200):
        self.sent.append((status, data))

    def _send_error(self, status, message):
        self.sent.append((status, {"error": message}))


class NpmStaleSelectionTest(unittest.TestCase):
    def setUp(self):
        cache = mock.patch.object(server, "_npm_cache", [{"name": "quill-cli"}])
        cache.start()
        self.addCleanup(cache.stop)

    def uninstall(self, name="quill-cli"):
        handler = FakeHandler({})
        handler._handle_npm_uninstall(name)
        self.assertEqual(len(handler.sent), 1)
        return handler.sent[0]

    def test_a_package_gone_from_a_fresh_scan_asks_for_a_new_confirmation(self):
        removed = mock.Mock(return_value={"success": True})
        with ExitStack() as stack:
            rescan = stack.enter_context(mock.patch.object(server, "get_npm", return_value=[]))
            stack.enter_context(mock.patch.object(server, "npm_uninstall", removed))
            status, data = self.uninstall("parchment-utils")
        self.assertEqual(status, 409)
        self.assertEqual(data["code"], "npm_selection_stale")
        self.assertFalse(data["listed"])
        rescan.assert_called_once_with(force_refresh=True)
        removed.assert_not_called()

    def test_a_still_listed_package_is_not_retried_without_a_new_confirmation(self):
        removed = mock.Mock(return_value={"success": True})
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(server, "_npm_cache", []))
            stack.enter_context(
                mock.patch.object(server, "get_npm", return_value=[{"name": "quill-cli"}])
            )
            stack.enter_context(mock.patch.object(server, "npm_uninstall", removed))
            status, data = self.uninstall("quill-cli")
        self.assertEqual(status, 409)
        self.assertEqual(data["code"], "npm_selection_stale")
        self.assertTrue(data["listed"])
        removed.assert_not_called()

    def test_a_protected_package_is_still_refused_before_any_scan(self):
        with mock.patch.object(server, "get_npm") as rescan:
            status, _data = self.uninstall("npm")
        self.assertEqual(status, 403)
        rescan.assert_not_called()


if __name__ == "__main__":
    unittest.main()
