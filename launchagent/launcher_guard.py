"""Recognize only Sweepr's own Applications launcher before replacing it."""

import argparse
import os
import plistlib
import re
import shutil
import stat
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from xml.parsers.expat import ExpatError

MARKER_NAME = ".sweepr-launcher-owned"
MARKER_BODY = b"sweepr-launcher-v1\n"
MAX_BYTES = 16 * 1024
EXPECTED_INFO = {
    "CFBundleExecutable": "Sweepr",
    "CFBundleIdentifier": "com.sweepr.launcher",
    "CFBundleName": "Sweepr",
    "CFBundleIconFile": "Sweepr",
    "CFBundlePackageType": "APPL",
    "CFBundleVersion": "1.0",
    "LSUIElement": True,
}
LEGACY_TAIL = r"""
# Check if server is already running
if curl -s -o /dev/null -w "%{http_code}" "$URL/api/health" 2>/dev/null | grep -q "200"; then
    open "$URL"
    exit 0
fi

# Start server in background with full PATH so brew/npm are found
PATH="$FULL_PATH" "$PYTHON" "$SERVER_SCRIPT" --no-browser &

# Wait for server to be ready (up to 5 seconds)
for i in $(seq 1 50); do
    if curl -s -o /dev/null "$URL/api/health" 2>/dev/null; then
        open "$URL"
        exit 0
    fi
    sleep 0.1
done

osascript -e 'display dialog "Sweepr failed to start." buttons {"OK"} default button "OK" with icon stop'
exit 1
"""
LEGACY_PREFIX = re.compile(
    r'#!/bin/bash\nexport PATH="[^"\n]+"\nPORT=47836\nURL="http://localhost:\$PORT"\n'
    r'PYTHON="/[^"\n]+"\nSERVER_SCRIPT="/[^"\n]+/server\.py"\n'
)


class UnownedLauncher(ValueError):
    """The existing bundle is not verified as a Sweepr launcher."""


@contextmanager
def child_dir(parent, name):
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def read_regular(parent, name):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            raise UnownedLauncher("unexpected file type or size")
        result = file.read(MAX_BYTES + 1)
        if len(result) > MAX_BYTES:
            raise UnownedLauncher("unexpected file size")
        return result


def inspect(bundle):
    """Return a pinned identity for a verified bundle, or None if absent."""
    # lstat only detects a missing leaf. An existing symlink never counts
    # as absent even if it points to a nonexistent target.
    try:
        bundle.lstat()
    except FileNotFoundError:
        return None
    try:
        with child_dir(None, bundle) as outer:
            if set(os.listdir(outer)) != {"Contents"}:
                raise UnownedLauncher("unexpected bundle structure")
            with child_dir(outer, "Contents") as contents:
                names = set(os.listdir(contents))
                base = {"Info.plist", "MacOS", "Resources"}
                if names not in (base, base | {MARKER_NAME}):
                    raise UnownedLauncher("unexpected bundle contents")
                if plistlib.loads(read_regular(contents, "Info.plist")) != EXPECTED_INFO:
                    raise UnownedLauncher("bundle metadata does not match")
                with child_dir(contents, "MacOS") as mac_os:
                    if set(os.listdir(mac_os)) != {"Sweepr"}:
                        raise UnownedLauncher("unexpected launcher executable")
                    executable = read_regular(mac_os, "Sweepr")
                    if not os.stat("Sweepr", dir_fd=mac_os, follow_symlinks=False).st_mode & 0o111:
                        raise UnownedLauncher("launcher executable is not executable")
                with child_dir(contents, "Resources") as resources:
                    if set(os.listdir(resources)) not in (set(), {"Sweepr.icns"}):
                        raise UnownedLauncher("unexpected bundle resources")
                    if "Sweepr.icns" in os.listdir(resources) and not stat.S_ISREG(
                        os.stat("Sweepr.icns", dir_fd=resources, follow_symlinks=False).st_mode
                    ):
                        raise UnownedLauncher("unexpected icon type")
                if MARKER_NAME in names and read_regular(contents, MARKER_NAME) != MARKER_BODY:
                    raise UnownedLauncher("ownership marker does not match")
                script = executable.decode("utf-8")
                if (
                    not script.endswith(LEGACY_TAIL)
                    or LEGACY_PREFIX.fullmatch(script[: -len(LEGACY_TAIL)]) is None
                ):
                    raise UnownedLauncher("launcher template does not match")
            raw_stat = os.fstat(outer)
            return raw_stat.st_dev, raw_stat.st_ino
    except (OSError, ValueError, EOFError, OverflowError, TypeError, ExpatError) as exc:
        if isinstance(exc, UnownedLauncher):
            raise
        raise UnownedLauncher("bundle could not be verified") from exc


def remove_verified(bundle):
    """Never delete a bundle whose identity or ownership is uncertain."""
    identity = inspect(bundle)
    if identity is None:
        return False
    # Rename into an owned directory on the same filesystem, then verify
    # again before doing any recursive deletion. If someone swaps the
    # destination during this interval, preserve the moved object for review.
    holding = Path(tempfile.mkdtemp(prefix=".sweepr-remove-", dir=bundle.parent))
    saved = holding / bundle.name
    try:
        bundle.rename(saved)
    except OSError:
        holding.rmdir()
        raise
    try:
        confirmed = inspect(saved)
    except UnownedLauncher as exc:
        raise UnownedLauncher(
            f"bundle changed during removal; nothing deleted; inspect {saved}"
        ) from exc
    if confirmed != identity:
        raise UnownedLauncher(f"bundle changed during removal; nothing deleted; inspect {saved}")
    shutil.rmtree(saved)
    holding.rmdir()
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--remove", action="store_true")
    opts = parser.parse_args()
    try:
        if opts.bundle.name != "Sweepr.app":
            raise UnownedLauncher("unexpected launcher destination")
        if opts.remove:
            remove_verified(opts.bundle)
        else:
            inspect(opts.bundle)
    except (OSError, UnownedLauncher) as exc:
        print(f"Sweepr stopped at {opts.bundle}: {exc}.", file=sys.stderr)
        print("Inspect or move the existing item yourself before trying again.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
