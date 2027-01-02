"""Every category the scanners report has its plain line in the UI."""

import re
import unittest
from pathlib import Path

from lib.associated_files import SEARCH_LOCATIONS
from lib.orphan_scanner import DEVELOPER_CACHES, SCAN_LOCATIONS

CATEGORIES_JS = Path(__file__).resolve().parents[2] / "static" / "js" / "categories.js"
# Categories set directly in the scanners rather than from a location list
OTHER = ("Home Folder", "Command-line Tools", "Web Shortcut", "Leftover")


class CategoryLineTests(unittest.TestCase):
    def test_every_category_has_a_line(self):
        block = CATEGORIES_JS.read_text().split("const CATEGORY_INFO = {")[1].split("\n};")[0]
        described = {
            quoted or bare
            for quoted, bare in re.findall(r'^  (?:"([^"]+)"|(\w+)):', block, re.MULTILINE)
        }
        wanted = {name for name, _ in SEARCH_LOCATIONS + SCAN_LOCATIONS + DEVELOPER_CACHES} | set(
            OTHER
        )
        self.assertEqual(wanted - described, set())


if __name__ == "__main__":
    unittest.main()
