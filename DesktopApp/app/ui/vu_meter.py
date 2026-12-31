"""Smooth 60fps 48-bar centered studio waveform level meter matching the dark-studio UI."""

from __future__ import annotations

import math
import time

from PyQt5.QtCore import QRectF, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QSizePolicy, QWidget


class VuMeterWidget(QWidget):
    _BAR_COUNT = 48

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(48)
        self.setMinimumWidth(140)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self._target = 0.0
        self._display = 0.0
        self._peak = 0.0
        self._peak_hold_until = 0.0
        self._phase = 0.0
        self._muted = False
        self._bars = [0.0] * self._BAR_COUNT
        self._last_t = time.monotonic()

        self._timer = QTimer(self)
        self._timer.setInterval(16)  # ~60 fps ONLY while actively moving & visible
        self._timer.timeout.connect(self._step)

    def sizeHint(self) -> QSize:
        return QSize(360, 48)

    def minimumSizeHint(self) -> QSize:
        return QSize(140, 48)

    @property
    def display_level(self) -> float:
        return self._display

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        if self._muted:
            self._target = 0.0
        self.update()

    def set_level(self, level_0_to_1: float) -> None:
        if self._muted:
            self.reset()
            return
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
        elif not self.isVisible():
            self._display = 0.0
            self._peak = 0.0
            self._bars = [0.0] * self._BAR_COUNT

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

        rate = 20.0 if self._target > self._display else 7.2
        alpha = 1.0 - math.exp(-rate * dt)
        self._display += (self._target - self._display) * alpha
        if self._display < 0.002 and self._target < 0.002:
            self._display = 0.0

        if now >= self._peak_hold_until:
            self._peak = max(self._display, self._peak - 0.55 * dt)
        if self._peak < 0.002 and self._target < 0.002:
            self._peak = 0.0

        self._phase += dt * 9.5
        n = self._BAR_COUNT
        active = not self._muted and self._display > 0.004
        for i in range(n):
            if active:
                shape = math.sin((i / max(1, n - 1)) * math.pi)
                wave = 0.52 + 0.48 * math.sin(self._phase * 1.35 + i * 0.46)
                goal = min(1.0, self._display * (0.40 + 0.78 * shape) * wave)
            else:
                goal = 0.0
            self._bars[i] += (goal - self._bars[i]) * (0.48 if goal > self._bars[i] else 0.22)
            if self._bars[i] < 0.002:
                self._bars[i] = 0.0

        self.update()

        if self._target < 0.002 and self._display == 0.0 and self._peak == 0.0 and max(self._bars) == 0.0:
            self._timer.stop()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        w = float(self.width())
        h = float(self.height())
        radius = 8.0

        # Card inner frame matching HTML canvas box
        box = QPainterPath()
        box.addRoundedRect(0.5, 0.5, w - 1.0, h - 1.0, radius, radius)
        p.fillPath(box, QColor("#151c29"))
        p.setPen(QPen(QColor("#222e42"), 1.0))
        p.drawPath(box)

        # Subtle vertical grid guide lines (25%, 50%, 75%)
        p.setPen(QPen(QColor(36, 48, 69, 72), 1.0))
        for frac in (0.25, 0.50, 0.75):
            gx = w * frac
            p.drawLine(int(gx), 6, int(gx), int(h - 6))

        # Symmetric 48 centered rounded waveform bars
        pad_x = 10.0
        gap = 3.0
        avail_w = max(10.0, w - pad_x * 2.0)
        bar_w = max(2.0, (avail_w - gap * (self._BAR_COUNT - 1)) / self._BAR_COUNT)
        mid_y = h / 2.0
        max_bar_h = max(8.0, h - 16.0)

        p.setPen(Qt.NoPen)
        for i, val in enumerate(self._bars):
            bar_h = max(4.0, val * max_bar_h)
            x = pad_x + i * (bar_w + gap)
            y = mid_y - bar_h / 2.0
            r = min(bar_w / 2.0, 2.5)

            if self._muted or val < 0.04:
                col = QColor("#8fa0b8")
                col.setAlpha(64)
            elif val > 0.86:
                col = QColor("#ef4444")
                col.setAlpha(235)
            elif val > 0.65:
                col = QColor("#f59e0b")
                col.setAlpha(230)
            else:
                col = QColor("#22c55e" if i % 2 == 0 else "#3b82f6")
                col.setAlpha(220)

            p.setBrush(col)
            p.drawRoundedRect(QRectF(x, y, bar_w, bar_h), r, r)

        # Peak hold line when actively receiving audio
        if not self._muted and self._peak > 0.05:
            px = pad_x + min(1.0, self._peak) * avail_w
            p.setPen(QPen(QColor("#ef4444" if self._peak > 0.86 else "#22c55e"), 2.0))
            p.drawLine(int(px), 6, int(px), int(h - 6))

        p.end()
