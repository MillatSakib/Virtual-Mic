"""Entry point for Virtual Mic Desktop App (single-instance safe, Ubuntu + Windows)."""

from __future__ import annotations

import ctypes
import os
import platform
import signal
import sys

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication

_QT_ARGV: list[str] = []

from app.config import load_config
from app.ui.main_window import MainWindow
from app.ui.tray import create_app_icon
from app.whisper.hotkey import send_ipc_command


def main() -> int:
    if "--toggle" in sys.argv:
        return 0 if send_ipc_command("TOGGLE", timeout_sec=1.0) else 1
    if "--stop" in sys.argv:
        return 0 if send_ipc_command("STOP", timeout_sec=1.0) else 1

    start_minimized = "--minimized" in sys.argv or "--tray" in sys.argv
    is_windows = platform.system().lower() == "windows"

    # Prevent duplicate instances (App Menu / Start Menu click focuses the running tray instance)
    if not start_minimized and send_ipc_command("SHOW", timeout_sec=0.5):
        return 0

    if is_windows:
        try:
            # Ensure Windows groups taskbar icon under Virtual Mic logo instead of python.exe
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "com.kovence.virtualmic.desktop"
            )
        except Exception:
            pass
    else:
        # Work around PyQt5 5.15.13 + PyInstaller XCB segfault in QXcbIntegration::wmClass()
        # (prevents calling QCoreApplication::arguments() on freed argv[0]) and sets WM_CLASS cleanly.
        os.environ.setdefault("RESOURCE_NAME", "Virtual Mic")

    global _QT_ARGV
    _QT_ARGV = list(sys.argv)
    app = QApplication(_QT_ARGV)
    # Fusion style prevents native GTK/system white popup backgrounds on dark QComboBox menus
    app.setStyle("Fusion")
    app.setApplicationName("Virtual Mic")
    if not is_windows:
        # Matches virtualmic.desktop on Wayland (app_id) while applicationName matches StartupWMClass on XWayland
        app.setDesktopFileName("virtualmic")
    app.setWindowIcon(create_app_icon())
    app.setQuitOnLastWindowClosed(False)

    cfg = load_config()
    window = MainWindow(cfg)

    shutdown_pending = False

    def handle_sig(_signum, _frame):
        nonlocal shutdown_pending
        shutdown_pending = True

    signal.signal(signal.SIGINT, handle_sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, handle_sig)

    # Periodic wakeup lets C++ Qt event loop process Python SIGTERM/SIGINT handlers
    # immediately instead of hanging until systemd sends SIGKILL (which orphans PipeWire nodes).
    sig_timer = QTimer()
    sig_timer.setInterval(250)

    def _poll_signal():
        if shutdown_pending:
            sig_timer.stop()
            window._quit_app()

    sig_timer.timeout.connect(_poll_signal)
    sig_timer.start()

    if start_minimized and cfg.access_token and cfg.refresh_token:
        window.hide()
    else:
        window.show()
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
