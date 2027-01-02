"""Known developer caches are offered as their own categories."""

import tempfile
import unittest
from pathlib import Path

from lib.orphan_scanner import DEVELOPER_CACHES, _developer_caches


class DeveloperCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def cache(self, name, files=("blob",)):
        path = self.root / name
        path.mkdir(parents=True)
        for f in files:
            (path / f).write_bytes(b"x" * 4096)
        return path

    def test_first_cut_is_the_agreed_five(self):
        self.assertEqual(
            [name for name, _ in DEVELOPER_CACHES],
            [
                "Xcode DerivedData",
                "npm Cache",
                "Yarn Cache",
                "pip Cache",
                "Homebrew Downloads",
            ],
        )

    def test_existing_cache_is_offered_with_its_category(self):
        path = self.cache("DerivedData")
        found = _developer_caches(set(), [("Xcode DerivedData", path)])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["path"], str(path))
        self.assertEqual(found[0]["category"], "Xcode DerivedData")
        self.assertGreater(found[0]["size"], 0)
        self.assertFalse(found[0]["protected"])

    def test_missing_and_empty_caches_are_skipped(self):
        empty = self.cache("empty", files=())
        found = _developer_caches(
            set(),
            [("npm Cache", self.root / "missing"), ("Yarn Cache", empty)],
        )
        self.assertEqual(found, [])

    def test_symlinked_cache_root_is_skipped(self):
        target = self.cache("elsewhere")
        link = self.root / "pip"
        link.symlink_to(target, target_is_directory=True)
        self.assertEqual(_developer_caches(set(), [("pip Cache", link)]), [])

    def test_already_seen_path_is_not_offered_twice(self):
        path = self.cache("Homebrew")
        seen = {str(path.resolve())}
        self.assertEqual(
            _developer_caches(seen, [("Homebrew Downloads", path)]), []
        )


if __name__ == "__main__":
    unittest.main()
