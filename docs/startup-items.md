# Startup Items

The Startup Items tab is a read-only inventory of the startup sources Sweepr can read. It is not a claim of everything that starts automatically: app-bundled helpers do not always leave a plist in the usual folders, and some macOS background-item records cannot be read without administrator access. The scan lives in `lib/startup_items.py` and runs via `GET /api/startup-items`.

The tab is separate from the uninstall flow. Opening or refreshing it never requests elevated privileges and never modifies startup configuration: there is no disable, delete, undo, or alert action in this version, and nothing from this tab is offered for removal.

## Sources

Each source is listed separately and degrades on its own. A source that cannot be read shows its own "could not read" state, and a partly readable source says what is missing, rather than failing the whole tab or being silently omitted.

| Source | Where it is read from |
| --- | --- |
| User LaunchAgents | `~/Library/LaunchAgents` |
| Shared LaunchAgents | `/Library/LaunchAgents` |
| LaunchDaemons | `/Library/LaunchDaemons` |
| System LaunchAgents | `/System/Library/LaunchAgents` |
| System LaunchDaemons | `/System/Library/LaunchDaemons` |
| macOS login and background items | Login items from System Events; background items from `sfltool dumpbtm` when it can be read without administrator access |

Entries from macOS-owned locations are labelled system entries, not app leftovers, and are never flagged as missing-target leftovers.

## What each entry shows

- **Configured, enabled, and running** are separate fields. Configured means the entry exists in its source. Enabled comes from a plist `Disabled` key or the launchd override listing (`launchctl print-disabled`), or from the background-item disposition. Running comes from `launchctl print` for launchd jobs and from the process list for login and background items. Any of these is "unknown" when it cannot be verified, for example when a listing cannot be read or a plist is malformed.
- **Target and whether it exists.** A target is flagged missing only when a resolvable path is confirmed absent. A relative program name, an unreadable folder, or a `BundleProgram` that cannot be resolved from the plist alone is unknown, not missing. For interpreter-run jobs the script is checked, as in the Agents tab.
- **Attributed app**, only with clear evidence: the target lives inside an app bundle, an `AssociatedBundleIdentifiers` entry matches an installed app, or the label is (or is under) an installed app's bundle identifier. Otherwise it shows "unknown" rather than a guess.
- **Configuration path** for plist entries, and the source it came from.

Entries are deduplicated across sources only with enough evidence that they are the same item: the same configuration path, or the same identifier together with the same target. A shared name or a shared target alone is not enough.
