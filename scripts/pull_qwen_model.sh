#!/usr/bin/env bash
# Download Qwen2.5 Instruct GGUF into models/ (uses project venv hf CLI).
# Usage: scripts/pull_qwen_model.sh
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$APP_DIR"

HF_REPO="${LLM_HF_REPO:-Qwen/Qwen2.5-1.5B-Instruct-GGUF}"
HF_FILE="${LLM_HF_FILE:-qwen2.5-1.5b-instruct-q4_k_m.gguf}"
OUT_DIR="${LLM_MODEL_DIR:-$APP_DIR/models}"
OUT_PATH="$OUT_DIR/$HF_FILE"

say()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mWARN:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

mkdir -p "$OUT_DIR"

# Accept an already-present file or a symlink to ~/models/...
if [[ -e "$OUT_PATH" ]]; then
  size=$(stat -c%s "$OUT_PATH" 2>/dev/null || stat -f%z "$OUT_PATH")
  if [[ "$size" -gt 100000000 ]]; then
    say "Model already present: $OUT_PATH ($(numfmt --to=iec "$size" 2>/dev/null || echo "$size bytes"))"
    exit 0
  fi
fi

# Reuse a previously downloaded home-directory copy if available.
HOME_COPY="${HOME}/models/${HF_FILE}"
if [[ -f "$HOME_COPY" ]]; then
  size=$(stat -c%s "$HOME_COPY")
  if [[ "$size" -gt 100000000 ]]; then
    say "Linking existing model from $HOME_COPY"
    ln -sfn "$HOME_COPY" "$OUT_PATH"
    exit 0
  fi
fi

VPY="$APP_DIR/.venv/bin/python"
[[ -x "$VPY" ]] || die "Project venv missing. Run ./install.sh first."

say "Ensuring huggingface_hub is installed in .venv"
"$VPY" -m pip install -q -U huggingface_hub

say "Downloading $HF_REPO / $HF_FILE -> $OUT_DIR"
if [[ -x "$APP_DIR/.venv/bin/hf" ]]; then
  "$APP_DIR/.venv/bin/hf" download "$HF_REPO" "$HF_FILE" --local-dir "$OUT_DIR"
else
  "$VPY" - <<PY
from huggingface_hub import hf_hub_download
path = hf_hub_download(repo_id="$HF_REPO", filename="$HF_FILE", local_dir="$OUT_DIR")
print(path)
PY
fi

[[ -e "$OUT_PATH" ]] || die "Download finished but $OUT_PATH is missing"
say "Model ready: $OUT_PATH"
