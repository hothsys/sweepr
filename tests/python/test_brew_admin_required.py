"""Exercise brew error handling without running brew or sudo."""

import subprocess
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lib import brew_scanner


class BrewAdminRequiredTest(unittest.TestCase):
    def test_authentication_required_does_not_run_autoremove(self):
        errors = (
            "sudo: a terminal is required to read the password\nsudo: a password is required",
            "  sudo: no tty present and no askpass program specified",
        )
        for error in errors:
            for package_type in ("cask", "formula"):
                with self.subTest(error=error, package_type=package_type), ExitStack() as stack:
                    run = stack.enter_context(
                        mock.patch.object(
                            brew_scanner.subprocess,
                            "run",
                            return_value=subprocess.CompletedProcess([], 1, "", error),
                        )
                    )
                    autoremove = stack.enter_context(mock.patch.object(brew_scanner, "_autoremove"))
                    result = brew_scanner.uninstall_package("example", package_type)
                    self.assertFalse(result["success"])
                    self.assertEqual(result["code"], "brew_admin_required")
                    kind = "--cask" if package_type == "cask" else "--formula"
                    self.assertEqual(
                        result["terminal_command"],
                        f"HOMEBREW_NO_AUTOREMOVE=1 brew uninstall {kind} example",
                    )
                    self.assertEqual(run.call_args[1]["stdin"], subprocess.DEVNULL)
                    self.assertEqual(run.call_count, 1)
                    autoremove.assert_not_called()

    def test_unrelated_error_preserves_the_message(self):
        error = "Error: package is still required by another formula"
        with mock.patch.object(
            brew_scanner.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 1, "", error),
        ):
            self.assertEqual(
                brew_scanner.uninstall_package("example", "formula"),
                {"success": False, "error": error},
            )

    def test_handoff_targets_selected_package_not_item_named_in_error(self):
        error = "Uninstalling a different item\nsudo: a password is required"
        with mock.patch.object(
            brew_scanner.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 1, "", error),
        ):
            result = brew_scanner.uninstall_package("example", "cask", zap=True)
        self.assertEqual(
            result["terminal_command"], "HOMEBREW_NO_AUTOREMOVE=1 brew uninstall --cask example"
        )

    def test_success_preserves_autoremove(self):
        result = subprocess.CompletedProcess([], 0, "Removed\n", "")
        with mock.patch.object(
            brew_scanner.subprocess, "run", return_value=result
        ), mock.patch.object(brew_scanner, "_autoremove", return_value=["dependency"]):
            self.assertEqual(
                brew_scanner.uninstall_package("example", "formula"),
                {"success": True, "output": "Removed", "autoremoved": ["dependency"]},
            )


class BrewInstallStatusTest(unittest.TestCase):
    def test_fresh_inventory_distinguishes_all_three_states(self):
        cases = (
            ("example", 0, "homebrew/cask/example\n", "installed"),
            ("example", 0, "unrelated\n", "not_listed"),
            ("example", 1, "", "unknown"),
            ("owner/tap/example", 0, "example\n", "unknown"),
            ("example", 0, "unexpected output!\n", "unknown"),
        )
        for name, code, stdout, expected in cases:
            with self.subTest(name=name, code=code, stdout=stdout):
                result = subprocess.CompletedProcess([], code, stdout, "")
                with mock.patch.object(brew_scanner.subprocess, "run", return_value=result) as run:
                    self.assertEqual(brew_scanner.package_install_status(name, "cask"), expected)
                self.assertEqual(run.call_args[0][0], ["brew", "list", "--cask", "--full-name"])

    def test_invalid_input_never_runs_brew(self):
        with mock.patch.object(brew_scanner.subprocess, "run") as run:
            self.assertEqual(brew_scanner.package_install_status("--force", "cask"), "unknown")
            self.assertEqual(brew_scanner.package_install_status("example", "other"), "unknown")
        run.assert_not_called()
