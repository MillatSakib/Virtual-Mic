"""Custom dark-studio PyQt5 widgets: Argon neon glow card, toggle switch, pulsing dot, vector icons & toast."""

from __future__ import annotations

import math
import time

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QFont,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

# Exact semantic dark-studio palette matching the HTML/CSS design reference
PALETTE = {
    "background": "#0b0f17",
    "content": "#0f1520",
    "card": "#151c29",
    "sidebar": "#111824",
    "border": "#243045",
    "card_border": "#222e42",
    "foreground": "#e6edf7",
    "muted": "#8fa0b8",
    "placeholder": "#64748b",
    "primary": "#3b82f6",
    "secondary": "#1e293b",
    "accent": "#38bdf8",
    "link": "#38bdf8",
    "success": "#22c55e",
    "warning": "#f59e0b",
    "error": "#ef4444",
}


def render_vector_icon(kind: str, color: str = "#8fa0b8", size: int = 16) -> QPixmap:
    """Render crisp SVG-style vector icons with QPainter (zero font/emoji dependency on Linux & Windows)."""
    dpr = 2
    px = size * dpr
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(dpr, dpr)

    s = float(size)
    c = QColor(color)
    pen = QPen(c, max(1.4, s * 0.115), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    if kind == "mic":
        p.drawRoundedRect(QRectF(s * 0.36, s * 0.10, s * 0.28, s * 0.46), s * 0.14, s * 0.14)
        p.drawArc(QRectF(s * 0.21, s * 0.22, s * 0.58, s * 0.50), 180 * 16, 180 * 16)
        p.drawLine(QPointF(s * 0.50, s * 0.72), QPointF(s * 0.50, s * 0.90))
        p.drawLine(QPointF(s * 0.34, s * 0.90), QPointF(s * 0.66, s * 0.90))
    elif kind == "mic_off":
        p.drawLine(QPointF(s * 0.14, s * 0.14), QPointF(s * 0.86, s * 0.86))
        p.drawRoundedRect(QRectF(s * 0.37, s * 0.12, s * 0.26, s * 0.40), s * 0.13, s * 0.13)
        p.drawArc(QRectF(s * 0.22, s * 0.24, s * 0.56, s * 0.48), 205 * 16, 145 * 16)
        p.drawLine(QPointF(s * 0.50, s * 0.72), QPointF(s * 0.50, s * 0.89))
    elif kind == "phone":
        p.drawRoundedRect(QRectF(s * 0.26, s * 0.10, s * 0.48, s * 0.80), s * 0.09, s * 0.09)
        p.setBrush(c)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(s * 0.50, s * 0.76), s * 0.055, s * 0.055)
    elif kind == "monitor":
        p.drawRoundedRect(QRectF(s * 0.11, s * 0.16, s * 0.78, s * 0.52), s * 0.08, s * 0.08)
        p.drawLine(QPointF(s * 0.50, s * 0.68), QPointF(s * 0.50, s * 0.84))
        p.drawLine(QPointF(s * 0.31, s * 0.84), QPointF(s * 0.69, s * 0.84))
    elif kind == "chat":
        path = QPainterPath()
        path.moveTo(s * 0.16, s * 0.20)
        path.lineTo(s * 0.84, s * 0.20)
        path.quadTo(s * 0.90, s * 0.20, s * 0.90, s * 0.27)
        path.lineTo(s * 0.90, s * 0.63)
        path.quadTo(s * 0.90, s * 0.70, s * 0.84, s * 0.70)
        path.lineTo(s * 0.36, s * 0.70)
        path.lineTo(s * 0.14, s * 0.86)
        path.lineTo(s * 0.14, s * 0.27)
        path.quadTo(s * 0.14, s * 0.20, s * 0.16, s * 0.20)
        p.drawPath(path)
    elif kind == "logout":
        p.drawLine(QPointF(s * 0.38, s * 0.18), QPointF(s * 0.18, s * 0.18))
        p.drawLine(QPointF(s * 0.18, s * 0.18), QPointF(s * 0.18, s * 0.82))
        p.drawLine(QPointF(s * 0.18, s * 0.82), QPointF(s * 0.38, s * 0.82))
        p.drawLine(QPointF(s * 0.42, s * 0.50), QPointF(s * 0.84, s * 0.50))
        p.drawLine(QPointF(s * 0.66, s * 0.32), QPointF(s * 0.84, s * 0.50))
        p.drawLine(QPointF(s * 0.66, s * 0.68), QPointF(s * 0.84, s * 0.50))
    elif kind == "copy":
        p.drawRoundedRect(QRectF(s * 0.35, s * 0.35, s * 0.50, s * 0.50), s * 0.08, s * 0.08)
        p.drawLine(QPointF(s * 0.62, s * 0.20), QPointF(s * 0.25, s * 0.20))
        p.drawLine(QPointF(s * 0.20, s * 0.25), QPointF(s * 0.20, s * 0.62))
    elif kind == "chevron_down":
        p.drawLine(QPointF(s * 0.24, s * 0.38), QPointF(s * 0.50, s * 0.64))
        p.drawLine(QPointF(s * 0.50, s * 0.64), QPointF(s * 0.76, s * 0.38))
    elif kind == "chevron_right":
        p.drawLine(QPointF(s * 0.38, s * 0.24), QPointF(s * 0.64, s * 0.50))
        p.drawLine(QPointF(s * 0.64, s * 0.50), QPointF(s * 0.38, s * 0.76))

    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


class PulsingDot(QWidget):
    """Tiny circular status dot with optional soft expanding halo pulse (zero CPU when idle)."""

    def __init__(self, color: str = "#22c55e", pulsing: bool = False, size: int = 12, parent=None):
        super().__init__(parent)
        self._color = QColor(color)
        self._pulsing = pulsing
        self._phase = 0.0
        self._last_t = time.monotonic()
        self.setFixedSize(size, size)

        self._timer = QTimer(self)
        self._timer.setInterval(33)  # ~30 fps
        self._timer.timeout.connect(self._tick)
        if pulsing:
            self._timer.start()

    def set_state(self, color: str, pulsing: bool) -> None:
        self._color = QColor(color)
        self._pulsing = bool(pulsing)
        if self._pulsing and self.isVisible():
            if not self._timer.isActive():
                self._last_t = time.monotonic()
                self._timer.start()
        else:
            self._timer.stop()
            self._phase = 0.0
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._pulsing and not self._timer.isActive():
            self._last_t = time.monotonic()
            self._timer.start()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def _tick(self) -> None:
        if not self.isVisible() or not self._pulsing:
            self._timer.stop()
            return
        now = time.monotonic()
        dt = min(0.08, max(0.001, now - self._last_t))
        self._last_t = now
        self._phase = (self._phase + dt * 0.52) % 1.0
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        core_r = min(self.width(), self.height()) * 0.28

        if self._pulsing:
            wave = 0.5 - 0.5 * math.cos(self._phase * 2.0 * math.pi)
            ring_r = core_r * (1.0 + 0.95 * wave)
            halo = QColor(self._color)
            halo.setAlphaF(max(0.0, 0.52 * (1.0 - wave)))
            p.setPen(Qt.NoPen)
            p.setBrush(halo)
            p.drawEllipse(QPointF(cx, cy), ring_r, ring_r)

        p.setPen(Qt.NoPen)
        p.setBrush(self._color)
        p.drawEllipse(QPointF(cx, cy), core_r, core_r)
        p.end()


class ToggleSwitch(QWidget):
    """Smooth animated pill toggle switch matching the dark-studio HTML reference."""

    toggled = pyqtSignal(bool)

    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self._checked = bool(checked)
        self._pos = 1.0 if self._checked else 0.0
        self._last_t = time.monotonic()
        self.setFixedSize(40, 22)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._step)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool, emit_signal: bool = False) -> None:
        val = bool(checked)
        if val == self._checked:
            return
        self._checked = val
        if self.isVisible():
            self._last_t = time.monotonic()
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._pos = 1.0 if val else 0.0
            self.update()
        if emit_signal:
            self.toggled.emit(self._checked)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.isEnabled():
            self.setChecked(not self._checked, emit_signal=True)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter) and self.isEnabled():
            self.setChecked(not self._checked, emit_signal=True)
            return
        super().keyPressEvent(event)

    def _step(self) -> None:
        now = time.monotonic()
        dt = min(0.05, max(0.001, now - self._last_t))
        self._last_t = now
        target = 1.0 if self._checked else 0.0
        alpha = 1.0 - math.exp(-18.0 * dt)
        self._pos += (target - self._pos) * alpha
        if abs(target - self._pos) < 0.01:
            self._pos = target
            self._timer.stop()
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = float(self.width()), float(self.height())
        r = h / 2.0

        off_c = QColor("#2a364b")
        on_c = QColor(PALETTE["primary"])
        t = self._pos
        bg = QColor(
            int(off_c.red() + (on_c.red() - off_c.red()) * t),
            int(off_c.green() + (on_c.green() - off_c.green()) * t),
            int(off_c.blue() + (on_c.blue() - off_c.blue()) * t),
        )
        if not self.isEnabled():
            bg.setAlpha(120)

        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(QRectF(0.0, 0.0, w, h), r, r)

        knob_d = h - 6.0
        x = 3.0 + (w - knob_d - 6.0) * t
        p.setBrush(QColor("#f1f5f9"))
        p.drawEllipse(QRectF(x, 3.0, knob_d, knob_d))
        p.end()


class ArgonGlowCard(QWidget):
    """
    Signature LIVE device card with a slim spinning multi-color neon "Argon" border,
    counter-rotating specular shimmer, and layered soft outer bloom halo.
    Zero CPU overhead when not live or when hidden in the system tray.
    """

    def __init__(self, is_live: bool = False, parent=None):
        super().__init__(parent)
        self._is_live = bool(is_live)
        self._angle = 0.0
        self._last_t = time.monotonic()
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        # Generous outer margin lets the soft shadow-type neon bloom fade to 0 alpha with zero clipping
        pad = 16 if self._is_live else 0
        self._outer_pad = pad

        self.inner = QWidget(self)
        self.inner.setStyleSheet("background: transparent;")
        self.content_layout = QHBoxLayout(self.inner)
        self.content_layout.setContentsMargins(13, 10, 13, 10)
        self.content_layout.setSpacing(10)

        root = QVBoxLayout(self)
        root.setContentsMargins(pad + 2, pad + 2, pad + 2, pad + 2)
        root.setSpacing(0)
        root.addWidget(self.inner)

        self._timer = QTimer(self)
        self._timer.setInterval(33)  # ~30 fps smooth neon spin
        self._timer.timeout.connect(self._tick)
        if self._is_live:
            self._timer.start()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._is_live and not self._timer.isActive():
            self._last_t = time.monotonic()
            self._timer.start()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def _tick(self) -> None:
        if not self.isVisible() or not self._is_live:
            self._timer.stop()
            return
        now = time.monotonic()
        dt = min(0.08, max(0.001, now - self._last_t))
        self._last_t = now
        self._angle = (self._angle + dt * 112.0) % 360.0
        self.update()

    def _build_argon_gradient(self, rect: QRectF, angle_deg: float, alpha: int = 255) -> QConicalGradient:
        g = QConicalGradient(rect.center(), -angle_deg)
        stops = [
            (0.00, "#00f5d4"),
            (0.05, "#e0f2fe"),
            (0.16, "#00ff88"),
            (0.30, "#22d3ee"),
            (0.44, "#3b82f6"),
            (0.58, "#a855f7"),
            (0.73, "#f43f8e"),
            (0.85, "#ff7a18"),
            (0.94, "#38bdf8"),
            (1.00, "#00f5d4"),
        ]
        for pos, hex_c in stops:
            col = QColor(hex_c)
            col.setAlpha(alpha)
            g.setColorAt(pos, col)
        return g

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        if not self._is_live:
            r = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)
            path = QPainterPath()
            path.addRoundedRect(r, 11.0, 11.0)
            p.fillPath(path, QColor(PALETTE["content"]))
            p.setPen(QPen(QColor(PALETTE["border"]), 1.0))
            p.drawPath(path)
            p.end()
            return

        pad = float(self._outer_pad)
        card_rect = QRectF(pad + 0.5, pad + 0.5, self.width() - 2 * pad - 1.0, self.height() - 2 * pad - 1.0)
        card_radius = 12.0

        # 1. Soft balanced shadow-type neon outer bloom (7 smooth quadratic falloff rings — zero hard edge)
        pulse = 0.84 + 0.16 * math.sin(math.radians(self._angle * 1.5))

        # Subtle ambient emerald/cyan halo shadow (balanced between subtle & reference glow)
        for expand, pen_w, base_alpha, hex_c in (
            (10.5, 10.0, 14, "#0ea5e9"),
            (7.5, 8.0, 22, "#10b981"),
        ):
            amb_r = card_rect.adjusted(-expand, -expand, expand, expand)
            ac = QColor(hex_c)
            ac.setAlpha(int(base_alpha * pulse))
            p.setPen(QPen(ac, pen_w))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(amb_r, card_radius + expand * 0.72, card_radius + expand * 0.72)

        # Multi-color spinning neon aura fading smoothly outward
        for expand, pen_w, base_alpha in (
            (10.5, 8.5, 12),
            (8.2, 7.0, 20),
            (6.2, 5.8, 30),
            (4.4, 4.8, 44),
            (2.9, 3.8, 62),
            (1.7, 2.8, 82),
            (0.8, 2.0, 106),
        ):
            halo_r = card_rect.adjusted(-expand, -expand, expand, expand)
            grad = self._build_argon_gradient(card_rect, self._angle, int(base_alpha * pulse))
            p.setPen(QPen(QBrush(grad), pen_w))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(halo_r, card_radius + expand * 0.7, card_radius + expand * 0.7)

        # 2. Inner dark studio fill (subtle cyan-tinted card matching HTML var(--card) 96% + #00f5d4 4%)
        inner_path = QPainterPath()
        inner_path.addRoundedRect(card_rect.adjusted(1.5, 1.5, -1.5, -1.5), card_radius - 1.5, card_radius - 1.5)
        p.fillPath(inner_path, QColor("#14212c"))

        # Subtle inner cyan rim glow
        p.setPen(QPen(QColor(0, 245, 212, 42), 2.8))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(card_rect.adjusted(2.5, 2.5, -2.5, -2.5), card_radius - 2.0, card_radius - 2.0)

        # 3. Razor-sharp 1.8px rotating rainbow Argon border
        border_grad = self._build_argon_gradient(card_rect, self._angle, 255)
        p.setPen(QPen(QBrush(border_grad), 1.9))
        p.drawRoundedRect(card_rect.adjusted(0.6, 0.6, -0.6, -0.6), card_radius, card_radius)

        # 4. Counter-rotating liquid neon specular shimmer arc
        shimmer = QConicalGradient(card_rect.center(), self._angle * 1.25 + 180.0)
        shimmer.setColorAt(0.00, QColor(255, 255, 255, 0))
        shimmer.setColorAt(0.70, QColor(255, 255, 255, 0))
        shimmer.setColorAt(0.81, QColor(56, 189, 248, 120))
        shimmer.setColorAt(0.91, QColor(236, 72, 153, 195))
        shimmer.setColorAt(0.97, QColor(255, 255, 255, 240))
        shimmer.setColorAt(1.00, QColor(255, 255, 255, 0))
        p.setPen(QPen(QBrush(shimmer), 1.6))
        p.drawRoundedRect(card_rect.adjusted(0.6, 0.6, -0.6, -0.6), card_radius, card_radius)

        p.end()


class AvatarBadge(QLabel):
    """Compact circular user-initial badge."""

    def __init__(self, letter: str = "U", size: int = 24, parent=None):
        super().__init__(letter[:1].upper() if letter else "U", parent)
        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet(
            f"background-color: rgba(59, 130, 246, 0.18);"
            f"color: {PALETTE['primary']};"
            f"border-radius: {size // 2}px;"
            f"font-size: 11px; font-weight: 700;"
        )


class ToastBanner(QFrame):
    """Floating bottom-right toast banner for lightweight feedback (copy, mute, block, etc.)."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("ToastBanner")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.hide()

        layout = QHBoxLayout(self)
        layout.setContentsMargins(13, 8, 13, 8)
        layout.setSpacing(8)

        self._dot = QLabel("●")
        self._dot.setStyleSheet(f"color: {PALETTE['primary']}; font-size: 10px; background: transparent;")
        self._lbl = QLabel("")
        self._lbl.setStyleSheet(
            f"color: {PALETTE['foreground']}; font-size: 12px; font-weight: 600; background: transparent;"
        )
        layout.addWidget(self._dot)
        layout.addWidget(self._lbl)

        self.setStyleSheet(
            f"QFrame#ToastBanner {{"
            f"  background-color: {PALETTE['card']};"
            f"  border: 1px solid {PALETTE['border']};"
            f"  border-radius: 10px;"
            f"}}"
        )

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(2400)
        self._timer.timeout.connect(self.hide)

    def show_message(self, message: str, dot_color: str | None = None) -> None:
        self._dot.setStyleSheet(
            f"color: {dot_color or PALETTE['primary']}; font-size: 10px; background: transparent;"
        )
        self._lbl.setText(message)
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()
        self._timer.start()

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self.move(
            max(12, parent.width() - self.width() - 18),
            max(12, parent.height() - self.height() - 18),
        )
