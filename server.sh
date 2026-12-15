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
  # Python is already a requirement, so use it instead of lsof (not always installed on Linux)
  python3 -c 'import socket, sys; sys.exit(socket.socket().connect_ex(("127.0.0.1", int(sys.argv[1]))) != 0)' "$1"
}

open_browser() {
  if command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$1" >/dev/null 2>&1 || true
  else
    open "$1" 2>/dev/null || true
  fi
}


start() {
  local port="${1:-$DEFAULT_PORT}"
  local pid
  if pid="$(running_pid)"; then
    echo "$APP_TITLE is already running (PID $pid) at http://localhost:$(cat "$PORT_FILE")"
    open_browser "http://localhost:$(cat "$PORT_FILE")"
    return 0
  fi
  if port_in_use "$port"; then
    echo "Port $port is already in use by another program. Change it in server.py (PORT)." >&2
    return 1
  fi


  echo "Starting $APP_TITLE on port $port (log: ${LOG_FILE#"$APP_DIR"/})..."
  export SWEEPR_PORT="$port"
  nohup python3 -u "$APP_DIR/server.py" >"$LOG_FILE" 2>&1 &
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
      echo "$APP_TITLE started in $((SECONDS - started)) s (PID $started_pid) at http://localhost:$port"
      return 0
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
