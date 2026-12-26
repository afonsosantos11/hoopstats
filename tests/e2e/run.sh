#!/usr/bin/env bash
# Start a seeded HoopStats server, run the browser e2e checks against it, then clean up.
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
PORT="${E2E_PORT:-$(free_port)}"
export CDP_PORT="${CDP_PORT:-$(free_port)}"
TMP="$(mktemp -d)"
SERVER_PID=""
cleanup() {
  if [ -n "$SERVER_PID" ]; then kill "$SERVER_PID" 2>/dev/null || true; fi
  rm -rf "$TMP"
}
trap cleanup EXIT

"${PY[@]}" tests/e2e/seed.py "$TMP/data" "$TMP/sample.webm" > "$TMP/seed.log"
HOOPSTATS_DATA_DIR="$TMP/data" "${PY[@]}" -m uvicorn hoopstats.api.app:app --host 127.0.0.1 --port "$PORT" > "$TMP/server.log" 2>&1 &
SERVER_PID=$!

for _ in $(seq 1 80); do
  if curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then break; fi
  sleep 0.05
done
if ! curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
  echo "server did not start; log:" >&2
  cat "$TMP/server.log" >&2
  exit 1
fi

PYTHON_JSON="$(node -e 'console.log(JSON.stringify(process.argv.slice(1)))' -- "${PY[@]}")"
BASE_URL="http://127.0.0.1:$PORT" DB_PATH="$TMP/data/hoopstats.db" PYTHON_JSON="$PYTHON_JSON" CHROME_BIN="$CHROME_BIN" SHOTS_DIR="${SHOTS_DIR:-$TMP/shots}" node tests/e2e/selection_paint.mjs
BASE_URL="http://127.0.0.1:$PORT" DB_PATH="$TMP/data/hoopstats.db" PYTHON_JSON="$PYTHON_JSON" CHROME_BIN="$CHROME_BIN" SHOTS_DIR="${SHOTS_DIR:-$TMP/shots}" node tests/e2e/review_lists.mjs
BASE_URL="http://127.0.0.1:$PORT" DB_PATH="$TMP/data/hoopstats.db" PYTHON_JSON="$PYTHON_JSON" CHROME_BIN="$CHROME_BIN" SHOTS_DIR="${SHOTS_DIR:-$TMP/shots}" node tests/e2e/review_panels_paint.mjs
BASE_URL="http://127.0.0.1:$PORT" DB_PATH="$TMP/data/hoopstats.db" PYTHON_JSON="$PYTHON_JSON" CHROME_BIN="$CHROME_BIN" SHOTS_DIR="${SHOTS_DIR:-$TMP/shots}" node tests/e2e/ui.mjs
BASE_URL="http://127.0.0.1:$PORT" DB_PATH="$TMP/data/hoopstats.db" PYTHON_JSON="$PYTHON_JSON" CHROME_BIN="$CHROME_BIN" SHOTS_DIR="${SHOTS_DIR:-$TMP/shots}" node tests/e2e/roster_lookup.mjs
BASE_URL="http://127.0.0.1:$PORT" DB_PATH="$TMP/data/hoopstats.db" PYTHON_JSON="$PYTHON_JSON" CHROME_BIN="$CHROME_BIN" SHOTS_DIR="${SHOTS_DIR:-$TMP/shots}" node tests/e2e/games_lazy.mjs
BASE_URL="http://127.0.0.1:$PORT" DB_PATH="$TMP/data/hoopstats.db" PYTHON_JSON="$PYTHON_JSON" CHROME_BIN="$CHROME_BIN" SHOTS_DIR="${SHOTS_DIR:-$TMP/shots}" node tests/e2e/roster_incremental.mjs
BASE_URL="http://127.0.0.1:$PORT" DB_PATH="$TMP/data/hoopstats.db" PYTHON_JSON="$PYTHON_JSON" CHROME_BIN="$CHROME_BIN" SHOTS_DIR="${SHOTS_DIR:-$TMP/shots}" node tests/e2e/games_poll.mjs
BASE_URL="http://127.0.0.1:$PORT" DB_PATH="$TMP/data/hoopstats.db" PYTHON_JSON="$PYTHON_JSON" CHROME_BIN="$CHROME_BIN" SHOTS_DIR="${SHOTS_DIR:-$TMP/shots}" node tests/e2e/queue_window.mjs
BASE_URL="http://127.0.0.1:$PORT" DB_PATH="$TMP/data/hoopstats.db" PYTHON_JSON="$PYTHON_JSON" CHROME_BIN="$CHROME_BIN" SHOTS_DIR="${SHOTS_DIR:-$TMP/shots}" node tests/e2e/upload_incremental.mjs
