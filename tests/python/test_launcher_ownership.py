"""Do not run the real installer or write /Applications for these tests."""

import importlib.util
import pathlib
import plistlib
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "launcher_guard", ROOT / "launchagent/launcher_guard.py"
)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def legacy_launcher():
    old_script = (ROOT / "launchagent/install.sh").read_text()
    shell_template = old_script.split("<< LAUNCHER\n", 1)[1].split("\nLAUNCHER\n", 1)[0] + "\n"
    return (
        shell_template.replace('"$FULL_PATH"', '"/bin:/usr/bin"', 1)
        .replace("$PORT", "47836", 1)
        .replace('"$PYTHON"', '"/opt/homebrew/bin/python3"', 1)
        .replace('"$SERVER_SCRIPT"', '"/Users/example/Sweepr/server.py"', 1)
        .replace("\\$", "$")
    )


def fake_bundle(path, *, marker=None, launcher=None):
    contents = path / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    (contents / "Resources").mkdir()
    (contents / "Info.plist").write_bytes(plistlib.dumps(guard.EXPECTED_INFO))
    executable = contents / "MacOS" / "Sweepr"
    executable.write_text(launcher or legacy_launcher())
    executable.chmod(0o755)
    if marker is not None:
        (contents / guard.MARKER_NAME).write_bytes(marker)
    return path


class LauncherOwnershipTests(unittest.TestCase):
    def test_unrelated_app_with_the_same_identifier_is_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = fake_bundle(pathlib.Path(tmp) / "Sweepr.app", launcher="#!/bin/bash\nexit 0\n")
            with self.assertRaises(guard.UnownedLauncher):
                guard.remove_verified(target)
            self.assertTrue((target / "Contents/MacOS/Sweepr").exists())

    def test_missing_allowed_but_dangling_symlink_and_plain_file_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = pathlib.Path(tmp) / "Sweepr.app"
            self.assertFalse(guard.remove_verified(target))
            target.symlink_to(pathlib.Path(tmp) / "missing")
            with self.assertRaises(guard.UnownedLauncher):
                guard.remove_verified(target)
            self.assertTrue(target.is_symlink())
            target.unlink()
            target.write_text("unrelated file")
            with self.assertRaises(guard.UnownedLauncher):
                guard.remove_verified(target)
            self.assertEqual(target.read_text(), "unrelated file")

    def test_marked_bundle_removed_without_following_a_link_instead(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = pathlib.Path(tmp)
            target = fake_bundle(home / "Sweepr.app", marker=guard.MARKER_BODY)
            other = home / "outside"
            other.write_text("keep")
            icon = target / "Contents/Resources/Sweepr.icns"
            icon.symlink_to(other)
            with self.assertRaises(guard.UnownedLauncher):
                guard.remove_verified(target)
            icon.unlink()
            self.assertTrue(guard.remove_verified(target))
            self.assertFalse(target.exists())
            self.assertEqual(other.read_text(), "keep")

    def test_genuine_legacy_launcher_can_be_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = pathlib.Path(tmp) / "Sweepr.app"
            old_launcher = legacy_launcher()
            fake_bundle(target, launcher=old_launcher)
            self.assertTrue(guard.remove_verified(target))
            self.assertFalse(target.exists())
            fake_bundle(target, marker=guard.MARKER_BODY, launcher=old_launcher)
            self.assertTrue(guard.remove_verified(target))

    def test_changed_object_is_never_recursively_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            target = fake_bundle(base / "Sweepr.app", marker=guard.MARKER_BODY)
            identity = guard.inspect(target)
            # A changed inode at the second, post-move check must stop removal.
            with patch.object(
                guard, "inspect", side_effect=[identity, (42, 43)]
            ), self.assertRaises(guard.UnownedLauncher):
                guard.remove_verified(target)
            preserved = list(base.glob(".sweepr-remove-*/Sweepr.app"))
            self.assertEqual(len(preserved), 1)
            self.assertEqual(
                (preserved[0] / "Contents" / guard.MARKER_NAME).read_bytes(), guard.MARKER_BODY
            )

    def test_guard_and_exclusive_creation_precede_launchagent_changes(self):
        install = (ROOT / "launchagent/install.sh").read_text()
        uninstall = (ROOT / "launchagent/uninstall.sh").read_text()
        self.assertLess(
            install.index('launcher_guard.py" --remove'), install.index('mkdir "$APP_DEST"')
        )
        self.assertLess(install.index('mkdir "$APP_DEST"'), install.index("launchctl unload"))
        self.assertLess(
            uninstall.index('launcher_guard.py" --remove'), uninstall.index("launchctl unload")
        )
        self.assertNotIn('rm -rf "$APP_DEST"', install)
        self.assertNotIn('rm -rf "$APP_PATH"', uninstall)
