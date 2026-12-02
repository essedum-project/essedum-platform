#!/usr/bin/env bash
# Stop all four services started by ./start_services.sh.

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="$HERE/logs"

stop_one() {
  local name="$1"
  local pidfile="$LOG_DIR/$name.pid"

  if [[ ! -f "$pidfile" ]]; then
    echo "[$name] no pidfile - skipping"
    return 0
  fi

  local pid
  pid="$(cat "$pidfile")"

  if ! kill -0 "$pid" 2>/dev/null; then
    echo "[$name] pid $pid not alive - cleaning pidfile"
    rm -f "$pidfile"
    return 0
  fi

  echo "[$name] sending SIGTERM to $pid"
  kill "$pid" 2>/dev/null || true

  for _ in $(seq 1 10); do
    if ! kill -0 "$pid" 2>/dev/null; then
      break
    fi
    sleep 0.5
  done

  if kill -0 "$pid" 2>/dev/null; then
    echo "[$name] still alive after 5s, sending SIGKILL"
    kill -9 "$pid" 2>/dev/null || true
  fi

  rm -f "$pidfile"
  echo "[$name] stopped"
}

stop_one "triaging_agent"
stop_one "remediation_agent"
stop_one "rca_agent"
stop_one "mcp_server"

echo "All services stopped."
