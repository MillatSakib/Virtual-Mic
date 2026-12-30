"""Compact frameless always-on-top floating dictation status pill (never steals keyboard focus)."""

from __future__ import annotations

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QProgressBar, QWidget


class DictationHud(QWidget):
    def __init__(self):
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus,
        )
        # Solid opaque pill avoids GNOME XWayland alpha XVisual fallback bugs
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setStyleSheet("background-color: #0F172A;")

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.pill = QFrame()
        self.pill.setMinimumWidth(220)
        self.pill.setStyleSheet(
            """
            QFrame {
                background-color: rgba(15, 23, 42, 235);
                border: 1px solid #334155;
                border-radius: 20px;
            }
            """
        )
        row = QHBoxLayout(self.pill)
        row.setContentsMargins(16, 8, 16, 8)
        row.setSpacing(10)

        self.dot = QLabel("●")
        self.dot.setStyleSheet("color: #22C55E; font-size: 16px; border: none; background: transparent;")

        self.lbl = QLabel("Listening...")
        self.lbl.setStyleSheet(
            "color: #F8FAFC; font-size: 13px; font-weight: 600; border: none; background: transparent;"
        )

        self.meter = QProgressBar()
        self.meter.setRange(0, 100)
        self.meter.setValue(0)
        self.meter.setTextVisible(False)
        self.meter.setFixedSize(70, 8)
        self.meter.setStyleSheet(
            """
            QProgressBar {
                background-color: #1E293B;
                border: none;
                border-radius: 4px;
            }
            QProgressBar::chunk {
                background-color: #22C55E;
                border-radius: 4px;
            }
            """
        )

        row.addWidget(self.dot)
        row.addWidget(self.lbl)
        row.addWidget(self.meter)
        outer.addWidget(self.pill)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)
        self._last_state = ""
        self._last_message = ""

    def show_state(self, state: str, message: str, level: float = 0.0) -> None:
        if state == "idle":
            self._last_state = "idle"
            self._last_message = ""
            self._hide_timer.stop()
            self.hide()
            return

        # Fast path: during listening, avoid CSS reparses — only update text/meter!
        if state == "listening" and state == self._last_state:
            self.meter.setValue(int(round(max(0.0, min(1.0, level)) * 100)))
            if message != self._last_message:
                self._last_message = message
                self.lbl.setText(message)
                self.adjustSize()
                self._reposition()
            return

        self._hide_timer.stop()
        self._last_state = state
        self._last_message = message
        if state == "listening":
            self.dot.setStyleSheet("color: #EF4444; font-size: 16px; border: none; background: transparent;")
            self.pill.setStyleSheet(
                "QFrame { background-color: rgba(15, 23, 42, 240); border: 1px solid #EF4444; border-radius: 20px; }"
            )
            self.meter.setVisible(True)
            self.meter.setValue(int(round(max(0.0, min(1.0, level)) * 100)))
        elif state == "transcribing":
            self.dot.setStyleSheet("color: #38BDF8; font-size: 16px; border: none; background: transparent;")
            self.pill.setStyleSheet(
                "QFrame { background-color: rgba(15, 23, 42, 240); border: 1px solid #38BDF8; border-radius: 20px; }"
            )
            self.meter.setVisible(False)
        elif state == "done":
            self.dot.setStyleSheet("color: #22C55E; font-size: 16px; border: none; background: transparent;")
            self.pill.setStyleSheet(
                "QFrame { background-color: rgba(15, 23, 42, 240); border: 1px solid #22C55E; border-radius: 20px; }"
            )
            self.meter.setVisible(False)
            self._hide_timer.start(2200)
        elif state == "error":
            self.dot.setStyleSheet("color: #F59E0B; font-size: 16px; border: none; background: transparent;")
            self.pill.setStyleSheet(
                "QFrame { background-color: rgba(15, 23, 42, 240); border: 1px solid #F59E0B; border-radius: 20px; }"
            )
            self.meter.setVisible(False)
            self._hide_timer.start(2800)

        self.lbl.setText(message)
        self.adjustSize()
        self._reposition()
        if not self.isVisible():
            self.show()

    def _reposition(self) -> None:
        screen = QApplication.primaryScreen()
        if not screen:
            return
        geo = screen.availableGeometry()
        self.setMaximumWidth(max(240, geo.width() - 32))
        x = geo.x() + max(0, (geo.width() - self.width()) // 2)
        y = geo.y() + min(42, max(8, geo.height() // 20))
        self.move(x, y)
