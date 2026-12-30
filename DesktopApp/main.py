"""Entry point for Virtual Mic Desktop App."""

from __future__ import annotations

import signal
import sys

from PyQt5.QtWidgets import QApplication

from app.config import load_config
from app.ui.main_window import MainWindow
from app.ui.tray import create_app_icon


def main() -> int:
    start_minimized = "--minimized" in sys.argv or "--tray" in sys.argv

    app = QApplication(sys.argv)
    app.setApplicationName("Virtual Mic")
    app.setApplicationDisplayName("Virtual Mic")
    # Matches virtualmic.desktop so Ubuntu Dock & Alt+Tab show the exact mobile app logo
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
