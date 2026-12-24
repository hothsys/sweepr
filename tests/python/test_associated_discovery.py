import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lib import associated_files
from lib.associated_files import _discover_candidates, find_associated_files


class AssociatedDiscoveryTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        for name in ("Documents", "Pictures", "Movies"):
            (self.home / name).mkdir()

    def test_bundle_id_folder_found_in_documents(self):
        (self.home / "Documents" / "com.example.catalog").mkdir()
        found = _discover_candidates("com.example.catalog", "CatalogApp", self.home)
        expected = str((self.home / "Documents" / "com.example.catalog").resolve())
        self.assertEqual([f["path"] for f in found], [expected])
        self.assertIs(found[0]["candidate"], True)

    def test_bundle_id_folder_at_home_root(self):
        (self.home / "com.example.catalog").mkdir()
        found = _discover_candidates("com.example.catalog", "CatalogApp", self.home)
        self.assertEqual(len(found), 1)

    def test_weak_matches_hidden(self):
        # App name alone, app name with a suffix, and a partial bundle id
        # are all weak evidence and stay hidden.
        (self.home / "Documents" / "CatalogApp").mkdir()
        (self.home / "Documents" / "Catalog App").mkdir()
        (self.home / "Documents" / "CatalogApp.app").mkdir()
        (self.home / "Pictures" / "com.example.catalog.backup").mkdir()
        (self.home / "Movies" / "catalog").mkdir()
        self.assertEqual(_discover_candidates("com.example.catalog", "CatalogApp", self.home), [])
        # No bundle id means no reliable identifier, so no candidates.
        self.assertEqual(_discover_candidates(None, "CatalogApp", self.home), [])

    def test_nested_matches_hidden(self):
        (self.home / "Documents" / "stuff").mkdir()
        (self.home / "Documents" / "stuff" / "com.example.catalog").mkdir()
        self.assertEqual(_discover_candidates("com.example.catalog", "CatalogApp", self.home), [])

    def test_symlinked_root_outside_scope_skipped(self):
        outside = self.home / "outside"
        (outside / "com.example.catalog").mkdir(parents=True)
        (self.home / "Documents").rmdir()
        (self.home / "Documents").symlink_to(outside, target_is_directory=True)
        self.assertEqual(_discover_candidates("com.example.catalog", "CatalogApp", self.home), [])

    def test_symlinked_candidate_skipped(self):
        target = self.home / "elsewhere"
        target.mkdir()
        (self.home / "Documents" / "com.example.catalog").symlink_to(
            target, target_is_directory=True
        )
        self.assertEqual(_discover_candidates("com.example.catalog", "CatalogApp", self.home), [])

    def test_regular_file_candidate_skipped(self):
        # Only folders are offered, as the docs say: a regular file named
        # exactly with the bundle id is not a candidate.
        (self.home / "Documents" / "com.example.catalog").write_text("not a folder")
        self.assertEqual(_discover_candidates("com.example.catalog", "CatalogApp", self.home), [])

    def test_standard_folders_never_candidates(self):
        self.assertEqual(_discover_candidates("Documents", "Documents", self.home), [])

    def test_default_scan_does_not_run_discovery(self):
        (self.home / "Documents" / "com.example.catalog").mkdir()
        app = self.home / "CatalogApp.app"
        app.mkdir()
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(associated_files, "SEARCH_LOCATIONS", []))
            stack.enter_context(
                mock.patch.object(associated_files, "_mdfind_search", return_value=[])
            )
            stack.enter_context(
                mock.patch.object(associated_files, "home_folders_for_app", return_value=[])
            )
            stack.enter_context(
                mock.patch.object(associated_files, "cli_links_into", return_value=[])
            )
            default = find_associated_files(
                "com.example.catalog", "CatalogApp", str(app), home=self.home
            )
            opted_in = find_associated_files(
                "com.example.catalog",
                "CatalogApp",
                str(app),
                discover=True,
                home=self.home,
            )
        self.assertEqual(default, [])
        self.assertEqual([f["candidate"] for f in opted_in], [True])


if __name__ == "__main__":
    unittest.main()
