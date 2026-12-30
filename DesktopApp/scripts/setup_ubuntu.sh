#!/usr/bin/env bash
set -euo pipefail

# One-command full Ubuntu setup for Virtual Mic Desktop App (from source):
# 1. Creates .venv and installs all required Python packages
# 2. Installs hicolor icons (48..512), App Menu launcher, and systemd --user autostart
# 3. Verifies zero-sudo PipeWire & clipboard helpers are available

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$APP_DIR"

echo "=== [1/3] Checking system helpers (zero sudo required if already installed) ==="
for cmd in pw-cli pw-cat pw-link pw-record; do
  if command -v "$cmd" >/dev/null 2>&1; then
    echo "  [OK] $cmd"
  else
    echo "  [WARN] $cmd not found (install: sudo apt install pipewire-bin)"
  fi
done
if command -v wl-copy >/dev/null 2>&1 || command -v xclip >/dev/null 2>&1; then
  echo "  [OK] clipboard tool available"
else
  echo "  [WARN] wl-copy/xclip not found (optional for auto-paste: sudo apt install wl-clipboard)"
fi

echo "=== [2/3] Setting up Python virtual environment ==="
bash "$APP_DIR/scripts/setup_venv.sh"

echo "=== [3/3] Installing icons, launcher & auto-start service ==="
bash "$APP_DIR/scripts/install_autostart_ubuntu.sh"

echo ""
echo "Setup complete! Launch anytime from App Menu -> 'Virtual Mic'."
