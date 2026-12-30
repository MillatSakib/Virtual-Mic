"""
Cross-platform global hotkey registration & single-instance IPC.

- Ubuntu / Linux (GNOME Wayland/X11):
  - Global hotkey via /usr/bin/gsettings custom-keybinding + toggle_dictation.sh
  - Private Unix domain socket IPC (<5ms response)
- Windows 10/11:
  - Native Win32 RegisterHotKey / UnregisterHotKey + WM_HOTKEY via Qt's
    QAbstractNativeEventFilter (zero extra packages, zero polling, instant <1ms)
  - Private localhost loopback TCP IPC (127.0.0.1 + random secret token in
    %APPDATA%\\VirtualMic\\ipc.json) for single-instance focus & control.
"""

from __future__ import annotations

import ast
import ctypes
import json
import os
from pathlib import Path
import platform
import secrets
import shutil
import socket
import subprocess
import sys
import threading
from typing import Callable

GSETTINGS_BIN = "/usr/bin/gsettings" if os.path.exists("/usr/bin/gsettings") else (shutil.which("gsettings") or "")
CUSTOM_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
BINDING_SCHEMA_PREFIX = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
BINDING_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/virtualmic-dictate/"
BINDING_NAME = "Virtual Mic Dictation (Whisper)"

# Win32 hotkey constants
_WM_HOTKEY = 0x0312
_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_WIN = 0x0008
_MOD_NOREPEAT = 0x4000
_WIN_HOTKEY_ID = 0x564D  # 'VM'

_WIN_VK_MAP = {
    "space": 0x20,
    "return": 0x0D,
    "enter": 0x0D,
    "tab": 0x09,
    "escape": 0x1B,
    "esc": 0x1B,
    "backspace": 0x08,
    "delete": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pgup": 0x21,
    "pageup": 0x21,
    "pgdown": 0x22,
    "pagedown": 0x22,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
}
for _i in range(1, 25):
    _WIN_VK_MAP[f"f{_i}"] = 0x70 + (_i - 1)


def _is_windows() -> bool:
    return platform.system().lower() == "windows"


def _win_ipc_state_file() -> Path:
    base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    return base / "VirtualMic" / "ipc.json"


def ipc_socket_path() -> str:
    if _is_windows():
        return str(_win_ipc_state_file())
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime_dir:
        uid = os.getuid() if hasattr(os, "getuid") else 0
        runtime_dir = f"/run/user/{uid}"
    return str(Path(runtime_dir) / "virtualmic-dictate.sock")


def _clean_subprocess_env() -> dict[str, str]:
    """Restore original LD_LIBRARY_PATH so system CLIs (/usr/bin/gsettings) don't load PyInstaller libs."""
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        orig = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if orig is not None:
            env["LD_LIBRARY_PATH"] = orig
        else:
            env.pop("LD_LIBRARY_PATH", None)
    return env


def toggle_script_path() -> str:
    if getattr(sys, "frozen", False):
        return f"{Path(sys.executable).resolve()} --toggle"
    return str(Path(__file__).resolve().parent.parent.parent / "scripts" / "toggle_dictation.sh")


def qt_hotkey_to_gnome(hotkey: str) -> str:
    """Convert readable shortcut like 'Ctrl+Alt+Space' to GNOME binding '<Primary><Alt>space'."""
    raw = (hotkey or "").strip()
    if not raw:
        return ""
    if raw.startswith("<"):
        return raw

    parts = [p.strip() for p in raw.split("+") if p.strip()]
    mods: list[str] = []
    key = ""
    for p in parts:
        low = p.lower()
        if low in ("ctrl", "control", "primary"):
            mods.append("<Primary>")
        elif low == "alt":
            mods.append("<Alt>")
        elif low == "shift":
            mods.append("<Shift>")
        elif low in ("super", "meta", "win"):
            mods.append("<Super>")
        else:
            key = p

    key_map = {
        "space": "space",
        "return": "Return",
        "enter": "Return",
        "tab": "Tab",
        "escape": "Escape",
        "esc": "Escape",
        "backspace": "BackSpace",
        "delete": "Delete",
    }
    key_norm = key_map.get(key.lower(), key.lower() if len(key) == 1 else key)
    return "".join(mods) + key_norm


def qt_hotkey_to_win32(hotkey: str) -> tuple[int, int] | None:
    """Convert readable shortcut like 'Ctrl+Alt+Space' into (modifiers, virtual_key)."""
    raw = (hotkey or "").strip()
    if not raw:
        return None
    parts = [p.strip() for p in raw.split("+") if p.strip()]
    if not parts:
        return None

    mods = 0
    key = ""
    for p in parts:
        low = p.lower()
        if low in ("ctrl", "control", "primary"):
            mods |= _MOD_CONTROL
        elif low == "alt":
            mods |= _MOD_ALT
        elif low == "shift":
            mods |= _MOD_SHIFT
        elif low in ("super", "meta", "win"):
            mods |= _MOD_WIN
        else:
            key = p

    if not key:
        return None
    low_key = key.lower()
    if low_key in _WIN_VK_MAP:
        vk = _WIN_VK_MAP[low_key]
    elif len(key) == 1 and key.isascii() and key.isalnum():
        vk = ord(key.upper())
    else:
        return None
    return (mods | _MOD_NOREPEAT, vk)


def _read_custom_keybinding_list() -> list[str]:
    if not GSETTINGS_BIN:
        return []
    res = subprocess.run(
        [GSETTINGS_BIN, "get", CUSTOM_SCHEMA, "custom-keybindings"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        timeout=2.0,
        check=False,
        env=_clean_subprocess_env(),
    )
    if res.returncode != 0:
        return []
    text = res.stdout.strip()
    if not text or text == "@as []":
        return []
    try:
        parsed = ast.literal_eval(text)
        return [str(x) for x in parsed] if isinstance(parsed, list) else []
    except Exception:
        return []


def register_gnome_hotkey(hotkey: str, command: str | None = None) -> tuple[bool, str]:
    if _is_windows() or platform.system().lower() != "linux":
        return False, "GNOME global hotkey is Ubuntu/Linux only."
    if not GSETTINGS_BIN:
        return False, "System gsettings not found."
    gnome_binding = qt_hotkey_to_gnome(hotkey)
    if not gnome_binding:
        return False, "Invalid shortcut key."

    cmd = command or toggle_script_path()
    try:
        existing = _read_custom_keybinding_list()
        if BINDING_PATH not in existing:
            existing.append(BINDING_PATH)
        list_literal = "[" + ", ".join(f"'{p}'" for p in existing) + "]"
        env = _clean_subprocess_env()
        subprocess.run(
            [GSETTINGS_BIN, "set", CUSTOM_SCHEMA, "custom-keybindings", list_literal],
            check=True,
            timeout=3.0,
            env=env,
        )
        schema_path = f"{BINDING_SCHEMA_PREFIX}:{BINDING_PATH}"
        subprocess.run([GSETTINGS_BIN, "set", schema_path, "name", BINDING_NAME], check=True, timeout=2.0, env=env)
        subprocess.run([GSETTINGS_BIN, "set", schema_path, "command", cmd], check=True, timeout=2.0, env=env)
        subprocess.run([GSETTINGS_BIN, "set", schema_path, "binding", gnome_binding], check=True, timeout=2.0, env=env)
        return True, f"Shortcut registered: {hotkey} ({gnome_binding})"
    except Exception as exc:
        return False, f"Failed to register GNOME shortcut: {exc}"


def unregister_gnome_hotkey() -> tuple[bool, str]:
    if _is_windows() or platform.system().lower() != "linux" or not GSETTINGS_BIN:
        return True, "Removed"
    try:
        env = _clean_subprocess_env()
        existing = _read_custom_keybinding_list()
        updated = [p for p in existing if p != BINDING_PATH]
        list_literal = "@as []" if not updated else ("[" + ", ".join(f"'{p}'" for p in updated) + "]")
        subprocess.run(
            [GSETTINGS_BIN, "set", CUSTOM_SCHEMA, "custom-keybindings", list_literal],
            check=True,
            timeout=2.0,
            env=env,
        )
        schema_path = f"{BINDING_SCHEMA_PREFIX}:{BINDING_PATH}"
        subprocess.run([GSETTINGS_BIN, "reset", schema_path, "name"], check=False, timeout=2.0, env=env)
        subprocess.run([GSETTINGS_BIN, "reset", schema_path, "command"], check=False, timeout=2.0, env=env)
        subprocess.run([GSETTINGS_BIN, "reset", schema_path, "binding"], check=False, timeout=2.0, env=env)
        return True, "Global shortcut removed."
    except Exception as exc:
        return False, f"Failed to unregister shortcut: {exc}"


class WindowsHotkeyManager:
    """Thread-free native Win32 RegisterHotKey listener wired into Qt's event loop."""

    def __init__(self, on_trigger: Callable[[], None]):
        self._on_trigger = on_trigger
        self._registered = False
        self._filter = None

    def register(self, hotkey: str) -> tuple[bool, str]:
        if not _is_windows():
            return False, "Win32 hotkey is Windows only."
        parsed = qt_hotkey_to_win32(hotkey)
        if parsed is None:
            return False, f"Unsupported Windows shortcut: {hotkey}"
        mods, vk = parsed

        self.unregister()
        try:
            from PyQt5.QtCore import QAbstractNativeEventFilter, QTimer
            from PyQt5.QtWidgets import QApplication

            class _MSG(ctypes.Structure):
                _fields_ = [
                    ("hwnd", ctypes.c_void_p),
                    ("message", ctypes.c_uint),
                    ("wParam", ctypes.c_size_t),
                    ("lParam", ctypes.c_ssize_t),
                    ("time", ctypes.c_ulong),
                    ("pt_x", ctypes.c_long),
                    ("pt_y", ctypes.c_long),
                ]

            cb = self._on_trigger

            class _HotkeyFilter(QAbstractNativeEventFilter):
                def nativeEventFilter(self, event_type, message):
                    if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                        try:
                            msg = _MSG.from_address(int(message))
                            if msg.message == _WM_HOTKEY and msg.wParam == _WIN_HOTKEY_ID:
                                QTimer.singleShot(0, cb)
                                return True, 0
                        except Exception:
                            pass
                    return False, 0

            user32 = ctypes.windll.user32
            user32.RegisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
            user32.RegisterHotKey.restype = ctypes.c_int
            if not user32.RegisterHotKey(None, _WIN_HOTKEY_ID, mods, vk):
                return False, f"Shortcut '{hotkey}' is already used by another Windows app."

            app = QApplication.instance()
            if app is not None:
                self._filter = _HotkeyFilter()
                app.installNativeEventFilter(self._filter)
            self._registered = True
            return True, f"Shortcut registered: {hotkey}"
        except Exception as exc:
            return False, f"Failed to register Windows shortcut: {exc}"

    def unregister(self) -> tuple[bool, str]:
        if not _is_windows():
            return True, "Removed"
        try:
            if self._registered:
                ctypes.windll.user32.UnregisterHotKey(None, _WIN_HOTKEY_ID)
                self._registered = False
            if self._filter is not None:
                from PyQt5.QtWidgets import QApplication

                app = QApplication.instance()
                if app is not None:
                    app.removeNativeEventFilter(self._filter)
                self._filter = None
            return True, "Global shortcut removed."
        except Exception as exc:
            return False, f"Failed to unregister Windows shortcut: {exc}"


def register_global_hotkey(
    hotkey: str,
    win_manager: WindowsHotkeyManager | None = None,
    command: str | None = None,
) -> tuple[bool, str]:
    if _is_windows():
        if win_manager is None:
            return False, "Windows hotkey manager not initialized."
        return win_manager.register(hotkey)
    return register_gnome_hotkey(hotkey, command=command)


def unregister_global_hotkey(win_manager: WindowsHotkeyManager | None = None) -> tuple[bool, str]:
    if _is_windows():
        if win_manager is None:
            return True, "Removed"
        return win_manager.unregister()
    return unregister_gnome_hotkey()


class DictationIpcServer:
    """
    Private local IPC server (<5ms response) for single-instance focus & dictation triggers.
    - Linux: AF_UNIX socket in $XDG_RUNTIME_DIR (mode 0600)
    - Windows: 127.0.0.1 ephemeral TCP port + random secret token in %APPDATA%\\VirtualMic\\ipc.json
    """

    def __init__(
        self,
        on_toggle: Callable[[], None],
        on_stop: Callable[[], None] | None = None,
        on_show: Callable[[], None] | None = None,
        state_file: Path | None = None,
    ):
        self._on_toggle = on_toggle
        self._on_stop = on_stop or on_toggle
        self._on_show = on_show
        self._sock_path = ipc_socket_path()
        self._state_file = state_file or _win_ipc_state_file()
        self._use_tcp = _is_windows() or state_file is not None
        self._token = ""
        self._stop_event = threading.Event()
        self._server_sock: socket.socket | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop_event.clear()

        if self._use_tcp:
            self._token = secrets.token_hex(16)
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", 0))
            port = srv.getsockname()[1]
            srv.listen(8)
            srv.settimeout(0.5)
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            self._state_file.write_text(
                json.dumps({"port": port, "token": self._token}),
                encoding="utf-8",
            )
            self._server_sock = srv
        else:
            try:
                if os.path.exists(self._sock_path):
                    os.unlink(self._sock_path)
            except OSError:
                pass
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(self._sock_path)
            os.chmod(self._sock_path, 0o600)
            srv.listen(8)
            srv.settimeout(0.5)
            self._server_sock = srv

        self._thread = threading.Thread(target=self._loop, name="vmic-dictate-ipc", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop_event.is_set() and self._server_sock is not None:
            try:
                conn, _ = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                raw = conn.recv(128).decode("utf-8", errors="ignore").strip()
                if self._use_tcp:
                    parts = raw.split(None, 1)
                    if len(parts) != 2 or not secrets.compare_digest(parts[0], self._token):
                        conn.sendall(b"ERR\n")
                        continue
                    data = parts[1].strip().upper()
                else:
                    data = raw.upper()

                if data == "TOGGLE":
                    self._on_toggle()
                    conn.sendall(b"OK\n")
                elif data == "STOP":
                    self._on_stop()
                    conn.sendall(b"OK\n")
                elif data == "SHOW":
                    if self._on_show is not None:
                        self._on_show()
                    conn.sendall(b"OK\n")
                else:
                    conn.sendall(b"PONG\n")
            except OSError:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def stop(self) -> None:
        self._stop_event.set()
        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except OSError:
                pass
            self._server_sock = None
        if self._use_tcp:
            try:
                if self._state_file.exists():
                    self._state_file.unlink()
            except OSError:
                pass
        else:
            try:
                if os.path.exists(self._sock_path):
                    os.unlink(self._sock_path)
            except OSError:
                pass
        self._thread = None


def send_ipc_command(cmd: str = "TOGGLE", timeout_sec: float = 0.8, state_file: Path | None = None) -> bool:
    if _is_windows() or state_file is not None:
        path = state_file or _win_ipc_state_file()
        if not path.exists():
            return False
        try:
            info = json.loads(path.read_text(encoding="utf-8"))
            port = int(info["port"])
            token = str(info["token"])
        except Exception:
            return False
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=timeout_sec) as cli:
                cli.settimeout(timeout_sec)
                cli.sendall(f"{token} {cmd.strip()}\n".encode("utf-8"))
                resp = cli.recv(32)
                return resp.startswith(b"OK")
        except OSError:
            return False

    sock_path = ipc_socket_path()
    if not os.path.exists(sock_path):
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as cli:
            cli.settimeout(timeout_sec)
            cli.connect(sock_path)
            cli.sendall((cmd.strip() + "\n").encode("utf-8"))
            resp = cli.recv(32)
            return resp.startswith(b"OK")
    except OSError:
        return False
