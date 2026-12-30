"""Entry point for Virtual Mic Desktop App (single-instance safe, Ubuntu + Windows)."""

from __future__ import annotations

import ctypes
import platform
import signal
import sys

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication

from app.config import load_config
from app.ui.main_window import MainWindow
from app.ui.tray import create_app_icon
from app.whisper.hotkey import send_ipc_command


def main() -> int:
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

    app = QApplication(sys.argv)
    app.setApplicationName("Virtual Mic")
    if not is_windows:
        # Matches virtualmic.desktop on Wayland (app_id) while applicationName matches StartupWMClass on XWayland
        app.setDesktopFileName("virtualmic")
    app.setWindowIcon(create_app_icon())
    app.setQuitOnLastWindowClosed(False)

    cfg = load_config()
    window = MainWindow(cfg)

    def handle_sig(_signum, _frame):
        QTimer.singleShot(0, window._quit_app)

    signal.signal(signal.SIGINT, handle_sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, handle_sig)

    if start_minimized and cfg.access_token and cfg.refresh_token:
        window.hide()
    else:
        window.show()
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
