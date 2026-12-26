<p align="center">
  <img src="logo.svg" alt="Sweepr logo" width="220">
</p>

<h1 align="center">Sweepr</h1>

<p align="center"><em>A macOS system cleaner that finds and removes applications, Homebrew packages, npm globals, LaunchAgents, and orphaned files left behind by uninstalled apps.</em></p>

Sweepr scans your Mac for installed apps and leftover files, warns before risky removals, and moves what you remove to the Trash. It runs as a small local Python server with a browser UI.

## Quick Start

On a new Mac, `./server.sh start` offers to install Apple's Command Line Tools, which include a new enough Python.

Requirements: macOS and Python 3.8+ ([Python on macOS](https://docs.python.org/3/using/mac.html) covers installing it). No pip install, no build step, no external Python packages.

```bash
git clone https://github.com/hothsys/sweepr
cd sweepr
./server.sh start
```

The browser opens after the launcher verifies the server. Running `./server.sh start` again
reuses the current server. After a code update, it asks before restarting a verified server
from the same checkout. Declining (or running without a terminal) leaves it alone. If the
listener cannot be verified, it is left alone; check which app owns the port. A Sweepr server
started before revision reporting was added will need to be stopped separately from the checkout
that started it before launching this version.

Stop with `./server.sh stop` (`status` and `logs` work too).

To start Sweepr at login and add it to your Applications folder, run `bash launchagent/install.sh` (undo with `bash launchagent/uninstall.sh`). See [Running as a service](docs/service.md) for details.

## Screenshots

| Applications | App files | Startup Items | Storage Analyzer |
| --- | --- | --- | --- |
| ![Sweepr listing the installed applications with sizes](docs/images/apps-list.png) | ![Sweepr showing the associated files for one application](docs/images/app-files.png) | ![Sweepr showing the read-only Startup Items inventory grouped by source](docs/images/startup-items.png) | ![Sweepr storage analyzer ranking folders by disk usage](docs/images/storage-view.png) |

## Documentation

Full documentation lives in the [`docs/`](docs/) folder:

| Page | What it covers |
| --- | --- |
| [Features](docs/features.md) | Feature overview |
| [Architecture](docs/architecture.md) | Modules, API endpoints, request and data flow, how it works |
| [Application scanning](docs/scanning.md) | Discovery, Spotlight metadata, asynchronous sizes, icons |
| [Associated files](docs/associated-files.md) | How related `~/Library` files are found for an app |
| [Storage analyzer](docs/storage.md) | The separate full-screen analyzer, fast lazy sizing, and drill-down |
| [Orphan detection](docs/orphans.md) | Finding leftovers of apps that are no longer installed |
| [Homebrew and npm](docs/homebrew-and-npm.md) | The two-phase brew scan, npm globals, and uninstall |
| [LaunchAgents](docs/launch-agents.md) | The Agents tab and stale-agent detection |
| [Startup Items](docs/startup-items.md) | The read-only Startup Items inventory and its sources |
| [Removal and uninstallers](docs/removal.md) | The Trash mechanism and custom uninstaller support |
| [Risk assessment](docs/risk-assessment.md) | How the safe and caution banners are decided |
| [Running as a service](docs/service.md) | The LaunchAgent, starting and stopping, single-instance behavior |
| [Logging](docs/logging.md) | Log files, rotation, and reading a refresh in the log |
| [Troubleshooting](docs/troubleshooting.md) | Common messages and how to resolve them |

## Disclaimer

Sweepr moves files to the Trash; it does not permanently delete them immediately. However, removing the wrong application or associated files can break software or affect system behaviour. **Use at your own risk.** Always verify what you are removing before confirming. The authors accept no responsibility for data loss or system issues resulting from use of this software.

## License

This project is licensed under the [MIT](LICENSE.md) License. See the [LICENSE.md](LICENSE.md) file for details.

---

Built with [Claude Code](https://claude.ai/claude-code)
