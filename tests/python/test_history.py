import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lib import history, trash


class RemovalHistory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        (self.home / ".Trash").mkdir()
        patcher = mock.patch.object(Path, "home", return_value=self.home)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.item = self.home / "leftover.txt"
        self.item.write_text("mine")

    def remove(self):
        self.assertEqual(trash.move_to_trash([str(self.item)])["failed"], [])
        return history.entries()[0]

    def test_removal_is_listed_and_restored(self):
        entry = self.remove()
        self.assertEqual((entry["path"], entry["state"]), (str(self.item), "restorable"))
        self.assertTrue(history.restore(entry["id"])[0])
        self.assertEqual(self.item.read_text(), "mine")
        self.assertEqual(history.entries()[0]["state"], "restored")

    def test_occupied_location_is_refused(self):
        entry = self.remove()
        self.item.write_text("newer")
        ok, message, _ = history.restore(entry["id"])
        self.assertFalse(ok)
        self.assertIn("already at", message)
        self.assertEqual(self.item.read_text(), "newer")

    def test_a_different_item_with_the_same_trash_name_is_not_restored(self):
        entry = self.remove()
        other = self.home / "other"
        other.write_text("someone else")
        os.replace(other, self.home / ".Trash" / "leftover.txt")
        self.assertFalse(history.restore(entry["id"])[0])
        self.assertFalse(self.item.exists())

    def test_finder_removal_is_not_restorable(self):
        history.record(str(self.home / "x"), None, None)
        entry = history.entries()[0]
        self.assertEqual(entry["state"], "not_restorable")
        self.assertFalse(history.restore(entry["id"])[0])


if __name__ == "__main__":
    unittest.main()
