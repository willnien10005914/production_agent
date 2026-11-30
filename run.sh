#!/usr/bin/env bash
# Usage: ./run.sh [start|demo|status|collector|test|initdb]
#   start      (default) run the API + dashboard in the foreground
#   demo       load SYNTHETIC demo data into the database
#   status     query /api/v1/health and /api/v1/health/llm
#   collector  run the sample collector locally (uses collector/collector_config.json)
#   test       run the unit tests
#   initdb     create/migrate the database
set -euo pipefail
cd "$(dirname "$0")"
PY=".venv/bin/python"; [[ -x "$PY" ]] || PY="python3"
if [[ -f .env ]]; then set -a; . ./.env; set +a; fi
export PYTHONPATH="$(pwd)${PYTHONPATH:+:$PYTHONPATH}"
cmd="${1:-start}"; [[ $# -gt 0 ]] && shift || true

case "$cmd" in
  start)
    HOST="${AGENT_HOST:-127.0.0.1}"; PORT="${AGENT_PORT:-8000}"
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
PYEOF
    ;;
  *) sed -n '2,8p' "$0"; exit 2 ;;
esac
