#!/usr/bin/env bash
# Build the vendored / patched Llama Chat UI into app/web/llama-chat/
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$APP_DIR/third_party/llama-chat-src/ui/apps/chat"
OUT="$APP_DIR/app/web/llama-chat"

if [[ ! -f "$SRC/package.json" ]]; then
  echo "Missing Llama Chat sources at $SRC" >&2
  echo "Clone with: git clone --depth 1 --filter=blob:none --sparse https://github.com/ggml-org/llama.cpp.git third_party/llama-chat-src && (cd third_party/llama-chat-src && git sparse-checkout set ui)" >&2
  exit 1
fi

command -v npm >/dev/null || { echo "Node.js/npm required (Node >= 20)" >&2; exit 1; }

cd "$SRC"
if [[ ! -d node_modules ]]; then
  npm install
fi

export NODE_OPTIONS="${NODE_OPTIONS:---max-old-space-size=3072}"
# Chat-only keeps the bundle smaller on Jetson; agentic/MCP still available via llama-server flags later.
VITE_PUBLIC_AGENTIC="${VITE_PUBLIC_AGENTIC:-false}" npm run build

rm -rf "$OUT"
mkdir -p "$OUT"
cp -a "$SRC/dist/." "$OUT/"
# Same-origin: empty/missing server => browser talks to the FastAPI host (which proxies llama-server).
printf '%s\n' '{ "server": "" }' > "$OUT/config.json"
echo "Built Llama Chat -> $OUT"
