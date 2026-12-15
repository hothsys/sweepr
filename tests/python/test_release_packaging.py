"""Keep the release bundle aligned with the documented quick start."""

import re
import stat
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def manifest(workflow):
    """Extract the literal, top-level artifact entries from a thin caller."""
    text = (ROOT / ".github" / "workflows" / f"{workflow}.yml").read_text()
    block = re.search(r"(?m)^      artifact-path: \|\n((?:^        \S[^\n]*\n)+)", text)
    if not block:
        raise AssertionError(f"{workflow}.yml has no literal artifact manifest")
    return {entry.strip() for entry in block[1].splitlines()}


class ReleasePackagingTests(unittest.TestCase):
    def test_build_and_release_ship_documented_launcher(self):
        readme = (ROOT / "README.md").read_text()
        self.assertIn("./server.sh start", readme)
        self.assertIn("./server.sh stop", readme)
        build, release = manifest("build"), manifest("release")
        self.assertEqual(build, release)
        self.assertIn("server.sh", build)
        self.assertTrue((ROOT / "server.sh").stat().st_mode & stat.S_IXUSR)
