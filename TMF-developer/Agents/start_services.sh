#!/usr/bin/env bash
# Bring the MCP server + 3 agents up in the background on Ubuntu / Linux.
# Logs go to ./logs/<service>.log, PIDs to ./logs/<service>.pid.
#
#   ./start_services.sh
#
# Stop with ./stop_services.sh

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

VENV_DIR="$HERE/.venv"
VENV_PY="$VENV_DIR/bin/python"
REQ_FILE="$HERE/requirements.txt"
LOG_DIR="$HERE/logs"
mkdir -p "$LOG_DIR"

# Auto-create venv and install requirements if missing.
if [[ ! -x "$VENV_PY" ]]; then
  echo "[venv] not found at $VENV_DIR - creating..."
  PY_BIN="${PYTHON:-python3}"
  if ! command -v "$PY_BIN" >/dev/null 2>&1; then
    echo "ERROR: $PY_BIN not found on PATH. Install Python 3 or set PYTHON=<path>." >&2
    exit 1
  fi
  "$PY_BIN" -m venv "$VENV_DIR" || {
    echo "ERROR: failed to create venv. On Debian/Ubuntu try: sudo apt-get install -y python3-venv" >&2
    exit 1
  }
  "$VENV_PY" -m pip install --upgrade pip setuptools wheel
  echo "[venv] ready at $VENV_DIR"
fi

# Ensure dependencies are installed (idempotent: re-runs are cheap if up-to-date).
if [[ -f "$REQ_FILE" ]]; then
  if ! "$VENV_PY" -c "import mcp, anthropic, fastapi, uvicorn, httpx" >/dev/null 2>&1; then
    echo "[venv] installing $REQ_FILE"
    "$VENV_PY" -m pip install -r "$REQ_FILE"
  fi
fi

# API key must be provided via environment (never hardcode).
: "${ANTHROPIC_API_KEY:?Set ANTHROPIC_API_KEY in your environment}"
export ANTHROPIC_API_KEY

# Auto-create .env from .env.example if missing.
ENV_FILE="$HERE/.env"
ENV_EXAMPLE="$HERE/.env.example"
if [[ ! -f "$ENV_FILE" ]]; then
  if [[ -f "$ENV_EXAMPLE" ]]; then
    cp "$ENV_EXAMPLE" "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    echo "[env] created $ENV_FILE from .env.example"
  else
    echo "WARNING: neither $ENV_FILE nor $ENV_EXAMPLE found" >&2
  fi
fi

# Inject the hardcoded key into .env if the line is missing or still a placeholder.
if [[ -f "$ENV_FILE" ]]; then
  if grep -qE '^ANTHROPIC_API_KEY=' "$ENV_FILE"; then
    if grep -qE '^ANTHROPIC_API_KEY=(\s*$|sk-ant-REPLACE.*|sk-ant-\.\.\.*|<.*>)' "$ENV_FILE"; then
      tmp="$(mktemp)"
      awk -v key="$ANTHROPIC_API_KEY" '
        /^ANTHROPIC_API_KEY=/ { print "ANTHROPIC_API_KEY=" key; next }
        { print }
      ' "$ENV_FILE" > "$tmp" && mv "$tmp" "$ENV_FILE"
      chmod 600 "$ENV_FILE"
      echo "[env] replaced placeholder ANTHROPIC_API_KEY in $ENV_FILE"
    fi
  else
    echo "ANTHROPIC_API_KEY=$ANTHROPIC_API_KEY" >> "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    echo "[env] appended ANTHROPIC_API_KEY to $ENV_FILE"
  fi
fi

# Stash the hardcoded key so .env can't override it with a placeholder.
HARDCODED_KEY="$ANTHROPIC_API_KEY"

# Load .env so child processes see ANTHROPIC_API_KEY and URL overrides.
if [[ -f "$ENV_FILE" ]]; then
  set -o allexport
  # shellcheck disable=SC1091
  source "$ENV_FILE"
  set +o allexport
  echo "Loaded environment from $ENV_FILE"
fi

# Final guard: if .env still carried a bogus value, restore the hardcoded one.
if [[ -z "${ANTHROPIC_API_KEY:-}" \
      || "$ANTHROPIC_API_KEY" == sk-ant-REPLACE* \
      || "$ANTHROPIC_API_KEY" == sk-ant-...* \
      || "$ANTHROPIC_API_KEY" == sk-ant-\<* ]]; then
  echo "[env] WARNING: .env had a placeholder ANTHROPIC_API_KEY - overriding with hardcoded value"
  export ANTHROPIC_API_KEY="$HARDCODED_KEY"
fi
echo "[env] ANTHROPIC_API_KEY prefix: ${ANTHROPIC_API_KEY:0:14}..."

start_service() {
  local name="$1"      # short label / filename
  local module="$2"    # python -m <module>
  local port="$3"      # for the readiness probe

  local log="$LOG_DIR/$name.log"
  local pidfile="$LOG_DIR/$name.pid"

  if [[ -f "$pidfile" ]] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then
    echo "[$name] already running (pid $(cat "$pidfile"))"
    return 0
  fi

  echo "[$name] starting on :$port -> $log"
  nohup "$VENV_PY" -m "$module" >"$log" 2>&1 &
  echo $! >"$pidfile"
}

wait_for_port() {
  local label="$1"
  local port="$2"
  local timeout="${3:-25}"
  local waited=0
  while (( waited < timeout )); do
    if (echo > "/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
      echo "[$label] :$port is up"
      return 0
    fi
    sleep 1
    waited=$((waited + 1))
  done
  echo "WARNING: [$label] :$port did not open within ${timeout}s - check $LOG_DIR/$label.log" >&2
  return 1
}

start_service "mcp_server"        "mcp_server.server"        8800
wait_for_port  "mcp_server"        8800 || true

start_service "rca_agent"         "rca_agent.agent"          8802
start_service "remediation_agent" "remediation_agent.agent"  8803
start_service "triaging_agent"    "triaging_agent.agent"     "${AGENT_PORT:-8086}"

wait_for_port  "rca_agent"         8802 || true
wait_for_port  "remediation_agent" 8803 || true
wait_for_port  "triaging_agent"    "${AGENT_PORT:-8086}" || true

echo
echo "Status:"
for n in mcp_server rca_agent remediation_agent triaging_agent; do
  pidfile="$LOG_DIR/$n.pid"
  if [[ -f "$pidfile" ]] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then
    printf "  %-20s pid=%s  log=%s\n" "$n" "$(cat "$pidfile")" "$LOG_DIR/$n.log"
  else
    printf "  %-20s NOT RUNNING (see %s)\n" "$n" "$LOG_DIR/$n.log"
  fi
done

echo
echo "Run the demo with:"
echo "  $VENV_PY run_demo.py"
echo "Tail a service log with:"
echo "  tail -f $LOG_DIR/triaging_agent.log"
echo "Stop everything with:"
echo "  ./stop_services.sh"
