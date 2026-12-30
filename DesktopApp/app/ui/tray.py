"""Cached system tray icon and brand logo loader (zero repeated disk I/O or D-Bus icon spam)."""

from __future__ import annotations

from pathlib import Path

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QAction, QMenu, QSystemTrayIcon

LOGO_PATH = Path(__file__).resolve().parent.parent / "assets" / "logo.png"

_BASE_LOGO_PIXMAP: QPixmap | None = None
_SCALED_CACHE: dict[int, QPixmap] = {}
_TRAY_ICON_CACHE: dict[str, QIcon] = {}
_APP_ICON_CACHE: QIcon | None = None

_STATUS_COLORS = {
    "muted": "#F59E0B",
    "live": "#22C55E",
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
    pix = load_logo_pixmap(256)
    if not pix.isNull():
        _APP_ICON_CACHE = QIcon(pix)
    else:
        _APP_ICON_CACHE = _build_status_icon("connected")
    return _APP_ICON_CACHE


def _build_status_icon(state_key: str) -> QIcon:
    if state_key in _TRAY_ICON_CACHE:
        return _TRAY_ICON_CACHE[state_key]

    color_hex = _STATUS_COLORS.get(state_key, "#64748B")
    base = load_logo_pixmap(64)
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)

    if not base.isNull():
        p.drawPixmap(0, 0, 64, 64, base)
        p.setBrush(QColor(color_hex))
        p.setPen(QPen(QColor("#0B1120"), 3))
        p.drawEllipse(42, 42, 20, 20)
    else:
        p.setBrush(QColor(color_hex))
        p.setPen(Qt.NoPen)
        p.drawEllipse(6, 6, 52, 52)
        p.setBrush(QColor("#0F172A"))
        p.drawRoundedRect(24, 15, 16, 24, 8, 8)
    p.end()

    icon = QIcon(pix)
    _TRAY_ICON_CACHE[state_key] = icon
    return icon


def create_mic_icon(status_color_hex: str = "#22C55E") -> QIcon:
    for key, val in _STATUS_COLORS.items():
        if val.lower() == status_color_hex.lower():
            return _build_status_icon(key)
    return _build_status_icon("connected")


class TrayController:
    def __init__(self, window, on_show, on_toggle_mute, on_quit, on_toggle_dictation=None):
        # Pre-warm all 4 tiny tray icons once at startup
        for k in _STATUS_COLORS:
            _build_status_icon(k)

        self.tray = QSystemTrayIcon(_build_status_icon("disconnected"), window)
        self.tray.setToolTip("Virtual Mic Desktop")

        menu = QMenu()
        show_action = QAction("Open Virtual Mic", menu)
        show_action.triggered.connect(on_show)
        menu.addAction(show_action)

        if on_toggle_dictation is not None:
            dictate_action = QAction("Start / Stop Whisper Dictation", menu)
            dictate_action.triggered.connect(on_toggle_dictation)
            menu.addAction(dictate_action)

        self.mute_action = QAction("Mute Mic Output", menu)
        self.mute_action.setCheckable(True)
        self.mute_action.triggered.connect(on_toggle_mute)
        menu.addAction(self.mute_action)

        menu.addSeparator()
        quit_action = QAction("Quit", menu)
        quit_action.triggered.connect(on_quit)
        menu.addAction(quit_action)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: on_show() if reason == QSystemTrayIcon.Trigger else None
        )

        self._last_state_key = "disconnected"
        self._last_tooltip = "Virtual Mic Desktop"
        self._last_muted = False

    def show(self) -> None:
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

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
            tooltip = "Virtual Mic — Connected (Idle)"
        else:
            state_key = "disconnected"
            tooltip = "Virtual Mic — Disconnected"

        # Dirty-state guard: NEVER emit redundant D-Bus StatusNotifierItem updates!
        if state_key != self._last_state_key:
            self._last_state_key = state_key
            self.tray.setIcon(_build_status_icon(state_key))
        if tooltip != self._last_tooltip:
            self._last_tooltip = tooltip
            self.tray.setToolTip(tooltip)
        if muted != self._last_muted:
            self._last_muted = muted
            self.mute_action.setChecked(muted)

    def hide(self) -> None:
        self.tray.hide()
