#!/usr/bin/env bash
# Start seeded HoopStats servers, run the browser e2e checks against them, then clean up.
# Requires: CHROME_BIN (Chrome/Chromium), ffmpeg, node, and the project Python env.
set -euo pipefail

here="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$here"

if [[ -x .venv/bin/python ]] && .venv/bin/python -c "import hoopstats" >/dev/null 2>&1; then
  PY=(.venv/bin/python)
elif [[ -n "${PYTHON:-}" ]]; then
  read -r -a PY <<< "$PYTHON"
else
  PY=(uv run python)
fi

CHROME_BIN="${CHROME_BIN:-$(command -v google-chrome || command -v google-chrome-stable || command -v chromium || command -v chrome || true)}"
if [ -z "$CHROME_BIN" ] || [ ! -x "$CHROME_BIN" ]; then
  echo "CHROME_BIN is not set and no Chrome/Chromium binary was found on PATH" >&2
  exit 2
fi

free_port() {
  node -e "const net=require('node:net');const s=net.createServer();s.listen(0,'127.0.0.1',()=>{console.log(s.address().port);s.close();});"
}

free_port_excluding() {
  local port skip
  while :; do
    port="$(free_port)"
    for skip in "$@"; do
      if [ -n "$skip" ] && [ "$port" = "$skip" ]; then continue 2; fi
    done
    printf '%s\n' "$port"
    return
  done
}

TMP="$(mktemp -d)"
PIDS=()
cleanup() {
  local pid signaled=0
  for pid in "${PIDS[@]}"; do
    if kill -TERM -- "-$pid" 2>/dev/null; then signaled=1; fi
  done
  if [ "$signaled" -eq 1 ]; then sleep 0.2; fi
  for pid in "${PIDS[@]}"; do
    kill -KILL -- "-$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
  done
  rm -rf "$TMP"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Run one or more scripts sequentially against a fresh seeded server and database.
run_group() {
  local name="$1"
  shift
  (
    set -euo pipefail
    local dir="$TMP/$name"
    mkdir -p "$dir"
    local port cdp_port=""
    if [ "$name" = ui ]; then
      port="${E2E_PORT:-$(free_port)}"
      cdp_port="${CDP_PORT:-$(free_port_excluding "$port")}"
    else
      port="$(free_port_excluding "${E2E_PORT:-}" "${CDP_PORT:-}")"
    fi
    local server_pid=""
    group_cleanup() {
      if [ -n "$server_pid" ]; then
        kill "$server_pid" 2>/dev/null || true
        wait "$server_pid" 2>/dev/null || true
      fi
    }
    trap group_cleanup EXIT

    "${PY[@]}" tests/e2e/seed.py "$dir/data" "$dir/sample.webm" > "$dir/seed.log"
    HOOPSTATS_DATA_DIR="$dir/data" "${PY[@]}" -m uvicorn hoopstats.api.app:app --host 127.0.0.1 --port "$port" > "$dir/server.log" 2>&1 &
    server_pid=$!

    for _ in $(seq 1 120); do
      if curl -fsS "http://127.0.0.1:$port/api/health" >/dev/null 2>&1; then break; fi
      sleep 0.1
    done
    if ! curl -fsS "http://127.0.0.1:$port/api/health" >/dev/null 2>&1; then
      echo "server did not start; log:" >&2
      cat "$dir/server.log" >&2
      exit 1
    fi

    local python_json
    python_json="$(node -e 'console.log(JSON.stringify(process.argv.slice(1)))' -- "${PY[@]}")"
    for script in "$@"; do
      if [ "$name" = rest ]; then
        cdp_port="$(free_port_excluding "$port" "${E2E_PORT:-}" "${CDP_PORT:-}")"
      fi
      BASE_URL="http://127.0.0.1:$port" DB_PATH="$dir/data/hoopstats.db" PYTHON_JSON="$python_json" CHROME_BIN="$CHROME_BIN" CDP_PORT="$cdp_port" SHOTS_DIR="${SHOTS_DIR:-$dir/shots}" node "tests/e2e/$script"
    done
  ) > "$TMP/$name.log" 2>&1
}

# The main UI script is the long pole; the remaining independent suites share a
# second server so they finish while it runs.
set -m
run_group ui ui.mjs &
ui_pid=$!
PIDS+=("$ui_pid")
run_group rest selection_paint.mjs review_lists.mjs review_panels_paint.mjs roster_lookup.mjs games_lazy.mjs roster_incremental.mjs games_poll.mjs queue_window.mjs upload_incremental.mjs review_delta.mjs presets_window.mjs segments_window.mjs stats_window.mjs &
rest_pid=$!
PIDS+=("$rest_pid")
set +m

ui_rc=0
rest_rc=0
wait "$ui_pid" || ui_rc=$?
wait "$rest_pid" || rest_rc=$?
cat "$TMP/ui.log"
cat "$TMP/rest.log"
test "$ui_rc" -eq 0 && test "$rest_rc" -eq 0
