"""Entry point for Virtual Mic Desktop App (single-instance safe)."""

from __future__ import annotations

import signal
import sys

from PyQt5.QtWidgets import QApplication

from app.config import load_config
from app.ui.main_window import MainWindow
from app.ui.tray import create_app_icon
from app.whisper.hotkey import send_ipc_command


def main() -> int:
    start_minimized = "--minimized" in sys.argv or "--tray" in sys.argv

    # Prevent duplicate instances (App Menu click simply brings the running tray instance forward)
    if not start_minimized and send_ipc_command("SHOW", timeout_sec=0.5):
        return 0

    app = QApplication(sys.argv)
    app.setApplicationName("Virtual Mic")
    # Matches virtualmic.desktop on Wayland (app_id) while applicationName matches StartupWMClass on XWayland
    app.setDesktopFileName("virtualmic")
    app.setWindowIcon(create_app_icon())
    app.setQuitOnLastWindowClosed(False)

    cfg = load_config()
    window = MainWindow(cfg)

    def handle_sig(_signum, _frame):
        window._quit_app()

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    if start_minimized and cfg.access_token and cfg.refresh_token:
        window.hide()
    else:
        window.show()
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
