"""Tests for the read-only Startup Items inventory (sweepr #93).

Fixture plists in a temp home, fake read-only command runner. Nothing here
touches a real launchd, login item, or startup configuration. Run from the
repo root:
    python3 -m unittest discover -s tests/python -v
"""

import hashlib
import os
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from lib import startup_items

GUI = f"gui/{os.getuid()}" if hasattr(os, "getuid") else "gui/501"


def write_plist(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        plistlib.dump(data, f)


def write_app(apps_dir, name, bundle_id):
    bundle = apps_dir / f"{name}.app"
    write_plist(
        bundle / "Contents" / "Info.plist",
        {"CFBundleName": name, "CFBundleIdentifier": bundle_id},
    )
    exe = bundle / "Contents" / "MacOS" / name.replace(" ", "")
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text("stub\n")
    return bundle


class FakeRunner:
    """Answers only the read-only listings, records every argv."""

    def __init__(
        self,
        loaded=None,
        disabled=None,
        login_items=(),
        dumpbtm=None,
        processes=(),
        fail=(),
    ):
        self.calls = []
        self.loaded = loaded or {}
        self.disabled = disabled or {}
        self.login_items = login_items
        self.dumpbtm = dumpbtm
        self.processes = processes
        self.fail = set(fail)

    def __call__(self, argv):
        self.calls.append(list(argv))
        tool = argv[0]
        if tool in self.fail:
            return 1, "", f"{tool}: not permitted"
        if argv[:2] == ["launchctl", "print"]:
            domain = argv[2]
            lines = ["services = {"]
            for label, pid in self.loaded.get(domain, {}).items():
                lines.append(f"\t{pid}\t-\t{label}")
            lines.append("}")
            return 0, "\n".join(lines), ""
        if argv[:2] == ["launchctl", "print-disabled"]:
            domain = argv[2]
            lines = ["disabled services = {"]
            for label, is_disabled in self.disabled.get(domain, {}).items():
                lines.append('\t"{}" => {}'.format(label, "true" if is_disabled else "false"))
            lines.append("}")
            return 0, "\n".join(lines), ""
        if tool == "osascript":
            out = "".join(
                "{}\t{}\t{}\n".format(name, path, "true" if hidden else "false")
                for name, path, hidden in self.login_items
            )
            return 0, out, ""
        if argv[:2] == ["sfltool", "dumpbtm"]:
            if self.dumpbtm is None:
                return 1, "", "sfltool: must be run as root"
            return 0, self.dumpbtm, ""
        if tool == "ps":
            return 0, "".join(f"{pid} {comm}\n" for pid, comm in self.processes), ""
        raise AssertionError(f"unexpected command: {argv!r}")


class StartupItemsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.user_agents = self.home / "Library" / "LaunchAgents"
        self.shared_agents = Path(self.tmp.name) / "Library" / "LaunchAgents"
        self.daemons = Path(self.tmp.name) / "Library" / "LaunchDaemons"
        self.system_agents = Path(self.tmp.name) / "System" / "Library" / "LaunchAgents"
        self.apps_dir = self.home / "Applications"
        for folder in (self.user_agents, self.shared_agents, self.daemons, self.system_agents):
            folder.mkdir(parents=True)

    def sources(self):
        sources = startup_items.default_sources(self.home)
        paths = {
            "user_launch_agents": self.user_agents,
            "shared_launch_agents": self.shared_agents,
            "launch_daemons": self.daemons,
            "system_launch_agents": self.system_agents,
            "system_launch_daemons": Path(self.tmp.name) / "missing",
        }
        for source in sources:
            if source["id"] in paths:
                source["path"] = str(paths[source["id"]])
        return sources

    def scan(self, runner=None, lister=None):
        return startup_items.scan_startup_items(
            sources=self.sources(),
            runner=runner or FakeRunner(),
            app_dirs=[self.apps_dir],
            lister=lister,
            home=self.home,
        )

    def by_name(self, result, name):
        for item in result["items"]:
            if item["name"] == name:
                return item
        self.fail(f"no item named {name!r} in {[i['name'] for i in result['items']]!r}")

    def test_enabled_running_and_attributed_by_label(self):
        bundle = write_app(self.apps_dir, "Pine Notes", "com.example.pinenotes")
        helper = bundle / "Contents" / "MacOS" / "PineNotes"
        write_plist(
            self.user_agents / "com.example.pinenotes.helper.plist",
            {"Label": "com.example.pinenotes.helper", "Program": str(helper), "RunAtLoad": True},
        )
        runner = FakeRunner(loaded={GUI: {"com.example.pinenotes.helper": 4242}})
        item = self.by_name(self.scan(runner), "com.example.pinenotes.helper")
        self.assertTrue(item["configured"])
        self.assertTrue(item["enabled"])
        self.assertTrue(item["running"])
        self.assertEqual(item["pid"], 4242)
        self.assertTrue(item["target_exists"])
        self.assertFalse(item["missing_target"])
        self.assertEqual(item["attributed_app"], "Pine Notes")

    def test_disabled_plist_and_override(self):
        write_plist(
            self.user_agents / "com.example.off.plist",
            {"Label": "com.example.off", "Program": "/bin/true", "Disabled": True},
        )
        write_plist(
            self.user_agents / "com.example.override.plist",
            {"Label": "com.example.override", "Program": "/bin/true"},
        )
        runner = FakeRunner(disabled={GUI: {"com.example.override": True}})
        result = self.scan(runner)
        self.assertFalse(self.by_name(result, "com.example.off")["enabled"])
        self.assertFalse(self.by_name(result, "com.example.override")["enabled"])

    def test_orphaned_only_when_target_confirmed_absent(self):
        gone_dir = self.home / "Library" / "Application Support" / "gone"
        gone_dir.mkdir(parents=True)
        write_plist(
            self.user_agents / "com.example.gone.plist",
            {"Label": "com.example.gone", "Program": str(gone_dir / "helper")},
        )
        # Relative program: resolves through launchd's PATH, so existence is
        # unknown and it must not be flagged missing.
        write_plist(
            self.user_agents / "com.example.relative.plist",
            {"Label": "com.example.relative", "ProgramArguments": ["some-tool", "--flag"]},
        )
        result = self.scan()
        gone = self.by_name(result, "com.example.gone")
        self.assertFalse(gone["target_exists"])
        self.assertTrue(gone["missing_target"])
        relative = self.by_name(result, "com.example.relative")
        self.assertIsNone(relative["target_exists"])
        self.assertFalse(relative["missing_target"])

    def test_malformed_and_unattributable(self):
        (self.user_agents / "com.example.broken.plist").write_text("not a plist {{{")
        write_plist(
            self.user_agents / "org.mystery.agent.plist",
            {"Label": "org.mystery.agent", "Program": "/bin/true"},
        )
        result = self.scan()
        broken = self.by_name(result, "com.example.broken")
        self.assertTrue(broken["configured"])
        self.assertIsNone(broken["enabled"])
        self.assertIsNone(broken["running"])
        self.assertIsNone(broken["target_exists"])
        self.assertFalse(broken["missing_target"])
        self.assertTrue(broken["parse_error"])
        self.assertEqual(broken["attributed_app"], "unknown")
        mystery = self.by_name(result, "org.mystery.agent")
        self.assertEqual(mystery["attributed_app"], "unknown")
        self.assertIsNone(mystery["attributed_bundle_id"])

    def test_unknown_when_launchctl_cannot_be_read(self):
        write_plist(
            self.user_agents / "com.example.agent.plist",
            {"Label": "com.example.agent", "Program": "/bin/true"},
        )
        item = self.by_name(self.scan(FakeRunner(fail=("launchctl",))), "com.example.agent")
        self.assertTrue(item["configured"])
        self.assertIsNone(item["enabled"])
        self.assertIsNone(item["running"])

    def test_system_entries_labelled_and_never_missing_leftovers(self):
        gone_dir = Path(self.tmp.name) / "System" / "Library" / "CoreServices"
        gone_dir.mkdir(parents=True)
        write_plist(
            self.system_agents / "com.apple.example.plist",
            {"Label": "com.apple.example", "Program": str(gone_dir / "gone")},
        )
        item = self.by_name(self.scan(), "com.apple.example")
        self.assertTrue(item["is_system"])
        self.assertFalse(item["missing_target"])
        source = next(s for s in self.scan()["sources"] if s["id"] == "system_launch_agents")
        self.assertEqual(source["status"], "ok")
        self.assertEqual(source["count"], 1)

    def test_unreadable_source_degrades_without_hiding_others(self):
        write_plist(
            self.user_agents / "com.example.agent.plist",
            {"Label": "com.example.agent", "Program": "/bin/true"},
        )

        def lister(path):
            if Path(path) == self.shared_agents:
                raise PermissionError("denied")
            return sorted(Path(path).iterdir())

        result = self.scan(lister=lister)
        shared = next(s for s in result["sources"] if s["id"] == "shared_launch_agents")
        self.assertEqual(shared["status"], "could_not_read")
        self.assertIn("Could not read", shared["error"])
        self.assertEqual(self.by_name(result, "com.example.agent")["source"], "user_launch_agents")
        missing = next(s for s in result["sources"] if s["id"] == "system_launch_daemons")
        self.assertEqual(missing["status"], "not_present")

    def test_login_item_attributed_and_background_partial(self):
        bundle = write_app(self.apps_dir, "Pine Notes", "com.example.pinenotes")
        runner = FakeRunner(login_items=[("Pine Notes", str(bundle), False)])
        result = self.scan(runner)
        item = self.by_name(result, "Pine Notes")
        self.assertEqual(item["kind"], "Login item")
        self.assertEqual(item["attributed_app"], "Pine Notes")
        self.assertEqual(item["attributed_bundle_id"], "com.example.pinenotes")
        self.assertTrue(item["enabled"])
        self.assertFalse(item["running"])
        # sfltool needs root here: partial, with the reason, no elevation.
        source = next(s for s in result["sources"] if s["id"] == "login_background_items")
        self.assertEqual(source["status"], "partial")
        self.assertIn("does not request administrator access", source["note"])

    def test_background_items_parsed_and_deduped_with_evidence(self):
        bundle = write_app(self.apps_dir, "Pine Notes", "com.example.pinenotes")
        dumpbtm = (
            " Items:\n"
            " #1:\n"
            "                 Name: Pine Notes\n"
            "                 Type: app (0x2)\n"
            "          Disposition: [enabled, allowed, visible] (0xb)\n"
            "           Identifier: com.example.pinenotes\n"
            f"                  URL: file://{bundle}/\n"
            " #2:\n"
            "                 Name: Mystery Helper\n"
            "                 Type: agent (0x8)\n"
            "          Disposition: [disabled, allowed] (0x9)\n"
            "           Identifier: org.mystery.helper\n"
            "                  URL: file:///bin/true\n"
        )
        runner = FakeRunner(login_items=[("Pine Notes", str(bundle), False)], dumpbtm=dumpbtm)
        result = self.scan(runner)
        pine = [i for i in result["items"] if i["name"] == "Pine Notes"]
        self.assertEqual(len(pine), 1, "same bundle id and target dedupes")
        self.assertIn("macOS login and background items", pine[0]["also_seen_in"])
        mystery = self.by_name(result, "Mystery Helper")
        self.assertFalse(mystery["enabled"])
        self.assertEqual(mystery["attributed_app"], "unknown")

    def test_unrecognized_background_format_is_not_empty_source(self):
        runner = FakeRunner(
            login_items=[("Pine Notes", "/bin/true", False)],
            dumpbtm="some future format\nwith no known records\n",
        )
        result = self.scan(runner)
        source = next(s for s in result["sources"] if s["id"] == "login_background_items")
        self.assertEqual(source["status"], "partial")
        self.assertIn("unrecognized sfltool dumpbtm format", source["note"])

    def test_recognized_empty_background_listing_is_readable(self):
        runner = FakeRunner(dumpbtm="Records for UID 501\n Items:\n")
        result = self.scan(runner)
        source = next(s for s in result["sources"] if s["id"] == "login_background_items")
        self.assertEqual(source["status"], "ok")
        self.assertEqual(source["count"], 0)

    def test_system_login_and_background_never_missing_leftovers(self):
        dumpbtm = (
            " Items:\n"
            " #1:\n"
            "                 Name: Apple Helper\n"
            "                 Type: agent (0x8)\n"
            "          Disposition: [enabled, allowed] (0xb)\n"
            "           Identifier: com.apple.example.helper\n"
            "                  URL: file:///Library/Apple/Helper/gone\n"
        )
        runner = FakeRunner(
            login_items=[("Apple Login", "/Library/Apple/Login.app", False)],
            dumpbtm=dumpbtm,
        )
        real_exists = startup_items._exe_exists
        with mock.patch.object(
            startup_items,
            "_exe_exists",
            lambda path: False if str(path).startswith("/Library/Apple/") else real_exists(path),
        ):
            result = self.scan(runner)
        for name in ("Apple Helper", "Apple Login"):
            item = self.by_name(result, name)
            self.assertTrue(item["is_system"], name)
            self.assertFalse(item["target_exists"], name)
            self.assertFalse(item["missing_target"], name)

    def test_same_target_alone_does_not_dedupe(self):
        write_plist(
            self.user_agents / "com.example.one.plist",
            {"Label": "com.example.one", "Program": "/bin/true"},
        )
        write_plist(
            self.shared_agents / "com.example.two.plist",
            {"Label": "com.example.two", "Program": "/bin/true"},
        )
        result = self.scan()
        names = [i["name"] for i in result["items"]]
        self.assertIn("com.example.one", names)
        self.assertIn("com.example.two", names)

    def test_scan_never_writes_or_elevates(self):
        write_plist(
            self.user_agents / "com.example.agent.plist",
            {"Label": "com.example.agent", "Program": "/bin/true"},
        )

        def snapshot():
            state = {}
            for path in sorted(Path(self.tmp.name).rglob("*")):
                if path.is_file():
                    state[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
            return state

        before = snapshot()
        runner = FakeRunner()
        self.scan(runner)
        self.scan(runner)
        self.assertEqual(snapshot(), before)
        for argv in runner.calls:
            self.assertNotIn("sudo", argv)
            self.assertNotIn("bootout", argv)
            self.assertNotIn("disable", argv)
            self.assertNotIn("enable", argv)
            if argv[0] == "osascript":
                script = argv[2]
                for verb in ("delete login", "make new", "remove", "set hidden", "set path"):
                    self.assertNotIn(verb, script)


if __name__ == "__main__":
    unittest.main()
