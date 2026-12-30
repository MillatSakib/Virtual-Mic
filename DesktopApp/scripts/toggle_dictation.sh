#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SOCK="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/virtualmic-dictate.sock"

if [ ! -S "$SOCK" ]; then
  # Service not running — start it quietly and notify briefly
  systemctl --user start virtualmic-desktop.service >/dev/null 2>&1 || true
  for _ in $(seq 1 20); do
    [ -S "$SOCK" ] && break
    sleep 0.1
  done
fi

exec python3 -c "
import socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(1.0)
try:
    s.connect('$SOCK')
    s.sendall(b'TOGGLE\n')
    s.recv(16)
finally:
    s.close()
"
