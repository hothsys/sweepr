"""Read-only inventory of the startup sources Sweepr can read.

This is deliberately not a claim of everything that starts automatically:
app-bundled helpers do not always leave a plist in the usual folders, and
some macOS background-item records cannot be read without administrator
access. Each source is reported separately, and a source that cannot be
read says so instead of being silently omitted or failing the whole tab.

Nothing here writes, disables, deletes, or asks for elevated privileges.
The only commands run are read-only listings: `launchctl print`,
`launchctl print-disabled`, a System Events login-item listing (the same
read lib/trash.py already does), `sfltool dumpbtm` without sudo, and `ps`.
"""

import os
import plistlib
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlparse

from lib.launchagent_scanner import _exe_exists, _executable, _load_plist, _script_target
from lib.log import log

# Login items through System Events, read-only properties only. Background
# items registered through SMAppService are not in this list; those come
# from `sfltool dumpbtm` below when it can be read unprivileged.
_LOGIN_ITEMS_SCRIPT = (
    'tell application "System Events"\n'
    'set out to ""\n'
    "repeat with li in every login item\n"
    "set out to out & (name of li) & tab & (path of li) & tab & (hidden of li) & linefeed\n"
    "end repeat\n"
    "return out\n"
    "end tell"
)


def default_sources(home=None):
    """The sources, kept separate so each can degrade on its own. macOS-owned
    locations are their own sources and are labelled system entries, never
    app leftovers."""
    home = Path(home) if home else Path.home()
    gui = f"gui/{os.getuid()}" if hasattr(os, "getuid") else "gui/501"
    return [
        {
            "id": "user_launch_agents",
            "label": "User LaunchAgents",
            "kind": "User LaunchAgent",
            "path": str(home / "Library" / "LaunchAgents"),
            "domain": gui,
            "system": False,
        },
        {
            "id": "shared_launch_agents",
            "label": "Shared LaunchAgents",
            "kind": "Shared LaunchAgent",
            "path": "/Library/LaunchAgents",
            "domain": gui,
            "system": False,
        },
        {
            "id": "launch_daemons",
            "label": "LaunchDaemons",
            "kind": "LaunchDaemon",
            "path": "/Library/LaunchDaemons",
            "domain": "system",
            "system": False,
        },
        {
            "id": "system_launch_agents",
            "label": "System LaunchAgents",
            "kind": "System LaunchAgent",
            "path": "/System/Library/LaunchAgents",
            "domain": gui,
            "system": True,
        },
        {
            "id": "system_launch_daemons",
            "label": "System LaunchDaemons",
            "kind": "System LaunchDaemon",
            "path": "/System/Library/LaunchDaemons",
            "domain": "system",
            "system": True,
        },
        {
            "id": "login_background_items",
            "label": "macOS login and background items",
            "kind": "Login item",
            "path": None,
            "domain": None,
            "system": False,
        },
    ]


def _is_system_path(path):
    """macOS-owned locations. The one predicate behind both the system
    label and the missing-target flag, so a system entry is never flagged
    as an orphan leftover."""
    return bool(path) and str(path).startswith(("/System/", "/Library/Apple/"))


def _default_runner(argv):
    result = subprocess.run(argv, capture_output=True, text=True, timeout=10)
    return result.returncode, result.stdout, result.stderr


def scan_startup_items(sources=None, runner=None, app_dirs=None, lister=None, home=None):
    """Return {"sources": [...], "items": [...]}. Each source carries its own
    status: "ok", "partial", "not_present", or "could_not_read"."""
    home = Path(home) if home else Path.home()
    sources = sources if sources is not None else default_sources(home)
    runner = runner or _default_runner
    lister = lister or (lambda p: sorted(Path(p).iterdir()))
    if app_dirs is None:
        app_dirs = [Path("/Applications"), Path("/System/Applications"), home / "Applications"]
    apps = _app_index(app_dirs, lister)

    launchd = _launchd_state(runner, {s["domain"] for s in sources if s.get("domain")})
    processes = _process_list(runner)

    source_results = []
    items = []
    for source in sources:
        if source["id"] == "login_background_items":
            result, found = _scan_login_background(source, runner, apps, processes)
        else:
            result, found = _scan_plist_source(source, lister, apps, launchd)
        source_results.append(result)
        items.extend(found)

    items = _dedupe(items)
    counts = {}
    for item in items:
        counts[item["source"]] = counts.get(item["source"], 0) + 1
    for result in source_results:
        result["count"] = counts.get(result["id"], 0)
    log.info(
        "scan_startup_items: %d items across %d sources",
        len(items),
        len(source_results),
    )
    return {"sources": source_results, "items": items}


# ── launchd state: enabled and running, unknown when unverifiable ──


def _launchd_state(runner, domains):
    """Per domain: {"loaded": {(label): pid} or None, "disabled": {label: bool}
    or None}. None means that listing could not be read, so state depending
    on it is unknown rather than guessed."""
    state = {}
    for domain in sorted(domains):
        loaded = None
        try:
            code, out, _err = runner(["launchctl", "print", domain])
            if code == 0:
                loaded = _parse_launchctl_print(out)
        except (OSError, subprocess.TimeoutExpired) as e:
            log.warning("startup_items: launchctl print %s failed: %s", domain, e)
        disabled = None
        try:
            code, out, _err = runner(["launchctl", "print-disabled", domain])
            if code == 0:
                disabled = _parse_print_disabled(out)
        except (OSError, subprocess.TimeoutExpired) as e:
            log.warning("startup_items: launchctl print-disabled %s failed: %s", domain, e)
        state[domain] = {"loaded": loaded, "disabled": disabled}
    return state


def _parse_launchctl_print(out):
    loaded = {}
    in_services = False
    for line in out.splitlines():
        stripped = line.strip()
        if stripped.startswith("services = {"):
            in_services = True
            continue
        if in_services:
            if stripped == "}":
                break
            parts = stripped.split(None, 2)
            if len(parts) == 3:
                pid, _code, label = parts
                try:
                    loaded[label] = int(pid)
                except ValueError:
                    continue
    return loaded


def _parse_print_disabled(out):
    # Lines look like: "com.example.agent" => true   (true means disabled)
    disabled = {}
    for line in out.splitlines():
        stripped = line.strip().rstrip(",")
        if "=>" not in stripped:
            continue
        label, _, value = stripped.partition("=>")
        label = label.strip().strip('"')
        value = value.strip().lower()
        if label and value in ("true", "false"):
            disabled[label] = value == "true"
    return disabled


def _process_list(runner):
    """[(pid, command path)] from ps, or None when it cannot be read."""
    try:
        code, out, _err = runner(["ps", "-axo", "pid=,comm="])
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("startup_items: ps failed: %s", e)
        return None
    if code != 0:
        return None
    processes = []
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2:
            try:
                processes.append((int(parts[0]), parts[1].strip()))
            except ValueError:
                continue
    return processes


def _running_from_processes(processes, target):
    if processes is None or not target or not os.path.isabs(target):
        return None, None
    prefix = target.rstrip("/") + "/"
    for pid, comm in processes:
        if comm == target or comm.startswith(prefix):
            return True, pid
    return False, None


# ── plist sources ──


def _scan_plist_source(source, lister, apps, launchd):
    result = {
        "id": source["id"],
        "label": source["label"],
        "path": source["path"],
        "status": "ok",
        "error": None,
        "note": None,
        "count": 0,
    }
    folder = Path(source["path"])
    if not folder.exists():
        result["status"] = "not_present"
        result["note"] = "Folder is not present on this Mac."
        return result, []
    try:
        entries = list(lister(folder))
    except OSError as e:
        log.warning("startup_items: could not read %s: %s", folder, e)
        result["status"] = "could_not_read"
        result["error"] = f"Could not read {folder}: {e}"
        return result, []

    items = []
    for entry in entries:
        entry = Path(entry)
        if not entry.name.endswith(".plist"):
            continue
        items.append(_plist_item(source, entry, apps, launchd))
    items.sort(key=lambda i: i["name"].lower())
    return result, items


def _plist_item(source, plist_path, apps, launchd):
    plist, err = _load_plist(plist_path)
    domain_state = launchd.get(source["domain"], {"loaded": None, "disabled": None})
    base = {
        "id": "{}:{}".format(source["id"], plist_path),
        "source": source["id"],
        "source_label": source["label"],
        "kind": source["kind"],
        "config_path": str(plist_path),
        "configured": True,
        "is_system": bool(source["system"]) or _is_system_path(plist_path),
        "also_seen_in": [],
    }
    if plist is None:
        # Still listed, so an unreadable entry is not silently invisible.
        base.update(
            {
                "name": plist_path.stem,
                "label": plist_path.stem,
                "target": "",
                "target_exists": None,
                "missing_target": False,
                "enabled": None,
                "running": None,
                "pid": None,
                "attributed_app": "unknown",
                "attributed_bundle_id": None,
                "parse_error": err,
                "note": "Could not read this plist, so what it runs is unknown.",
            }
        )
        return base

    label = plist.get("Label")
    label = label if isinstance(label, str) and label else plist_path.stem
    exe = _executable(plist, plist_path)
    args = plist.get("ProgramArguments")
    args = args if isinstance(args, list) else []
    script = _script_target(exe, args) if exe else None
    bundle_program = plist.get("BundleProgram")
    note = None
    if exe:
        target = exe
        check_target = script or exe
        target_exists = _exe_exists(check_target)
        if script and _exe_exists(exe) is False:
            target_exists = False
            check_target = exe
    elif isinstance(bundle_program, str) and bundle_program:
        # Relative to the app bundle it was installed from; that bundle is
        # not recorded in the plist, so existence cannot be verified here.
        target = bundle_program
        check_target = None
        target_exists = None
        note = "BundleProgram is relative to its app bundle, so its target cannot be checked from this plist alone."
    else:
        target = ""
        check_target = None
        target_exists = None
        note = "This plist declares nothing to run."

    # Enabled: a Disabled key or a launchd override disables it. Absence of
    # both only proves enabled when the override listing was readable.
    if plist.get("Disabled") is True:
        enabled = False
    elif domain_state["disabled"] is None:
        enabled = None
    else:
        enabled = not domain_state["disabled"].get(label, False)

    loaded = domain_state["loaded"]
    if loaded is None:
        running, pid = None, None
    elif label in loaded:
        pid = loaded[label] if loaded[label] > 0 else None
        running = pid is not None
    else:
        running, pid = False, None

    associated = plist.get("AssociatedBundleIdentifiers")
    associated = (
        [a for a in associated if isinstance(a, str)] if isinstance(associated, list) else []
    )
    attributed_app, attributed_bundle_id = _attribute(target, label, associated, apps)
    if _is_system_path(target):
        base["is_system"] = True

    base.update(
        {
            "name": label,
            "label": label,
            "target": target,
            "check_target": check_target,
            "target_exists": target_exists,
            # Flagged missing only when a resolvable path is confirmed
            # absent, and never for system entries: they are not leftovers.
            "missing_target": target_exists is False and not base["is_system"],
            "enabled": enabled,
            "running": running,
            "pid": pid,
            "attributed_app": attributed_app,
            "attributed_bundle_id": attributed_bundle_id,
            "parse_error": None,
            "note": note,
        }
    )
    return base


# ── login and background items ──


def _scan_login_background(source, runner, apps, processes):
    result = {
        "id": source["id"],
        "label": source["label"],
        "path": None,
        "status": "ok",
        "error": None,
        "note": None,
        "count": 0,
    }
    items = []
    problems = []

    login_items, login_error = _login_items(runner)
    if login_error:
        problems.append(f"Login items could not be read: {login_error}")
    else:
        for name, path, hidden in login_items:
            items.append(_login_item(source, name, path, hidden, apps, processes))

    background, background_error = _background_items(runner)
    if background_error:
        problems.append(
            f"Background items could not be read ({background_error}). Sweepr does not request "
            "administrator access to read them."
        )
    else:
        for record in background:
            items.append(_background_item(source, record, apps, processes))

    if problems and items:
        result["status"] = "partial"
        result["note"] = " ".join(problems)
    elif problems:
        # Nothing read at all: could-not-read even if one half returned an
        # empty-but-readable list is wrong, so only land here when both
        # halves failed, which is the case when items is empty and both
        # errors are present.
        if login_error and background_error:
            result["status"] = "could_not_read"
            result["error"] = " ".join(problems)
        else:
            result["status"] = "partial"
            result["note"] = " ".join(problems)
    items.sort(key=lambda i: i["name"].lower())
    return result, items


def _login_items(runner):
    try:
        code, out, err = runner(["osascript", "-e", _LOGIN_ITEMS_SCRIPT])
    except (OSError, subprocess.TimeoutExpired) as e:
        return [], str(e)
    if code != 0:
        return [], err.strip() or f"osascript exited {code}"
    items = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0]:
            hidden = len(parts) >= 3 and parts[2].strip().lower() == "true"
            items.append((parts[0], parts[1].strip(), hidden))
    return items, None


def _login_item(source, name, path, hidden, apps, processes):
    target_exists = _exe_exists(path) if path else None
    running, pid = _running_from_processes(processes, path)
    attributed_app, attributed_bundle_id = _attribute(path, None, [], apps)
    is_system = _is_system_path(path)
    return {
        "id": "{}:login:{}:{}".format(source["id"], name, path),
        "source": source["id"],
        "source_label": source["label"],
        "kind": "Login item",
        "name": name,
        "label": attributed_bundle_id or name,
        "config_path": None,
        "target": path,
        "check_target": path or None,
        "target_exists": target_exists,
        "missing_target": target_exists is False and not is_system,
        "configured": True,
        # A login item opens at login by being in the list; removing it is
        # how it is disabled, so listed means enabled. Hidden is separate.
        "enabled": True,
        "running": running,
        "pid": pid,
        "attributed_app": attributed_app,
        "attributed_bundle_id": attributed_bundle_id,
        "is_system": is_system,
        "parse_error": None,
        "note": "Opens hidden at login." if hidden else None,
        "also_seen_in": [],
    }


def _background_items(runner):
    try:
        code, out, err = runner(["sfltool", "dumpbtm"])
    except (OSError, subprocess.TimeoutExpired) as e:
        return [], str(e)
    if code != 0:
        return [], err.strip() or f"sfltool exited {code}"
    parsed = _parse_dumpbtm(out)
    if parsed is None:
        return [], "unrecognized sfltool dumpbtm format"
    return parsed, None


def _parse_dumpbtm(out):
    """Tolerant parse of `sfltool dumpbtm` records. Returns the records, an
    empty list for a recognized listing with no items, or None when the
    output is not a shape this parser understands, so an unknown format is
    never reported as an empty, readable source."""
    records = []
    current = None
    recognized = False
    for line in out.splitlines():
        stripped = line.strip()
        if stripped == "Items:" or stripped.startswith("Records for UID"):
            recognized = True
        if stripped.startswith("#") and stripped.endswith(":") and stripped[1:-1].isdigit():
            if current:
                records.append(current)
            current = {}
            continue
        if current is None or ":" not in stripped:
            continue
        key, _, value = stripped.partition(":")
        key = key.strip().lower()
        value = value.strip()
        if key in ("name", "identifier", "url", "type", "disposition", "developer name"):
            current[key] = value
            recognized = True
    if current:
        records.append(current)
    if not recognized:
        return None

    parsed = []
    for record in records:
        kind = record.get("type", "")
        if "developer" in kind.lower():
            continue  # grouping record, not itself a startup item
        if not record.get("name") and not record.get("identifier"):
            continue
        url = record.get("url", "")
        path = ""
        if url.startswith("file://"):
            path = unquote(urlparse(url).path).rstrip("/")
        disposition = record.get("disposition", "").lower()
        if "disabled" in disposition:
            enabled = False
        elif "enabled" in disposition:
            enabled = True
        else:
            enabled = None
        parsed.append(
            {
                "name": record.get("name") or record.get("identifier"),
                "identifier": record.get("identifier") or "",
                "path": path,
                "type": kind,
                "enabled": enabled,
            }
        )
    return parsed


def _background_item(source, record, apps, processes):
    path = record["path"]
    # For legacy agent/daemon records the URL is the plist, not the program;
    # existence of the plist does not prove the program exists.
    is_plist = path.endswith(".plist")
    target_exists = None if is_plist or not path else _exe_exists(path)
    running, pid = _running_from_processes(processes, None if is_plist else path)
    attributed_app, attributed_bundle_id = _attribute(
        "" if is_plist else path, record["identifier"], [], apps
    )
    is_system = _is_system_path(path)
    return {
        "id": "{}:background:{}:{}".format(source["id"], record["identifier"], path),
        "source": source["id"],
        "source_label": source["label"],
        "kind": "Background item",
        "name": record["name"],
        "label": record["identifier"] or record["name"],
        "config_path": path if is_plist else None,
        "target": path,
        "check_target": None if is_plist else (path or None),
        "target_exists": target_exists,
        "missing_target": target_exists is False and not is_system,
        "configured": True,
        "enabled": record["enabled"],
        "running": running,
        "pid": pid,
        "attributed_app": attributed_app,
        "attributed_bundle_id": attributed_bundle_id,
        "is_system": is_system,
        "parse_error": None,
        "note": None,
        "also_seen_in": [],
    }


# ── attribution: evidence only, otherwise "unknown" ──


def _app_index(app_dirs, lister):
    """Installed apps as [{"name", "bundle_id", "path"}], from Info.plists in
    the usual app folders (top level and one folder down, like the app scan).
    Read-only; unreadable folders are skipped."""
    apps = []
    seen = set()

    def add(bundle):
        bundle = Path(bundle)
        if str(bundle) in seen:
            return
        seen.add(str(bundle))
        name, bundle_id = bundle.stem, None
        try:
            with open(bundle / "Contents" / "Info.plist", "rb") as f:
                info = plistlib.load(f)
            if isinstance(info, dict):
                if isinstance(info.get("CFBundleName"), str):
                    name = info["CFBundleName"]
                if isinstance(info.get("CFBundleIdentifier"), str):
                    bundle_id = info["CFBundleIdentifier"]
        except Exception:
            pass
        apps.append({"name": name, "bundle_id": bundle_id, "path": str(bundle)})

    for app_dir in app_dirs:
        app_dir = Path(app_dir)
        if not app_dir.exists():
            continue
        try:
            entries = list(lister(app_dir))
        except OSError:
            continue
        for entry in entries:
            entry = Path(entry)
            if entry.name.endswith(".app"):
                add(entry)
            elif entry.is_dir() and not entry.name.startswith("."):
                try:
                    for sub in lister(entry):
                        if Path(sub).name.endswith(".app"):
                            add(sub)
                except OSError:
                    continue
    return apps


def _attribute(target, label, associated, apps):
    """(app name or "unknown", bundle id or None). Only clear evidence counts:
    the target lives inside an app bundle, an associated bundle id matches
    an installed app, or the label is (or is under) an installed bundle id."""
    if target and ".app/" in target:
        bundle = target[: target.index(".app/") + 4]
        for app in apps:
            if app["path"] == bundle:
                return app["name"], app["bundle_id"]
        # The bundle path itself is the evidence, installed folder or not.
        return Path(bundle).stem, _bundle_id_at(bundle)
    if target and target.endswith(".app"):
        for app in apps:
            if app["path"] == target:
                return app["name"], app["bundle_id"]
        return Path(target).stem, _bundle_id_at(target)
    for bundle_id in associated or []:
        for app in apps:
            if app["bundle_id"] == bundle_id:
                return app["name"], app["bundle_id"]
    if label:
        best = None
        for app in apps:
            bundle_id = app["bundle_id"]
            if (
                bundle_id
                and (label == bundle_id or label.startswith(bundle_id + "."))
                and (best is None or len(bundle_id) > len(best["bundle_id"]))
            ):
                best = app
        if best:
            return best["name"], best["bundle_id"]
    return "unknown", None


def _bundle_id_at(bundle):
    try:
        with open(Path(bundle) / "Contents" / "Info.plist", "rb") as f:
            info = plistlib.load(f)
        if isinstance(info, dict) and isinstance(info.get("CFBundleIdentifier"), str):
            return info["CFBundleIdentifier"]
    except Exception:
        pass
    return None


# ── dedupe: only with enough evidence the sources mean the same item ──


def _dedupe(items):
    kept = []
    for item in items:
        match = None
        for existing in kept:
            if _same_item(existing, item):
                match = existing
                break
        if match is None:
            kept.append(item)
        else:
            if item["source_label"] not in match["also_seen_in"]:
                match["also_seen_in"].append(item["source_label"])
            # Fill unknowns from the duplicate, never overwrite known state.
            for field in ("enabled", "running", "target_exists"):
                if match.get(field) is None and item.get(field) is not None:
                    match[field] = item[field]
            if match["attributed_app"] == "unknown" and item["attributed_app"] != "unknown":
                match["attributed_app"] = item["attributed_app"]
                match["attributed_bundle_id"] = item["attributed_bundle_id"]
            match["missing_target"] = match["target_exists"] is False and not match["is_system"]
    return kept


def _same_item(a, b):
    if a["config_path"] and a["config_path"] == b["config_path"]:
        return True
    # Same identifier and same target (or one side naming the other's plist)
    # is enough; a shared name or a shared target alone is not.
    a_ids = {a["label"], a.get("attributed_bundle_id")}
    b_ids = {b["label"], b.get("attributed_bundle_id")}
    if not (a_ids & b_ids) - {None, ""}:
        return False
    a_paths = {a["target"], a["config_path"]}
    b_paths = {b["target"], b["config_path"]}
    return bool((a_paths & b_paths) - {None, ""})
