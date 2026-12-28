"""What Sweepr moved to the Trash, so a removal can be put back."""

import json
import os
import secrets
import threading
import time
from pathlib import Path

from lib.log import log

MAX_ENTRIES = 500
_lock = threading.Lock()


def history_dir():
    return Path.home() / "Library" / "Application Support" / "Sweepr"


def _file():
    return history_dir() / "history.json"


def _load():
    try:
        with open(_file()) as f:
            entries = json.load(f)
    except (OSError, ValueError):
        return []
    return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


def _save(entries):
    history_dir().mkdir(parents=True, exist_ok=True)
    tmp = _file().with_suffix(".tmp")
    with open(tmp, "w") as f:
        json.dump(entries[-MAX_ENTRIES:], f)
    os.replace(tmp, _file())


def record(path, trash_path, identity):
    """Note one removal. trash_path is None when Finder chose the destination.

    A history failure is logged and never fails the removal itself.
    """
    entry = {
        "id": secrets.token_hex(8),
        "path": path,
        "trash_path": trash_path,
        "identity": identity,
        "removed_at": time.time(),
    }
    try:
        with _lock:
            _save([*_load(), entry])
    except OSError as e:
        log.warning("history: could not record %s: %s", path, e)


def identity(path):
    """Device and inode, which a rename keeps: tells the trashed item from a
    later one that happens to have the same name."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return [st.st_dev, st.st_ino]


def _state(entry):
    if entry.get("restored"):
        return "restored"
    if not entry.get("trash_path"):
        return "not_restorable"
    try:
        os.lstat(entry["trash_path"])
    except FileNotFoundError:
        return "gone"
    except OSError:
        return "restorable"  # can't look inside the Trash; restore will say why
    return "restorable" if identity(entry["trash_path"]) == entry.get("identity") else "gone"


def entries():
    """Newest first."""
    with _lock:
        items = _load()
    return [
        {
            "id": e.get("id"),
            "path": e.get("path"),
            "removed_at": e.get("removed_at"),
            "state": _state(e),
        }
        for e in reversed(items)
    ]


def restore(entry_id):
    """Move one removed item back. Returns (ok, message, original path)."""
    with _lock:
        items = _load()
        entry = next((e for e in items if e.get("id") == entry_id), None)
        if not entry:
            return False, "That removal is no longer in the history", None
        path, trashed = entry.get("path"), entry.get("trash_path")
        state = _state(entry)
        if state == "restored":
            return False, "Already restored", path
        if state == "not_restorable":
            return False, "Sweepr doesn't know where this went. Look in the Trash", path
        if state == "gone":
            return False, "It is no longer in the Trash", path
        if os.path.lexists(path):
            return False, "Something is already at the original location", path
        if not os.path.isdir(os.path.dirname(path)):
            return False, "The folder it was in no longer exists. Restore that first", path
        try:
            os.rename(trashed, path)
        except OSError as e:
            log.warning("history: could not restore %s: %s", path, e)
            return False, f"Could not move it back: {e.strerror}", path
        entry["restored"] = True
        try:
            _save(items)
        except OSError as e:
            log.warning("history: could not mark %s restored: %s", path, e)
    log.info("history: restored %s", path)
    return True, "Restored", path
