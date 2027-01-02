"""Tests for the removal safety checks (sweepr #19).

Covers the four guards in lib.handlers._handle_trash (a system app, Sweepr's own launcher,
an app a Homebrew cask owns, and file paths that were not offered for that app) and the
protected-path checks in lib/trash.py. Everything runs on temporary fake folders and fake
app bundles. The Trash call is replaced, so no real file is moved.

Standard library only. Run from the repo root:
    python3 -m unittest discover -s tests/python -v
"""

import contextlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lib import handlers as server
from lib import trash


def make_app(root, name, **extra):
    """A fake app bundle under root, plus the app dict the scanner would build for it."""
    bundle = Path(root) / f"{name}.app"
    (bundle / "Contents").mkdir(parents=True)
    app = {
        "name": name,
        "path": str(bundle),
        "bundle_id": f"com.example.{name.lower()}",
        "is_system": False,
        "size": 1024,
    }
    app.update(extra)
    return app


class FakeHandler(server.RequestHandler):
    """The real _handle_trash, with the socket and the request parsing left out."""

    def __init__(self, body):
        self._body = body
        self.sent = []

    def _send_json(self, data, status=200):
        self.sent.append((status, data))


class TrashGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.trashed = []

        def fake_trash(paths, expected=None):
            self.trashed.extend(paths)
            return {"success": list(paths), "failed": [], "skipped": []}

        patches = {
            "_trash": fake_trash,
            "quit_app": lambda path: {"ok": True},
            "find_login_items": lambda path: [],
            "delete_login_items": lambda items: [],
            "_invalidate_apps": lambda: None,
            "disk_usage": lambda path: (0, 0),
        }
        for name, value in patches.items():
            p = mock.patch.object(server, name, value)
            p.start()
            self.addCleanup(p.stop)
        server._offered_files.clear()
        self.addCleanup(server._offered_files.clear)
        server._trash_retries.clear()
        self.addCleanup(server._trash_retries.clear)
        server._app_identities.clear()
        self.addCleanup(server._app_identities.clear)

    @contextlib.contextmanager
    def scanner_says(self, app, found):
        """find_app returns app, and the file scan offers the dicts in found."""
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(server, "find_app", lambda identifier: app))
            stack.enter_context(mock.patch.object(server, "_other_apps", lambda a: []))
            stack.enter_context(
                mock.patch.object(server, "find_associated_files", lambda *a, **k: found)
            )
            yield

    def run_trash(self, app, body, associated=()):
        """Call _handle_trash for app. associated is what the file scan would offer."""
        with self.scanner_says(app, [{"path": p} for p in associated]):
            handler = FakeHandler(body)
            handler._handle_trash(app["path"])
        self.assertEqual(len(handler.sent), 1)
        return handler.sent[0]

    def test_system_app_is_blocked(self):
        app = make_app(self.root, "Safari", is_system=True)
        status, data = self.run_trash(app, {"include_app": True, "file_paths": []})
        self.assertEqual(status, 403)
        self.assertIn("system", data["error"].lower())
        self.assertEqual(self.trashed, [])

    def test_sweeprs_own_launcher_is_blocked(self):
        app = make_app(self.root, "Sweepr", is_self=True)
        status, data = self.run_trash(app, {"include_app": True, "file_paths": []})
        self.assertEqual(status, 403)
        self.assertIn("itself", data["error"])
        self.assertEqual(self.trashed, [])

    def test_homebrew_cask_app_is_blocked(self):
        app = make_app(self.root, "Firefox", brew_cask="firefox")
        status, data = self.run_trash(app, {"include_app": True, "file_paths": []})
        self.assertEqual(status, 409)
        self.assertIn("firefox", data["error"])
        self.assertEqual(self.trashed, [])

    def test_homebrew_cask_app_is_blocked_when_include_app_is_missing(self):
        app = make_app(self.root, "Firefox", brew_cask="firefox")
        status, _ = self.run_trash(app, {"file_paths": []})
        self.assertEqual(status, 409)
        self.assertEqual(self.trashed, [])

    def test_cask_app_files_alone_can_go_when_the_app_stays(self):
        app = make_app(self.root, "Firefox", brew_cask="firefox")
        cache = str(self.root / "firefox-cache")
        status, data = self.run_trash(
            app, {"include_app": False, "file_paths": [cache]}, associated=[cache]
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["success"], [cache])
        self.assertNotIn(app["path"], self.trashed)

    def test_path_that_was_not_offered_is_rejected(self):
        app = make_app(self.root, "Notes")
        offered = str(self.root / "notes-support")
        stranger = str(self.root / "photos-library")
        status, data = self.run_trash(
            app, {"include_app": True, "file_paths": [offered, stranger]}, associated=[offered]
        )
        self.assertEqual(status, 403)
        self.assertIn("not associated", data["error"])
        self.assertEqual(self.trashed, [], "one rejected path must stop the whole request")

    def test_path_cached_as_offered_is_accepted_and_others_are_not(self):
        app = make_app(self.root, "Notes")
        offered = str(self.root / "notes-support")
        with server._offered_lock:
            server._offered_files[app["path"]] = {offered: trash.item_identity(offered)}
        status, _ = self.run_trash(app, {"include_app": True, "file_paths": [offered]})
        self.assertEqual(status, 200)
        # Bundle first: if it changed since the scan, its files stay with it
        self.assertEqual(self.trashed, [app["path"], offered])
        status, _ = self.run_trash(
            app, {"include_app": True, "file_paths": [str(self.root / "elsewhere")]}
        )
        self.assertEqual(status, 403)

    def test_protected_files_are_not_offered_by_the_scan(self):
        app = make_app(self.root, "Notes")
        protected = str(self.root / "protected-thing")
        with self.scanner_says(app, [{"path": protected, "protected": True}]):
            handler = FakeHandler({"include_app": True, "file_paths": [protected]})
            handler._handle_trash(app["path"])
        self.assertEqual(handler.sent[0][0], 403)
        self.assertEqual(self.trashed, [])

    def test_file_paths_must_be_a_list_of_strings(self):
        app = make_app(self.root, "Notes")
        status, _ = self.run_trash(app, {"include_app": True, "file_paths": "not-a-list"})
        self.assertEqual(status, 400)
        self.assertEqual(self.trashed, [])

    def create_partial_trash(self):
        app = make_app(self.root, "Notes")
        failed = self.root / "notes-support"
        failed.mkdir()
        moved = self.root / "notes-cache"
        moved.mkdir()
        # Bundle first (#127), then its files: two _trash calls
        with mock.patch.object(
            server,
            "_trash",
            side_effect=[
                {"success": [app["path"]], "failed": [], "skipped": []},
                {
                    "success": [str(moved)],
                    "failed": [{"path": str(failed), "error": "busy"}],
                    "skipped": [],
                },
            ],
        ):
            status, data = self.run_trash(
                app, {"file_paths": [str(failed), str(moved)]}, [str(failed), str(moved)]
            )
        self.assertEqual(status, 200)
        self.assertEqual(data["retry_paths"], [str(failed)])
        Path(app["path"]).rename(self.root / "trashed.app")
        return app, failed, data["retry_token"]

    def test_partial_trash_retry_only_uses_original_failure_after_bundle_moves(self):
        app, failed, token = self.create_partial_trash()
        with mock.patch.object(server, "find_app", return_value=None):
            bad = FakeHandler({"retry_token": token, "file_paths": [str(self.root)]})
            bad._handle_trash(app["path"])
            self.assertEqual(bad.sent[0][0], 400)
            wrong = FakeHandler({"retry_token": token})
            wrong._handle_trash(app["path"] + "-other")
            self.assertEqual(wrong.sent[0][0], 409)
            retry = FakeHandler({"retry_token": token})
            retry._handle_trash(app["path"])
            self.assertEqual(retry.sent, [(200, {"success": [str(failed)], "failed": []})])
            repeated = FakeHandler({"retry_token": token})
            repeated._handle_trash(app["path"])
            self.assertEqual(repeated.sent[0][0], 409)
        self.assertEqual(self.trashed, [str(failed)])

    def test_partial_trash_retry_stops_if_app_returns(self):
        app, _, token = self.create_partial_trash()
        make_app(self.root, "Notes")
        retry = FakeHandler({"retry_token": token})
        retry._handle_trash(app["path"])
        self.assertEqual(retry.sent[0][0], 409)
        self.assertEqual(self.trashed, [])

    def test_partial_trash_retry_does_not_move_a_replaced_item(self):
        app, failed, token = self.create_partial_trash()
        failed.rename(failed.with_name("original"))
        failed.mkdir()
        retry = FakeHandler({"retry_token": token})
        retry._handle_trash(app["path"])
        self.assertEqual(retry.sent[0][1]["success"], [])
        self.assertIn("changed", retry.sent[0][1]["failed"][0]["error"])
        self.assertNotIn("retry_token", retry.sent[0][1])
        self.assertEqual(self.trashed, [])

    def test_partial_trash_retry_expires_without_moving_anything(self):
        with mock.patch.object(server.time, "monotonic", return_value=10):
            app, _, token = self.create_partial_trash()
        with mock.patch.object(server.time, "monotonic", return_value=311):
            retry = FakeHandler({"retry_token": token})
            retry._handle_trash(app["path"])
        self.assertEqual(retry.sent[0][0], 409)
        self.assertEqual(self.trashed, [])

    def test_unknown_app_is_404(self):
        with mock.patch.object(server, "find_app", lambda identifier: None):
            handler = FakeHandler({})
            handler._handle_trash("com.example.nothing")
        self.assertEqual(handler.sent[0][0], 404)


class ProtectedPathTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def test_system_locations_are_not_safe(self):
        for path in ("/System/Applications/Safari.app", "/usr/bin", "/usr", "/bin/ls", "/sbin"):
            self.assertFalse(trash.is_safe_to_trash(path), path)

    def test_top_level_folders_are_not_safe(self):
        for path in ("/", "/Applications", "/Library", "/Users", str(Path.home())):
            self.assertFalse(trash.is_safe_to_trash(path), path)

    def test_credential_folders_are_not_safe(self):
        for name in (".ssh", ".gnupg", ".aws", ".kube"):
            self.assertFalse(trash.is_safe_to_trash(str(Path.home() / name)), name)
        self.assertFalse(trash.is_safe_to_trash(str(Path.home() / "Library" / "Keychains")))

    def test_files_inside_credential_folders_are_not_safe(self):
        for folder in trash.CREDENTIAL_DIRS:
            for path in (folder / "key", folder / "nested" / "key"):
                self.assertFalse(trash.is_safe_to_trash(str(path)), str(path))

    def test_similarly_named_sibling_of_credential_folder_is_safe(self):
        with mock.patch.object(trash, "CREDENTIAL_DIRS", (self.root / ".ssh",)):
            self.assertTrue(trash.is_safe_to_trash(str(self.root / ".ssh-backup" / "key")))

    def test_link_into_credential_folder_is_not_safe(self):
        credential = self.root / ".ssh"
        credential.mkdir()
        (credential / "key").write_text("dummy")
        link = self.root / "innocent"
        os.symlink(credential, link)
        with mock.patch.object(trash, "CREDENTIAL_DIRS", (credential,)):
            self.assertFalse(trash.is_safe_to_trash(str(link / "key")))

    def test_credential_folder_that_is_a_link_is_not_safe(self):
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "key").write_text("dummy")
        credential = self.root / ".ssh"
        os.symlink(elsewhere, credential)
        with mock.patch.object(trash, "CREDENTIAL_DIRS", (credential,)):
            self.assertFalse(trash.is_safe_to_trash(str(credential / "key")))

    def test_folder_containing_credential_folder_is_not_safe(self):
        credential = self.root / "home" / ".ssh"
        credential.mkdir(parents=True)
        (credential / "key").write_text("dummy")
        with mock.patch.object(trash, "CREDENTIAL_DIRS", (credential,)):
            self.assertFalse(trash.is_safe_to_trash(str(self.root / "home")))
            self.assertFalse(trash.is_safe_to_trash(str(self.root)))
            self.assertTrue(trash.is_safe_to_trash(str(self.root / "home" / "other")))

    def test_sweeprs_own_folder_and_what_holds_it_are_not_safe(self):
        launcher = self.root / "Downloads" / "sweepr"
        (launcher / "lib").mkdir(parents=True)
        with mock.patch.object(trash, "SELF_DIR", str(launcher)):
            self.assertFalse(trash.is_safe_to_trash(str(launcher)))
            self.assertFalse(trash.is_safe_to_trash(str(launcher / "lib")))
            self.assertFalse(trash.is_safe_to_trash(str(launcher.parent)))
            self.assertTrue(trash.is_safe_to_trash(str(self.root / "elsewhere")))

    def test_a_fake_app_bundle_is_safe(self):
        app = make_app(self.root, "Notes")
        self.assertTrue(trash.is_safe_to_trash(app["path"]))

    def test_move_to_trash_refuses_a_protected_path_and_leaves_it_alone(self):
        launcher = self.root / "sweepr"
        launcher.mkdir()
        marker = launcher / "keep.txt"
        marker.write_text("keep")
        with mock.patch.object(trash, "SELF_DIR", str(launcher)):
            result = trash.move_to_trash([str(launcher)])
        self.assertEqual(result["success"], [])
        self.assertEqual(result["failed"][0]["error"], "Protected path")
        self.assertTrue(marker.exists())

    def test_symlink_into_a_protected_place_is_not_safe(self):
        link = self.root / "innocent.app"
        os.symlink("/usr", link)
        self.assertFalse(trash.is_safe_to_trash(str(link)))


if __name__ == "__main__":
    unittest.main()
