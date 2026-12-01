#!/usr/bin/env bash
# Build a portable release archive for Jetson Orin / x86 Ubuntu / Windows (WSL or Git Bash).
#
# Usage:
#   ./release.sh -v0.1
#   ./release.sh -v 0.1
#   ./release.sh --version 0.1
#   ./release.sh -v0.1 --with-llama-server   # also pack THIS host's llama-server binary (~0.9GB)
#   ./release.sh -v0.1 --no-model            # omit GGUF
#   ./release.sh -v0.1 --no-logs             # omit temp/ FCT samples + TRD
#   ./release.sh -v0.1 --outdir /path/to/dir
#   ./release.sh -v0.1 --format zip|tar|both # default: both
#
# Output (under --outdir, default ./dist):
#   production-agent-v0.1/
#   production-agent-v0.1.zip
#   production-agent-v0.1.tar.gz
#   SHA256SUMS-v0.1.txt
set -euo pipefail
cd "$(dirname "$0")"
APP_DIR="$(pwd)"

VERSION=""
OUTDIR="$APP_DIR/dist"
WITH_LLAMA_SERVER=0
WITH_MODEL=1
WITH_LOGS=1
FORMAT="both"   # zip | tar | both

say()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mWARN:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 2; }

usage() {
  sed -n '2,20p' "$0"
  exit 0
}

normalize_version() {
  local v="$1"
  v="${v#v}"
  v="${v#V}"
  [[ -n "$v" ]] || die "empty version"
  [[ "$v" =~ ^[0-9]+([.][0-9A-Za-z._-]+)*$ ]] || die "invalid version '$1' (example: 0.1 or v0.1)"
  printf '%s' "$v"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -h|--help) usage ;;
    -v|--version)
      [[ $# -ge 2 ]] || die "$1 needs a value (e.g. -v 0.1)"
      VERSION="$(normalize_version "$2")"
      shift
      ;;
    -v*)
      VERSION="$(normalize_version "${1#-v}")"
      ;;
    --version=*)
      VERSION="$(normalize_version "${1#--version=}")"
      ;;
    --with-llama-server) WITH_LLAMA_SERVER=1 ;;
    --no-llama-server) WITH_LLAMA_SERVER=0 ;;
    --no-model) WITH_MODEL=0 ;;
    --no-logs) WITH_LOGS=0 ;;
    --outdir)
      OUTDIR="${2:?--outdir needs a directory}"
      shift
      ;;
    --format)
      FORMAT="${2:?--format needs zip|tar|both}"
      shift
      case "$FORMAT" in zip|tar|both) ;; *) die "bad --format '$FORMAT'" ;; esac
      ;;
    *) die "Unknown option: $1 (try --help)" ;;
  esac
  shift
done

[[ -n "$VERSION" ]] || die "version required. Example: ./release.sh -v0.1"

PKG_NAME="production-agent-v${VERSION}"
STAGE="$OUTDIR/$PKG_NAME"
DEFAULT_GGUF="qwen2.5-1.5b-instruct-q4_k_m.gguf"
MODEL_LINK="$APP_DIR/models/$DEFAULT_GGUF"

need_cmd() { command -v "$1" >/dev/null || die "Missing required command: $1"; }
need_cmd tar
need_cmd find
need_cmd cp
need_cmd mkdir

if [[ "$FORMAT" == "zip" || "$FORMAT" == "both" ]]; then
  need_cmd zip || die "zip is required for --format zip/both (apt install zip)"
fi

say "Preparing release $PKG_NAME"
mkdir -p "$OUTDIR"
rm -rf "$STAGE"
mkdir -p "$STAGE"

# ---------- copy tree (portable sources) ----------
say "Copying application sources"
# Prefer rsync when available (cleaner excludes); fall back to tar pipeline.
EXCLUDES=(
  --exclude .git
  --exclude .venv
  --exclude __pycache__
  --exclude '*.pyc'
  --exclude .env
  --exclude dist
  --exclude 'data/*.db'
  --exclude 'data/*.db-wal'
  --exclude 'data/*.db-shm'
  --exclude data/logs
  --exclude data/demo
  --exclude data/sandbox
  --exclude data/collector_state.db
  --exclude data/collector_state.db-wal
  --exclude data/collector_state.db-shm
  --exclude collector/collector_config.json
  --exclude third_party/llama-chat-src
  --exclude third_party/llama.cpp
  --exclude third_party/llama-server
  --exclude 'models/*.gguf'
  --exclude temp
  --exclude '.cursor'
  --exclude 'node_modules'
)

if command -v rsync >/dev/null; then
  rsync -a "${EXCLUDES[@]}" "$APP_DIR"/ "$STAGE"/
else
  tar -C "$APP_DIR" \
    --exclude=.git --exclude=.venv --exclude=__pycache__ --exclude='*.pyc' \
    --exclude=.env --exclude=dist \
    --exclude='data/*.db' --exclude='data/*.db-wal' --exclude='data/*.db-shm' \
    --exclude=data/logs --exclude=data/demo --exclude=data/sandbox \
    --exclude=third_party/llama-chat-src --exclude=third_party/llama.cpp \
    --exclude=third_party/llama-server --exclude='models/*.gguf' --exclude=temp \
    --exclude=.cursor --exclude=node_modules \
    -cf - . | tar -C "$STAGE" -xf -
fi

# Ensure expected empty dirs exist in the package.
mkdir -p "$STAGE/models" "$STAGE/data/raw_logs" "$STAGE/data/documents" \
  "$STAGE/data/reports" "$STAGE/data/logs" "$STAGE/temp" "$STAGE/third_party"

# Never ship secrets
rm -f "$STAGE/.env"

# ---------- prebuilt UI (optional but recommended) ----------
if [[ -d "$APP_DIR/app/web/llama-chat" && -f "$APP_DIR/app/web/llama-chat/index.html" ]]; then
  say "Including prebuilt Llama Chat UI (app/web/llama-chat)"
  mkdir -p "$STAGE/app/web"
  rm -rf "$STAGE/app/web/llama-chat"
  cp -a "$APP_DIR/app/web/llama-chat" "$STAGE/app/web/"
else
  warn "Prebuilt Llama Chat UI missing. On target: ./scripts/build_llama_chat.sh (needs Node >= 20)"
fi

# ---------- model ----------
if [[ "$WITH_MODEL" -eq 1 ]]; then
  if [[ -e "$MODEL_LINK" ]]; then
    say "Including model $DEFAULT_GGUF (following symlink if needed)"
    mkdir -p "$STAGE/models"
    # -L: copy the referent file, not the symlink
    cp -L "$MODEL_LINK" "$STAGE/models/$DEFAULT_GGUF"
  else
    die "Model not found at $MODEL_LINK (use --no-model to omit, or ./scripts/pull_qwen_model.sh)"
  fi
else
  warn "Omitting model (--no-model)"
  printf '%s\n' \
    "Model omitted from this archive." \
    "On the target host run: ./install.sh --pull-model" \
    "Or place $DEFAULT_GGUF under models/" \
    > "$STAGE/models/README.txt"
fi

# ---------- test logs / TRD ----------
if [[ "$WITH_LOGS" -eq 1 ]]; then
  if [[ -d "$APP_DIR/temp" ]]; then
    say "Including temp/ FCT test logs + TRD"
    mkdir -p "$STAGE/temp"
    # Copy files only (no huge junk); keep structure flat as in repo
    find "$APP_DIR/temp" -maxdepth 1 -type f \( \
      -name '*.json' -o -name '*.xlsx' -o -name '*.xls' -o -name '*.csv' -o -name '*.md' -o -name '*.txt' \
    \) -exec cp -a {} "$STAGE/temp/" \;
    n="$(find "$STAGE/temp" -type f | wc -l | tr -d ' ')"
    echo "  packed $n file(s) into temp/"
  else
    warn "temp/ missing — package has empty temp/"
  fi
else
  warn "Omitting temp/ logs (--no-logs)"
fi

# ---------- optional host llama-server ----------
if [[ "$WITH_LLAMA_SERVER" -eq 1 ]]; then
  SRC_LLAMA="$APP_DIR/third_party/llama-server"
  if [[ -x "$SRC_LLAMA/current/llama-server" || -d "$SRC_LLAMA" ]]; then
    say "Including host llama-server binary tree (arch-specific; not portable to other OS/CPU)"
    mkdir -p "$STAGE/third_party"
    # Resolve 'current' symlink into a real directory copy
    if command -v rsync >/dev/null; then
      rsync -a --copy-links --exclude downloads "$SRC_LLAMA"/ "$STAGE/third_party/llama-server"/
    else
      mkdir -p "$STAGE/third_party/llama-server"
      cp -aL "$SRC_LLAMA"/. "$STAGE/third_party/llama-server"/ 2>/dev/null || \
        cp -a "$SRC_LLAMA"/. "$STAGE/third_party/llama-server"/
    fi
    # Recreate a local 'current' pointer if missing after copy
    if [[ ! -e "$STAGE/third_party/llama-server/current" ]]; then
      first="$(find "$STAGE/third_party/llama-server" -maxdepth 1 -mindepth 1 -type d ! -name downloads | head -1 || true)"
      if [[ -n "$first" ]]; then
        ln -sfn "$(basename "$first")" "$STAGE/third_party/llama-server/current"
      fi
    fi
    printf '%s\n' \
      "This archive includes a llama-server build for the packager host:" \
      "  OS=$(uname -s) arch=$(uname -m)" \
      "On a different OS/arch, delete third_party/llama-server and run:" \
      "  ./install.sh" \
      "  (or ./scripts/install_llama_server.sh)" \
      > "$STAGE/third_party/llama-server/PLATFORM_NOTE.txt"
  else
    warn "llama-server not installed locally; skipping binary pack"
  fi
else
  printf '%s\n' \
    "llama-server binary omitted (portable default)." \
    "Install on the target:" \
    "  Linux Jetson / x86:  ./install.sh" \
    "  Or:                  ./scripts/install_llama_server.sh" \
    "  Windows:             use WSL2 Ubuntu, or run Ollama and set LLM_BASE_URL in .env" \
    > "$STAGE/third_party/LLAMA_SERVER.txt"
fi

# ---------- version + platform notes ----------
BUILD_TIME="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
HOST_ARCH="$(uname -m)"
HOST_OS="$(uname -s)"
{
  echo "version=$VERSION"
  echo "package=$PKG_NAME"
  echo "built_at_utc=$BUILD_TIME"
  echo "built_on=${HOST_OS}/${HOST_ARCH}"
  echo "includes_model=$WITH_MODEL"
  echo "includes_temp_logs=$WITH_LOGS"
  echo "includes_llama_server=$WITH_LLAMA_SERVER"
  echo "default_model=$DEFAULT_GGUF"
} > "$STAGE/VERSION"

cat > "$STAGE/RELEASE.txt" <<EOF
Production AI Agent — release v${VERSION}
Built: ${BUILD_TIME} UTC on ${HOST_OS}/${HOST_ARCH}

Contents
--------
- Application source (FastAPI agent, skills, collector, patches)
- Prebuilt Llama Chat UI under app/web/llama-chat/ (if present at pack time)
- Local LLM GGUF: models/${DEFAULT_GGUF} $([ "$WITH_MODEL" -eq 1 ] && echo "(included)" || echo "(omitted)")
- Sample FCT PASS/FAIL logs + TRD under temp/ $([ "$WITH_LOGS" -eq 1 ] && echo "(included)" || echo "(omitted)")
- llama-server binary $([ "$WITH_LLAMA_SERVER" -eq 1 ] && echo "(included for packager host only)" || echo "(omitted — install on target)")

Quick start — Jetson Orin / Ubuntu x86_64
-----------------------------------------
1. unzip ${PKG_NAME}.zip && cd ${PKG_NAME}
2. ./install.sh                 # creates .venv, .env, DB; downloads llama-server for THIS arch
   # if model already in models/: no need for --pull-model
3. ./run.sh llm                 # start llama-server :8080
4. ./run.sh                     # UI http://<host>:8000/
5. Optional sandbox from temp/: ./run.sh sandbox   (or omit SKIP_SANDBOX on start)

Quick start — Windows
---------------------
Recommended: WSL2 Ubuntu, then same Linux steps above.
Alternative (Git Bash / PowerShell):
1. Install Python >= 3.10 and (optional) Ollama from https://ollama.com
2. python -m venv .venv
3. .venv\\Scripts\\pip install -r requirements.txt
4. copy .env.example to .env and set AGENT_API_KEY + LLM_BASE_URL
   - Ollama example: LLM_BASE_URL=http://127.0.0.1:11434/v1  LLM_MODEL=qwen2.5:1.5b
5. .venv\\Scripts\\python scripts\\init_db.py
6. .venv\\Scripts\\python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
Collector on Windows Fixture PC: see collector/ (stdlib only).

Security
--------
- This archive must NOT contain .env / API keys / production DB.
- Treat temp/ FCT logs as internal; do not publish publicly if they contain serials.

EOF

# Strip residual junk that may have slipped in
find "$STAGE" -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true
find "$STAGE" -type f -name '*.pyc' -delete 2>/dev/null || true
find "$STAGE" -name '.DS_Store' -delete 2>/dev/null || true

# ---------- archives ----------
say "Creating archives in $OUTDIR"
(
  cd "$OUTDIR"
  rm -f "${PKG_NAME}.zip" "${PKG_NAME}.tar.gz"
  if [[ "$FORMAT" == "tar" || "$FORMAT" == "both" ]]; then
    tar -czf "${PKG_NAME}.tar.gz" "$PKG_NAME"
    echo "  wrote ${PKG_NAME}.tar.gz ($(du -h "${PKG_NAME}.tar.gz" | awk '{print $1}'))"
  fi
  if [[ "$FORMAT" == "zip" || "$FORMAT" == "both" ]]; then
    # -q quiet, -r recursive; store large binary with default deflate (GGUF barely shrinks)
    zip -qr "${PKG_NAME}.zip" "$PKG_NAME"
    echo "  wrote ${PKG_NAME}.zip ($(du -h "${PKG_NAME}.zip" | awk '{print $1}'))"
  fi
)

SUMS="$OUTDIR/SHA256SUMS-v${VERSION}.txt"
say "Checksums → $SUMS"
(
  cd "$OUTDIR"
  if command -v sha256sum >/dev/null; then
    sha256sum ${PKG_NAME}.zip ${PKG_NAME}.tar.gz 2>/dev/null > "$SUMS" || true
  elif command -v shasum >/dev/null; then
    shasum -a 256 ${PKG_NAME}.zip ${PKG_NAME}.tar.gz 2>/dev/null > "$SUMS" || true
  else
    warn "No sha256sum/shasum; skipped checksum file"
    exit 0
  fi
)
[[ -f "$SUMS" ]] && cat "$SUMS"

# Manifest of packed sizes
say "Package summary"
{
  echo "package: $PKG_NAME"
  echo "stage:   $STAGE ($(du -sh "$STAGE" | awk '{print $1}'))"
  [[ -f "$OUTDIR/${PKG_NAME}.zip" ]] && echo "zip:     $OUTDIR/${PKG_NAME}.zip ($(du -h "$OUTDIR/${PKG_NAME}.zip" | awk '{print $1}'))"
  [[ -f "$OUTDIR/${PKG_NAME}.tar.gz" ]] && echo "tar.gz:  $OUTDIR/${PKG_NAME}.tar.gz ($(du -h "$OUTDIR/${PKG_NAME}.tar.gz" | awk '{print $1}'))"
  echo "model:   $([ -f "$STAGE/models/$DEFAULT_GGUF" ] && du -h "$STAGE/models/$DEFAULT_GGUF" | awk '{print $1}' || echo omitted)"
  echo "temp/:   $(find "$STAGE/temp" -type f 2>/dev/null | wc -l | tr -d ' ') files"
} 

say "Done. Extract on target and run ./install.sh (Linux) — see RELEASE.txt for Windows."
