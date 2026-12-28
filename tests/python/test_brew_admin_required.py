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
                    self.assertIs(run.call_args[1]["start_new_session"], True)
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

    def test_skipping_autoremove_keeps_unused_dependencies(self):
        result = subprocess.CompletedProcess([], 0, "Removed\n", "")
        with mock.patch.object(brew_scanner.subprocess, "run", return_value=result) as run:
            self.assertEqual(
                brew_scanner.uninstall_package("example", "formula", autoremove=False),
                {"success": True, "output": "Removed", "autoremoved": []},
            )
        # One brew call only, and `brew uninstall` itself is told not to autoremove
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args[0][0], ["brew", "uninstall", "example"])
        self.assertEqual(run.call_args[1]["env"]["HOMEBREW_NO_AUTOREMOVE"], "1")
        self.assertNotIn("HOMEBREW_NO_AUTOREMOVE", brew_scanner._BREW_ENV)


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


class BrewDetachedFromTerminalTest(unittest.TestCase):
    """Every brew subprocess must start in a new session, detached from the
    controlling tty, so a sudo prompt inside brew cannot leak onto the
    terminal that launched the server (#82)."""

    def assert_all_calls_detached(self, run):
        self.assertTrue(run.call_args_list)
        for call in run.call_args_list:
            self.assertIs(call[1].get("start_new_session"), True, call)

    def test_uninstall_and_autoremove_detach(self):
        ok = subprocess.CompletedProcess([], 0, "Removed\n", "")
        with mock.patch.object(brew_scanner.subprocess, "run", return_value=ok) as run:
            brew_scanner.uninstall_package("example", "cask")
        # The successful uninstall also runs brew autoremove.
        self.assertEqual(run.call_count, 2)
        self.assert_all_calls_detached(run)

    def test_untap_detaches(self):
        listed = subprocess.CompletedProcess([], 0, "", "")
        untapped = subprocess.CompletedProcess([], 0, "", "")
        with mock.patch.object(
            brew_scanner.subprocess, "run", side_effect=[listed, untapped]
        ) as run:
            self.assertEqual(brew_scanner.untap_if_unused("owner/tap"), (True, ""))
        self.assertEqual(run.call_count, 2)
        self.assert_all_calls_detached(run)

    def test_read_only_brew_calls_detach(self):
        cases = (
            (
                "package_install_status",
                lambda: brew_scanner.package_install_status("example", "cask"),
                subprocess.CompletedProcess([], 0, "example\n", ""),
            ),
            (
                "_find_cellar_path",
                brew_scanner._find_cellar_path,
                subprocess.CompletedProcess([], 0, "/nonexistent\n", ""),
            ),
            (
                "scan_homebrew",
                brew_scanner.scan_homebrew,
                subprocess.CompletedProcess([], 0, '{"formulae": [], "casks": []}', ""),
            ),
        )
        for name, invoke, result in cases:
            with self.subTest(name=name), ExitStack() as stack:
                run = stack.enter_context(
                    mock.patch.object(brew_scanner.subprocess, "run", return_value=result)
                )
                if name == "scan_homebrew":
                    stack.enter_context(
                        mock.patch.object(brew_scanner, "_get_cellar_path", return_value="")
                    )
                invoke()
                self.assert_all_calls_detached(run)
