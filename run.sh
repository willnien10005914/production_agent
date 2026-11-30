#!/usr/bin/env bash
# Usage: ./run.sh [start|demo|status|collector|test|initdb|llm|llm-stop]
#   start      (default) kill any previous agent on AGENT_PORT, then run API + dashboard
#   demo       load SYNTHETIC demo data into the database
#   status     query /api/v1/health and /api/v1/health/llm
#   collector  run the sample collector locally (uses collector/collector_config.json)
#   test       run the unit tests
#   initdb     create/migrate the database
#   llm        start llama-server in the background (Qwen2.5 GGUF)
#   llm-stop   stop background llama-server started by ./run.sh llm
set -euo pipefail
cd "$(dirname "$0")"
PY=".venv/bin/python"; [[ -x "$PY" ]] || PY="python3"
if [[ -f .env ]]; then set -a; . ./.env; set +a; fi
export PYTHONPATH="$(pwd)${PYTHONPATH:+:$PYTHONPATH}"
cmd="${1:-start}"; [[ $# -gt 0 ]] && shift || true

LLAMA_BIN="${LLAMA_SERVER_BIN:-third_party/llama-server/current/llama-server}"
MODEL_PATH="${LLM_MODEL_PATH:-models/qwen2.5-1.5b-instruct-q4_k_m.gguf}"
[[ "$MODEL_PATH" = /* ]] || MODEL_PATH="$(pwd)/$MODEL_PATH"
LLAMA_HOST="${LLAMA_HOST:-127.0.0.1}"
LLAMA_PORT="${LLAMA_PORT:-8080}"
LLAMA_NGL="${LLAMA_NGL:-99}"
LLAMA_CTX="${LLAMA_CTX:-8192}"
LLAMA_PID_FILE="${LLAMA_PID_FILE:-data/logs/llama-server.pid}"
LLAMA_LOG_FILE="${LLAMA_LOG_FILE:-data/logs/llama-server.log}"

# Free AGENT_PORT / leftover uvicorn so ./run.sh start is not blocked by a prior instance.
kill_previous_agent() {
  local port="$1"
  local pids=""
  if command -v lsof >/dev/null 2>&1; then
    pids="$(lsof -t -iTCP:"$port" -sTCP:LISTEN 2>/dev/null || true)"
  elif command -v fuser >/dev/null 2>&1; then
    pids="$(fuser -n tcp "$port" 2>/dev/null || true)"
  elif command -v ss >/dev/null 2>&1; then
    pids="$(ss -ltnp "sport = :$port" 2>/dev/null | sed -n 's/.*pid=\([0-9]\+\).*/\1/p' | sort -u || true)"
  fi
  # Also match uvicorn for this app (covers cases where the port helper missed).
  local uv_pids
  uv_pids="$(pgrep -f '[u]vicorn app\.main:app' 2>/dev/null || true)"
  pids="$(printf '%s\n%s\n' "$pids" "$uv_pids" | tr ' ' '\n' | awk 'NF' | sort -u)"
  if [[ -z "$pids" ]]; then
    return 0
  fi
  echo "Stopping previous agent process(es) on port ${port}: $(echo "$pids" | tr '\n' ' ')"
  # shellcheck disable=SC2086
  kill $pids 2>/dev/null || true
  sleep 1
  # shellcheck disable=SC2086
  kill -9 $pids 2>/dev/null || true
  sleep 0.3
}

case "$cmd" in
  start)
    HOST="${AGENT_HOST:-127.0.0.1}"; PORT="${AGENT_PORT:-8000}"
    kill_previous_agent "$PORT"
    echo "Production AI Agent -> http://${HOST}:${PORT}/   (LLM: ${LLM_BASE_URL:-unset}, model: ${LLM_MODEL:-unset})"
    # single worker on purpose: one LLM analysis at a time, small memory footprint
    exec "$PY" -m uvicorn app.main:app --host "$HOST" --port "$PORT" --workers 1 "$@"
    ;;
  demo)     exec "$PY" scripts/demo_data.py "$@" ;;
  initdb)   exec "$PY" scripts/init_db.py ;;
  test)     exec "$PY" -m unittest discover -s tests -t . -v "$@" ;;
  collector)
    [[ -f collector/collector_config.json ]] || { echo "Create collector/collector_config.json from collector/collector_config.example.json first." >&2; exit 1; }
    exec "$PY" -m collector.windows_collector.collector --config collector/collector_config.json "$@" ;;
  llm)
    [[ -x "$LLAMA_BIN" ]] || { echo "llama-server missing. Run ./install.sh (or scripts/install_llama_server.sh)." >&2; exit 1; }
    [[ -e "$MODEL_PATH" ]] || { echo "Model missing: $MODEL_PATH  (run ./install.sh --pull-model)" >&2; exit 1; }
    mkdir -p "$(dirname "$LLAMA_PID_FILE")" "$(dirname "$LLAMA_LOG_FILE")"
    if [[ -f "$LLAMA_PID_FILE" ]] && kill -0 "$(cat "$LLAMA_PID_FILE")" 2>/dev/null; then
      echo "llama-server already running (pid $(cat "$LLAMA_PID_FILE")) on http://${LLAMA_HOST}:${LLAMA_PORT}/v1"
      exit 0
    fi
    # Run from the binary directory so bundled shared libraries resolve.
    (
      cd "$(dirname "$LLAMA_BIN")"
      ./llama-server -m "$MODEL_PATH" -c "$LLAMA_CTX" --host "$LLAMA_HOST" --port "$LLAMA_PORT" -ngl "$LLAMA_NGL" "$@"
    ) >"$LLAMA_LOG_FILE" 2>&1 &
    echo $! >"$LLAMA_PID_FILE"
    echo "llama-server starting (pid $(cat "$LLAMA_PID_FILE")) -> http://${LLAMA_HOST}:${LLAMA_PORT}/v1"
    echo "log: $LLAMA_LOG_FILE"
    for _ in $(seq 1 30); do
      if curl -sf -m 1 "http://${LLAMA_HOST}:${LLAMA_PORT}/v1/models" >/dev/null 2>&1; then
        echo "llama-server ready"
        exit 0
      fi
      if ! kill -0 "$(cat "$LLAMA_PID_FILE")" 2>/dev/null; then
        echo "llama-server exited early; see $LLAMA_LOG_FILE" >&2
        exit 1
      fi
      sleep 1
    done
    echo "llama-server still loading model; check $LLAMA_LOG_FILE"
    ;;
  llm-stop)
    if [[ -f "$LLAMA_PID_FILE" ]]; then
      pid="$(cat "$LLAMA_PID_FILE")"
      if kill -0 "$pid" 2>/dev/null; then
        kill "$pid" 2>/dev/null || true
        sleep 1
        kill -9 "$pid" 2>/dev/null || true
        echo "stopped llama-server pid $pid"
      else
        echo "no running process for pid $pid"
      fi
      rm -f "$LLAMA_PID_FILE"
    else
      pkill -f 'llama-server -m' 2>/dev/null || true
      echo "no pid file; attempted pkill llama-server"
    fi
    ;;
  status)
    "$PY" - <<PYEOF
import json, os, urllib.request
base = "http://127.0.0.1:" + os.environ.get("AGENT_PORT", "8000")
for p in ("/api/v1/health", "/api/v1/health/llm"):
    try:
        with urllib.request.urlopen(base + p, timeout=5) as r:
            print(p, json.dumps(json.loads(r.read()), indent=2, ensure_ascii=False))
    except Exception as e:
        print(p, "-> UNREACHABLE:", e)
llm = os.environ.get("LLM_BASE_URL", "http://127.0.0.1:8080/v1").rstrip("/")
try:
    with urllib.request.urlopen(llm + "/models", timeout=5) as r:
        print("llm /models", json.dumps(json.loads(r.read()), indent=2, ensure_ascii=False)[:800])
except Exception as e:
    print("llm /models -> UNREACHABLE:", e)
PYEOF
    ;;
  *) sed -n '2,12p' "$0"; exit 2 ;;
esac
