"""Request handling for Sweepr: the HTTP handler, its endpoint handlers, and
the caches and offered-paths state they share. Startup lives in server.py."""

import contextlib
import json
import mimetypes
import os
import secrets
import stat
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from lib import history
from lib.associated_files import find_associated_files
from lib.brew_scanner import (
    APP_DIRS,
    cask_app_index,
    find_brew,
    is_third_party_tap,
    package_install_status,
    scan_homebrew,
    scan_homebrew_quick,
    suggested_fix,
    untap_if_unused,
)
from lib.brew_scanner import (
    uninstall_package as brew_uninstall,
)
from lib.home_data import external_command, home_folders_for_app
from lib.icons import get_icon_png
from lib.launch_identity import checkout_revision
from lib.launchagent_scanner import scan_launch_agents, unload_agent
from lib.log import log
from lib.npm_scanner import PROTECTED_PACKAGES as NPM_PROTECTED
from lib.npm_scanner import (
    find_npm,
    scan_npm_globals,
)
from lib.npm_scanner import (
    uninstall_package as npm_uninstall,
)
from lib.orphan_scanner import scan_orphans
from lib.scanner import calculate_dir_size, scan_applications
from lib.sizes import disk_usage
from lib.startup_items import scan_startup_items
from lib.storage_scanner import (
    get_roots,
    is_in_scope,
    list_children,
    scope_trees,
    scoped_path,
    stream_dir_sizes,
)
from lib.trash import (
    check_app_running,
    delete_login_items,
    find_login_items,
    is_safe_to_trash,
    item_identity,
    move_to_trash,
    quit_app,
    recheck_item,
)

PORT = int(os.environ.get("SWEEPR_PORT", 47836))
BASE_DIR = Path(__file__).resolve().parent.parent

# Requests must name this server in Host (blocks DNS rebinding), and POSTs from a
# browser must come from its own page (blocks other websites driving the API).
ALLOWED_HOSTS = {f"localhost:{PORT}", f"127.0.0.1:{PORT}", f"[::1]:{PORT}"}
ALLOWED_ORIGINS = {f"http://{h}" for h in ALLOWED_HOSTS}

_apps_cache = None
_brew_cache = None
_npm_cache = None
_npm_error = None

_apps_lock = threading.Lock()
_brew_lock = threading.Lock()
_npm_lock = threading.Lock()

_sizes_cache = {}
_sizes_lock = threading.Lock()
_sizes_complete = False
_sizes_total = 0

# Storage analyzer: per-directory size cache.
# path -> {"sizes": {child_path: bytes}, "complete": bool, "mtime": float|None,
#          "total": int|None, "computed_at": float}
_storage_cache = {}
_storage_refresh_pending = set()  # one follow-up per path already being scanned
_storage_lock = threading.Lock()
_storage_scanning = set()
_STORAGE_TTL = 60  # seconds a completed scan is trusted even if mtime shifts
# A directory's mtime only changes when its direct children change, so an
# unchanged mtime can't vouch for deeper changes forever
_STORAGE_MAX_AGE = 600
_STORAGE_CACHE_MAX = 256  # bound the drill cache in this long-running process

MAX_BODY = 1024 * 1024  # largest POST body accepted


def _code_mtime():
    """Newest modification time of the server's Python code. A running server
    keeps the code it started with, so if the files change afterwards (an update
    was copied in) the UI says a restart is needed instead of silently running
    the old version."""
    newest = 0.0
    for f in [BASE_DIR / "server.py", *list((BASE_DIR / "lib").glob("*.py"))]:
        with contextlib.suppress(OSError):
            newest = max(newest, f.stat().st_mtime)
    return newest


_STARTED_CODE_MTIME = _code_mtime()
_STARTED_AT = time.time()
try:
    _STARTED_REVISION = checkout_revision(BASE_DIR)
except OSError:
    _STARTED_REVISION = None

# Polled endpoints are logged at DEBUG so they don't flood the log at INFO
_QUIET_PATHS = (
    "/api/apps/sizes",
    "/api/storage/progress",
    "/api/brew/status",
    "/api/storage/roots",
    "/api/health",
)

# Bumped whenever a cache is invalidated or a rescan starts; background work
# started under an older generation discards its results instead of
# overwriting newer data
_sizes_gen = 0
_brew_gen = 0

# Paths the UI was actually shown. Trash requests may only name these, so the
# endpoints can't be used to remove arbitrary files. Each offered path maps to
# the identity the scan recorded for it (lib.trash.item_identity); right
# before a move the item is re-checked against that identity and skipped if
# it changed, was replaced or vanished since the scan (#127).
_offered_lock = threading.Lock()
_offered_orphans = {}  # path -> identity
_offered_agents = {}  # plist path -> agent dict
_offered_agent_identities = {}  # plist path -> identity
_offered_files = {}  # app path -> {associated file path: identity}
_offered_brew_leftovers = {}  # home folder path -> identity, found after a brew uninstall
_app_identities = {}  # app path -> identity as of the app scan the UI was shown


def _identities(paths):
    return {p: item_identity(p) for p in paths}


# A removed bundle can no longer supply a fresh offer. Keep a narrow, temporary
# record of the original failed associated paths for an explicit retry.
_trash_retries = {}
_TRASH_RETRY_SECONDS = 300
_TRASH_RETRY_MAX = 64


def _trash_retry_identity(path):
    try:
        entry = os.lstat(path)
        if stat.S_ISLNK(entry.st_mode):
            return None
        return (str(Path(path).resolve(strict=True)), entry.st_dev, entry.st_ino, entry.st_ctime_ns)
    except (OSError, RuntimeError):
        return None


def _issue_trash_retry(identifier, app_path, expires, result, original):
    pending = {
        failure["path"]: original[failure["path"]]
        for failure in result["failed"]
        if original.get(failure["path"]) is not None
    }
    now = time.monotonic()
    if not pending or expires <= now:
        return
    token = secrets.token_urlsafe(24)
    with _offered_lock:
        for old, (_, _, old_expiry, _) in list(_trash_retries.items()):
            if old_expiry <= now:
                del _trash_retries[old]
        if len(_trash_retries) >= _TRASH_RETRY_MAX:
            del _trash_retries[next(iter(_trash_retries))]
        _trash_retries[token] = (identifier, app_path, expires, pending)
    result["retry_token"] = token
    result["retry_paths"] = list(pending)


def _compute_sizes_background(apps, gen):
    global _sizes_complete
    t0 = time.time()
    log.info("_compute_sizes_background: computing sizes for %d apps (gen %d)", len(apps), gen)

    def compute_one(app):
        with _sizes_lock:
            if gen != _sizes_gen:
                return  # superseded by a newer pass; skip the disk walk
        size = calculate_dir_size(Path(app["path"]))
        with _sizes_lock:
            if gen != _sizes_gen:
                return
            _sizes_cache[app["path"]] = size
            app["size"] = size

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(compute_one, apps))

    with _sizes_lock:
        if gen != _sizes_gen:
            log.info("_compute_sizes_background: gen %d superseded, discarding", gen)
            return
        _sizes_complete = True
    log.info("_compute_sizes_background: complete in %.2fs", time.time() - t0)


def _start_size_computation(apps):
    global _sizes_cache, _sizes_complete, _sizes_total, _sizes_gen
    with _sizes_lock:
        _sizes_gen += 1
        gen = _sizes_gen
        _sizes_cache = {}
        _sizes_complete = False
        _sizes_total = len(apps)
    log.debug("_start_size_computation: starting background thread for %d apps", len(apps))
    threading.Thread(target=_compute_sizes_background, args=(apps, gen), daemon=True).start()


def _invalidate_apps():
    """Drop the app list so the next get_apps() rescans. Taking the lock means a
    scan already in progress finishes first, rather than storing its stale list
    after this."""
    global _apps_cache, _sizes_gen, _sizes_complete
    with _apps_lock:
        _apps_cache = None
    with _sizes_lock:
        _sizes_gen += 1  # stop the old size pass writing into the next one
        _sizes_complete = True


_brew_detailed = False
_brew_error = None


def get_brew(force_refresh=False):
    global _brew_cache, _brew_detailed, _brew_error, _brew_gen
    with _brew_lock:
        if _brew_cache is None or force_refresh:
            log.info(
                "get_brew: cache miss, running quick scan%s", " (forced)" if force_refresh else ""
            )
            _brew_gen += 1
            _brew_cache = scan_homebrew_quick()
            _brew_detailed = False
            _brew_error = None
            threading.Thread(target=_brew_fill_details, args=(_brew_gen,), daemon=True).start()
        else:
            log.debug("get_brew: cache hit (%d packages)", len(_brew_cache))
        return _brew_cache


def _invalidate_brew():
    global _brew_cache, _brew_gen
    with _brew_lock:
        _brew_cache = None
        _brew_gen += 1


def _brew_fill_details(gen):
    global _brew_cache, _brew_detailed, _brew_error
    log.info("_brew_fill_details: starting full brew scan (gen %d)", gen)
    full, err = scan_homebrew()
    with _brew_lock:
        if gen != _brew_gen:
            # An uninstall or refresh happened meanwhile; this data is out of date
            log.info("_brew_fill_details: gen %d superseded, discarding", gen)
            return
        if full is None:
            # Keep the quick list rather than blanking the tab
            _brew_error = err
            log.warning(
                "_brew_fill_details: detailed scan failed, keeping quick list (%d packages)",
                len(_brew_cache or []),
            )
        else:
            _brew_cache = _merge_brew_lists(_brew_cache or [], full)
            log.info("_brew_fill_details: complete (%d packages)", len(_brew_cache))
        _brew_detailed = True


def _merge_brew_lists(quick, full):
    """Detailed entries replace quick ones, but packages `brew info` couldn't load
    (untrusted tap, unsupported OS condition, renamed formula) stay listed from
    the quick pass instead of vanishing."""
    # keg_name covers renamed formulae, whose Cellar folder (and so the quick
    # list's name) is the old one
    detailed = {(p["type"], p["name"]) for p in full} | {
        (p["type"], p["keg_name"]) for p in full if p.get("keg_name")
    }
    kept = [dict(p, details_missing=True) for p in quick if (p["type"], p["name"]) not in detailed]
    if kept:
        log.info(
            "_merge_brew_lists: keeping %d package(s) brew info skipped: %s",
            len(kept),
            [p["name"] for p in kept],
        )
    return sorted(full + kept, key=lambda p: p["name"].lower())


def _invalidate_npm():
    global _npm_cache
    with _npm_lock:
        _npm_cache = None


def get_npm(force_refresh=False):
    global _npm_cache, _npm_error
    with _npm_lock:
        if _npm_cache is None or force_refresh:
            log.info("get_npm: cache miss, scanning%s", " (forced)" if force_refresh else "")
            _npm_cache, _npm_error = scan_npm_globals()
        else:
            log.debug("get_npm: cache hit (%d packages)", len(_npm_cache))
        return _npm_cache


def get_apps(force_refresh=False):
    global _apps_cache
    with _apps_lock:
        if _apps_cache is None or force_refresh:
            log.info("get_apps: cache miss, scanning%s", " (forced)" if force_refresh else "")
            _apps_cache = scan_applications()
            # Apps a Homebrew cask installed: trashing them leaves the cask registered,
            # and the next `brew upgrade` puts them back
            casks = cask_app_index()
            with _brew_lock:  # the detailed pass knows apps some older metadata doesn't list
                for p in _brew_cache or []:
                    for app_name in p.get("apps") or [] if p["type"] == "cask" else []:
                        casks.setdefault(app_name, p["name"])
            for a in _apps_cache:
                token = casks.get(os.path.basename(a["path"]))
                if token and os.path.dirname(a["path"]) in (
                    "/Applications",
                    str(Path.home() / "Applications"),
                ):
                    a["brew_cask"] = token
            # Baseline for the re-check before trashing: the bundle as this
            # scan, the one the UI lists, saw it
            with _offered_lock:
                _app_identities.clear()
                _app_identities.update(_identities(a["path"] for a in _apps_cache))
            _start_size_computation(_apps_cache)
        else:
            system = sum(1 for a in _apps_cache if a.get("is_system"))
            log.debug(
                "get_apps: cache hit (%d apps total, %d system, %d user)",
                len(_apps_cache),
                system,
                len(_apps_cache) - system,
            )
        return _apps_cache


def _other_apps(app):
    return [a for a in get_apps() if a is not app and not a.get("webloc") and not a.get("leftover")]


def find_app(identifier):
    """Match on full path first, then bundle id (some apps share a bundle id).
    `identifier` is already URL-decoded by the request handler."""
    by_bundle = None
    for app in get_apps():
        if app["path"] == identifier:
            return app
        if by_bundle is None and app["bundle_id"] and app["bundle_id"] == identifier:
            by_bundle = app
    return by_bundle


def _storage_scan(path):
    """Background worker: stream `du` sizes for `path` into the storage cache."""

    def on_child(child, size):
        with _storage_lock:
            entry = _storage_cache.get(path)
            if entry is not None:
                entry["sizes"][child] = size

    try:
        while True:
            total = stream_dir_sizes(path, on_child)
            try:
                mtime = os.stat(path).st_mtime
            except OSError:
                mtime = None
            with _storage_lock:
                if path in _storage_refresh_pending:
                    # The old walk may predate Refresh. Start one follow-up, without
                    # publishing "complete" until that newer walk finishes.
                    _storage_refresh_pending.remove(path)
                    _storage_cache[path] = _new_storage_entry()
                    continue
                entry = _storage_cache[path]
                if total is None:
                    total = sum(entry["sizes"].values())
                entry.update(complete=True, mtime=mtime, total=total, computed_at=time.time())
                _storage_scanning.discard(path)
                break
        log.info("_storage_scan: %s complete (%.1f MB)", path, (total or 0) / 1024 / 1024)
    except Exception:
        with _storage_lock:
            _storage_scanning.discard(path)
            _storage_refresh_pending.discard(path)
        raise


def _new_storage_entry(previous_sizes=None):
    return {
        "sizes": dict(previous_sizes or {}),
        "complete": False,
        "mtime": None,
        "total": None,
        "computed_at": 0,
    }


def _evict_storage_cache_locked(keep):
    """Bound _storage_cache to _STORAGE_CACHE_MAX (call while holding the lock).

    FIFO eviction of the oldest entries, skipping the just-added path and any
    directory currently being scanned.
    """
    if len(_storage_cache) <= _STORAGE_CACHE_MAX:
        return
    # Roots are never evicted: /api/storage/roots only reads the cache, so an
    # evicted root would show a spinner forever
    roots = {r["path"] for r in get_roots()}
    for k in list(_storage_cache):
        if len(_storage_cache) <= _STORAGE_CACHE_MAX:
            break
        if k == keep or k in _storage_scanning or k in roots:
            continue
        del _storage_cache[k]


def _ensure_storage_scan(path, *, refresh=False):
    """Return a fresh cached entry for `path`, or start a background scan.

    Fresh means a completed scan whose directory mtime is unchanged, or that
    finished within the last _STORAGE_TTL seconds (avoids constant rescans of
    busy directories like ~/Library). Explicit refresh bypasses that cache.
    """
    # Only the scope trees are ever sized; anything else gets no scan
    resolved = os.path.realpath(path)
    mtime = None
    for root in scope_trees():
        if resolved == root:
            with contextlib.suppress(OSError):
                mtime = os.stat(root).st_mtime
            break
        if resolved.startswith(root + os.sep):
            with contextlib.suppress(OSError):
                mtime = os.stat(resolved).st_mtime
            break
    else:
        return None
    with _storage_lock:
        cached = _storage_cache.get(path)
        if cached and cached["complete"] and not refresh:
            age = time.time() - cached["computed_at"]
            fresh = age < _STORAGE_TTL or (cached["mtime"] == mtime and age < _STORAGE_MAX_AGE)
            if fresh:
                return cached
        if path in _storage_scanning:
            if refresh:
                _storage_refresh_pending.add(path)
            return cached
        _storage_scanning.add(path)
        # Ordinary navigation can show cached sizes while rescanning. An explicit
        # refresh must not carry old child sizes into the completed result.
        old = _storage_cache.pop(path, None)
        _storage_cache[path] = _new_storage_entry(old["sizes"] if old and not refresh else None)
        _evict_storage_cache_locked(keep=path)
    threading.Thread(target=_storage_scan, args=(path,), daemon=True).start()
    return None


def _invalidate_storage_above(paths):
    """After trashing, drop cached sizes for every directory containing a trashed
    path so the storage view doesn't keep showing the old totals."""
    with _storage_lock:
        for key in list(_storage_cache):
            if key in _storage_scanning:
                continue
            if any(p == key or p.startswith(key.rstrip(os.sep) + os.sep) for p in paths):
                _storage_cache[key]["computed_at"] = 0
                _storage_cache[key]["mtime"] = None


def _trash(paths, expected=None):
    result = move_to_trash(paths, expected)
    if result["success"]:
        _invalidate_storage_above(result["success"])
    return result


def _offered_only(requested, offered):
    """Split `requested` into (paths to act on, paths that were not offered).

    The paths to act on are the scan's own strings from `offered`, not the
    request's, so removal only ever touches paths a scan produced.
    """
    by_path = {p: p for p in offered}
    unknown = [p for p in requested if p not in by_path]
    return [by_path[p] for p in requested if p in by_path], unknown


def _str_list(value):
    """Return value if it's a list of strings, else None."""
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return value
    return None


def _storage_breadcrumb(path):
    """Build a clickable trail from the containing root down to `path`."""
    for r in get_roots():
        rp = r["path"]
        if path == rp or path.startswith(rp + os.sep):
            crumbs = [{"label": r["label"], "path": rp}]
            rel = path[len(rp) :].strip(os.sep)
            if rel:
                acc = rp
                for part in rel.split(os.sep):
                    acc = acc + os.sep + part
                    crumbs.append({"label": part, "path": acc})
            return crumbs
    return [{"label": Path(path).name or path, "path": path}]


def _warm_storage_roots():
    roots = get_roots()
    log.info("_warm_storage_roots: warming %d roots", len(roots))

    def warm(r):
        p = r["path"]
        with _storage_lock:
            if p in _storage_scanning:
                return
            _storage_scanning.add(p)
            _storage_cache[p] = _new_storage_entry()
        _storage_scan(p)

    # Each root gets its own `du` so a fast root (Documents) resolves in well under
    # a second regardless of a slow one (Library) still walking.
    with ThreadPoolExecutor(max_workers=max(4, len(roots))) as executor:
        list(executor.map(warm, roots))
    log.info("_warm_storage_roots: complete")


class RequestHandler(BaseHTTPRequestHandler):
    def _check_host(self):
        host = self.headers.get("Host", "")
        if host in ALLOWED_HOSTS:
            return True
        log.warning("%s %s: rejected, unexpected Host %r", self.command, self.path, host)
        self._send_error(403, "Forbidden")
        return False

    def _check_post_origin(self):
        # Browsers always send Origin on POST; a missing one is a local non-browser client.
        origin = self.headers.get("Origin")
        if origin is not None and origin not in ALLOWED_ORIGINS:
            log.warning("POST %s: rejected, cross-origin request from %r", self.path, origin)
            self._send_error(403, "Cross-origin requests are not allowed")
            return False
        # Requiring JSON forces a CORS preflight for any cross-origin attempt, which
        # this server never approves.
        ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            log.warning("POST %s: rejected, Content-Type %r", self.path, ctype)
            self._send_error(415, "Content-Type must be application/json")
            return False
        return True

    def _request_path(self):
        # Decode exactly once, after dropping any query string
        return unquote(urlsplit(self.path).path)

    def _parse_body(self):
        """Read and validate the JSON body into self._body. Returns False after
        sending a 400/413 if it's malformed."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send_error(400, "Invalid Content-Length")
            return False
        if length < 0:
            self._send_error(400, "Invalid Content-Length")
            return False
        if length > MAX_BODY:
            self._send_error(413, "Request body too large")
            return False
        raw = self.rfile.read(length) if length else b""
        try:
            data = json.loads(raw) if raw.strip() else {}
        except (ValueError, UnicodeDecodeError):
            self._send_error(400, "Invalid JSON")
            return False
        if not isinstance(data, dict):
            self._send_error(400, "JSON body must be an object")
            return False
        self._body = data
        return True

    def do_GET(self):
        if not self._check_host():
            return
        try:
            self._dispatch_get(self._request_path())
        except (BrokenPipeError, ConnectionResetError):
            # The browser went away mid-response (tab closed or reloaded): not a bug
            log.debug("GET %s: client disconnected", self.path)
        except Exception:
            log.exception("GET %s: unhandled error", self.path)
            self._try_send_error(500, "Internal error")

    def do_POST(self):
        if not self._check_host() or not self._check_post_origin():
            return
        if not self._parse_body():
            return
        try:
            self._dispatch_post(self._request_path())
        except (BrokenPipeError, ConnectionResetError):
            # The browser went away mid-response (tab closed or reloaded): not a bug
            log.debug("POST %s: client disconnected", self.path)
        except Exception:
            log.exception("POST %s: unhandled error", self.path)
            self._try_send_error(500, "Internal error")

    def _try_send_error(self, status, message):
        # client already gone, or headers were already sent
        with contextlib.suppress(OSError):
            self._send_error(status, message)

    def _dispatch_get(self, path):
        if path == "/" or path == "" or path == "/static/index.html":
            log.info("─" * 60)
            log.info("Client loaded Sweepr UI: initializing modules + data")
            self._serve_file(BASE_DIR / "static" / "index.html", "text/html")
        elif path == "/favicon.ico":
            self._serve_file(BASE_DIR / "favicon.ico", "image/x-icon")
        elif path.startswith("/static/") and ".." not in path:
            fname = path.rsplit("/", 1)[-1]
            if path.endswith(".js"):
                log.info("  → init module: %s", fname)
            elif path.endswith(".css"):
                log.debug("  → init styles: %s", fname)
            self._serve_file(BASE_DIR / path.lstrip("/"))
        elif path == "/api/health":
            restart_needed = _code_mtime() > _STARTED_CODE_MTIME
            if restart_needed:
                log.debug("GET /api/health: code changed since start, restart needed")
            self._send_json(
                {
                    "status": "ok",
                    "started_at": _STARTED_AT,
                    "restart_needed": restart_needed,
                    "pid": os.getpid(),
                    "revision": _STARTED_REVISION,
                }
            )
        elif path == "/api/apps":
            apps = get_apps()
            log.info("GET /api/apps → %d apps", len(apps))
            self._send_json({"apps": apps})
        elif path == "/api/apps/refresh":
            apps = get_apps(force_refresh=True)
            log.info("GET /api/apps/refresh → %d apps", len(apps))
            self._send_json({"apps": apps})
        elif path == "/api/apps/sizes":
            with _sizes_lock:
                sizes = dict(_sizes_cache)
            log.debug("GET /api/apps/sizes → %d computed, complete=%s", len(sizes), _sizes_complete)
            self._send_json({"sizes": sizes, "complete": _sizes_complete})
        elif path.startswith("/api/apps/") and path.endswith("/icon"):
            identifier = path[len("/api/apps/") : -len("/icon")]
            self._handle_icon(identifier)
        elif path.startswith("/api/apps/") and path.endswith("/files"):
            identifier = path[len("/api/apps/") : -len("/files")]
            discover = parse_qs(urlsplit(self.path).query).get("discover") == ["1"]
            self._handle_files(identifier, discover=discover)
        elif path.startswith("/api/apps/") and path.endswith("/running"):
            identifier = path[len("/api/apps/") : -len("/running")]
            self._handle_running(identifier)
        elif path == "/api/tools":
            # The UI only shows a tab for a tool that is on this Mac
            self._send_json({"brew": find_brew() is not None, "npm": find_npm() is not None})
        elif path == "/api/brew":
            packages = get_brew()
            log.info("GET /api/brew → %d packages", len(packages))
            self._send_json({"packages": packages})
        elif path == "/api/brew/refresh":
            packages = get_brew(force_refresh=True)
            log.info("GET /api/brew/refresh → %d packages", len(packages))
            self._send_json({"packages": packages})
        elif path == "/api/brew/install-status":
            query = parse_qs(urlsplit(self.path).query)
            name = query.get("name", [""])[0]
            pkg_type = query.get("type", [""])[0]
            self._send_json({"state": package_install_status(name, pkg_type)})
        elif path == "/api/brew/status":
            self._send_json(
                {
                    "detailed": _brew_detailed,
                    "error": _brew_error,
                    "fix_command": suggested_fix(_brew_error),
                }
            )
        elif path == "/api/npm":
            packages = get_npm()
            log.info("GET /api/npm → %d packages", len(packages))
            self._send_json({"packages": packages, "error": _npm_error})
        elif path == "/api/npm/refresh":
            packages = get_npm(force_refresh=True)
            log.info("GET /api/npm/refresh → %d packages", len(packages))
            self._send_json({"packages": packages, "error": _npm_error})
        elif path == "/api/agents":
            agents = scan_launch_agents()
            with _offered_lock:
                _offered_agents.clear()
                _offered_agents.update({a["path"]: a for a in agents})
                _offered_agent_identities.clear()
                _offered_agent_identities.update(_identities(a["path"] for a in agents))
            log.info("GET /api/agents → %d agents", len(agents))
            self._send_json({"agents": agents})
        elif path == "/api/startup-items":
            # Read-only inventory; nothing here is offered for removal.
            inventory = scan_startup_items()
            log.info("GET /api/startup-items → %d items", len(inventory["items"]))
            self._send_json(inventory)
        elif path == "/api/orphans":
            self._handle_orphans()
        elif path == "/api/history":
            self._send_json({"items": history.entries()})
        elif path == "/api/storage/roots":
            self._handle_storage_roots()
        else:
            log.warning("GET %s → 404", path)
            self._send_error(404, "Not found")

    def _dispatch_post(self, path):
        if path.startswith("/api/apps/") and path.endswith("/trash"):
            identifier = path[len("/api/apps/") : -len("/trash")]
            self._handle_trash(identifier)
        elif path.startswith("/api/apps/") and path.endswith("/reveal"):
            identifier = path[len("/api/apps/") : -len("/reveal")]
            self._handle_reveal(identifier)
        elif path.startswith("/api/apps/") and path.endswith("/launch-uninstaller"):
            identifier = path[len("/api/apps/") : -len("/launch-uninstaller")]
            self._handle_launch_uninstaller(identifier)
        elif path == "/api/brew/leftovers/trash":
            self._handle_brew_leftovers_trash()
        elif path.startswith("/api/brew/") and path.endswith("/uninstall"):
            pkg_name = path[len("/api/brew/") : -len("/uninstall")]
            self._handle_brew_uninstall(pkg_name)
        elif path.startswith("/api/npm/") and path.endswith("/uninstall"):
            pkg_name = path[len("/api/npm/") : -len("/uninstall")]
            self._handle_npm_uninstall(pkg_name)
        elif path == "/api/agents/trash":
            self._handle_agent_trash()
        elif path == "/api/history/restore":
            self._handle_restore()
        elif path == "/api/orphans/trash":
            self._handle_orphan_trash()
        elif path == "/api/storage/roots":
            self._handle_storage_roots(refresh=True)
        elif path == "/api/storage/list":
            self._handle_storage_list()
        elif path == "/api/storage/progress":
            self._handle_storage_progress()
        elif path == "/api/storage/reveal":
            self._handle_storage_reveal()
        else:
            log.warning("POST %s → 404", path)
            self._send_error(404, "Not found")

    def _handle_restore(self):
        entry_id = self._body.get("id")
        if not isinstance(entry_id, str):
            self._send_error(400, "id is required")
            return
        ok, message, path = history.restore(entry_id)
        if ok:
            _invalidate_storage_above([path])
        self._send_json({"ok": ok, "message": message})

    def _handle_icon(self, identifier):
        app = find_app(identifier)
        if not app:
            self._send_error(404, "App not found")
            return
        png_data = get_icon_png(app["path"], app["bundle_id"])
        if not png_data:
            self._send_error(404, "No icon available")
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(png_data)))
        self.send_header("Cache-Control", "max-age=86400")
        self.end_headers()
        self.wfile.write(png_data)

    def _handle_files(self, identifier, discover=False):
        app = find_app(identifier)
        if not app:
            log.warning("_handle_files: app not found for %s", identifier)
            self._send_error(404, "App not found")
            return
        log.info("_handle_files: searching associated files for '%s'", app["name"])
        files = find_associated_files(
            app["bundle_id"], app["name"], app["path"], _other_apps(app), discover=discover
        )
        with _offered_lock:
            _offered_files[app["path"]] = _identities(
                f["path"] for f in files if not f.get("protected")
            )
            # Tie the bundle baseline to this confirm view, next to its
            # files: a rescan between the app list and here rebuilds
            # _app_identities, and the re-check should compare against the
            # bundle as the view the user confirms from saw it
            _app_identities[app["path"]] = item_identity(app["path"])
        total = sum(f["size"] for f in files)
        log.info(
            "_handle_files: found %d files (%.1f KB) for '%s'",
            len(files),
            total / 1024,
            app["name"],
        )
        self._send_json({"bundle_id": app["bundle_id"], "files": files, "total_size": total})

    def _handle_running(self, identifier):
        app = find_app(identifier)
        if not app:
            self._send_json({"running": False, "exists": False})
            return
        # exists lets the UI notice an app removed outside Sweepr (its own
        # uninstaller, Finder) while its detail page is open
        exists = os.path.lexists(app["path"])
        if not exists:
            log.info(
                "_handle_running: '%s' no longer exists at %s, dropping the app list",
                app["name"],
                app["path"],
            )
            _invalidate_apps()
            self._send_json({"running": False, "exists": False})
            return
        running = check_app_running(app["path"])
        log.debug(
            "_handle_running: '%s' is %s", app["name"], "running" if running else "not running"
        )
        self._send_json({"running": running, "exists": True})

    def _handle_trash(self, identifier):
        if "retry_token" in self._body:
            self._handle_trash_retry(identifier)
            return
        app = find_app(identifier)
        if not app:
            log.warning("_handle_trash: app not found for %s", identifier)
            self._send_error(404, "App not found")
            return
        if app["is_system"]:
            log.warning("_handle_trash: blocked, system app '%s'", app["name"])
            self._send_error(403, "Cannot remove system apps")
            return
        if app.get("is_self"):
            log.warning("_handle_trash: blocked, Sweepr's own launcher '%s'", app["path"])
            self._send_error(403, "Sweepr can't remove itself; run launchagent/uninstall.sh")
            return
        if app.get("brew_cask") and self._body.get("include_app", True):
            # Trashing it would leave the cask registered; `brew upgrade` reinstalls it
            log.warning(
                "_handle_trash: blocked, '%s' is managed by Homebrew cask %s",
                app["name"],
                app["brew_cask"],
            )
            self._send_error(
                409,
                f"{app['name']} was installed with Homebrew. Uninstall it with Homebrew "
                f"(cask {app['brew_cask']}) so it isn't reinstalled by brew upgrade.",
            )
            return

        data = self._body
        file_paths = _str_list(data.get("file_paths", []))
        if file_paths is None:
            self._send_error(400, "file_paths must be a list of strings")
            return
        with _offered_lock:
            offered = _offered_files.get(app["path"])
            app_identity = _app_identities.get(app["path"], ...)
        if offered is None:
            log.info("_handle_trash: no file list cached for '%s', scanning now", app["name"])
            offered = _identities(
                f["path"]
                for f in find_associated_files(
                    app["bundle_id"], app["name"], app["path"], _other_apps(app)
                )
                if not f.get("protected")
            )
        file_paths, unknown = _offered_only(file_paths, offered)
        if unknown:
            log.warning(
                "_handle_trash: rejected %d path(s) not associated with '%s': %s",
                len(unknown),
                app["name"],
                unknown[:5],
            )
            self._send_error(403, "Request includes files that are not associated with this app")
            return
        include_app = data.get("include_app", True)
        if app_identity is ...:
            # No app scan recorded this bundle (the list the UI showed came
            # from elsewhere): baseline it now, so the move is still
            # re-checked after the quit below. A recorded None is different:
            # the scan saw it but couldn't stat it, and stays unverifiable.
            app_identity = item_identity(app["path"])
        if include_app:
            # The app is the anchor of this removal. If it changed since the
            # scan (an update landed, say), its support files are the new
            # version's too, so remove nothing and let the user rescan and
            # re-confirm, rather than skipping the bundle and deleting its
            # data anyway. Checked before quitting: a changed app is not
            # Sweepr's to stop either.
            reason = recheck_item(app["path"], app_identity)
            if reason is not None:
                log.warning(
                    "_handle_trash: skipping '%s' and its %d file(s): app %s",
                    app["name"],
                    len(file_paths),
                    reason,
                )
                _invalidate_apps()  # the listed app is stale; next list rescans
                self._send_json(
                    {
                        "success": [],
                        "failed": [],
                        "skipped": [{"path": app["path"], "reason": reason}]
                        + [
                            {
                                "path": fp,
                                "reason": "not removed because the app changed since the scan",
                            }
                            for fp in file_paths
                        ],
                        "total_freed": 0,
                        "quit": None,
                        "login_items_removed": [],
                    }
                )
                return
        quit_info = None
        login_items = []
        if include_app and not app.get("webloc") and not app.get("leftover"):
            # A running app keeps going from memory after its bundle is trashed (and
            # recreates the support files being removed), so stop it first. If it
            # can't be stopped, remove nothing rather than half-remove it.
            quit_info = quit_app(app["path"])
            if not quit_info["ok"]:
                log.error(
                    "_handle_trash: aborting removal of '%s': %s", app["name"], quit_info["error"]
                )
                self._send_error(409, quit_info["error"])
                return
            # Matched now, deleted after the move succeeds (see find_login_items)
            login_items = find_login_items(app["path"])

        # Sizes come from our own data, never from the client
        file_sizes = {fp: disk_usage(fp)[0] for fp in file_paths}

        log.info("_handle_trash: trashing '%s' + %d associated files", app["name"], len(file_paths))
        # Captured before any move, while the files are still where the scan
        # saw them. A retry token is issued below only for files that failed;
        # skipped (changed) files are not retryable and need a rescan.
        retry_original = {fp: _trash_retry_identity(fp) for fp in file_paths} if include_app else {}
        if include_app:
            # Bundle first, re-checked at its move: if it changed during the
            # quit above, the files stay with it (see the anchor check).
            result = _trash([app["path"]], {app["path"]: app_identity})
            if result["success"]:
                files_result = _trash(file_paths, {fp: offered[fp] for fp in file_paths})
                for key in ("success", "failed", "skipped"):
                    result[key].extend(files_result[key])
            elif file_paths:
                result["skipped"].extend(
                    {
                        "path": fp,
                        "reason": "not removed because the app was not removed",
                    }
                    for fp in file_paths
                )
        else:
            result = _trash(file_paths, {fp: offered[fp] for fp in file_paths})
        success_set = set(result["success"])
        total_freed = sum(size for fp, size in file_sizes.items() if fp in success_set)
        if app["path"] in success_set:
            total_freed += app.get("size") or 0
        result["total_freed"] = total_freed
        result["quit"] = quit_info
        result["login_items_removed"] = (
            delete_login_items(login_items) if app["path"] in success_set else []
        )

        log.info(
            "_handle_trash: done: %d succeeded, %d failed, %d skipped, %.1f MB freed",
            len(result["success"]),
            len(result["failed"]),
            len(result["skipped"]),
            total_freed / 1024 / 1024,
        )
        if result["failed"]:
            for f in result["failed"]:
                log.error("_handle_trash: failed to trash %s: %s", f["path"], f["error"])
        for s in result["skipped"]:
            log.warning("_handle_trash: skipped %s: %s", s["path"], s["reason"])

        if result["success"]:
            with _offered_lock:
                if app["path"] in success_set:
                    _offered_files.pop(app["path"], None)
                    _app_identities.pop(app["path"], None)
                elif app["path"] in _offered_files:
                    for fp in success_set:
                        _offered_files[app["path"]].pop(fp, None)
            _invalidate_apps()

        if app["path"] in success_set:
            _issue_trash_retry(
                identifier,
                app["path"],
                time.monotonic() + _TRASH_RETRY_SECONDS,
                result,
                retry_original,
            )
        self._send_json(result)

    def _handle_trash_retry(self, identifier):
        token = self._body["retry_token"]
        if set(self._body) != {"retry_token"} or not isinstance(token, str):
            self._send_error(400, "A retry cannot add paths")
            return
        with _offered_lock:
            saved = _trash_retries.get(token)
            if saved is None or saved[0] != identifier or saved[2] <= time.monotonic():
                saved = None
            else:
                del _trash_retries[token]
        if saved is None:
            self._send_error(409, "This retry is no longer available. No extra files were moved.")
            return

        _, app_path, expires, pending = saved
        try:
            os.lstat(app_path)
        except FileNotFoundError:
            pass
        except OSError:
            self._send_error(
                409, "Could not check whether the app returned. No extra files were moved."
            )
            return
        else:
            self._send_error(
                409, "The app is present again. Refresh before trying another removal."
            )
            return

        result = {"success": [], "failed": []}
        retryable = {}
        for path, identity in pending.items():
            if _trash_retry_identity(path) != identity:
                result["failed"].append(
                    {"path": path, "error": "The original item changed or is unavailable."}
                )
                continue
            moved = _trash([path])
            result["success"].extend(moved["success"])
            result["failed"].extend(moved["failed"])
            if moved["failed"]:
                retryable[path] = identity
        if result["success"]:
            _invalidate_apps()
        _issue_trash_retry(identifier, app_path, expires, result, retryable)
        self._send_json(result)

    def _handle_reveal(self, identifier):
        app = find_app(identifier)
        if not app:
            log.warning("_handle_reveal: app not found for %s", identifier)
            self._send_error(404, "App not found")
            return
        log.info("_handle_reveal: revealing '%s' in Finder", app["name"])
        try:
            subprocess.Popen(["open", "-R", app["path"]])
            self._send_json({"revealed": True})
        except OSError as e:
            log.error("_handle_reveal: failed for '%s': %s", app["name"], e)
            self._send_error(500, str(e))

    def _handle_launch_uninstaller(self, identifier):
        app = find_app(identifier)
        if not app:
            log.warning("_handle_launch_uninstaller: app not found for %s", identifier)
            self._send_error(404, "App not found")
            return
        uninstaller = app.get("uninstaller")
        if not uninstaller:
            log.warning("_handle_launch_uninstaller: no uninstaller for '%s'", app["name"])
            self._send_error(404, "No uninstaller found")
            return
        try:
            kind = uninstaller["type"]
            path = uninstaller["path"]
            log.info(
                "_handle_launch_uninstaller: launching %s uninstaller for '%s': %s",
                kind,
                app["name"],
                path,
            )
            if kind == "app" or kind == "alias":
                subprocess.Popen(["open", path])
            elif kind == "executable":
                subprocess.Popen([path])
            elif kind == "script":
                subprocess.Popen(["open", "-a", "Terminal", path])
            self._send_json({"launched": True, "type": kind, "path": path})
        except OSError as e:
            log.error("_handle_launch_uninstaller: failed for '%s': %s", app["name"], e)
            self._send_error(500, str(e))

    def _handle_brew_uninstall(self, pkg_name):
        pkg_type = self._body.get("type", "formula")
        if pkg_type not in ("formula", "cask"):
            self._send_error(400, "type must be formula or cask")
            return
        zap = self._body.get("zap", False) is True and pkg_type == "cask"
        untap = self._body.get("untap") is True
        # Only an explicit false skips it, so older pages keep the default
        autoremove = self._body.get("autoremove") is not False
        # Only packages the scan listed; this also keeps option-like names
        # ("--force") from ever reaching brew's argument list
        with _brew_lock:
            pkg = next(
                (p for p in (_brew_cache or []) if p["name"] == pkg_name and p["type"] == pkg_type),
                None,
            )
        if not pkg:
            # The list the UI showed can be stale: every uninstall attempt drops
            # the cache while the UI keeps its copy. Rescan (read-only) so the
            # answer reflects now, then refuse: the user re-confirms against the
            # refreshed list. Nothing is retried and the name/type check is not
            # loosened.
            log.warning(
                "_handle_brew_uninstall: %s (%s) not in the scanned list, rescanning",
                pkg_name,
                pkg_type,
            )
            fresh = get_brew(force_refresh=True)
            listed = any(p["name"] == pkg_name and p["type"] == pkg_type for p in fresh)
            log.warning(
                "_handle_brew_uninstall: fresh scan %s %s (%s); asking for a new confirmation",
                "still lists" if listed else "does not list",
                pkg_name,
                pkg_type,
            )
            self._send_json(
                {
                    "success": False,
                    "code": "brew_selection_stale",
                    "listed": listed,
                    "error": (
                        "The package list changed; nothing was uninstalled"
                        if listed
                        else "Package is not in the current Homebrew list"
                    ),
                },
                409,
            )
            return
        if pkg_type == "cask":
            # Same reason as app removal: an app deleted while running keeps going.
            # A cask can install in either APP_DIRS folder (#55): quit every one
            # that exists. Only the base name joins, so an odd receipt value
            # cannot point outside those folders.
            for app_name in pkg.get("apps") or []:
                for app_dir in APP_DIRS:
                    app_path = os.path.join(os.path.expanduser(app_dir), os.path.basename(app_name))
                    if os.path.exists(app_path):
                        quit_info = quit_app(app_path)
                        if not quit_info["ok"]:
                            self._send_error(409, quit_info["error"])
                            return
        log.info(
            "_handle_brew_uninstall: uninstalling %s (%s, zap=%s, untap=%s)",
            pkg_name,
            pkg_type,
            zap,
            untap,
        )
        # The scanned list's own name, not the request's (they are equal here)
        result = brew_uninstall(pkg["name"], pkg_type, zap=zap, autoremove=autoremove)
        _invalidate_brew()
        if not result["success"]:
            log.error("_handle_brew_uninstall: failed for %s: %s", pkg_name, result["error"])
            if result.get("code") == "brew_admin_required":
                self._send_json(result, 409)
            else:
                self._send_error(500, result["error"])
            return
        log.info("_handle_brew_uninstall: success for %s", pkg_name)

        tap = pkg.get("tap")
        result["tap"] = tap
        if untap and is_third_party_tap(tap):
            result["untapped"], result["untap_note"] = untap_if_unused(tap)
        # Data the package kept in the home folder (~/.anylinuxfs), unless another
        # install of the same command still uses it
        leftovers = []
        for path, commands in home_folders_for_app(pkg["name"]):
            if external_command(commands):
                continue
            size, _ = disk_usage(path)
            leftovers.append({"path": path, "size": size})
        with _offered_lock:
            _offered_brew_leftovers.update(_identities(leftover["path"] for leftover in leftovers))
        if leftovers:
            log.info(
                "_handle_brew_uninstall: leftovers for %s: %s",
                pkg_name,
                [leftover["path"] for leftover in leftovers],
            )
        result["leftovers"] = leftovers
        # The app (for casks) is gone; make the Apps tab rescan
        if pkg_type == "cask":
            _invalidate_apps()
        self._send_json(result)

    def _handle_brew_leftovers_trash(self):
        paths = _str_list(self._body.get("paths"))
        if not paths:
            self._send_error(400, "paths must be a non-empty list of strings")
            return
        with _offered_lock:
            paths, unknown = _offered_only(paths, _offered_brew_leftovers)
            expected = {p: _offered_brew_leftovers[p] for p in paths}
        if unknown:
            log.warning("_handle_brew_leftovers_trash: rejected paths not offered: %s", unknown[:5])
            self._send_error(403, "Request includes paths that weren't offered as leftovers")
            return
        result = _trash(paths, expected)
        with _offered_lock:
            for p in result["success"]:
                _offered_brew_leftovers.pop(p, None)
        log.info(
            "_handle_brew_leftovers_trash: %d succeeded, %d failed, %d skipped",
            len(result["success"]),
            len(result["failed"]),
            len(result["skipped"]),
        )
        self._send_json(result)

    def _handle_npm_uninstall(self, pkg_name):
        if pkg_name in NPM_PROTECTED:
            log.warning("_handle_npm_uninstall: blocked, %s is part of Node.js", pkg_name)
            self._send_error(403, f"{pkg_name} ships with Node.js and can't be removed here")
            return
        with _npm_lock:
            listed = any(p["name"] == pkg_name for p in (_npm_cache or []))
        if not listed:
            # Same stale-list gap as the Homebrew tab: every uninstall attempt
            # drops the cache while the UI keeps its copy. Rescan (read-only) so
            # the answer reflects now, then refuse: the user re-confirms against
            # the refreshed list. No retry, no loosened name check.
            log.warning("_handle_npm_uninstall: %s not in the scanned list, rescanning", pkg_name)
            fresh = get_npm(force_refresh=True)
            still_listed = any(p["name"] == pkg_name for p in fresh)
            log.warning(
                "_handle_npm_uninstall: fresh scan %s %s; asking for a new confirmation",
                "still lists" if still_listed else "does not list",
                pkg_name,
            )
            self._send_json(
                {
                    "success": False,
                    "code": "npm_selection_stale",
                    "listed": still_listed,
                    "error": (
                        "The package list changed; nothing was uninstalled"
                        if still_listed
                        else "Package is not in the current npm list"
                    ),
                },
                409,
            )
            return
        log.info("_handle_npm_uninstall: uninstalling %s", pkg_name)
        result = npm_uninstall(pkg_name)
        _invalidate_npm()

        if result["success"]:
            log.info("_handle_npm_uninstall: success for %s", pkg_name)
            self._send_json(result)
        else:
            log.error("_handle_npm_uninstall: failed for %s: %s", pkg_name, result["error"])
            self._send_error(500, result["error"])

    def _handle_orphans(self):
        apps = get_apps()
        known_ids = {a["bundle_id"] for a in apps if a["bundle_id"]}
        known_names = {a["name"] for a in apps}
        log.info("_handle_orphans: scanning with %d known apps", len(apps))
        orphans = scan_orphans(known_ids, known_names)
        with _offered_lock:
            _offered_orphans.clear()
            _offered_orphans.update(
                _identities(
                    f["path"]
                    for g in orphans
                    for a in g["apps"]
                    for f in a["files"]
                    if not f.get("protected")
                )
            )
        total_size = sum(g["total_size"] for g in orphans)
        log.info(
            "_handle_orphans: found %d groups, %.1f MB", len(orphans), total_size / 1024 / 1024
        )
        self._send_json({"groups": orphans, "total_size": total_size})

    def _handle_orphan_trash(self):
        paths = _str_list(self._body.get("paths"))
        if not paths:
            self._send_error(400, "paths must be a non-empty list of strings")
            return

        with _offered_lock:
            paths, unknown = _offered_only(paths, _offered_orphans)
            expected = {p: _offered_orphans[p] for p in paths}
        if unknown:
            log.warning(
                "_handle_orphan_trash: rejected %d path(s) not in the last orphan scan: %s",
                len(unknown),
                unknown[:5],
            )
            self._send_error(403, "Request includes paths that were not found by the orphan scan")
            return

        log.info("_handle_orphan_trash: trashing %d orphan paths", len(paths))
        result = _trash(paths, expected)
        with _offered_lock:
            for p in result["success"]:
                _offered_orphans.pop(p, None)
        log.info(
            "_handle_orphan_trash: %d succeeded, %d failed, %d skipped",
            len(result["success"]),
            len(result["failed"]),
            len(result["skipped"]),
        )
        self._send_json(result)

    def _handle_agent_trash(self):
        paths = _str_list(self._body.get("paths"))
        if not paths:
            self._send_error(400, "paths must be a non-empty list of strings")
            return
        with _offered_lock:
            agents = [_offered_agents.get(p) for p in paths]
            expected = {p: _offered_agent_identities.get(p) for p in paths}
        if None in agents:
            unknown = [p for p, a in zip(paths, agents) if a is None]
            log.warning(
                "_handle_agent_trash: rejected %d path(s) not in the last agent scan: %s",
                len(unknown),
                unknown[:5],
            )
            self._send_error(403, "Request includes paths that were not found by the agent scan")
            return

        log.info("_handle_agent_trash: removing %d agent(s)", len(agents))
        success, failed, skipped, warnings = [], [], [], []
        for agent in agents:
            path = agent["path"]
            # Check before bootout: unloading a protected job (Sweepr's own) would
            # stop it even though the trash step then refuses the plist.
            if not is_safe_to_trash(path):
                log.warning("_handle_agent_trash: blocked, protected agent %s", path)
                failed.append({"path": path, "error": "Protected path"})
                continue
            # Trash first: if that fails (root-owned plist, cancelled prompt) the job
            # must keep running rather than end up stopped but still installed.
            # bootout targets the label, so it works after the plist has moved.
            result = _trash([path], {path: expected.get(path)})
            success.extend(result["success"])
            failed.extend(result["failed"])
            skipped.extend(result["skipped"])
            if not result["success"]:
                continue
            unloaded, err = unload_agent(agent["label"], agent["scope"])
            if not unloaded:
                warnings.append(
                    {
                        "path": path,
                        "label": agent["label"],
                        "warning": f"Still running until restart (could not unload: {err})",
                    }
                )
        with _offered_lock:
            for p in success:
                _offered_agents.pop(p, None)
                _offered_agent_identities.pop(p, None)
        log.info(
            "_handle_agent_trash: %d succeeded, %d failed, %d skipped, %d still loaded",
            len(success),
            len(failed),
            len(skipped),
            len(warnings),
        )
        self._send_json(
            {"success": success, "failed": failed, "skipped": skipped, "warnings": warnings}
        )

    def _body_path(self):
        """The normalized "path" string from the body, or None if missing or not a string."""
        raw = self._body.get("path")
        if not isinstance(raw, str) or not raw:
            return None
        return str(Path(raw))

    def _handle_storage_roots(self, *, refresh=False):
        roots = get_roots()
        home = str(Path.home())
        for r in roots:
            with _storage_lock:
                missing = r["path"] not in _storage_cache
            if refresh or missing:  # e.g. a root created after startup
                _ensure_storage_scan(r["path"], refresh=refresh)
        with _storage_lock:
            # Sum of already-finished home subfolders, used to seed Home's
            # partial so it climbs immediately instead of sitting on a spinner
            # while its own (slow) walk of ~/Library finishes.
            home_child_total = sum(
                c["total"]
                for r in roots
                for c in [_storage_cache.get(r["path"])]
                if c and c["complete"] and r["path"].startswith(home + os.sep)
            )
            for r in roots:
                p = r["path"]
                c = _storage_cache.get(p)
                if c and c["complete"]:
                    r["size"] = c["total"]
                    r["scanning"] = False
                else:
                    # Live partial: subfolders report as they finish, so show a
                    # growing total instead of a dead spinner for slow roots.
                    partial = sum(c["sizes"].values()) if c and c["sizes"] else 0
                    if p == home:
                        partial = max(partial, home_child_total)
                    r["size"] = partial if partial > 0 else None
                    r["scanning"] = True
        log.debug("storage roots → %d roots (refresh=%s)", len(roots), refresh)
        self._send_json({"roots": roots})

    def _handle_storage_list(self):
        norm = self._body_path()
        if not norm:
            self._send_error(400, "No path provided")
            return
        resolved = scoped_path(norm)
        if resolved is None:
            log.warning("_handle_storage_list: out of scope: %s", norm)
            self._send_error(403, "Path out of scope")
            return

        listing = list_children(resolved)
        if listing is None:
            self._send_error(403, "Directory not accessible")
            return

        _ensure_storage_scan(resolved, refresh=self._body.get("refresh") is True)
        with _storage_lock:
            c = _storage_cache.get(resolved) or {}
            sizes = dict(c.get("sizes", {}))
            complete = bool(c.get("complete"))

        entries = []
        for d in listing["dirs"]:
            d = dict(d)
            d["size"] = sizes.get(d["path"], 0)
            entries.append(d)
        entries.extend(listing["files"])
        entries.sort(key=lambda e: e["size"], reverse=True)

        parent = str(Path(norm).parent)
        if not is_in_scope(parent) or parent == norm:
            parent = None

        log.info(
            "_handle_storage_list: %s → %d entries (complete=%s)", norm, len(entries), complete
        )
        self._send_json(
            {
                "path": norm,
                "parent": parent,
                "breadcrumb": _storage_breadcrumb(norm),
                "entries": entries,
                "complete": complete,
            }
        )

    def _handle_storage_progress(self):
        norm = self._body_path()
        resolved = scoped_path(norm) if norm else None
        if resolved is None:
            self._send_error(403, "Path out of scope")
            return
        with _storage_lock:
            c = _storage_cache.get(resolved) or {}
            sizes = dict(c.get("sizes", {}))
            complete = bool(c.get("complete"))
        log.debug(
            "_handle_storage_progress: %s → %d sized, complete=%s", norm, len(sizes), complete
        )
        self._send_json({"sizes": sizes, "complete": complete})

    def _handle_storage_reveal(self):
        norm = self._body_path()
        resolved = scoped_path(norm) if norm else None
        if resolved is None:
            self._send_error(403, "Path out of scope")
            return
        exists = None
        for root in scope_trees():
            if resolved == root:
                exists = Path(root).exists()
                break
            if resolved.startswith(root + os.sep):
                exists = Path(resolved).exists()
                break
        if exists is None:
            self._send_error(403, "Path out of scope")
            return
        if not exists:
            self._send_error(404, "Path not found")
            return
        log.info("_handle_storage_reveal: revealing %s in Finder", resolved)
        try:
            subprocess.Popen(["open", "-R", resolved])
            self._send_json({"revealed": True})
        except OSError as e:
            log.error("_handle_storage_reveal: failed for %s: %s", resolved, e)
            self._send_error(500, str(e))

    def _serve_file(self, file_path, content_type=None):
        # Only files inside Sweepr's own folder are ever served; a static
        # path that resolves outside it (traversal, symlink) is a 404
        resolved = os.path.realpath(file_path)
        if not resolved.startswith(str(BASE_DIR) + os.sep):
            self._send_error(404, "Not found")
            return
        if not Path(resolved).is_file():
            self._send_error(404, "Not found")
            return
        if not content_type:
            content_type = mimetypes.guess_type(resolved)[0] or "application/octet-stream"
        # A header value never carries CR or LF, whatever the file name held
        content_type = content_type.replace("\r", "").replace("\n", "")
        kind, _, subtype = content_type.partition("/")
        if not kind or not subtype or not all(c.isalnum() or c in ".+-" for c in kind + subtype):
            content_type = "application/octet-stream"
        try:
            data = Path(resolved).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)
        except OSError as e:
            log.error("_serve_file: failed to read %s: %s", file_path, e)
            self._send_error(500, "Failed to read file")

    def _send_json(self, data, status=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error(self, status, message):
        self._send_json({"error": message}, status)

    def log_message(self, format, *args):
        path = urlsplit(self.path).path if hasattr(self, "path") else ""
        quiet = path.startswith(_QUIET_PATHS) or path.endswith("/icon")
        (log.debug if quiet else log.info)("HTTP %s", (format % args))
