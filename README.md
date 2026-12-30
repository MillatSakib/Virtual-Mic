# Virtual Mic

An internet-based virtual microphone system that turns an **Android phone** into a low-latency wireless microphone for **Ubuntu Linux** and **Windows 10/11** PCs over reliable **WebSocket / Socket.IO** binary PCM streaming — with multi-PC fan-out, account-isolated access control, and optional local **Whisper** real-time dictation.

---

## Architecture

```mermaid
flowchart LR
    Phone["Android App (Java)\nIsolated :mic Foreground Service"] -- "WSS / Socket.IO\nBinary PCM Audio" --> Server["Node.js Relay Server\nExpress + Socket.IO + JSON Store"]
    Server -- "Fan-out (Account-Isolated)" --> Ubuntu["Desktop App (Ubuntu)\nPyQt5 + PipeWire Virtual Mic"]
    Server -- "Fan-out (Account-Isolated)" --> Windows["Desktop App (Windows)\nPyQt5 + sounddevice / VB-CABLE"]
    Ubuntu -. "Optional Local STT" .-> Whisper["faster-whisper Dictation\n(Ctrl+Alt+Space)"]
    Windows -. "Optional Local STT" .-> Whisper
```

Sign in with the same account on your phone and one or more PCs. Press the mic button on Android once, and audio streams continuously in the background to every authorized PC linked to that account — even across different networks.

---

## Key Features

### Relay Server (`Server/`)
- **Reliable binary PCM relay** via Socket.IO over HTTPS/WSS with TCP `nodelay` and per-socket backpressure guards.
- **Zero-database minimal footprint**: persists users, devices, and refresh tokens in a single atomic JSON file (`store.json`), capped at **96 MB RAM** inside an ultra-minimal Alpine Docker container (`read_only: true`, non-root `node` user, `cap_drop: ALL`, `no-new-privileges`).
- **Multi-PC fan-out & device access controls**: per-account isolation, per-PC `Mic ON/OFF` toggle, instant device `Block / Unblock`, and soft `Remove` for offline devices.
- **Hardened security**: JWT access/refresh rotation, global & auth rate limiting, strict JSON/payload size limits (`64kb` HTTP / `20KB` socket frame), Slowloris timeouts, defensive HTTP headers, and loopback-only container port binding behind Nginx.

### Desktop Receiver (`DesktopApp/`)
- **Ubuntu Linux (PipeWire-first)**: zero-`sudo`, zero-kernel-module virtual microphone (`Virtual Mic (Phone)`) via `support.null-audio-sink` + isolated `pw-cat`/`pw-link` feeder. Automatically cleans up orphaned PipeWire nodes and handles `SIGTERM` cleanly.
- **Windows 10/11 parity**: audio routing via `sounddevice` (**VB-CABLE**), native Win32 clipboard/paste, Win32 global hotkeys, and loopback TCP single-instance IPC.
- **Modern dark-studio PyQt5 UI**: responsive scroll layout, 60fps VU meter, device management list (`You`, `LIVE`, `Mic OFF`, `Block`/`Unblock`, `Remove`), and system tray integration (zero-delay `libdbus-1` tray menu on Linux).
- **Local `faster-whisper` dictation**: download models on demand inside the app, toggle real-time chunked dictation with a global shortcut (default `Ctrl+Alt+Space`), and auto-paste text straight at your cursor.
- **Background autostart**: `systemd --user` service on Ubuntu, `HKCU\...\Run` entry on Windows.

### Android App (`Android App/`)
- **Background survival**: isolated `:mic` foreground service keeps streaming alive even under tight RAM conditions when the mic is **ON**, and releases locks/polling when **OFF** to save battery.
- **Smart network switching**: seamless reconnection on Wi-Fi ⇄ mobile data transitions.
- **Live controls & UI**: 60fps audio pulse animation, clear status pill (`Let's Connect`, `Connecting...`, `Connected • Waiting for PC`, `Connected • Streaming`), per-PC `Mic ON/OFF` toggle, `Block`/`Unblock`, offline `Remove`, and high-contrast status toasts.
- **Encrypted multi-process token storage** (`com.kovence.virtualmic`, minSdk 24).

---

## Repository Structure

```text
virtualMic/
├── Server/                         # Node.js (>=22) relay server + Docker & Nginx configs
│   ├── src/
│   │   ├── index.js                # Express + Socket.IO entrypoint & security middleware
│   │   ├── auth.js                 # Password hashing, JWT & refresh token helpers
│   │   ├── config.js               # Environment config loader
│   │   ├── store.js                # Zero-DB JSON store (atomic writes + pruning)
│   │   ├── routes/authRoutes.js    # REST auth & device-management routes
│   │   ├── socket/                 # Socket.IO gateway & binary audio protocol
│   │   └── tests/                  # fanout.test.js & security.test.js
│   ├── deploy/nginx.conf.example   # Hardened Nginx reverse-proxy template
│   ├── Dockerfile                  # Two-stage minified Alpine runtime image
│   ├── docker-compose.yml          # Hardened 96MB-capped container definition
│   └── .env.example                # Server environment variable template
├── DesktopApp/                     # Python PyQt5 desktop receiver (Ubuntu + Windows)
│   ├── main.py                     # Single-instance entrypoint (--minimized, --toggle, --stop)
│   ├── app/                        # Audio backends, UI, tray, networking & Whisper STT
│   ├── packaging/windows/          # Inno Setup 6 wizard script (virtualmic.iss)
│   ├── scripts/                    # Setup, autostart & packaging scripts
│   ├── tests/                      # Unit & Windows parity tests
│   └── requirements.txt
├── Android App/                    # Android Studio Java project (minSdk 24)
│   └── app/                        # UI, :mic foreground service, auth & Socket.IO client
└── .github/workflows/
    └── build-windows-exe.yml       # Manual-only (workflow_dispatch) Windows .exe CI build
```

---

## Prerequisites

| Component | Requirements |
| --- | --- |
| **Server** | Node.js `>= 22.0.0`, or Docker + Docker Compose (with Nginx & Certbot for production HTTPS) |
| **Desktop (Ubuntu)** | Ubuntu 22.04+ with PipeWire (`pw-cli`, `pw-cat`, `pw-link`, `pw-record`), Python 3.11+ (source mode only), optional `wl-clipboard` / `xclip` / `xdotool` for auto-paste |
| **Desktop (Windows)** | Windows 10/11 (x64), [VB-CABLE](https://vb-audio.com/Cable/) virtual audio driver, Python 3.11/3.12 (source/build only), Inno Setup 6 (building `.exe` only) |
| **Android** | Android Studio / JDK 11+ (Gradle wrapper included), target phone running Android 7.0+ (API 24+) |

---

## Running from Source

### 1. Relay Server

```bash
cd Server
cp .env.example .env
# Edit .env and set a strong JWT_SECRET (min 32 chars):
# node -e "console.log(require('crypto').randomBytes(48).toString('hex'))"
npm install
npm start       # or: npm run dev
```

Verify health:

```bash
curl http://127.0.0.1:3000/health
# {"ok":true}
```

### 2. Desktop App — Ubuntu

One-command source setup (creates `.venv`, installs packages, desktop icons, launcher, and `systemd --user` autostart service):

```bash
cd DesktopApp
bash scripts/setup_ubuntu.sh
```

Launch manually anytime:

```bash
bash scripts/run_ubuntu.sh
```

Manage the background service:

```bash
systemctl --user status virtualmic-desktop.service
systemctl --user restart virtualmic-desktop.service
```

### 3. Desktop App — Windows

```powershell
cd DesktopApp
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\scripts\setup_windows.ps1
.\scripts\install_autostart_windows.ps1
```

Install **VB-CABLE** and select `CABLE Input` as the output device in the app settings.

### 4. Android App

Open `Android App/` in Android Studio and run on a physical device, or build via Gradle:

```bash
cd "Android App"
./gradlew assembleDebug
```

Output APK: `Android App/app/build/outputs/apk/debug/app-debug.apk`

---

## Building Self-Contained Installers

All installers bundle Python and all application dependencies so end users do **not** need Python or `pip`.

### Ubuntu (`.deb`)

```bash
cd DesktopApp
bash scripts/build_deb_ubuntu.sh 1.0.0
```

- Output: `DesktopApp/dist/virtualmic_1.0.0_amd64.deb`
- Install (offline-friendly — no extra downloads required):
  ```bash
  sudo apt install ./DesktopApp/dist/virtualmic_1.0.0_amd64.deb
  ```

### Windows (`.exe`)

On a Windows 10/11 PC with Python 3.11/3.12 (x64) and Inno Setup 6 (`winget install JRSoftware.InnoSetup`):

```powershell
cd DesktopApp
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\scripts\build_exe_windows.ps1 -Version 1.0.0
```

- Output: `DesktopApp\dist\VirtualMic-Setup-1.0.0.exe` (Next → Next → Install wizard)

> **Optional cloud build (manual only):** You can also trigger `.github/workflows/build-windows-exe.yml` manually from GitHub **Actions → Build Windows Installer (.exe) → Run workflow**. It never runs automatically on git push or tag creation.

### Android (`.apk`)

```bash
cd "Android App"
./gradlew assembleDebug
# Output: app/build/outputs/apk/debug/app-debug.apk
```

---

## Production Server Deployment (Docker + Nginx + SSL)

1. **Prepare server directory & secrets:**
   ```bash
   cd Server
   cp .env.example .env
   chmod 600 .env
   # Set NODE_ENV=production and a strong 32+ char JWT_SECRET in .env
   mkdir -p data
   chown 1000:1000 data
   ```

2. **Build and launch the hardened container:**
   ```bash
   docker compose build
   docker compose up -d
   docker compose ps
   ```
   - Exposes `127.0.0.1:3200` (loopback only — never exposed directly to the public internet).
   - Persists account/device state at `./data/store.json` across restarts.
   - Resource limits: `mem_limit: 96m`, `cpus: "0.50"`, `pids_limit: 64`, `read_only: true`, `cap_drop: ALL`.

3. **Configure Nginx reverse proxy & HTTPS (Certbot):**
   - Adapt `Server/deploy/nginx.conf.example` for your domain (ensure WebSocket `$connection_upgrade` map exists in `/etc/nginx/conf.d/`).
   - Enable the site, issue an SSL certificate with Certbot, and reload Nginx:
     ```bash
     sudo certbot --nginx -d your-domain.example
     sudo nginx -t && sudo systemctl reload nginx
     ```

4. **Verify live deployment:**
   ```bash
   curl https://your-domain.example/health
   # {"ok":true}
   ```

---

## REST API Overview

| Method | Endpoint | Auth | Purpose |
| --- | --- | --- | --- |
| `GET` | `/health` | Public | Minimal liveness check (`{"ok":true}`) |
| `POST` | `/api/auth/register` | Public (rate-limited) | Create a new account |
| `POST` | `/api/auth/login` | Public (rate-limited) | Sign in and register device |
| `POST` | `/api/auth/refresh` | Refresh token | Rotate access/refresh tokens |
| `POST` | `/api/auth/logout` | Refresh token | Revoke current session |
| `GET` | `/api/me` | Bearer JWT | Current user profile |
| `GET` | `/api/devices` | Bearer JWT | List devices, online status & live publisher |
| `POST` | `/api/devices/block` | Bearer JWT | Block & disconnect a device |
| `POST` | `/api/devices/unblock` | Bearer JWT | Unblock a previously blocked device |
| `POST` | `/api/devices/mic-access` | Bearer JWT | Enable/pause mic audio for a specific PC |
| `POST` | `/api/devices/remove` | Bearer JWT | Hide an offline device until it reconnects |

---

## Environment Variables (`Server/.env`)

| Variable | Default | Description |
| --- | --- | --- |
| `NODE_ENV` | `development` | Set to `production` in deployment (enables HSTS & strict CORS) |
| `HOST` | `0.0.0.0` | Bind interface inside host/container |
| `PORT` | `3000` | HTTP & WebSocket port |
| `JWT_SECRET` | *(required)* | Strong random secret (min 32 characters) |
| `JWT_ACCESS_TTL_SEC` | `86400` | Access token lifetime (seconds) |
| `REFRESH_TOKEN_TTL_SEC` | `7776000` | Refresh token lifetime (seconds) |
| `STORE_PATH` | `./data/store.json` | Path to JSON store file |
| `CORS_ORIGIN` | `*` | Comma-separated allowed origins (disabled in prod when `*`) |
| `MAX_SOCKET_BUFFERED_BYTES` | `65536` | Backpressure limit per desktop socket |
| `AUTH_RATE_LIMIT_WINDOW_MS` | `60000` | Auth rate-limit window (ms) |
| `AUTH_RATE_LIMIT_MAX` | `30` | Max auth requests per IP per window |

---

## Running Tests

```bash
# Relay server (fan-out + security test suite)
cd Server && npm test

# Desktop app (unit + Windows parity tests)
cd DesktopApp && .venv/bin/python -m pytest -q tests
```

---

## Troubleshooting & Notes

- **Whisper models:** Optional speech-to-text model weights (`base ~141 MB`, `large-v3-turbo ~1.5 GB`, etc.) are **not** bundled inside installers — they download on demand inside the Desktop App only when using dictation.
- **Windows virtual audio:** End users must install **VB-CABLE** once so apps (Discord, Zoom, Meet, OBS) can select `CABLE Output` as their microphone.
- **Android background streaming:** Disable battery optimization for **Virtual Mic** and grant notification + microphone permissions so streaming stays uninterrupted while the mic is **ON**.
- **Ubuntu PipeWire:** On Ubuntu 22.10+ PipeWire is preinstalled. If `pw-cli` / `pw-cat` are missing, install `pipewire-bin`.
