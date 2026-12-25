"""Finding brew, which decides whether its tab is shown."""

import os
import unittest
from unittest import mock

from lib import brew_scanner


class FindBrewTest(unittest.TestCase):
    def test_missing_brew(self):
        with mock.patch("shutil.which", return_value=None), mock.patch(
            "os.access", return_value=False
        ):
            self.assertIsNone(brew_scanner.find_brew())

    def test_brew_outside_path_is_found_and_added(self):
        with mock.patch.dict(os.environ, {"PATH": "/usr/bin"}), mock.patch.dict(
            brew_scanner._BREW_ENV
        ), mock.patch("shutil.which", return_value=None), mock.patch(
            "os.access", return_value=True
        ):
            self.assertEqual(brew_scanner.find_brew(), "/opt/homebrew/bin/brew")
            self.assertIn("/opt/homebrew/bin", brew_scanner._BREW_ENV["PATH"])
