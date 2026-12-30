#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LOGO_PATH="$APP_DIR/app/assets/logo.png"
RUN_SCRIPT="$APP_DIR/scripts/run_ubuntu.sh"

SYSTEMD_DIR="$HOME/.config/systemd/user"
APPS_DIR="$HOME/.local/share/applications"
ICONS_BASE="$HOME/.local/share/icons/hicolor"

mkdir -p "$SYSTEMD_DIR" "$APPS_DIR"

if [ ! -d "$APP_DIR/.venv" ]; then
  bash "$APP_DIR/scripts/setup_venv.sh"
fi

# 1. Install exact mobile app logo into standard hicolor icon theme sizes
if [ -f "$LOGO_PATH" ]; then
  python3 - "$LOGO_PATH" "$ICONS_BASE" <<'PY'
from pathlib import Path
import sys
from PIL import Image

src = Path(sys.argv[1])
base = Path(sys.argv[2])
img = Image.open(src).convert("RGBA")
for size in (48, 64, 128, 256, 512):
    out_dir = base / f"{size}x{size}" / "apps"
    out_dir.mkdir(parents=True, exist_ok=True)
    img.resize((size, size), Image.Resampling.LANCZOS).save(out_dir / "virtualmic.png", "PNG", optimize=True)
PY
  if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$ICONS_BASE" >/dev/null 2>&1 || true
  fi
fi

# 2. App Menu & Dock launcher (exact StartupWMClass match for Qt5 XWayland + absolute logo icon)
cat > "$APPS_DIR/virtualmic.desktop" <<EOF
[Desktop Entry]
Name=Virtual Mic
Comment=Internet-based Virtual Microphone receiver
Exec=$RUN_SCRIPT
Icon=$LOGO_PATH
Terminal=false
Type=Application
Categories=AudioVideo;Audio;Network;
StartupWMClass=Virtual Mic
EOF
chmod +x "$APPS_DIR/virtualmic.desktop"
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
fi

# 3. systemd --user service (auto-starts on login & auto-restarts on crash)
cat > "$SYSTEMD_DIR/virtualmic-desktop.service" <<EOF
[Unit]
Description=Virtual Mic Desktop Receiver (PipeWire Virtual Microphone)
After=graphical-session.target pipewire-pulse.service network-online.target
Wants=pipewire-pulse.service network-online.target

[Service]
Type=simple
WorkingDirectory=$APP_DIR
ExecStart=$RUN_SCRIPT --minimized
Restart=always
RestartSec=5
Environment=QT_QPA_PLATFORM=xcb
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now virtualmic-desktop.service
echo "Installed logo icons, launcher, and virtualmic-desktop.service"
systemctl --user status virtualmic-desktop.service --no-pager -l | head -n 14
