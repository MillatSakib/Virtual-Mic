"""Smooth 60fps studio VU level meter widget with dB gradient, peak-hold needle, and zero idle CPU."""

from __future__ import annotations

import time

from PyQt5.QtCore import QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QSizePolicy, QWidget


class VuMeterWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(22)
        self.setMinimumWidth(140)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self._target = 0.0
        self._display = 0.0
        self._peak = 0.0
        self._peak_hold_until = 0.0
        self._last_t = time.monotonic()

        self._timer = QTimer(self)
        self._timer.setInterval(16)  # ~60 fps ONLY while actively moving & visible
        self._timer.timeout.connect(self._step)

        self._font = QFont("Inter", 9)
        self._font.setBold(True)

    def sizeHint(self) -> QSize:
        return QSize(240, 22)

    def minimumSizeHint(self) -> QSize:
        return QSize(140, 22)

    def set_level(self, level_0_to_1: float) -> None:
        val = max(0.0, min(1.0, float(level_0_to_1)))
        self._target = val
        now = time.monotonic()
        if val >= self._peak:
            self._peak = val
            self._peak_hold_until = now + 0.65

        if self.isVisible() and not self._timer.isActive():
            if val > 0.004 or self._display > 0.004 or self._peak > 0.004:
                self._last_t = now
                self._timer.start()

    def reset(self) -> None:
        self._target = 0.0
        if self.isVisible() and not self._timer.isActive() and (self._display > 0.004 or self._peak > 0.004):
            self._last_t = time.monotonic()
            self._timer.start()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if (self._target > 0.004 or self._display > 0.004 or self._peak > 0.004) and not self._timer.isActive():
            self._last_t = time.monotonic()
            self._timer.start()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def _step(self) -> None:
        if not self.isVisible():
            self._timer.stop()
            return

        now = time.monotonic()
        dt = min(0.05, max(0.001, now - self._last_t))
        self._last_t = now

        # Fast responsive attack, silky smooth exponential release
        rate = 22.0 if self._target > self._display else 6.8
        alpha = 1.0 - pow(2.718281828, -rate * dt)
        self._display += (self._target - self._display) * alpha

        if self._display < 0.002 and self._target < 0.002:
            self._display = 0.0

        # Peak-hold needle glides down gently after hold period
        if now >= self._peak_hold_until:
            self._peak = max(self._display, self._peak - 0.55 * dt)
        if self._peak < 0.002 and self._target < 0.002:
            self._peak = 0.0

        self.update()

        if self._target < 0.002 and self._display == 0.0 and self._peak == 0.0:
            self._timer.stop()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        w = self.width()
        h = self.height()
        radius = 8.0

        # Track background
        track = QPainterPath()
        track.addRoundedRect(0.5, 0.5, w - 1.0, h - 1.0, radius, radius)
        p.fillPath(track, QColor("#131C30"))
        p.setPen(QPen(QColor("#1E2B45"), 1.0))
        p.drawPath(track)

        # Active smoothed level fill with studio gradient
        fill_w = max(0.0, (w - 4.0) * self._display)
        if fill_w >= 2.0:
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(2.0, 2.0, w - 4.0, h - 4.0, radius - 1.5, radius - 1.5)
            p.setClipPath(clip)

            grad = QLinearGradient(2.0, 0.0, w - 2.0, 0.0)
            grad.setColorAt(0.0, QColor("#10B981"))   # emerald
            grad.setColorAt(0.58, QColor("#38BDF8"))  # cyan
            grad.setColorAt(0.82, QColor("#F59E0B"))  # amber
            grad.setColorAt(1.0, QColor("#EF4444"))   # peak red

            bar = QPainterPath()
            bar.addRoundedRect(2.0, 2.0, fill_w, h - 4.0, radius - 1.5, radius - 1.5)
            p.fillPath(bar, grad)
            p.restore()

        # Subtle studio dB scale ticks
        p.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
        for frac in (0.25, 0.50, 0.72, 0.88):
            tx = 2.0 + (w - 4.0) * frac
            p.drawLine(int(tx), 3, int(tx), h - 3)

        # Crisp peak-hold indicator needle
        if self._peak > 0.02:
            px = min(w - 4.0, max(3.0, 2.0 + (w - 4.0) * self._peak))
            p.setPen(QPen(QColor(248, 250, 252, 220), 2.0))
            p.drawLine(int(px), 3, int(px), h - 3)

        # Clean centered readout label
        pct = int(round(self._display * 100))
        label = f"Mic Level: {pct}%" if pct > 0 else "Mic Level: Idle"
        p.setFont(self._font)
        p.setPen(QColor("#F8FAFC") if pct > 40 else QColor("#CBD5E1"))
        p.drawText(self.rect(), Qt.AlignCenter, label)
        p.end()
