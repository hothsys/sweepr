#!/usr/bin/env bash
# Start, stop, and check on the Sweepr server. Part of the org-wide ./server.sh
# launch convention (hothsys/.github#57).
#
#   ./server.sh start  run in the background and open the browser
#   ./server.sh stop           shut it down
#   ./server.sh restart
#   ./server.sh status
#   ./server.sh logs           follow this run's log

set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PID_FILE="$APP_DIR/.server.pid"
PORT_FILE="$APP_DIR/.server.port"
LOG_FILE="$APP_DIR/.server.log"
DEFAULT_PORT=47836
APP_TITLE="Sweepr"

running_identity() {
  [[ -f "$PID_FILE" ]] || return 1
  local identity
  # Strict identity: the process must run this folder's server.py. A live
  # but unrelated or uncertain PID is stale and is never signaled. Prints
  # "PID START_IDENTIFIER" so stop can bind escalation and cleanup to
  # this original identity instead of re-reading the file later.
  if identity="$(python3 "$APP_DIR/lib/pid_identity.py" check "$PID_FILE" "$APP_DIR/server.py" 2>/dev/null)"; then
    echo "$identity"
    return 0
  fi
  rm -f "$PID_FILE" "$PORT_FILE"
  return 1
}

running_pid() {
  local identity
  identity="$(running_identity)" || return 1
  echo "${identity%% *}"
}

port_in_use() {
  python3 - "$1" <<'PYTHON'
import socket
import sys

for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
    try:
        with socket.socket(family) as sock:
            sock.settimeout(0.3)
            if sock.connect_ex((host, int(sys.argv[1]))) == 0:
                sys.exit(0)
    except OSError:
        continue
sys.exit(1)
PYTHON
}

open_browser() {
  if command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$1" >/dev/null 2>&1 || true
  else
    open "$1" 2>/dev/null || true
  fi
}


# On a new Mac this path is only a placeholder until the Command Line Tools are in.
APPLE_PYTHON="${APPLE_PYTHON:-/usr/bin/python3}"
CLT_INSTALLER="Install Command Line Developer Tools"

ensure_command_line_tools() {
  # Only when python3 is Apple's placeholder. A Mac with its own Python, and
  # Linux, never see the installer.
  [[ "$(uname -s)" == Darwin ]] || return 0
  [[ "$(command -v python3 || true)" == "$APPLE_PYTHON" ]] || return 0
  xcode-select -p >/dev/null 2>&1 && return 0

  local rerun="Run xcode-select --install, click Install, then run $0 start again."
  echo "Apple's Command Line Tools are missing. Starting the installer..."
  if ! xcode-select --install && ! pgrep -f "$CLT_INSTALLER" >/dev/null 2>&1; then
    echo "The installer did not start. $rerun" >&2
    return 1
  fi

  local poll="${CLT_POLL_SECONDS:-5}" limit="${CLT_WAIT_SECONDS:-3600}"
  local started=$SECONDS seen=0 gone=0
  echo "Click Install in Apple's dialog (enter your password if asked). Waiting for it to finish..."
  until xcode-select -p >/dev/null 2>&1; do
    if pgrep -f "$CLT_INSTALLER" >/dev/null 2>&1; then
      seen=1 gone=0
    elif (( seen )); then
      gone=$((gone + 1))
    fi
    # The dialog was open and has stayed closed: cancelled.
    if (( gone >= 3 )); then
      echo "The install was closed before it finished. $rerun" >&2
      return 1
    fi
    if (( SECONDS - started >= limit )); then
      echo "Gave up waiting for the Command Line Tools. $rerun" >&2
      return 1
    fi
    sleep "$poll"
  done
  echo "Command Line Tools installed."
}

start() {
  local port="${1:-$DEFAULT_PORT}"
  local saved_port revision identity rest live_revision answer
  # Establish the physical checkout as cwd, even for absolute-path invocations.
  cd -P "$APP_DIR"
  # Before anything runs python3, which is only a placeholder on a new Mac.
  ensure_command_line_tools || return 1
  if [[ -f "$PORT_FILE" ]]; then
    saved_port="$(cat "$PORT_FILE")"
    if [[ "$saved_port" =~ ^[1-9][0-9]{0,4}$ ]] && (( saved_port <= 65535 )) && port_in_use "$saved_port"; then
      port="$saved_port"
    fi
  fi
  if [[ ! "$port" =~ ^[1-9][0-9]{0,4}$ ]] || (( port > 65535 )); then
    echo "Invalid port: $port" >&2
    return 1
  fi
  if ! revision="$(python3 -m lib.launch_identity revision)"; then
    echo "Could not verify this Sweepr checkout. No process was stopped." >&2
    return 1
  fi
  if port_in_use "$port"; then
    if ! identity="$(python3 -m lib.launch_identity inspect "$port")"; then
      echo "Port $port is in use, but its listener could not be verified as this Sweepr checkout. Left it running." >&2
      return 1
    fi
    rest="${identity#* }"
    live_revision="${rest%% *}"
    if [[ "$live_revision" == "$revision" ]]; then
      echo "$APP_TITLE is already up to date at http://localhost:$port"
      open_browser "http://localhost:$port"
      return 0
    fi
    answer=""
    if [[ -t 0 ]]; then
      read -r -p "Sweepr was updated. Restart this checkout's server now? [y/N] " answer || answer=""
      answer="${answer%$'\r'}"
    fi
    if [[ "$answer" != y && "$answer" != Y ]]; then
      echo "Restart declined; the running Sweepr server was left alone."
      return 0
    fi
    if ! python3 -m lib.launch_identity stop-confirmed "$port" "$identity" "$revision"; then
      echo "Sweepr or its listener changed after the prompt. No process was stopped." >&2
      return 1
    fi
    for _ in $(seq 1 20); do
      if ! port_in_use "$port" && ! kill -0 "${identity%% *}" 2>/dev/null; then
        break
      fi
      sleep 0.25
    done
    if port_in_use "$port" || kill -0 "${identity%% *}" 2>/dev/null; then
      echo "The old listener did not stop cleanly. Sweepr was not restarted." >&2
      return 1
    fi
  fi

  echo "Starting $APP_TITLE on port $port (log: ${LOG_FILE#"$APP_DIR"/})..."
  export SWEEPR_PORT="$port"
  nohup python3 -u server.py --no-browser >"$LOG_FILE" 2>&1 &
  local started_pid=$!
  local start_id
  start_id="$(python3 "$APP_DIR/lib/pid_identity.py" start "$started_pid" 2>/dev/null || true)"
  if [[ -n "$start_id" ]]; then
    echo "$started_pid $start_id" >"$PID_FILE"
  else
    echo "$started_pid" >"$PID_FILE"
  fi
  echo "$port" >"$PORT_FILE"

  # Wait for the server to start listening (up to 10 minutes; the first run
  # may install dependencies first)
  local started=$SECONDS
  for _ in $(seq 1 2400); do
    if port_in_use "$port"; then
      identity="$(python3 -m lib.launch_identity inspect "$port")" || identity=""
      if [[ "$identity" == "$started_pid $revision "* ]]; then
        echo "$APP_TITLE started in $((SECONDS - started)) s (PID $started_pid) at http://localhost:$port"
        open_browser "http://localhost:$port"
        return 0
      fi
      echo "Port $port is listening, but the new Sweepr process and revision could not both be verified. Browser not opened." >&2
      return 1
    fi
    if ! running_pid >/dev/null; then
      tail -n 30 "$LOG_FILE" | sed 's/^/  /' >&2
      echo "$APP_TITLE failed to start; the log lines above say why (full log: $0 logs)." >&2
      return 1
    fi
    sleep 0.25
  done
  echo "$APP_TITLE is running but not yet listening on port $port; check: $0 logs" >&2
  return 1
}

stop() {
  local identity pid start_id
  if ! identity="$(running_identity)"; then
    echo "$APP_TITLE is not running."
    return 0
  fi
  pid="${identity%% *}"
  start_id="${identity#* }"
  [[ "$start_id" == "$pid" ]] && start_id=""
  echo "Stopping $APP_TITLE (PID $pid)..."
  kill "$pid"
  for _ in $(seq 1 20); do
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.25
  done
  # Re-check identity immediately before escalating to SIGKILL, bound to the
  # exact process already signaled: if the PID file or the process identity
  # changed, skip the escalation rather than signaling a different process.
  # An incomplete identity (no start identifier from the first check) also
  # skips escalation and the cleanup below: fail closed.
  if [[ -n "$start_id" ]] && kill -0 "$pid" 2>/dev/null; then
    local rechecked
    rechecked="$(python3 "$APP_DIR/lib/pid_identity.py" check "$PID_FILE" "$APP_DIR/server.py" "$pid" "$start_id" 2>/dev/null || true)"
    if [[ "${rechecked%% *}" == "$pid" ]]; then
      echo "Server did not exit cleanly; forcing it."
      kill -9 "$pid"
    fi
  fi
  # Only remove the PID and port files if they still name this exact
  # process identity (same PID and start identifier), not just the PID.
  if python3 "$APP_DIR/lib/pid_identity.py" matches "$PID_FILE" "$pid" "$start_id" 2>/dev/null; then
    rm -f "$PID_FILE" "$PORT_FILE"
  fi
  echo "$APP_TITLE stopped."
}

status() {
  local pid
  if pid="$(running_pid)"; then
    echo "$APP_TITLE is running (PID $pid) at http://localhost:$(cat "$PORT_FILE")"
  else
    echo "$APP_TITLE is not running."
    return 1
  fi
}

case "${1:-}" in
  start)   start "${2:-}" ;;
  stop)    stop ;;
  restart) stop; start "${2:-}" ;;
  status)  status ;;
  logs)    touch "$LOG_FILE"; tail -n 50 -f "$LOG_FILE" ;;
  *)
    echo "Usage: $0 {start|stop|restart|status|logs}" >&2
    exit 1
    ;;
esac
