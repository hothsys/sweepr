"""Tests for the re-check before trashing (sweepr #127).

A scan records each offered item's identity; right before the move the item
is re-checked against it. Changed, replaced or vanished items are skipped
with the reason, unchanged items move, and a changed app bundle keeps its
associated files with it. Everything runs on temporary folders with a fake
home, so the Trash is a temp folder and no real file is moved.

Standard library only. Run from the repo root:
    python3 -m unittest discover -s tests/python -v
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lib import handlers as server
from lib import history, trash


class RecheckSetup:
    """Temp home/work folders shared by the test cases below."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "home"
        (self.home / ".Trash").mkdir(parents=True)
        self.work = self.root / "work"
        self.work.mkdir()
        # move_to_trash puts items in Path.home() / ".Trash"
        env = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)

    def make_file(self, name="notes.txt", text="hello"):
        path = self.work / name
        path.write_text(text)
        return path


class RecheckTest(RecheckSetup, unittest.TestCase):
    def test_unchanged_item_moves(self):
        path = self.make_file()
        expected = {str(path): trash.item_identity(path)}
        result = trash.move_to_trash([str(path)], expected)
        self.assertEqual(result["success"], [str(path)])
        self.assertEqual(result["failed"], [])
        self.assertEqual(result["skipped"], [])
        self.assertFalse(path.exists())
        self.assertEqual((self.home / ".Trash" / "notes.txt").read_text(), "hello")

    def test_item_changed_in_place_is_skipped(self):
        path = self.make_file()
        expected = {str(path): trash.item_identity(path)}
        path.write_text("hello, with new work in it")
        result = trash.move_to_trash([str(path)], expected)
        self.assertEqual(result["success"], [])
        self.assertEqual(result["failed"], [])
        self.assertEqual(
            result["skipped"], [{"path": str(path), "reason": "changed since the scan"}]
        )
        self.assertEqual(path.read_text(), "hello, with new work in it")
        self.assertFalse((self.home / ".Trash" / "notes.txt").exists())

    def test_replaced_item_is_skipped_even_with_same_size_and_dates(self):
        path = self.make_file()
        identity = trash.item_identity(path)
        # A different item renamed over the path, as an update or reinstall
        # lands: same name, size and timestamps, different inode
        replacement = self.make_file("replacement.txt", "HELLO")
        os.utime(replacement, ns=(identity[4], identity[4]))
        os.replace(replacement, path)
        result = trash.move_to_trash([str(path)], {str(path): identity})
        self.assertEqual(result["success"], [])
        self.assertEqual(
            result["skipped"], [{"path": str(path), "reason": "was replaced since the scan"}]
        )
        self.assertEqual(path.read_text(), "HELLO")

    def test_item_replaced_by_a_link_is_skipped(self):
        path = self.make_file()
        identity = trash.item_identity(path)
        link = self.work / "link.txt"
        os.symlink(self.home, link)
        os.replace(link, path)
        result = trash.move_to_trash([str(path)], {str(path): identity})
        self.assertEqual(result["success"], [])
        self.assertEqual(result["skipped"][0]["reason"], "was replaced since the scan")
        self.assertTrue(path.is_symlink())

    def test_missing_item_is_skipped_not_failed(self):
        path = self.make_file()
        expected = {str(path): trash.item_identity(path)}
        path.unlink()
        result = trash.move_to_trash([str(path)], expected)
        self.assertEqual(result["success"], [])
        self.assertEqual(result["failed"], [])
        self.assertEqual(result["skipped"], [{"path": str(path), "reason": "no longer exists"}])

    def test_folder_with_a_new_child_is_skipped(self):
        folder = self.work / "support"
        folder.mkdir()
        (folder / "data.txt").write_text("old")
        # Pin the folder's times to the epoch first: adding a child right
        # after the identity is recorded does not reliably move a folder's
        # modification time (ext4 often leaves it unchanged), so without
        # this the test passes or fails depending on the filesystem
        os.utime(folder, ns=(0, 0))
        expected = {str(folder): trash.item_identity(folder)}
        (folder / "new-work.txt").write_text("written after the scan")
        result = trash.move_to_trash([str(folder)], expected)
        self.assertEqual(result["success"], [])
        self.assertEqual(result["skipped"][0]["reason"], "changed since the scan")
        self.assertTrue((folder / "new-work.txt").exists())

    def test_unchanged_folder_moves(self):
        folder = self.work / "support"
        folder.mkdir()
        (folder / "data.txt").write_text("old")
        expected = {str(folder): trash.item_identity(folder)}
        result = trash.move_to_trash([str(folder)], expected)
        self.assertEqual(result["success"], [str(folder)])
        self.assertTrue((self.home / ".Trash" / "support" / "data.txt").exists())

    def test_item_without_a_recorded_identity_is_skipped(self):
        # Fail closed: a scan identity that could not be recorded (or a path
        # the scan never recorded) has nothing to confirm against
        path = self.make_file()
        for expected in ({str(path): None}, {}):
            result = trash.move_to_trash([str(path)], expected)
            self.assertEqual(result["success"], [])
            self.assertEqual(
                result["skipped"][0]["reason"], "could not be verified against the scan"
            )
            self.assertTrue(path.exists())

    def test_one_changed_item_does_not_stop_the_others(self):
        changed = self.make_file("changed.txt")
        steady = self.make_file("steady.txt")
        expected = {str(p): trash.item_identity(p) for p in (changed, steady)}
        changed.write_text("changed after the scan")
        result = trash.move_to_trash([str(changed), str(steady)], expected)
        self.assertEqual(result["success"], [str(steady)])
        self.assertEqual([s["path"] for s in result["skipped"]], [str(changed)])
        self.assertTrue(changed.exists())
        self.assertFalse(steady.exists())

    def test_history_records_only_what_actually_moved(self):
        # Removal history (#125) must reflect the re-check outcome: the
        # skipped item was never removed, so it gets no history entry
        changed = self.make_file("changed.txt")
        steady = self.make_file("steady.txt")
        expected = {str(p): trash.item_identity(p) for p in (changed, steady)}
        changed.write_text("changed after the scan")
        trash.move_to_trash([str(changed), str(steady)], expected)
        self.assertEqual([e["path"] for e in history.entries()], [str(steady)])


class FakeHandler(server.RequestHandler):
    """The real trash handlers, with the socket and request parsing left out."""

    def __init__(self, body):
        self._body = body
        self.sent = []

    def _send_json(self, data, status=200):
        self.sent.append((status, data))


class HandlerRecheckTest(RecheckSetup, unittest.TestCase):
    def setUp(self):
        super().setUp()
        for store in (
            server._offered_files,
            server._app_identities,
            server._offered_orphans,
        ):
            store.clear()
            self.addCleanup(store.clear)

    def test_changed_app_keeps_its_files_and_is_not_quit(self):
        bundle = self.work / "Notes.app"
        (bundle / "Contents").mkdir(parents=True)
        support = self.work / "notes-support"
        support.mkdir()
        (support / "data.txt").write_text("data")
        app = {
            "name": "Notes",
            "path": str(bundle),
            "bundle_id": "com.example.notes",
            "is_system": False,
            "size": 1024,
        }
        # Pin the bundle's times to the epoch first, as in
        # test_folder_with_a_new_child_is_skipped: a child added right after
        # the identity is recorded does not reliably move the modification
        # time, which would make this test filesystem-dependent
        os.utime(bundle, ns=(0, 0))
        with server._offered_lock:
            server._app_identities[app["path"]] = trash.item_identity(bundle)
            server._offered_files[app["path"]] = {str(support): trash.item_identity(support)}
        # An update lands after the scan: a new file at the bundle's top level
        (bundle / "UpdatedMarker").write_text("new version")

        quit_calls = []
        patches = {
            "find_app": lambda identifier: app,
            "quit_app": lambda path: quit_calls.append(path) or {"ok": True},
            "find_login_items": lambda path: [],
            "delete_login_items": lambda items: [],
            "_invalidate_apps": lambda: None,
            "disk_usage": lambda path: (0, 0),
        }
        with mock.patch.multiple(server, **patches):
            handler = FakeHandler({"include_app": True, "file_paths": [str(support)]})
            handler._handle_trash(app["path"])

        status, data = handler.sent[0]
        self.assertEqual(status, 200)
        self.assertEqual(data["success"], [])
        self.assertEqual(data["failed"], [])
        self.assertEqual(
            data["skipped"],
            [
                {"path": app["path"], "reason": "changed since the scan"},
                {
                    "path": str(support),
                    "reason": "not removed because the app changed since the scan",
                },
            ],
        )
        self.assertEqual(quit_calls, [], "a changed app must not be quit either")
        self.assertTrue(bundle.exists())
        self.assertTrue((support / "data.txt").exists())

    def test_files_view_records_the_bundle_identity_it_shows(self):
        # The bundle baseline is recorded again when the confirm view loads
        # its files, so a rescan between the app list and the confirm view
        # cannot leave the re-check comparing against a scan the user
        # never confirmed from
        bundle = self.work / "Notes.app"
        (bundle / "Contents").mkdir(parents=True)
        app = {
            "name": "Notes",
            "path": str(bundle),
            "bundle_id": "com.example.notes",
            "is_system": False,
            "size": 1024,
        }
        with server._offered_lock:
            server._app_identities[app["path"]] = ("stale",)
        patches = {
            "find_app": lambda identifier: app,
            "find_associated_files": lambda *args, **kwargs: [],
            "_other_apps": lambda app: [],
        }
        with mock.patch.multiple(server, **patches):
            handler = FakeHandler({})
            handler._handle_files(app["path"])
        self.assertEqual(handler.sent[0][0], 200)
        self.assertEqual(server._app_identities[app["path"]], trash.item_identity(bundle))

    def test_retry_token_covers_failed_files_not_skipped_ones(self):
        # Bundle moves, one file fails, one is skipped for changing: the
        # retry token (for after the bundle is gone) names only the failed
        # file; the changed one needs a rescan, not a retry
        bundle = self.work / "Notes.app"
        (bundle / "Contents").mkdir(parents=True)
        failed = self.work / "notes-support"
        failed.mkdir()
        changed = self.work / "notes-cache"
        changed.mkdir()
        app = {
            "name": "Notes",
            "path": str(bundle),
            "bundle_id": "com.example.notes",
            "is_system": False,
            "size": 1024,
        }
        with server._offered_lock:
            server._app_identities[app["path"]] = trash.item_identity(bundle)
            server._offered_files[app["path"]] = {
                str(failed): trash.item_identity(failed),
                str(changed): trash.item_identity(changed),
            }
        server._trash_retries.clear()
        self.addCleanup(server._trash_retries.clear)
        patches = {
            "find_app": lambda identifier: app,
            "quit_app": lambda path: {"ok": True},
            "find_login_items": lambda path: [],
            "delete_login_items": lambda items: [],
            "_invalidate_apps": lambda: None,
            "disk_usage": lambda path: (0, 0),
            "_trash": mock.Mock(
                side_effect=[
                    {"success": [app["path"]], "failed": [], "skipped": []},
                    {
                        "success": [],
                        "failed": [{"path": str(failed), "error": "busy"}],
                        "skipped": [{"path": str(changed), "reason": "changed since the scan"}],
                    },
                ]
            ),
        }
        with mock.patch.multiple(server, **patches):
            handler = FakeHandler({"include_app": True, "file_paths": [str(failed), str(changed)]})
            handler._handle_trash(app["path"])

        status, data = handler.sent[0]
        self.assertEqual(status, 200)
        self.assertEqual(data["success"], [app["path"]])
        self.assertEqual(data["retry_paths"], [str(failed)])
        self.assertEqual(
            data["skipped"], [{"path": str(changed), "reason": "changed since the scan"}]
        )

    def test_changed_orphan_is_skipped_and_reported(self):
        orphan = self.make_file("orphan.txt")
        with server._offered_lock:
            server._offered_orphans[str(orphan)] = trash.item_identity(orphan)
        orphan.write_text("new data after the orphan scan")
        handler = FakeHandler({"paths": [str(orphan)]})
        handler._handle_orphan_trash()
        status, data = handler.sent[0]
        self.assertEqual(status, 200)
        self.assertEqual(data["success"], [])
        self.assertEqual(
            data["skipped"], [{"path": str(orphan), "reason": "changed since the scan"}]
        )
        self.assertTrue(orphan.exists())


if __name__ == "__main__":
    unittest.main()
