#!/usr/bin/env bash
# =============================================================================
#  Virtual Mic — Fully Self-Contained Windows 64-bit Installer (.exe) Builder
#  Runs natively on Ubuntu/Debian Linux — NO Wine, NO Windows PC required!
#
#  How it works:
#    - Downloads official Windows Python 3.12 embeddable runtime (isolated ._pth)
#    - Cross-downloads real win_amd64 binary wheels via pip (--only-binary=:all:)
#      including PyQt5, sounddevice (PortAudio), faster-whisper, ctranslate2,
#      onnxruntime, av, tokenizers, socketio, keyring (+ pywin32-ctypes)
#    - Renders multi-size Windows .ico (16..256) from app/assets/logo.png
#    - Compiles native GUI launcher VirtualMic.exe via NSIS (makensis)
#    - Compiles full NSIS Modern UI Next->Next->Install setup wizard:
#        DesktopApp/dist/VirtualMic-Setup-<VERSION>.exe
#
#  Prerequisites on Ubuntu/Debian:
#    sudo apt-get update && sudo apt-get install -y nsis unzip curl
#
#  Usage:
#    bash scripts/build_exe_linux.sh [VERSION] [--clean-cache]
# =============================================================================
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$APP_DIR"

VERSION="1.0.0"
CLEAN_CACHE=0
for arg in "$@"; do
  case "$arg" in
    --clean-cache) CLEAN_CACHE=1 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *)
      if [[ "$arg" =~ ^[0-9]+\.[0-9]+\.[0-9]+([.-][0-9A-Za-z]+)*$ ]]; then
        VERSION="$arg"
      else
        echo "ERROR: Unknown argument: $arg" >&2
        exit 1
      fi
      ;;
  esac
done

PKG_NAME="virtualmic"
APP_NAME="Virtual Mic"
APP_EXE="VirtualMic.exe"

PY_VER="3.12.10"
PY_MM="3.12"
PY_TAG="312"
PY_ABI="cp312"

# Normalize version to X.Y.Z.W for PE VIProductVersion
IFS='.' read -r _v1 _v2 _v3 _v4 <<< "${VERSION%%-*}"
VI_VERSION="${_v1:-1}.${_v2:-0}.${_v3:-0}.${_v4:-0}"

CACHE_DIR="${XDG_CACHE_HOME:-${HOME}/.cache}/virtualmic-win-build"
PIP_CACHE_DIR="${CACHE_DIR}/pip"
BUILD_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/virtualmic-win-build.XXXXXX")"
trap 'rm -rf "${BUILD_ROOT}"' EXIT

STAGE_DIR="${BUILD_ROOT}/VirtualMic"
NSI_DIR="${BUILD_ROOT}/nsis"
DIST_DIR="${APP_DIR}/dist"
OUT_EXE="${DIST_DIR}/VirtualMic-Setup-${VERSION}.exe"

# Pick host Python (prefer clean build/pyi-venv or .venv with Pillow)
if [ -x "${APP_DIR}/build/pyi-venv/bin/python" ]; then
  HOST_PYTHON="${APP_DIR}/build/pyi-venv/bin/python"
elif [ -x "${APP_DIR}/.venv/bin/python" ]; then
  HOST_PYTHON="${APP_DIR}/.venv/bin/python"
else
  HOST_PYTHON="$(command -v python3 || command -v python || true)"
fi
if [ -z "${HOST_PYTHON}" ] || [ ! -x "${HOST_PYTHON}" ]; then
  echo "ERROR: python3 not found." >&2
  exit 1
fi

MISSING_TOOLS=()
command -v makensis >/dev/null 2>&1 || MISSING_TOOLS+=("nsis")
command -v unzip >/dev/null 2>&1 || MISSING_TOOLS+=("unzip")
if ! command -v curl >/dev/null 2>&1 && ! command -v wget >/dev/null 2>&1; then
  MISSING_TOOLS+=("curl")
fi
if [ "${#MISSING_TOOLS[@]}" -gt 0 ]; then
  echo "ERROR: Missing required tools: ${MISSING_TOOLS[*]}" >&2
  echo "Install with: sudo apt-get update && sudo apt-get install -y ${MISSING_TOOLS[*]}" >&2
  exit 1
fi

download_file() {
  local url="$1"
  local dest="$2"
  local tmp="${dest}.part"
  rm -f "${tmp}"
  if command -v curl >/dev/null 2>&1; then
    curl -fL --retry 3 --retry-delay 2 -o "${tmp}" "${url}"
  else
    wget -O "${tmp}" "${url}"
  fi
  mv -f "${tmp}" "${dest}"
}

if [ "${CLEAN_CACHE}" -eq 1 ]; then
  echo "Cleaning cache (${CACHE_DIR})..."
  rm -rf "${CACHE_DIR}"
fi

mkdir -p "${CACHE_DIR}" "${PIP_CACHE_DIR}" "${NSI_DIR}" "${DIST_DIR}"
mkdir -p "${STAGE_DIR}/python"

echo "================================================================="
echo "  Building ${APP_NAME} ${VERSION} Windows x64 Installer (on Linux)"
echo "  Output: ${OUT_EXE}"
echo "================================================================="

# -----------------------------------------------------------------------------
# [1/6] Generate multi-size Windows .ico from app/assets/logo.png
# -----------------------------------------------------------------------------
echo "[1/6] Generating multi-size Windows icon (virtualmic.ico)..."
ICO_PATH="${NSI_DIR}/virtualmic.ico"
"${HOST_PYTHON}" - "${APP_DIR}/app/assets/logo.png" "${ICO_PATH}" <<'PYEOF'
import sys
from pathlib import Path
from PIL import Image

src = Path(sys.argv[1])
out = Path(sys.argv[2])
if not src.exists():
    raise SystemExit(f"Missing icon source: {src}")

img = Image.open(src).convert("RGBA")
sizes = [(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (256, 256)]
out.parent.mkdir(parents=True, exist_ok=True)
img.save(out, format="ICO", sizes=sizes)
print(f"  Generated {out} ({out.stat().st_size} bytes)")
PYEOF

# -----------------------------------------------------------------------------
# [2/6] Prepare official Windows Python 3.12 embeddable runtime
# -----------------------------------------------------------------------------
echo "[2/6] Preparing Windows Python ${PY_VER} embeddable runtime..."
PY_ZIP="${CACHE_DIR}/python-${PY_VER}-embed-amd64.zip"
ALT_PY_ZIP="${XDG_CACHE_HOME:-${HOME}/.cache}/kovence-win-build/python-${PY_VER}-embed-amd64.zip"
PY_URL="https://www.python.org/ftp/python/${PY_VER}/python-${PY_VER}-embed-amd64.zip"

if [ ! -f "${PY_ZIP}" ]; then
  if [ -f "${ALT_PY_ZIP}" ]; then
    echo "  Reusing cached ${ALT_PY_ZIP}"
    cp -f "${ALT_PY_ZIP}" "${PY_ZIP}"
  else
    echo "  Downloading ${PY_URL}..."
    download_file "${PY_URL}" "${PY_ZIP}"
  fi
fi

unzip -q -o "${PY_ZIP}" -d "${STAGE_DIR}/python"

# Isolate runtime from any conflicting system/Conda Python on target Windows PC
cat > "${STAGE_DIR}/python/python${PY_TAG}._pth" <<EOF
python${PY_TAG}.zip
.
Lib/site-packages
..
import site
EOF

SITE_PACKAGES="${STAGE_DIR}/python/Lib/site-packages"
mkdir -p "${SITE_PACKAGES}"

# -----------------------------------------------------------------------------
# [3/6] Cross-install Windows (win_amd64, cp312) binary wheels
# -----------------------------------------------------------------------------
echo "[3/6] Installing Windows (win_amd64, Python ${PY_MM}) packages..."
# Explicitly include Windows-marker dependencies (sounddevice, pywin32-ctypes,
# colorama, cffi) because pip evaluates sys_platform markers against Linux host!
WIN_PKGS=(
  "PyQt5>=5.15.9"
  "numpy>=1.24.0"
  "requests>=2.31.0"
  "python-socketio[client]>=5.11.0"
  "websocket-client>=1.7.0"
  "keyring>=24.0.0"
  "pywin32-ctypes>=0.2.2"
  "sounddevice>=0.4.6"
  "cffi>=1.16.0"
  "colorama>=0.4.6"
  "faster-whisper>=1.1.0"
  "huggingface-hub>=0.24.0"
  "certifi>=2024.2.2"
)

"${HOST_PYTHON}" -m pip install \
  --target "${SITE_PACKAGES}" \
  --platform win_amd64 \
  --python-version "${PY_MM}" \
  --implementation cp \
  --abi "${PY_ABI}" \
  --only-binary=:all: \
  --upgrade \
  --no-compile \
  --cache-dir "${PIP_CACHE_DIR}" \
  "${WIN_PKGS[@]}"

# Verify critical Windows runtime binaries & packages landed inside site-packages
echo "  Verifying bundled Windows packages & native DLLs..."
"${HOST_PYTHON}" - "${SITE_PACKAGES}" <<'PYEOF'
import sys
from pathlib import Path

sp = Path(sys.argv[1])
checks = {
    "PyQt5": sp / "PyQt5",
    "PyQt5 qwindows.dll": sp / "PyQt5" / "Qt5" / "plugins" / "platforms" / "qwindows.dll",
    "sounddevice": sp / "sounddevice.py",
    "PortAudio DLL": sp / "_sounddevice_data" / "portaudio-binaries" / "libportaudio64bit.dll",
    "cffi": sp / "cffi",
    "keyring": sp / "keyring",
    "win32ctypes": sp / "win32ctypes",
    "socketio": sp / "socketio",
    "engineio": sp / "engineio",
    "websocket": sp / "websocket",
    "requests": sp / "requests",
    "numpy": sp / "numpy",
    "faster_whisper": sp / "faster_whisper",
    "ctranslate2": sp / "ctranslate2",
    "onnxruntime": sp / "onnxruntime",
    "tokenizers": sp / "tokenizers",
    "av": sp / "av",
    "huggingface_hub": sp / "huggingface_hub",
    "tqdm": sp / "tqdm",
    "colorama": sp / "colorama",
}
missing = [k for k, p in checks.items() if not p.exists()]
if missing:
    raise SystemExit(f"ERROR: Missing Windows bundled artifacts: {', '.join(missing)}")
print(f"  [OK] All {len(checks)} Windows runtime checks passed!")

dlls = sorted(str(p.relative_to(sp)) for p in sp.rglob("*.dll"))
print(f"  Bundled DLL count: {len(dlls)}")
for key in ("vcruntime", "msvcp", "libportaudio", "qwindows", "ctranslate2", "onnxruntime"):
    hits = [d for d in dlls if key in d.lower()]
    if hits:
        print(f"    {key}: {hits[0]}" + (f" (+{len(hits)-1} more)" if len(hits) > 1 else ""))
PYEOF

# Trim unneeded dev/doc bloat to keep installer compact
rm -rf "${SITE_PACKAGES}/PyQt5/Qt5/qml" \
       "${SITE_PACKAGES}/PyQt5/Qt5/translations" \
       "${SITE_PACKAGES}/PyQt5/bindings" \
       "${SITE_PACKAGES}/PyQt5/uic" \
       "${SITE_PACKAGES}/PyQt5/Qt5/bin/Qt5WebEngine"* 2>/dev/null || true
find "${SITE_PACKAGES}" -name "*.pyi" -delete 2>/dev/null || true
find "${STAGE_DIR}" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
find "${STAGE_DIR}" -name "*.pyc" -delete 2>/dev/null || true

# -----------------------------------------------------------------------------
# [4/6] Stage Virtual Mic source, assets & native Windows GUI launcher
# -----------------------------------------------------------------------------
echo "[4/6] Staging Virtual Mic app & compiling ${APP_EXE} launcher..."
cp -f "${APP_DIR}/main.py" "${STAGE_DIR}/main.py"
cp -r "${APP_DIR}/app" "${STAGE_DIR}/app"
cp -f "${ICO_PATH}" "${STAGE_DIR}/app/assets/logo.ico"
find "${STAGE_DIR}/app" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
find "${STAGE_DIR}/app" -name "*.pyc" -delete 2>/dev/null || true

cat > "${STAGE_DIR}/VirtualMic-Debug.bat" <<'EOF'
@echo off
setlocal
cd /d "%~dp0"
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "PATH=%~dp0python;%~dp0python\Lib\site-packages\PyQt5\Qt5\bin;%PATH%"
"%~dp0python\python.exe" "%~dp0main.py" %*
pause
EOF

LAUNCHER_NSI="${NSI_DIR}/launcher.nsi"
cat > "${LAUNCHER_NSI}" <<EOF
Unicode True
SilentInstall silent
RequestExecutionLevel user
Icon "${ICO_PATH}"
OutFile "${STAGE_DIR}/${APP_EXE}"
Caption "${APP_NAME}"
VIProductVersion "${VI_VERSION}"
VIAddVersionKey "ProductName" "${APP_NAME}"
VIAddVersionKey "FileDescription" "${APP_NAME} - Internet Virtual Microphone Desktop Receiver"
VIAddVersionKey "CompanyName" "MillatSakib"
VIAddVersionKey "FileVersion" "${VI_VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"

!include "FileFunc.nsh"

Section ""
    \${GetParameters} \$0
    SetOutPath "\$EXEDIR"
    System::Call 'Kernel32::SetEnvironmentVariableW(w "PYTHONHOME", i 0)'
    System::Call 'Kernel32::SetEnvironmentVariableW(w "PYTHONPATH", i 0)'
    System::Call 'Kernel32::SetEnvironmentVariableW(w "PYTHONNOUSERSITE", w "1")'
    ReadEnvStr \$1 "PATH"
    System::Call 'Kernel32::SetEnvironmentVariableW(w "PATH", w "\$EXEDIR\\python;\$EXEDIR\\python\\Lib\\site-packages\\PyQt5\\Qt5\\bin;\$1")'
    Exec '"\$EXEDIR\\python\\pythonw.exe" "\$EXEDIR\\main.py" \$0'
SectionEnd
EOF

makensis -NOCD -V2 "${LAUNCHER_NSI}"

# -----------------------------------------------------------------------------
# [5/6] Compile full NSIS Modern UI Windows Setup Installer (.exe)
# -----------------------------------------------------------------------------
echo "[5/6] Compiling ${OUT_EXE} (LZMA solid compression)..."
INSTALLED_KB=$(du -sk "${STAGE_DIR}" | awk '{print $1}')

INSTALLER_NSI="${NSI_DIR}/installer.nsi"
cat > "${INSTALLER_NSI}" <<EOF
Unicode True
!include "MUI2.nsh"
!include "x64.nsh"

!define APP_NAME "${APP_NAME}"
!define APP_EXE "${APP_EXE}"
!define APP_VERSION "${VERSION}"
!define APP_PUBLISHER "MillatSakib"
!define APP_URL "https://mic.millatsakib.com"
!define UNINST_KEY "Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\${PKG_NAME}"
!define RUN_KEY "Software\\Microsoft\\Windows\\CurrentVersion\\Run"

Name "\${APP_NAME} \${APP_VERSION}"
OutFile "${OUT_EXE}"
InstallDir "\$LOCALAPPDATA\\Programs\\\${APP_NAME}"
InstallDirRegKey HKCU "\${UNINST_KEY}" "InstallLocation"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 32

!define MUI_ABORTWARNING
!define MUI_ICON "${ICO_PATH}"
!define MUI_UNICON "${ICO_PATH}"
!define MUI_FINISHPAGE_RUN "\$INSTDIR\\\${APP_EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "Launch \${APP_NAME}"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"

VIProductVersion "${VI_VERSION}"
VIAddVersionKey /LANG=\${LANG_ENGLISH} "ProductName" "\${APP_NAME}"
VIAddVersionKey /LANG=\${LANG_ENGLISH} "FileDescription" "\${APP_NAME} \${APP_VERSION} Setup Installer"
VIAddVersionKey /LANG=\${LANG_ENGLISH} "CompanyName" "\${APP_PUBLISHER}"
VIAddVersionKey /LANG=\${LANG_ENGLISH} "FileVersion" "${VI_VERSION}"
VIAddVersionKey /LANG=\${LANG_ENGLISH} "ProductVersion" "\${APP_VERSION}"

Function .onInit
    \${IfNot} \${RunningX64}
        MessageBox MB_OK|MB_ICONSTOP "\${APP_NAME} requires 64-bit Windows 10 or Windows 11."
        Abort
    \${EndIf}
    SetRegView 64
    SetShellVarContext current
FunctionEnd

Function un.onInit
    SetRegView 64
    SetShellVarContext current
FunctionEnd

!macro STOP_VMIC_PROCESSES TARGET_DIR UNIQ
    IfFileExists "\${TARGET_DIR}\\*.*" 0 stop_done_\${UNIQ}
        DetailPrint "Stopping running \${APP_NAME} processes..."
        System::Call 'Kernel32::SetEnvironmentVariableW(w "VMIC_STOP_DIR", w "\${TARGET_DIR}")'
        nsExec::ExecToLog '"\$SYSDIR\\WindowsPowerShell\\v1.0\\powershell.exe" -NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -Command "\$\$dir = [System.IO.Path]::GetFullPath(\$\$env:VMIC_STOP_DIR).TrimEnd([char]92) + [char]92; \$\$match = { try { \$\$_.Path -and \$\$_.Path.StartsWith(\$\$dir, [System.StringComparison]::OrdinalIgnoreCase) } catch { \$\$false } }; \$\$procs = @(Get-Process -ErrorAction SilentlyContinue | Where-Object \$\$match); foreach (\$\$p in \$\$procs) { try { if (\$\$p.CloseMainWindow()) { \$\$null = \$\$p.WaitForExit(1500) } } catch {} }; \$\$procs = @(Get-Process -ErrorAction SilentlyContinue | Where-Object \$\$match); foreach (\$\$p in \$\$procs) { try { Stop-Process -Id \$\$p.Id -Force -ErrorAction SilentlyContinue; \$\$null = \$\$p.WaitForExit(3000) } catch {} }"'
        nsExec::ExecToLog '"\$SYSDIR\\taskkill.exe" /F /IM "\${APP_EXE}" /T'
        Sleep 300
    stop_done_\${UNIQ}:
!macroend

Section "\${APP_NAME} (Required)" SecCore
    SectionIn RO
    SetOutPath "\$INSTDIR"

    !insertmacro STOP_VMIC_PROCESSES "\$INSTDIR" "install"

    ; Clean previous runtime on upgrade
    RMDir /r "\$INSTDIR\\app"
    RMDir /r "\$INSTDIR\\python"
    Delete "\$INSTDIR\\main.py"

    File /r "${STAGE_DIR}/*"

    WriteUninstaller "\$INSTDIR\\Uninstall.exe"

    ; Register in Windows Add/Remove Programs (per-user, no admin required)
    WriteRegStr HKCU "\${UNINST_KEY}" "DisplayName" "\${APP_NAME}"
    WriteRegStr HKCU "\${UNINST_KEY}" "DisplayVersion" "\${APP_VERSION}"
    WriteRegStr HKCU "\${UNINST_KEY}" "Publisher" "\${APP_PUBLISHER}"
    WriteRegStr HKCU "\${UNINST_KEY}" "URLInfoAbout" "\${APP_URL}"
    WriteRegStr HKCU "\${UNINST_KEY}" "InstallLocation" "\$INSTDIR"
    WriteRegStr HKCU "\${UNINST_KEY}" "DisplayIcon" "\$INSTDIR\\\${APP_EXE},0"
    WriteRegStr HKCU "\${UNINST_KEY}" "UninstallString" '"\$INSTDIR\\Uninstall.exe"'
    WriteRegStr HKCU "\${UNINST_KEY}" "QuietUninstallString" '"\$INSTDIR\\Uninstall.exe" /S'
    WriteRegDWORD HKCU "\${UNINST_KEY}" "NoModify" 1
    WriteRegDWORD HKCU "\${UNINST_KEY}" "NoRepair" 1
    WriteRegDWORD HKCU "\${UNINST_KEY}" "EstimatedSize" ${INSTALLED_KB}
SectionEnd

Section "Start Menu Shortcuts" SecStartMenu
    CreateDirectory "\$SMPROGRAMS\\\${APP_NAME}"
    CreateShortcut "\$SMPROGRAMS\\\${APP_NAME}\\\${APP_NAME}.lnk" "\$INSTDIR\\\${APP_EXE}" "" "\$INSTDIR\\\${APP_EXE}" 0
    CreateShortcut "\$SMPROGRAMS\\\${APP_NAME}\\Uninstall \${APP_NAME}.lnk" "\$INSTDIR\\Uninstall.exe" "" "\$INSTDIR\\Uninstall.exe" 0
SectionEnd

Section "Desktop Shortcut" SecDesktop
    CreateShortcut "\$DESKTOP\\\${APP_NAME}.lnk" "\$INSTDIR\\\${APP_EXE}" "" "\$INSTDIR\\\${APP_EXE}" 0
SectionEnd

Section "Start automatically with Windows" SecAutostart
    WriteRegStr HKCU "\${RUN_KEY}" "VirtualMic" '"\$INSTDIR\\\${APP_EXE}" --minimized'
SectionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
    !insertmacro MUI_DESCRIPTION_TEXT \${SecCore} "Core \${APP_NAME} app, bundled Python 3.12 runtime, PyQt5 UI, audio & Whisper libraries."
    !insertmacro MUI_DESCRIPTION_TEXT \${SecStartMenu} "Create Start Menu shortcuts for \${APP_NAME}."
    !insertmacro MUI_DESCRIPTION_TEXT \${SecDesktop} "Create a Desktop shortcut for \${APP_NAME}."
    !insertmacro MUI_DESCRIPTION_TEXT \${SecAutostart} "Launch \${APP_NAME} minimized to the system tray when Windows starts."
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Section "Uninstall"
    !insertmacro STOP_VMIC_PROCESSES "\$INSTDIR" "uninstall"

    Delete "\$DESKTOP\\\${APP_NAME}.lnk"
    RMDir /r "\$SMPROGRAMS\\\${APP_NAME}"
    DeleteRegValue HKCU "\${RUN_KEY}" "VirtualMic"
    DeleteRegKey HKCU "\${UNINST_KEY}"

    RMDir /r "\$INSTDIR"
SectionEnd
EOF

makensis -NOCD -V2 "${INSTALLER_NSI}"

# -----------------------------------------------------------------------------
# [6/6] Summary
# -----------------------------------------------------------------------------
echo "[6/6] DONE! Self-contained Windows Installer built:"
ls -lh "${OUT_EXE}"
sha256sum "${OUT_EXE}"
file "${OUT_EXE}"
echo ""
echo "Note: Copy ${OUT_EXE} to any 64-bit Windows 10/11 PC and run Next -> Next -> Install."
echo "      End users need VB-CABLE (https://vb-audio.com/Cable/) once for the virtual microphone driver."
