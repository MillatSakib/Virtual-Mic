"""
Global hotkey registration (GNOME Wayland/X11 native custom-keybinding via /usr/bin/gsettings)
plus ultra-fast local Unix domain socket IPC listener inside DesktopApp.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import threading
from typing import Callable

GSETTINGS_BIN = "/usr/bin/gsettings" if os.path.exists("/usr/bin/gsettings") else (shutil.which("gsettings") or "")
CUSTOM_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
BINDING_SCHEMA_PREFIX = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
BINDING_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/virtualmic-dictate/"
BINDING_NAME = "Virtual Mic Dictation (Whisper)"


def ipc_socket_path() -> str:
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return str(Path(runtime_dir) / "virtualmic-dictate.sock")


def toggle_script_path() -> str:
    return str(Path(__file__).resolve().parent.parent.parent / "scripts" / "toggle_dictation.sh")


def qt_hotkey_to_gnome(hotkey: str) -> str:
    """Convert readable shortcut like 'Ctrl+Alt+Space' to GNOME binding '<Primary><Alt>space'."""
    raw = (hotkey or "").strip()
    if not raw:
        return ""
    # Already in GNOME format?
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
    if platform.system().lower() != "linux":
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
        subprocess.run(
            [GSETTINGS_BIN, "set", CUSTOM_SCHEMA, "custom-keybindings", list_literal],
            check=True,
            timeout=3.0,
        )
        schema_path = f"{BINDING_SCHEMA_PREFIX}:{BINDING_PATH}"
        subprocess.run([GSETTINGS_BIN, "set", schema_path, "name", BINDING_NAME], check=True, timeout=2.0)
        subprocess.run([GSETTINGS_BIN, "set", schema_path, "command", cmd], check=True, timeout=2.0)
        subprocess.run([GSETTINGS_BIN, "set", schema_path, "binding", gnome_binding], check=True, timeout=2.0)
        return True, f"Shortcut registered: {hotkey} ({gnome_binding})"
    except Exception as exc:
        return False, f"Failed to register GNOME shortcut: {exc}"


def unregister_gnome_hotkey() -> tuple[bool, str]:
    if platform.system().lower() != "linux" or not GSETTINGS_BIN:
        return True, "Removed"
    try:
        existing = _read_custom_keybinding_list()
        updated = [p for p in existing if p != BINDING_PATH]
        list_literal = "@as []" if not updated else ("[" + ", ".join(f"'{p}'" for p in updated) + "]")
        subprocess.run(
            [GSETTINGS_BIN, "set", CUSTOM_SCHEMA, "custom-keybindings", list_literal],
            check=True,
            timeout=2.0,
        )
        schema_path = f"{BINDING_SCHEMA_PREFIX}:{BINDING_PATH}"
        subprocess.run([GSETTINGS_BIN, "reset", schema_path, "name"], check=False, timeout=2.0)
        subprocess.run([GSETTINGS_BIN, "reset", schema_path, "command"], check=False, timeout=2.0)
        subprocess.run([GSETTINGS_BIN, "reset", schema_path, "binding"], check=False, timeout=2.0)
        return True, "Global shortcut removed."
    except Exception as exc:
        return False, f"Failed to unregister shortcut: {exc}"


class DictationIpcServer:
    """Listens on a private Unix domain socket so hotkey & single-instance launcher respond in <5ms."""

    def __init__(
        self,
        on_toggle: Callable[[], None],
        on_stop: Callable[[], None] | None = None,
        on_show: Callable[[], None] | None = None,
    ):
        self._on_toggle = on_toggle
        self._on_stop = on_stop or on_toggle
        self._on_show = on_show
        self._sock_path = ipc_socket_path()
        self._stop_event = threading.Event()
        self._server_sock: socket.socket | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if platform.system().lower() == "windows":
            return
        if self._thread is not None:
            return
        self._stop_event.clear()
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
                data = conn.recv(64).decode("utf-8", errors="ignore").strip().upper()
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
        try:
            if os.path.exists(self._sock_path):
                os.unlink(self._sock_path)
        except OSError:
            pass
        self._thread = None


def send_ipc_command(cmd: str = "TOGGLE", timeout_sec: float = 0.8) -> bool:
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
