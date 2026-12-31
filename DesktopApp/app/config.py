"""Persistent configuration and secure token storage for Virtual Mic DesktopApp."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import platform
import socket
import uuid

APP_NAME = "virtualmic-desktop"
KEYRING_SERVICE = "com.kovence.virtualmic.desktop"


def _config_dir() -> Path:
    system = platform.system().lower()
    if system == "windows":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        return base / "VirtualMic"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / "virtualmic"


CONFIG_DIR = _config_dir()
CONFIG_FILE = CONFIG_DIR / "config.json"


def default_device_name() -> str:
    host = socket.gethostname() or "Desktop"
    sys_name = "Ubuntu" if platform.system().lower() == "linux" else platform.system()
    return f"{host} ({sys_name})"[:60]


def current_platform_name() -> str:
    sys_name = platform.system().lower()
    if "windows" in sys_name:
        return "windows"
    if "darwin" in sys_name:
        return "macos"
    return "linux"


@dataclass
class AppConfig:
    server_url: str = "https://mic.millatsakib.com"
    device_id: str = field(default_factory=lambda: f"desk-{uuid.uuid4().hex[:16]}")
    device_name: str = field(default_factory=default_device_name)
    backend: str = "auto"  # "auto" | "pipewire" | "pulse" | "windows"
    windows_output_device: str = ""
    jitter_target_ms: int = 120
    gain_percent: int = 100
    noise_gate_enabled: bool = False
    noise_gate_threshold: float = 0.012
    minimize_to_tray: bool = True
    # Stored securely when keyring is available, otherwise inside 0600 config.json
    email: str = ""
    display_name: str = ""
    access_token: str = ""
    refresh_token: str = ""
    # Local Whisper speech-to-text & global dictation hotkey
    whisper_model: str = "base"
    whisper_language: str = "auto"  # "auto" | "en" | "bn" | "hi" | ...
    dictation_enabled: bool = False
    dictation_hotkey: str = "Ctrl+Alt+Space"
    dictation_input_mode: str = "auto"  # "auto" (phone if live else PC mic) | "phone" | "local"
    dictation_auto_paste: bool = True
    dictation_shift_paste: bool = False  # Ctrl+Shift+V for terminals
    dictation_restore_clipboard: bool = True
    dictation_realtime_mode: bool = True
    dictation_pause_ms: int = 650
    dictation_max_chunk_sec: float = 4.5


def _try_keyring_get(key: str) -> str | None:
    try:
        import keyring
        return keyring.get_password(KEYRING_SERVICE, key)
    except Exception:
        return None


_LAST_KEYRING_STATE: dict[str, str | None] = {
    "access_token": None,
    "refresh_token": None,
}


def _try_keyring_set(key: str, value: str) -> bool:
    if _LAST_KEYRING_STATE.get(key) == value:
        return True
    try:
        import keyring
        if value:
            keyring.set_password(KEYRING_SERVICE, key, value)
        else:
            try:
                keyring.delete_password(KEYRING_SERVICE, key)
            except Exception:
                pass
        _LAST_KEYRING_STATE[key] = value
        return True
    except Exception:
        return False


def load_config() -> AppConfig:
    cfg = AppConfig()
    if CONFIG_FILE.exists():
        try:
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if hasattr(cfg, k):
                        setattr(cfg, k, v)
        except Exception:
            pass

    if not cfg.access_token:
        tok = _try_keyring_get("access_token")
        if tok:
            cfg.access_token = tok
            _LAST_KEYRING_STATE["access_token"] = tok
    if not cfg.refresh_token:
        rtok = _try_keyring_get("refresh_token")
        if rtok:
            cfg.refresh_token = rtok
            _LAST_KEYRING_STATE["refresh_token"] = rtok

    return cfg


def save_config(cfg: AppConfig) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    data = asdict(cfg)

    access_in_keyring = _try_keyring_set("access_token", cfg.access_token)
    refresh_in_keyring = _try_keyring_set("refresh_token", cfg.refresh_token)
    if access_in_keyring:
        data["access_token"] = ""
    if refresh_in_keyring:
        data["refresh_token"] = ""

    tmp_path = CONFIG_FILE.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp_path, 0o600)
    except Exception:
        pass
    tmp_path.replace(CONFIG_FILE)
    try:
        os.chmod(CONFIG_FILE, 0o600)
    except Exception:
        pass
