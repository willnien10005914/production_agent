#!/usr/bin/env bash
# Production AI Agent - installer for Jetson Orin (JetPack / Ubuntu aarch64) and generic Linux x86_64.
# Does NOT modify system Python. Downloads llama-server by default; model download requires --pull-model.
#
#   ./install.sh                      # venv + deps + .env + llama-server + DB + self-test
#   ./install.sh --pull-model         # also download Qwen2.5-1.5B Instruct GGUF (or ollama pull if --use-ollama)
#   ./install.sh --skip-llama         # do not install llama-server
#   ./install.sh --use-ollama         # prefer Ollama instead of llama.cpp defaults
#   ./install.sh --wheelhouse DIR     # offline install from pre-downloaded wheels
#   ./install.sh --with-systemd       # install + enable agent (+ llama-server if present) via systemd
#   ./install.sh --python /path/to/python3.11
#   ./install.sh --skip-tests
set -euo pipefail
cd "$(dirname "$0")"
APP_DIR="$(pwd)"

PULL_MODEL=0; WHEELHOUSE=""; WITH_SYSTEMD=0; PYBIN=""; SKIP_TESTS=0
WITH_LLAMA=1; USE_OLLAMA=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --pull-model) PULL_MODEL=1 ;;
    --skip-llama) WITH_LLAMA=0 ;;
    --use-ollama) USE_OLLAMA=1; WITH_LLAMA=0 ;;
    --wheelhouse) WHEELHOUSE="${2:?--wheelhouse needs a directory}"; shift ;;
    --with-systemd) WITH_SYSTEMD=1 ;;
    --python) PYBIN="${2:?--python needs a path}"; shift ;;
    --skip-tests) SKIP_TESTS=1 ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

say()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mWARN:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

DEFAULT_GGUF="qwen2.5-1.5b-instruct-q4_k_m.gguf"
DEFAULT_MODEL_NAME="qwen2.5-1.5b-instruct"
DEFAULT_MODEL_REL="models/$DEFAULT_GGUF"
DEFAULT_MODEL_PATH="$APP_DIR/$DEFAULT_MODEL_REL"

# ---------- 1. environment report ----------
say "Environment report"
echo "  arch      : $(uname -m)"
echo "  kernel    : $(uname -r)"
[[ -f /etc/os-release ]] && echo "  os        : $(. /etc/os-release; echo "$PRETTY_NAME")"
if [[ -f /etc/nv_tegra_release ]]; then echo "  L4T       : $(head -1 /etc/nv_tegra_release)"; else echo "  L4T       : (not a Jetson / file not found)"; fi
if command -v free >/dev/null; then free -m | awk 'NR==2{printf "  RAM       : %s MB total, %s MB available\n",$2,$7} NR==3{printf "  swap      : %s MB total, %s MB used\n",$2,$3}'; fi
echo "  disk free : $(df -h "$APP_DIR" | awk 'NR==2{print $4" on "$6}')"
FREE_MB=$(df -Pm "$APP_DIR" | awk 'NR==2{print $4}')
[[ "$FREE_MB" -ge 1500 ]] || warn "Less than 1.5 GB free disk; models need several GB more."
if command -v free >/dev/null; then
  SWAP_MB=$(free -m | awk 'NR==3{print $2}')
  [[ "$SWAP_MB" -gt 0 ]] || warn "No swap configured. On an 8GB Jetson consider zram/swap to avoid OOM during model load."
fi

# ---------- 2. python (>=3.10; 3.11+ preferred; system python untouched) ----------
find_python() {
  local c
  if [[ -n "$PYBIN" ]]; then echo "$PYBIN"; return; fi
  for c in python3.12 python3.11 python3.10 python3; do
    if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)' 2>/dev/null; then
      echo "$c"; return
    fi
  done
}
PY="$(find_python || true)"
[[ -n "$PY" ]] || die "Python >= 3.10 not found. JetPack 6 (Ubuntu 22.04) ships 3.10, so 'python3' should work; on older images install python3.10+ (e.g. 'sudo apt install python3.10 python3.10-venv') or pass --python PATH."
say "Using $($PY --version) at $(command -v "$PY")"
$PY -c 'import sqlite3; c=sqlite3.connect(":memory:"); c.execute("create virtual table t using fts5(a)")' 2>/dev/null \
  || warn "This Python's SQLite lacks FTS5 (needed only for the later knowledge-search phase)."

# ---------- 3. virtualenv + dependencies ----------
if [[ ! -x .venv/bin/python ]]; then
  say "Creating virtualenv .venv"
  $PY -m venv .venv || die "venv creation failed. On Ubuntu/JetPack run: sudo apt install python3-venv (or python3.X-venv), then re-run."
fi
VPY=".venv/bin/python"
say "Installing Python dependencies"
if [[ -n "$WHEELHOUSE" ]]; then
  $VPY -m pip install --no-index --find-links "$WHEELHOUSE" -r requirements.txt
else
  $VPY -m pip install --upgrade pip >/dev/null
  $VPY -m pip install -r requirements.txt || die "pip install failed. If this device is offline, build a wheelhouse on a connected machine of the same arch/Python: pip download -d wheels -r requirements.txt, copy it here, and use --wheelhouse wheels."
fi

# ---------- 4. config ----------
configure_env_for_llama() {
  local env_file="$1"
  local model_path="$2"
  $VPY - "$env_file" "$model_path" "$DEFAULT_MODEL_NAME" <<'PYEOF'
import re, sys
path, model_path, model_name = sys.argv[1], sys.argv[2], sys.argv[3]
text = open(path).read()
repl = {
    r"^LLM_BASE_URL=.*$": "LLM_BASE_URL=http://127.0.0.1:8080/v1",
    r"^LLM_MODEL=.*$": f"LLM_MODEL={model_name}",
    r"^LLM_MODEL_PATH=.*$": f"LLM_MODEL_PATH={model_path}",
}
for pat, val in repl.items():
    if re.search(pat, text, flags=re.M):
        text = re.sub(pat, val, text, flags=re.M)
    else:
        text = text.rstrip() + f"\n{val}\n"
open(path, "w").write(text)
PYEOF
}

if [[ ! -f .env ]]; then
  say "Creating .env (with a generated API key)"
  cp .env.example .env
  KEY="$($VPY -c 'import secrets; print(secrets.token_urlsafe(24))')"
  $VPY - "$KEY" <<'PYEOF'
import sys, re
key = sys.argv[1]
s = open(".env").read()
s = re.sub(r"^AGENT_API_KEY=.*$", f"AGENT_API_KEY={key}", s, flags=re.M)
open(".env", "w").write(s)
PYEOF
  chmod 600 .env
  echo "  API key saved in .env (give it to collectors and engineers; keep it out of git)."
else
  say ".env already exists - left unchanged (except LLM keys when installing llama-server)"
fi
mkdir -p data/raw_logs data/documents data/reports data/logs data/demo models

say "Initialising database"
set -a; . ./.env; set +a
$VPY scripts/init_db.py

# ---------- 5. local LLM runtime ----------
say "Checking local LLM runtime"
if [[ "$WITH_LLAMA" -eq 1 ]]; then
  say "Installing llama-server (llama.cpp)"
  bash scripts/install_llama_server.sh || warn "llama-server install failed"
  if [[ -x third_party/llama-server/current/llama-server ]]; then
    configure_env_for_llama .env "$DEFAULT_MODEL_REL"
    set -a; . ./.env; set +a
    echo "  llama-server: $(third_party/llama-server/current/llama-server --version 2>/dev/null | head -1 || true)"
    echo "  .env pointed at LLM_BASE_URL=http://127.0.0.1:8080/v1 model=$DEFAULT_MODEL_NAME"
  fi
  if [[ "$PULL_MODEL" -eq 1 ]]; then
    say "Downloading Qwen2.5 GGUF (as requested by --pull-model)"
    bash scripts/pull_qwen_model.sh || warn "model download failed"
  else
    if [[ -e "$DEFAULT_MODEL_PATH" ]]; then
      echo "  Model present: $DEFAULT_MODEL_PATH"
    else
      echo "  Model not downloaded. To fetch Qwen2.5:  ./install.sh --pull-model"
      echo "  Or:  ./scripts/pull_qwen_model.sh"
    fi
  fi
elif [[ "$USE_OLLAMA" -eq 1 ]] || command -v ollama >/dev/null; then
  if command -v ollama >/dev/null; then
    echo "  ollama found: $(ollama --version 2>/dev/null | head -1)"
    if [[ "$PULL_MODEL" -eq 1 ]]; then
      say "Pulling model '${LLM_MODEL:-qwen2.5:1.5b}' (as requested by --pull-model)"
      ollama pull "${LLM_MODEL:-qwen2.5:1.5b}" || warn "ollama pull failed; choose a model that exists on your runtime and set LLM_MODEL in .env"
    else
      echo "  Model not downloaded. To fetch it:  ollama pull ${LLM_MODEL:-qwen2.5:1.5b}   (or re-run with --pull-model --use-ollama)"
    fi
  else
    warn "Ollama not installed. Install from https://ollama.com or re-run without --use-ollama to use llama-server."
  fi
else
  warn "No local LLM runtime selected. Agent still runs (ingestion, analytics, rules, deterministic reports)."
fi

# ---------- 6. self-test ----------
if [[ "$SKIP_TESTS" -eq 0 ]]; then
  say "Running self-test"
  $VPY -m unittest discover -s tests -t . 2>&1 | tail -n 6
fi

# ---------- 7. optional systemd ----------
if [[ "$WITH_SYSTEMD" -eq 1 ]]; then
  say "Installing systemd service(s) (sudo required)"
  UNIT=/etc/systemd/system/production-agent.service
  sed -e "s#__APP_DIR__#$APP_DIR#g" -e "s#__USER__#$(id -un)#g" deploy/systemd/production-agent.service | sudo tee "$UNIT" >/dev/null
  if [[ -x third_party/llama-server/current/llama-server && -e "${LLM_MODEL_PATH:-$DEFAULT_MODEL_PATH}" ]]; then
    LUNIT=/etc/systemd/system/llama-server.service
    MODEL_ABS="${LLM_MODEL_PATH:-$DEFAULT_MODEL_PATH}"
    [[ "$MODEL_ABS" = /* ]] || MODEL_ABS="$APP_DIR/$MODEL_ABS"
    sed -e "s#__APP_DIR__#$APP_DIR#g" -e "s#__USER__#$(id -un)#g" -e "s#__MODEL_PATH__#$MODEL_ABS#g" \
      deploy/systemd/llama-server.service | sudo tee "$LUNIT" >/dev/null
    sudo systemctl daemon-reload
    sudo systemctl enable --now llama-server.service
    echo "  service: sudo systemctl status llama-server"
  else
    sudo systemctl daemon-reload
    warn "Skipped llama-server.service (binary or model missing). Start later with: ./run.sh llm"
  fi
  sudo systemctl enable --now production-agent.service
  echo "  service: sudo systemctl status production-agent"
fi

cat <<MSG

Install complete.
  Start LLM    : ./run.sh llm        (llama-server on :8080)
  Start server : ./run.sh            (dashboard: http://<this-device>:${AGENT_PORT:-8000}/ )
  Demo data    : ./run.sh demo       (SYNTHETIC data, clearly labelled in the UI)
  Status       : ./run.sh status
  Tests        : ./run.sh test
Read README.md for collectors, LLM setup and security notes.
MSG
