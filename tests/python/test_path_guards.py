"""Tests for the path and name guards behind the CodeQL fixes (sweepr #70).

Storage paths must resolve inside a storage root before anything lists,
sizes, or reveals them; removal acts on the scan's own offered strings, not
the request's; a brew name may not look like an option; static files are
only served from inside Sweepr's own folder. Everything runs on temporary
folders.

Standard library only. Run from the repo root:
    python3 -m unittest discover -s tests/python -v
"""

import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lib import brew_scanner, handlers, storage_scanner


class ScopedPathTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "root"
        (self.root / "sub").mkdir(parents=True)
        self.outside = Path(self.tmp.name) / "outside"
        self.outside.mkdir()
        defs = mock.patch.object(storage_scanner, "_ROOT_DEFS", [("Root", str(self.root), "")])
        defs.start()
        self.addCleanup(defs.stop)

    def test_a_path_inside_a_root_resolves(self):
        self.assertEqual(
            storage_scanner.scoped_path(str(self.root / "sub")),
            os.path.realpath(self.root / "sub"),
        )
        self.assertEqual(storage_scanner.scoped_path(str(self.root)), os.path.realpath(self.root))

    def test_a_path_outside_every_root_is_rejected(self):
        self.assertIsNone(storage_scanner.scoped_path(str(self.outside)))
        self.assertIsNone(storage_scanner.scoped_path(str(self.root / ".." / "outside")))
        # A sibling whose name merely starts with the root's name is outside
        sibling = Path(str(self.root) + "-sibling")
        sibling.mkdir()
        self.assertIsNone(storage_scanner.scoped_path(str(sibling)))

    def test_a_symlink_out_of_a_root_is_rejected(self):
        link = self.root / "escape"
        link.symlink_to(self.outside, target_is_directory=True)
        self.assertIsNone(storage_scanner.scoped_path(str(link)))


class OfferedOnlyTest(unittest.TestCase):
    def test_removal_acts_on_the_scans_own_strings(self):
        offered = {"/tmp/offered-a", "/tmp/offered-b"}
        requested = ["".join(["/tmp/offered", "-a"])]
        paths, unknown = handlers._offered_only(requested, offered)
        self.assertEqual(unknown, [])
        self.assertEqual(paths, ["/tmp/offered-a"])
        # The scan's string object, not the equal request string
        self.assertIs(paths[0], next(p for p in offered if p == "/tmp/offered-a"))

    def test_unoffered_paths_are_split_out(self):
        paths, unknown = handlers._offered_only(
            ["/tmp/offered-a", "/etc/passwd"], {"/tmp/offered-a"}
        )
        self.assertEqual(paths, ["/tmp/offered-a"])
        self.assertEqual(unknown, ["/etc/passwd"])


class BrewNameTest(unittest.TestCase):
    def test_an_option_like_name_is_rejected(self):
        self.assertFalse(brew_scanner._is_safe_name("--force"))
        self.assertFalse(brew_scanner._is_safe_name("-f"))

    def test_ordinary_names_pass(self):
        self.assertTrue(brew_scanner._is_safe_name("firefox"))
        self.assertTrue(brew_scanner._is_safe_name("homebrew/cask/firefox"))
        self.assertTrue(brew_scanner._is_safe_name("python@3.12"))


class FakeServeHandler(handlers.RequestHandler):
    """The real _serve_file, with the socket left out."""

    def __init__(self):
        self.errors = []
        self.headers = []
        self.wfile = io.BytesIO()

    def _send_error(self, status, message):
        self.errors.append(status)

    def send_response(self, status):
        self.status = status

    def send_header(self, name, value):
        self.headers.append((name, value))

    def end_headers(self):
        pass


class ServeFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name) / "app"
        (self.base / "static").mkdir(parents=True)
        (self.base / "static" / "app.js").write_text("hello")
        self.outside = Path(self.tmp.name) / "secret.txt"
        self.outside.write_text("secret")
        patch = mock.patch.object(handlers, "BASE_DIR", self.base.resolve())
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_file_inside_the_folder_is_served(self):
        handler = FakeServeHandler()
        handler._serve_file(self.base / "static" / "app.js")
        self.assertEqual(handler.errors, [])
        self.assertEqual(handler.wfile.getvalue(), b"hello")
        self.assertIn(("Content-Type", "text/javascript"), handler.headers)

    def test_a_file_outside_the_folder_is_a_404(self):
        handler = FakeServeHandler()
        handler._serve_file(self.base / "static" / ".." / ".." / "secret.txt")
        self.assertEqual(handler.errors, [404])
        self.assertEqual(handler.wfile.getvalue(), b"")

    def test_a_symlink_out_of_the_folder_is_a_404(self):
        link = self.base / "static" / "escape.txt"
        link.symlink_to(self.outside)
        handler = FakeServeHandler()
        handler._serve_file(link)
        self.assertEqual(handler.errors, [404])
        self.assertEqual(handler.wfile.getvalue(), b"")

    def test_a_content_type_with_crlf_falls_back(self):
        handler = FakeServeHandler()
        handler._serve_file(self.base / "static" / "app.js", "text/html\r\nX-Injected: 1")
        self.assertIn(("Content-Type", "application/octet-stream"), handler.headers)


if __name__ == "__main__":
    unittest.main()
