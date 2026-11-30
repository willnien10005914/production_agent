#!/usr/bin/env bash
# Download a SharpAI/llama-server-build prebuilt llama-server into third_party/llama-server.
# Usage: scripts/install_llama_server.sh [--force]
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$APP_DIR"

FORCE=0
[[ "${1:-}" == "--force" ]] && FORCE=1

VERSION="${LLAMA_SERVER_VERSION:-v0.7.0}"
DEST_ROOT="$APP_DIR/third_party/llama-server"
CACHE_DIR="$DEST_ROOT/downloads"
CURRENT="$DEST_ROOT/current"

say()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mWARN:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

need_cmd() { command -v "$1" >/dev/null || die "Missing required command: $1"; }
need_cmd curl
need_cmd tar

arch="$(uname -m)"
os="$(uname -s | tr '[:upper:]' '[:lower:]')"

has_lib() {
  local name="$1"
  ldconfig -p 2>/dev/null | grep -q "$name" && return 0
  [[ -e "/usr/local/cuda/lib64/$name" || -e "/usr/lib/aarch64-linux-gnu/$name" || -e "/usr/lib/x86_64-linux-gnu/$name" ]]
}

pick_artifact() {
  local cuda13=0 cuda12=0
  has_lib "libcudart.so.13" && cuda13=1
  has_lib "libcudart.so.12" && cuda12=1
  # Jetson / NVIDIA driver present but toolkit libs not yet installed: prefer CUDA 13 on modern JetPack.
  if [[ -f /etc/nv_tegra_release || -e /dev/nvhost-ctrl ]] || command -v nvidia-smi >/dev/null; then
    if [[ "$cuda13" -eq 0 && "$cuda12" -eq 0 ]]; then
      warn "NVIDIA GPU detected but libcudart not found yet; installing CUDA 13 runtime is recommended."
      cuda13=1
    fi
  fi

  case "$os-$arch" in
    linux-aarch64|linux-arm64)
      if [[ "$cuda13" -eq 1 ]]; then echo "llama-server-${VERSION}-linux-arm64-cuda-13.tar.gz"
      elif [[ "$cuda12" -eq 1 ]]; then echo "llama-server-${VERSION}-linux-arm64-cuda-12.tar.gz"
      else echo "llama-server-${VERSION}-linux-arm64-cpu.tar.gz"
      fi
      ;;
    linux-x86_64|linux-amd64)
      if [[ "$cuda13" -eq 1 ]]; then echo "llama-server-${VERSION}-linux-x64-cuda-13.tar.gz"
      elif [[ "$cuda12" -eq 1 ]]; then echo "llama-server-${VERSION}-linux-x64-cuda-12.tar.gz"
      else echo "llama-server-${VERSION}-linux-x64-cpu.tar.gz"
      fi
      ;;
    darwin-arm64)
      echo "llama-server-${VERSION}-macos-arm64-metal.tar.gz"
      ;;
    darwin-x86_64)
      echo "llama-server-${VERSION}-macos-x64-cpu.tar.gz"
      ;;
    *)
      die "Unsupported platform: $os $arch"
      ;;
  esac
}

ensure_cuda_runtime() {
  local artifact="$1"
  [[ "$artifact" == *cuda-13* || "$artifact" == *cuda-12* ]] || return 0
  if has_lib "libcudart.so.13" || has_lib "libcudart.so.12"; then
    return 0
  fi
  if ! command -v apt-get >/dev/null; then
    warn "CUDA runtime libraries missing; llama-server GPU build may fail to start."
    return 0
  fi
  if ! sudo -n true 2>/dev/null; then
    warn "CUDA runtime missing and sudo is unavailable. Install e.g. cuda-cudart-13-2 libcublas-13-2, then re-run."
    return 0
  fi
  say "Installing CUDA 13 runtime packages (sudo)"
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y cuda-cudart-13-2 libcublas-13-2 >/dev/null
}

artifact="$(pick_artifact)"
url="https://github.com/SharpAI/llama-server-build/releases/download/${VERSION}/${artifact}"
extract_dir="$DEST_ROOT/${artifact%.tar.gz}"

if [[ -x "$CURRENT/llama-server" && "$FORCE" -eq 0 ]]; then
  say "llama-server already installed at $CURRENT"
  "$CURRENT/llama-server" --version 2>/dev/null | head -1 || true
  exit 0
fi

ensure_cuda_runtime "$artifact"
mkdir -p "$CACHE_DIR" "$DEST_ROOT"
tarball="$CACHE_DIR/$artifact"

if [[ ! -f "$tarball" || "$FORCE" -eq 1 ]]; then
  say "Downloading $artifact"
  curl -fL --retry 3 -o "$tarball.partial" "$url"
  mv "$tarball.partial" "$tarball"
fi

say "Extracting into $extract_dir"
rm -rf "$extract_dir"
mkdir -p "$extract_dir"
tar -xzf "$tarball" -C "$extract_dir" --strip-components=1
ln -sfn "$extract_dir" "$CURRENT"

[[ -x "$CURRENT/llama-server" ]] || die "llama-server binary missing after extract"
say "Installed $($CURRENT/llama-server --version 2>/dev/null | head -1)"
echo "  binary: $CURRENT/llama-server"
