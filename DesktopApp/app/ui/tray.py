"""Ultra-light system tray controller.

On Linux/GNOME, uses InstantDBusTray (libdbus-1 StatusNotifierItem + com.canonical.dbusmenu
WITHOUT an `Activate` method) so Ubuntu's `ubuntu-appindicators` extension sets
`supportsActivation = false` and opens the dropdown menu in ~0 ms on LEFT-click instead of
Qt5 QSystemTrayIcon's hardcoded 400 ms double-click wait timer.

Falls back cleanly to QSystemTrayIcon on Windows or non-SNI Linux desktops.
"""

from __future__ import annotations

from pathlib import Path
import platform
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QAction, QMenu, QSystemTrayIcon


def _resolve_logo_path() -> Path:
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            cand = Path(meipass) / "app" / "assets" / "logo.png"
            if cand.exists():
                return cand
        exe_cand = Path(sys.executable).resolve().parent / "app" / "assets" / "logo.png"
        if exe_cand.exists():
            return exe_cand
    return Path(__file__).resolve().parent.parent / "assets" / "logo.png"


LOGO_PATH = _resolve_logo_path()
TRAY_ICON_DIR = Path.home() / ".local" / "share" / "virtualmic" / "tray-icons"

_BASE_LOGO_PIXMAP: QPixmap | None = None
_SCALED_CACHE: dict[int, QPixmap] = {}
_TRAY_ICON_CACHE: dict[str, QIcon] = {}
_TRAY_PNG_CACHE: dict[str, str] = {}
_APP_ICON_CACHE: QIcon | None = None

_STATUS_COLORS = {
    "muted": "#F59E0B",
    "live": "#10B981",
    "connected": "#3B82F6",
    "disconnected": "#64748B",
}


def load_logo_pixmap(size: int = 64) -> QPixmap:
    global _BASE_LOGO_PIXMAP
    if size in _SCALED_CACHE:
        return _SCALED_CACHE[size]
    if _BASE_LOGO_PIXMAP is None and LOGO_PATH.exists():
        pix = QPixmap(str(LOGO_PATH))
        _BASE_LOGO_PIXMAP = pix if not pix.isNull() else QPixmap()
    if _BASE_LOGO_PIXMAP is None or _BASE_LOGO_PIXMAP.isNull():
        return QPixmap()
    scaled = _BASE_LOGO_PIXMAP.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    _SCALED_CACHE[size] = scaled
    return scaled


def create_app_icon() -> QIcon:
    global _APP_ICON_CACHE
    if _APP_ICON_CACHE is not None:
        return _APP_ICON_CACHE
    icon = QIcon()
    for sz in (16, 24, 32, 48, 64, 128, 256):
        pix = load_logo_pixmap(sz)
        if not pix.isNull():
            icon.addPixmap(pix)
    _APP_ICON_CACHE = icon if not icon.isNull() else _build_status_icon("connected")
    return _APP_ICON_CACHE


def _build_status_pixmap(state_key: str, sz: int = 24) -> QPixmap:
    color_hex = _STATUS_COLORS.get(state_key, "#64748B")
    base = load_logo_pixmap(sz)
    pix = QPixmap(sz, sz)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)

    if not base.isNull():
        p.drawPixmap(0, 0, sz, sz, base)
        p.setBrush(QColor(color_hex))
        p.setPen(QPen(QColor("#060A13"), 1.5))
        p.drawEllipse(15, 15, 8, 8)
    else:
        p.setBrush(QColor(color_hex))
        p.setPen(Qt.NoPen)
        p.drawEllipse(2, 2, sz - 4, sz - 4)
    p.end()
    return pix


def _build_status_icon(state_key: str) -> QIcon:
    if state_key in _TRAY_ICON_CACHE:
        return _TRAY_ICON_CACHE[state_key]
    icon = QIcon(_build_status_pixmap(state_key, 24))
    _TRAY_ICON_CACHE[state_key] = icon
    return icon


def _ensure_tray_icon_files() -> dict[str, str]:
    """Write 4 tiny 24x24 PNG icons once so SNI uses IconThemePath/IconName (~390B vs 25KB D-Bus)."""
    if len(_TRAY_PNG_CACHE) == len(_STATUS_COLORS):
        return _TRAY_PNG_CACHE
    TRAY_ICON_DIR.mkdir(parents=True, exist_ok=True)
    for key in _STATUS_COLORS:
        name = f"virtualmic-tray-{key}"
        out = TRAY_ICON_DIR / f"{name}.png"
        if not out.exists():
            _build_status_pixmap(key, 24).save(str(out), "PNG")
        _TRAY_PNG_CACHE[key] = name
    return _TRAY_PNG_CACHE


def create_mic_icon(status_color_hex: str = "#10B981") -> QIcon:
    for key, val in _STATUS_COLORS.items():
        if val.lower() == status_color_hex.lower():
            return _build_status_icon(key)
    return _build_status_icon("connected")


class TrayController:
    def __init__(self, window, on_show, on_toggle_mute, on_quit, on_toggle_dictation=None):
        for k in _STATUS_COLORS:
            _build_status_icon(k)

        self._dbus_tray = None
        self._qt_tray: QSystemTrayIcon | None = None
        self._qt_mute_action: QAction | None = None

        if "linux" in platform.system().lower():
            try:
                from .dbus_tray import InstantDBusTray

                icon_names = _ensure_tray_icon_files()
                self._dbus_tray = InstantDBusTray(
                    icon_dir=str(TRAY_ICON_DIR),
                    icon_names=icon_names,
                    on_show=on_show,
                    on_toggle_mute=on_toggle_mute,
                    on_quit=on_quit,
                    on_toggle_dictation=on_toggle_dictation,
                )
                self.tray = self._dbus_tray
            except Exception as exc:
                print(f"[tray] InstantDBusTray unavailable ({exc}), falling back to QSystemTrayIcon")
                self._dbus_tray = None

        if self._dbus_tray is None:
            qt_tray = QSystemTrayIcon(_build_status_icon("disconnected"), window)
            qt_tray.setToolTip("Virtual Mic")

            menu = QMenu()
            show_action = QAction("Open Virtual Mic", menu)
            show_action.triggered.connect(on_show)
            menu.addAction(show_action)

            if on_toggle_dictation is not None:
                dictate_action = QAction("Toggle Whisper Dictation", menu)
                dictate_action.triggered.connect(on_toggle_dictation)
                menu.addAction(dictate_action)

            mute_action = QAction("Mute Output", menu)
            mute_action.setCheckable(True)
            mute_action.triggered.connect(on_toggle_mute)
            menu.addAction(mute_action)

            menu.addSeparator()
            quit_action = QAction("Quit", menu)
            quit_action.triggered.connect(on_quit)
            menu.addAction(quit_action)
            menu.ensurePolished()

            qt_tray.setContextMenu(menu)
            qt_tray.activated.connect(
                lambda reason: on_show() if reason == QSystemTrayIcon.Trigger else None
            )
            self._qt_tray = qt_tray
            self._qt_mute_action = mute_action
            self.tray = qt_tray

        self._last_state_key = "disconnected"
        self._last_tooltip = "Virtual Mic"
        self._last_muted = False

    def show(self) -> None:
        if self._dbus_tray is not None:
            self._dbus_tray.show()
            return
        if self._qt_tray is not None and QSystemTrayIcon.isSystemTrayAvailable():
            self._qt_tray.show()

    def set_state(self, connected: bool, streaming: bool, muted: bool, publisher_name: str = "") -> None:
        if muted:
            state_key = "muted"
            tooltip = "Virtual Mic — Muted"
        elif streaming:
            state_key = "live"
            src = f" from {publisher_name}" if publisher_name else ""
            tooltip = f"Virtual Mic — LIVE{src}"
        elif connected:
            state_key = "connected"
            tooltip = "Virtual Mic — Connected"
        else:
            state_key = "disconnected"
            tooltip = "Virtual Mic — Offline"

        if self._dbus_tray is not None:
            if state_key != self._last_state_key:
                self._last_state_key = state_key
                self._dbus_tray.set_icon_state(state_key)
            if tooltip != self._last_tooltip:
                self._last_tooltip = tooltip
                self._dbus_tray.set_title(tooltip)
            if muted != self._last_muted:
                self._last_muted = muted
                self._dbus_tray.set_muted(muted)
            return

        if state_key != self._last_state_key:
            self._last_state_key = state_key
            self._qt_tray.setIcon(_build_status_icon(state_key))
        if tooltip != self._last_tooltip:
            self._last_tooltip = tooltip
            self._qt_tray.setToolTip(tooltip)
        if muted != self._last_muted:
            self._last_muted = muted
            self._qt_mute_action.setChecked(muted)

    def hide(self) -> None:
        if self._dbus_tray is not None:
            self._dbus_tray.hide()
        if self._qt_tray is not None:
            self._qt_tray.hide()
