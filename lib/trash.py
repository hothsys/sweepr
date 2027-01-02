import contextlib
import os
import plistlib
import signal
import stat
import subprocess
import time
from pathlib import Path

from lib import history
from lib.log import log
from lib.sizes import CONTAINER_MARKER

PROTECTED_CONTAINER_HELP = (
    "macOS protects this app container: other programs, Finder included, aren't allowed to "
    "remove it. It's harmless to leave. To remove it, give your terminal app (Terminal, "
    "iTerm, Hyper...) Full Disk Access in System Settings > Privacy & Security, delete the "
    "folder from it, then turn the access off again."
)

PROTECTED_PREFIXES = (
    "/System/",
    "/usr/",
    "/bin/",
    "/sbin/",
    "/Library/Apple/",
)

# Sweepr's project root (lib/ is one level down), not just lib/
SELF_DIR = str(Path(__file__).parent.parent.resolve())

# Credentials and keys: never removable, whatever a scan matches. Unlike the
# exact folders below, everything inside these is protected too.
CREDENTIAL_DIRS = (
    Path.home() / ".ssh",
    Path.home() / ".gnupg",
    Path.home() / ".aws",
    Path.home() / ".kube",
    Path.home() / "Library" / "Keychains",
)

# Folders that must never be trashed themselves, though items inside them can be.
PROTECTED_EXACT = {
    str(Path(p).resolve())
    for p in (
        "/",
        "/Applications",
        "/Applications/Utilities",
        "/Library",
        "/Users",
        Path.home(),
        Path.home() / "Applications",
        Path.home() / "Library",
        # The removal history, which restore depends on
        history.history_dir(),
        # Sweepr's own launcher and LaunchAgent; remove these with launchagent/uninstall.sh
        "/Applications/Sweepr.app",
        Path.home() / "Library" / "LaunchAgents" / "com.sweepr.server.plist",
    )
}

SYSTEM_APPS_DIR = Path("/System/Applications")

QUIT_GRACE_SECONDS = 8  # time a normally-quitting app gets before it's forced


def item_identity(path):
    """Identity of the item at `path` as a scan saw it, or None if it can't be
    stat'ed. Recorded when a scan offers an item for removal and compared again
    right before the move (see recheck_item), so a confirmation given against
    the scan can't remove something that has since become a different item.

    The top-level entry only: device and inode (which item it is), its type,
    size and modification time (whether it changed in place), and a symlink's
    target. A folder's contents are not walked: that would cost a full walk
    per item and skip on any log or cache write inside it. A folder's own
    size/mtime still catch children being added, removed or renamed at its
    top level."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    target = None
    if stat.S_ISLNK(st.st_mode):
        try:
            target = os.readlink(path)
        except OSError:
            return None
    return (st.st_dev, st.st_ino, stat.S_IFMT(st.st_mode), st.st_size, st.st_mtime_ns, target)


def recheck_item(path, expected):
    """Why the item at `path` must not be trashed against a scan that recorded
    `expected` (from item_identity), or None if it is still that item,
    unchanged. A missing/unreadable recording fails closed: without a scan
    identity there is nothing to confirm against."""
    if expected is None:
        return "could not be verified against the scan"
    current = item_identity(path)
    if current is None:
        if not os.path.lexists(path):
            return "no longer exists"
        return "could not be checked against the scan"
    if current[:3] != expected[:3]:
        # Different device, inode or type: whatever sits at this path now is
        # not the item the scan offered, even if name, size and dates match
        # (an update or reinstall lands exactly like this).
        return "was replaced since the scan"
    if current[5] != expected[5]:
        return "link target changed since the scan"
    if current[3:5] != expected[3:5]:
        return "changed since the scan"
    return None


def move_to_trash(paths, expected=None):
    """Move each path to the Trash. When `expected` maps paths to the identity
    a scan recorded for them (item_identity), each item is re-checked right
    before its own move and skipped, with the reason, if it changed, was
    replaced or vanished since the scan; the rest still move. Without
    `expected` there is no scan to check against and items move as before."""
    log.info("move_to_trash: trashing %d path(s)", len(paths))
    success = []
    failed = []
    skipped = []
    for p in paths:
        if expected is not None:
            reason = recheck_item(p, expected.get(p))
            if reason is not None:
                log.warning("move_to_trash: skipping %s: %s", p, reason)
                skipped.append({"path": p, "reason": reason})
                continue
        # History identity is captured after the re-check, right before the
        # move, and recorded below only when the move succeeds: skipped and
        # failed items never enter the removal history (#125).
        item = history.identity(p)
        ok, err, dest = _trash_single(p)
        if ok:
            history.record(p, dest, item)
            log.info("move_to_trash: trashed %s", p)
            success.append(p)
        else:
            log.error("move_to_trash: failed to trash %s: %s", p, err)
            failed.append({"path": p, "error": err})
    log.info(
        "move_to_trash: done — %d succeeded, %d failed, %d skipped",
        len(success),
        len(failed),
        len(skipped),
    )
    return {"success": success, "failed": failed, "skipped": skipped}


def running_pids(app_path):
    """PIDs of processes running from inside the app bundle that belong to the
    app: the app itself plus its helpers, XPC services and embedded login items.
    Matching on the bundle path (not the executable name) can't confuse two apps
    that share an executable name.

    App extensions (.appex: widgets, Share and Finder extensions) are excluded.
    macOS hosts and relaunches them on its own whether or not the app is open
    (Office's widgets run permanently), so they neither mean the app is running
    nor can be stopped for good; they go away once the bundle is gone."""
    prefix = str(Path(app_path).resolve()).rstrip("/") + "/"
    try:
        result = subprocess.run(
            ["ps", "-axo", "pid=,comm="], capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("running_pids: ps failed: %s", e)
        return []
    pids = []
    for line in result.stdout.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[1].startswith(prefix) and ".appex/" not in parts[1]:
            with contextlib.suppress(ValueError):
                pids.append(int(parts[0]))
    return [pid for pid in pids if pid != os.getpid()]


def _main_executable(app_path):
    plist_path = Path(app_path) / "Contents" / "Info.plist"
    try:
        with open(plist_path, "rb") as f:
            exe = plistlib.load(f).get("CFBundleExecutable", "")
    except Exception:
        return None
    if not exe:
        return None
    return str(Path(app_path).resolve() / "Contents" / "MacOS" / exe)


def check_app_running(app_path):
    """True only when the app's own main program is running, i.e. the app is
    open. Helpers and extensions running in the background don't count here
    (removal still stops helpers; see quit_app)."""
    exe = _main_executable(app_path)
    if not exe:
        return False
    try:
        result = subprocess.run(["ps", "-axo", "comm="], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("check_app_running: ps failed: %s", e)
        return False
    running = any(line.strip() == exe for line in result.stdout.splitlines())
    log.debug("check_app_running: %s → %s", app_path, "running" if running else "not running")
    return running


def _wait_for_exit(app_path, seconds):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if not running_pids(app_path):
            return True
        time.sleep(0.25)
    return not running_pids(app_path)


def quit_app(app_path):
    """Stop everything running from inside the app bundle before it's trashed.

    A running app keeps going from memory after its bundle is deleted (and can
    recreate the support files just removed), so: ask it to quit normally, which
    lets it save; then SIGTERM whatever is left; then SIGKILL. Returns a dict:
    was_running, forced, ok, and error when something couldn't be stopped.
    """
    pids = running_pids(app_path)
    if not pids:
        return {"was_running": False, "forced": False, "ok": True}
    name = Path(app_path).stem
    log.info("quit_app: %s is running (pids %s), asking it to quit", name, pids)

    # Address the app by path, not bundle id: another copy with the same id may be
    # running and must not be quit. "ignoring application responses" keeps a
    # save-changes dialog from blocking us; we poll for exit instead.
    escaped = str(app_path).replace("\\", "\\\\").replace('"', '\\"')
    # "is running" checks without launching; a plain tell would start the app if
    # Launch Services doesn't know it's running (e.g. a helper started directly)
    script = (
        f'if application "{escaped}" is running then\n'
        f'ignoring application responses\ntell application "{escaped}" to quit\nend ignoring\n'
        f"end if"
    )
    try:
        subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("quit_app: quit request failed for %s: %s", name, e)
    if _wait_for_exit(app_path, QUIT_GRACE_SECONDS):
        log.info("quit_app: %s quit normally", name)
        return {"was_running": True, "forced": False, "ok": True}

    for sig, wait in ((signal.SIGTERM, 3), (signal.SIGKILL, 2)):
        remaining = running_pids(app_path)
        log.warning("quit_app: %s still running (pids %s), sending %s", name, remaining, sig.name)
        denied = []
        for pid in remaining:
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass
            except PermissionError:
                denied.append(pid)  # owned by root or another user
        if _wait_for_exit(app_path, wait):
            log.info("quit_app: %s stopped with %s", name, sig.name)
            return {"was_running": True, "forced": True, "ok": True}
        if denied and sig == signal.SIGKILL:
            break

    remaining = running_pids(app_path)
    log.error("quit_app: could not stop %s (pids %s still running)", name, remaining)
    return {
        "was_running": True,
        "forced": True,
        "ok": False,
        "error": f"{name} is still running and could not be quit "
        f"(some of its processes need administrator rights to stop)",
    }


def find_login_items(app_path):
    """Names of Login Items (System Settings > General > Login Items) that open
    this app. Call it BEFORE trashing: once the bundle moves, System Events
    reports the item's path as missing and it can no longer be matched. Items the
    app registered itself through SMAppService aren't listed here; they stop
    working once the bundle is gone."""
    target = str(Path(app_path)).rstrip("/")
    script = (
        'tell application "System Events"\n'
        'set out to ""\n'
        "repeat with li in every login item\n"
        "set out to out & (name of li) & tab & (path of li) & linefeed\n"
        "end repeat\n"
        "return out\n"
        "end tell"
    )
    try:
        result = subprocess.run(
            ["osascript", "-e", script], capture_output=True, text=True, timeout=15
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("find_login_items: could not list login items: %s", e)
        return []
    if result.returncode != 0:
        # Most often macOS hasn't granted permission to control System Events
        log.warning("find_login_items: listing failed: %s", result.stderr.strip())
        return []
    names = []
    for line in result.stdout.splitlines():
        item_name, _, item_path = line.partition("\t")
        if item_path.rstrip("/") == target:
            names.append(item_name)
    log.info("find_login_items: %d login item(s) open %s: %s", len(names), target, names)
    return names


def delete_login_items(names):
    """Delete login items by name; returns the names actually removed."""
    removed = []
    for item_name in names:
        esc = item_name.replace("\\", "\\\\").replace('"', '\\"')
        try:
            r = subprocess.run(
                [
                    "osascript",
                    "-e",
                    f'tell application "System Events" to delete login item "{esc}"',
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            log.warning("delete_login_items: could not remove %r: %s", item_name, e)
            continue
        if r.returncode == 0:
            log.info("delete_login_items: removed login item %r", item_name)
            removed.append(item_name)
        else:
            log.warning("delete_login_items: could not remove %r: %s", item_name, r.stderr.strip())
    return removed


def _trash_single(path):
    if not _verify_safe(path):
        log.warning("_trash_single: blocked — protected path: %s", path)
        return False, "Protected path", None

    p = Path(path)
    # lexists, not exists: a dangling symlink (a common leftover) is still removable
    if not os.path.lexists(path):
        log.warning("_trash_single: path does not exist: %s", path)
        return False, "Path does not exist", None

    trash_dir = Path.home() / ".Trash"
    # Finder hides dot-named items, inside the Trash too, so ~/.ollama would sit
    # there invisibly: impossible to see or restore. Give it a visible name that
    # records the original.
    trash_name = (
        f"{p.name[1:]} (was {p.name})" if p.name.startswith(".") and len(p.name) > 1 else p.name
    )
    dest = trash_dir / trash_name
    if os.path.lexists(dest):
        # Keep a real extension (Foo 1.app, notes 1.txt), but don't split
        # dotted folder names (com.google.Chrome -> com.google.Chrome 1)
        if trash_name != p.name:
            base, suffix = trash_name, ""
        elif p.is_file() or p.suffix in (".app", ".plist", ".savedState", ".bundle"):
            base, suffix = p.stem, p.suffix
        else:
            base, suffix = p.name, ""
        i = 1
        while os.path.lexists(dest):
            dest = trash_dir / f"{base} {i}{suffix}"
            i += 1
    log.debug("_trash_single: moving %s → %s", path, dest)
    try:
        # A plain rename only. shutil.move falls back to copy-then-delete when the
        # rename is refused, which for a protected folder (another app's container
        # on newer macOS) copied part of it into the Trash, failed on a protected
        # file and left both the partial copy and the original behind.
        os.rename(str(p), str(dest))
        return True, "", str(dest)
    except OSError as e:
        if isinstance(e, PermissionError) and os.path.lexists(os.path.join(path, CONTAINER_MARKER)):
            # Another app's container: macOS blocks Finder too (it fails with "you
            # don't have permission"), so don't pop that dialog on top of ours
            log.warning("_trash_single: %s is a protected app container: %s", path, e)
            return False, PROTECTED_CONTAINER_HELP, None
        if os.path.islink(path):
            # Never hand a symlink to Finder: its alias coercion follows the link,
            # failing (-1700) when the target is gone and acting on the target
            # instead of the link when it isn't. Move the link itself, with admin
            # rights, which is what root-owned folders like /usr/local/bin need.
            log.warning(
                "_trash_single: rename refused for symlink %s (%s), moving it with admin rights",
                path,
                e,
            )
            return (*_trash_link_with_admin(path, str(dest)), None)
        # EPERM/EACCES: protected or root-owned. EXDEV: on another volume, whose
        # Trash is elsewhere. Finder handles these, asking for permission as needed.
        log.warning("_trash_single: rename refused for %s (%s), falling back to Finder", path, e)
        return (*_trash_via_osascript(path), None)


def _applescript_str(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _trash_link_with_admin(path, dest):
    """Move a symlink (not its target) into the user's Trash with administrator
    rights, then give it back to the user so emptying the Trash needs no password.
    macOS shows its own password prompt; cancelling it fails cleanly."""
    user = str(os.getuid())
    script = (
        f'do shell script "/bin/mv -n -- " & quoted form of {_applescript_str(path)} & " " & quoted form of {_applescript_str(dest)} '
        f'& " && /usr/sbin/chown -h {user} " & quoted form of {_applescript_str(dest)} with administrator privileges'
    )
    try:
        result = subprocess.run(
            ["osascript", "-e", script], capture_output=True, text=True, timeout=120
        )
    except subprocess.TimeoutExpired:
        log.error("_trash_link_with_admin: timed out waiting for the password prompt for %s", path)
        return False, "Timed out waiting for the administrator password"
    except OSError as e:
        log.error("_trash_link_with_admin: OSError for %s: %s", path, e)
        return False, str(e)
    if os.path.lexists(path):
        err = result.stderr.strip()
        if "-128" in err or "cancel" in err.lower():
            log.info("_trash_link_with_admin: password prompt cancelled for %s", path)
            return False, "Cancelled: administrator password is needed to remove this command link"
        log.error("_trash_link_with_admin: failed for %s: %s", path, err)
        return False, err or "Could not move the link"
    log.info("_trash_link_with_admin: moved %s to %s", path, dest)
    return True, ""


def _trash_via_osascript(path):
    log.debug("_trash_via_osascript: %s", path)
    escaped = path.replace("\\", "\\\\").replace('"', '\\"')
    script = f'tell application "Finder" to delete (POSIX file "{escaped}" as alias)'
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode == 0:
            # A zero exit code is not proof of removal. When the privileged delete
            # is denied (Finder's own auth prompt, or a privilege-management agent
            # intercepting it) Finder still copies the item into the Trash and
            # osascript still exits 0, while the original stays where it was.
            # Confirm the source is actually gone before reporting success.
            if os.path.lexists(path):
                log.error("_trash_via_osascript: Finder reported success but %s still exists", path)
                return False, "Removal was cancelled or requires administrator privileges"
            log.info("_trash_via_osascript: succeeded for %s", path)
            return True, ""
        err = result.stderr.strip() or "Permission denied"
        log.error("_trash_via_osascript: failed for %s: %s", path, err)
        return False, err
    except subprocess.TimeoutExpired:
        log.error("_trash_via_osascript: timed out for %s", path)
        return False, "Operation timed out"
    except OSError as e:
        log.error("_trash_via_osascript: OSError for %s: %s", path, e)
        return False, str(e)


def is_safe_to_trash(path):
    return _verify_safe(path)


def _inside_credential_dir(path):
    # Check the path as given and as resolved: a link into a credential
    # folder is caught by the resolved path, and a credential folder that
    # is itself a link elsewhere is caught by the original path. Case is
    # folded because the macOS filesystem usually is too.
    candidates = {
        os.path.normpath(os.path.join(os.getcwd(), os.path.expanduser(str(path)))),
        str(Path(path).resolve()),
    }
    for credential_dir in CREDENTIAL_DIRS:
        for base in {
            os.path.normpath(os.path.expanduser(str(credential_dir))),
            str(Path(credential_dir).resolve()),
        }:
            folded_base = base.casefold()
            for candidate in candidates:
                folded = candidate.casefold()
                if folded == folded_base or folded.startswith(folded_base + os.sep):
                    return True
                # A folder that contains a credential folder is just as
                # unsafe: trashing it takes the credential folder with it.
                if folded_base.startswith(folded.rstrip(os.sep) + os.sep):
                    return True
    return False


def _verify_safe(path):
    if _inside_credential_dir(path):
        return False
    resolved = str(Path(path).resolve())
    for prefix in PROTECTED_PREFIXES:
        # The prefixes end in "/", so also block the directories themselves (/usr)
        if resolved.startswith(prefix) or resolved == prefix.rstrip("/"):
            return False
    if resolved == SELF_DIR or resolved.startswith(SELF_DIR + os.sep):
        return False
    # Any folder that contains Sweepr (e.g. ~/Downloads when it lives there)
    if SELF_DIR.startswith(resolved.rstrip(os.sep) + os.sep):
        return False
    if resolved in PROTECTED_EXACT:
        return False
    # A folder in /Applications that mirrors one in /System/Applications
    # (Utilities, and any similar folder a future macOS adds)
    rp = Path(resolved)
    return not (
        str(rp.parent) == "/Applications"
        and not rp.name.endswith(".app")
        and (SYSTEM_APPS_DIR / rp.name).is_dir()
    )
