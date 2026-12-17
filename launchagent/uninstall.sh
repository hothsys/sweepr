#!/bin/bash
set -e

PLIST_LABEL="com.sweepr.server"
PLIST_PATH="$HOME/Library/LaunchAgents/${PLIST_LABEL}.plist"
APP_PATH="/Applications/Sweepr.app"
PID_FILE="/tmp/sweepr.pid"
SCRIPT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

# Check and remove only the verified launcher before touching related state.
PYTHON="$(command -v python3 || true)"
if [ -z "$PYTHON" ]; then
    echo "Sweepr uninstall needs Python 3 to verify launcher ownership. Nothing was removed." >&2
    exit 1
fi
"$PYTHON" "$SCRIPT_DIR/launchagent/launcher_guard.py" --remove "$APP_PATH"

echo "Uninstalling Sweepr..."

# Stop LaunchAgent
if [ -f "$PLIST_PATH" ]; then
    launchctl unload "$PLIST_PATH" 2>/dev/null || true
    rm -f "$PLIST_PATH"
    echo "  LaunchAgent removed."
fi

# Stop server process
if [ -f "$PID_FILE" ]; then
    # Strict identity: only signal a process verified as this Sweepr server.
    if IDENTITY=$("$PYTHON" "$SCRIPT_DIR/lib/pid_identity.py" check "$PID_FILE" "$SCRIPT_DIR/server.py" 2>/dev/null); then
        PID="${IDENTITY%% *}"
        kill "$PID" 2>/dev/null || true
        echo "  Server process stopped (PID $PID)."
    fi
    rm -f "$PID_FILE"
fi

echo ""
echo "Uninstall complete. The server files in $(cd "$(dirname "$0")/.." && pwd) were not removed."
echo "Delete that directory manually if you no longer need it."
