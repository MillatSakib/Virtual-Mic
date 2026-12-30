#!/usr/bin/env bash
set -euo pipefail

# Builds a completely self-contained Ubuntu .deb installer with ALL Python
# packages & libraries bundled inside /opt/virtualmic (no Python/pip needed by end user).
# Optional Whisper model weights (~75MB-3GB) are still downloaded on demand inside the app.
#
# Output: DesktopApp/dist/virtualmic_<VERSION>_amd64.deb

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="${1:-1.0.0}"
ARCH="$(dpkg --print-architecture)"
PKG_NAME="virtualmic"
BUILD_ROOT="$APP_DIR/build/deb-stage"
DEB_ROOT="$BUILD_ROOT/${PKG_NAME}_${VERSION}_${ARCH}"
DIST_DIR="$APP_DIR/dist"
OUT_DEB="$DIST_DIR/${PKG_NAME}_${VERSION}_${ARCH}.deb"

cd "$APP_DIR"

echo "=== [1/4] Preparing clean isolated build venv & PyInstaller ==="
# Isolated venv (without --system-site-packages) avoids Anaconda conda-meta/MKL hook
# conflicts and guarantees a clean, reproducible, pure-PyPI .deb bundle.
BUILD_VENV="$APP_DIR/build/pyi-venv"
PY_BIN="$(command -v python3)"
if [ ! -d "$BUILD_VENV" ]; then
  "$PY_BIN" -m venv "$BUILD_VENV"
fi
source "$BUILD_VENV/bin/activate"
python -m pip install --upgrade pip
python -m pip install -r "$APP_DIR/requirements.txt" "pyinstaller>=6.10.0" "pillow>=10.0.0,<12.0.0"

echo "=== [2/4] Bundling ALL Python packages & assets with PyInstaller ==="
rm -rf "$BUILD_ROOT" "$DIST_DIR/virtualmic"
mkdir -p "$DIST_DIR"

# Collect full native/data dependencies for audio, networking, keyring & Whisper STT
EXTRA_ARGS=()
for pkg in faster_whisper ctranslate2 onnxruntime tokenizers av huggingface_hub tqdm keyring; do
  if python -c "import $pkg" >/dev/null 2>&1; then
    EXTRA_ARGS+=(--collect-all "$pkg")
  fi
done

pyinstaller \
  --noconfirm \
  --clean \
  --onedir \
  --windowed \
  --name virtualmic \
  --workpath "$BUILD_ROOT/pyi-work" \
  --specpath "$BUILD_ROOT/pyi-spec" \
  --distpath "$DIST_DIR" \
  --add-data "$APP_DIR/app/assets:app/assets" \
  --hidden-import "engineio.async_drivers.threading" \
  --hidden-import "socketio" \
  --hidden-import "keyring.backends.SecretService" \
  --hidden-import "keyring.backends.chainer" \
  --hidden-import "PyQt5.QtWidgets" \
  --hidden-import "PyQt5.QtCore" \
  --hidden-import "PyQt5.QtGui" \
  "${EXTRA_ARGS[@]}" \
  "$APP_DIR/main.py"

echo "=== [3/4] Assembling Debian package tree ==="
mkdir -p \
  "$DEB_ROOT/DEBIAN" \
  "$DEB_ROOT/opt/virtualmic" \
  "$DEB_ROOT/usr/bin" \
  "$DEB_ROOT/usr/share/applications" \
  "$DEB_ROOT/etc/xdg/autostart" \
  "$DEB_ROOT/usr/share/icons/hicolor"

cp -a "$DIST_DIR/virtualmic/." "$DEB_ROOT/opt/virtualmic/"

# Generate standard hicolor icon sizes (48..512)
python - "$APP_DIR/app/assets/logo.png" "$DEB_ROOT/usr/share/icons/hicolor" <<'PY'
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

# Launcher wrapper ensures XWayland/X11 tray & Dock icon compatibility
cat > "$DEB_ROOT/usr/bin/virtualmic" <<'EOF'
#!/usr/bin/env bash
export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-xcb}"
export RESOURCE_NAME="Virtual Mic"
export PYTHONUNBUFFERED=1
exec /opt/virtualmic/virtualmic "$@"
EOF
chmod 0755 "$DEB_ROOT/usr/bin/virtualmic"

# App Menu entry
cat > "$DEB_ROOT/usr/share/applications/virtualmic.desktop" <<'EOF'
[Desktop Entry]
Name=Virtual Mic
Comment=Internet-based Virtual Microphone receiver & Whisper dictation
Exec=/usr/bin/virtualmic
Icon=virtualmic
Terminal=false
Type=Application
Categories=AudioVideo;Audio;Network;
StartupWMClass=Virtual Mic
EOF

# Automatic background launch on desktop login (minimized to system tray)
cat > "$DEB_ROOT/etc/xdg/autostart/virtualmic.desktop" <<'EOF'
[Desktop Entry]
Name=Virtual Mic
Comment=Start Virtual Mic Receiver in system tray on login
Exec=/usr/bin/virtualmic --minimized
Icon=virtualmic
Terminal=false
Type=Application
X-GNOME-Autostart-enabled=true
StartupWMClass=Virtual Mic
EOF

INSTALLED_KB="$(du -sk "$DEB_ROOT/opt/virtualmic" | awk '{print $1}')"

cat > "$DEB_ROOT/DEBIAN/control" <<EOF
Package: ${PKG_NAME}
Version: ${VERSION}
Section: sound
Priority: optional
Architecture: ${ARCH}
Installed-Size: ${INSTALLED_KB}
Maintainer: MillatSakib <millatsakib01@gmail.com>
Depends: libc6, libgl1, libxcb1
Suggests: pipewire-bin, wl-clipboard, xclip, xdotool
Description: Internet-based Virtual Microphone Desktop Receiver
 Receives reliable low-latency audio from the Virtual Mic Android app over
 WebSocket/Socket.IO and exposes it as a PipeWire virtual microphone, with
 optional local faster-whisper real-time speech-to-text dictation.
 All Python runtime dependencies and Qt/audio/Whisper libraries are bundled
 inside /opt/virtualmic so installation needs no downloads.
EOF

cat > "$DEB_ROOT/DEBIAN/postinst" <<'EOF'
#!/usr/bin/env bash
set -e
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi
exit 0
EOF
chmod 0755 "$DEB_ROOT/DEBIAN/postinst"

cat > "$DEB_ROOT/DEBIAN/prerm" <<'EOF'
#!/usr/bin/env bash
set -e
# Stop running instances cleanly before upgrade/removal
if [ "$1" = "remove" ]; then
  pkill -f "/opt/virtualmic/virtualmic" >/dev/null 2>&1 || true
fi
exit 0
EOF
chmod 0755 "$DEB_ROOT/DEBIAN/prerm"

echo "=== [4/4] Building .deb package ==="
fakeroot dpkg-deb --build --root-owner-group "$DEB_ROOT" "$OUT_DEB"

echo ""
echo "DONE! Built self-contained Ubuntu installer:"
ls -lh "$OUT_DEB"
echo "Install via double-click or: sudo apt install \"$OUT_DEB\""
