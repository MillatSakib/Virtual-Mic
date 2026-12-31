"""Modern responsive dark-studio PyQt5 GUI for Virtual Mic Desktop (Ubuntu-first, Windows-ready)."""

from __future__ import annotations

from datetime import datetime
import math
import platform
import threading

from PyQt5.QtCore import QEvent, QObject, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QKeySequence, QPalette
from PyQt5.QtWidgets import (
    QApplication,
    QBoxLayout,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..audio_backend.windows_wasapi import WindowsWasapiBackend
from ..auth_client import AuthClient, AuthError
from ..config import AppConfig, save_config
from ..receiver_engine import ReceiverEngine, ReceiverSnapshot
from ..whisper.dictation_controller import DictationController
from ..whisper.hotkey import (
    DictationIpcServer,
    WindowsHotkeyManager,
    register_global_hotkey,
    unregister_global_hotkey,
)
from ..whisper.model_manager import (
    delete_model,
    download_model,
    is_model_downloaded,
    list_models_status,
)
from .dictation_hud import DictationHud
from .studio_widgets import (
    PALETTE,
    ArgonGlowCard,
    AvatarBadge,
    PulsingDot,
    ToastBanner,
    ToggleSwitch,
    render_vector_icon,
)
from .tray import TrayController, create_app_icon, load_logo_pixmap
from .vu_meter import VuMeterWidget

DARK_STYLESHEET = f"""
QWidget {{
    background-color: {PALETTE['background']};
    color: {PALETTE['foreground']};
    font-family: "Inter", "Segoe UI", "Ubuntu", -apple-system, sans-serif;
    font-size: 13px;
}}
QWidget#ContentRoot {{
    background-color: {PALETTE['content']};
}}
QFrame#HeaderBar {{
    background-color: {PALETTE['card']};
    border: none;
    border-bottom: 1px solid {PALETTE['border']};
}}
QFrame#NavContainer {{
    background-color: {PALETTE['content']};
    border: 1px solid {PALETTE['border']};
    border-radius: 11px;
}}
QFrame#AccountPill {{
    background-color: {PALETTE['content']};
    border: 1px solid {PALETTE['border']};
    border-radius: 17px;
}}
QFrame#Card {{
    background-color: {PALETTE['card']};
    border: 1px solid {PALETTE['card_border']};
    border-radius: 13px;
}}
QFrame#SubCard {{
    background-color: {PALETTE['content']};
    border: 1px solid {PALETTE['border']};
    border-radius: 11px;
}}
QFrame#LogHeader {{
    background-color: {PALETTE['sidebar']};
    border: none;
    border-bottom: 1px solid {PALETTE['border']};
    border-top-left-radius: 12px;
    border-top-right-radius: 12px;
}}
QFrame#MetricCard {{
    background-color: {PALETTE['content']};
    border: 1px solid {PALETTE['border']};
    border-radius: 10px;
}}
QFrame#MetricCardWarn {{
    background-color: rgba(245, 158, 11, 0.08);
    border: 1px solid rgba(245, 158, 11, 0.38);
    border-radius: 10px;
}}
QFrame#FormatChip {{
    background-color: {PALETTE['content']};
    border: 1px solid {PALETTE['border']};
    border-radius: 8px;
}}
QFrame#Divider {{
    background-color: {PALETTE['border']};
    border: none;
    max-height: 1px;
    min-height: 1px;
}}
QLabel {{
    background: transparent;
    border: none;
}}
QLineEdit, QComboBox, QKeySequenceEdit {{
    background-color: {PALETTE['content']};
    border: 1px solid {PALETTE['border']};
    border-radius: 8px;
    padding: 7px 11px;
    color: {PALETTE['foreground']};
    font-size: 12px;
}}
QLineEdit:focus, QComboBox:focus, QKeySequenceEdit:focus {{
    border: 1px solid {PALETTE['primary']};
}}
QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    border: none;
    width: 26px;
    background: transparent;
}}
QComboBoxPrivateContainer {{
    background-color: {PALETTE['card']};
    border: 1px solid {PALETTE['border']};
    border-radius: 8px;
}}
QComboBox QAbstractItemView,
QComboBox QListView {{
    background-color: {PALETTE['card']};
    color: {PALETTE['foreground']};
    border: 1px solid {PALETTE['border']};
    border-radius: 8px;
    padding: 4px;
    outline: none;
    selection-background-color: {PALETTE['secondary']};
    selection-color: {PALETTE['foreground']};
}}
QComboBox QAbstractItemView::item,
QComboBox QListView::item {{
    background-color: {PALETTE['card']};
    color: {PALETTE['foreground']};
    padding: 6px 10px;
    min-height: 26px;
    border-radius: 5px;
}}
QComboBox QAbstractItemView::item:hover,
QComboBox QAbstractItemView::item:selected,
QComboBox QListView::item:hover,
QComboBox QListView::item:selected {{
    background-color: {PALETTE['secondary']};
    color: {PALETTE['foreground']};
}}
QPlainTextEdit {{
    background-color: {PALETTE['content']};
    border: 1px solid {PALETTE['border']};
    border-radius: 9px;
    padding: 8px 10px;
    color: {PALETTE['foreground']};
    font-size: 12px;
}}
QPushButton {{
    background-color: {PALETTE['content']};
    border: 1px solid {PALETTE['border']};
    border-radius: 8px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 600;
    color: {PALETTE['foreground']};
}}
QPushButton:hover {{
    background-color: {PALETTE['secondary']};
}}
QPushButton:disabled {{
    color: {PALETTE['placeholder']};
    background-color: #0e141f;
    border-color: #1b2537;
}}
QPushButton#NavTabActive {{
    background-color: {PALETTE['card']};
    border: 1px solid rgba(56, 189, 248, 0.22);
    border-radius: 8px;
    padding: 6px 13px;
    color: {PALETTE['foreground']};
    font-weight: 600;
}}
QPushButton#NavTabIdle {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 6px 13px;
    color: {PALETTE['muted']};
    font-weight: 500;
}}
QPushButton#NavTabIdle:hover {{
    color: {PALETTE['foreground']};
    background-color: rgba(30, 41, 59, 0.45);
}}
QPushButton#PrimaryBtn {{
    background-color: {PALETTE['primary']};
    border: 1px solid {PALETTE['primary']};
    color: #ffffff;
    border-radius: 9px;
    padding: 7px 14px;
}}
QPushButton#PrimaryBtn:hover {{
    background-color: #2563eb;
    border-color: #2563eb;
}}
QPushButton#PrimaryBtn:disabled {{
    background-color: #1e3a5f;
    border-color: #1e3a5f;
    color: #94a3b8;
}}
QPushButton#GhostBtn {{
    background: transparent;
    border: 1px solid transparent;
    color: {PALETTE['muted']};
    padding: 4px 9px;
    border-radius: 7px;
}}
QPushButton#GhostBtn:hover {{
    background-color: {PALETTE['secondary']};
    color: {PALETTE['foreground']};
}}
QPushButton#CopyChipBtn {{
    background-color: {PALETTE['content']};
    border: 1px solid {PALETTE['border']};
    border-radius: 6px;
    padding: 2px 8px;
    color: {PALETTE['link']};
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#CopyChipBtn:hover {{
    border-color: {PALETTE['link']};
}}
QPushButton#ValuePillBtn {{
    background-color: {PALETTE['content']};
    border: 1px solid {PALETTE['border']};
    border-radius: 6px;
    padding: 2px 8px;
    color: {PALETTE['foreground']};
    font-family: monospace;
    font-size: 11px;
    font-weight: 700;
}}
QPushButton#ValuePillBtn:hover {{
    border-color: {PALETTE['primary']};
}}
QPushButton#MuteBtnIdle {{
    background-color: {PALETTE['content']};
    border: 1px solid {PALETTE['border']};
    border-radius: 10px;
    padding: 8px 14px;
    color: {PALETTE['foreground']};
    font-weight: 600;
}}
QPushButton#MuteBtnIdle:hover {{
    background-color: {PALETTE['secondary']};
}}
QPushButton#MuteBtnActive {{
    background-color: rgba(239, 68, 68, 0.14);
    border: 1px solid rgba(239, 68, 68, 0.48);
    border-radius: 10px;
    padding: 8px 14px;
    color: {PALETTE['error']};
    font-weight: 600;
}}
QPushButton#FilterActive {{
    background-color: {PALETTE['card']};
    border: 1px solid {PALETTE['border']};
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    color: {PALETTE['foreground']};
}}
QPushButton#FilterIdle {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 11px;
    color: {PALETTE['muted']};
}}
QPushButton#FilterIdle:hover {{
    color: {PALETTE['foreground']};
}}
QPushButton#BlockBtn {{
    background-color: rgba(239, 68, 68, 0.10);
    border: 1px solid rgba(239, 68, 68, 0.42);
    border-radius: 7px;
    padding: 3px 11px;
    font-size: 11px;
    font-weight: 600;
    color: {PALETTE['error']};
}}
QPushButton#BlockBtn:hover {{
    background-color: rgba(239, 68, 68, 0.22);
}}
QPushButton#UnblockBtn {{
    background-color: {PALETTE['card']};
    border: 1px solid {PALETTE['border']};
    border-radius: 7px;
    padding: 3px 11px;
    font-size: 11px;
    font-weight: 600;
    color: {PALETTE['foreground']};
}}
QPushButton#UnblockBtn:hover {{
    background-color: {PALETTE['secondary']};
}}
QPushButton#RemoveBtn {{
    background-color: {PALETTE['card']};
    border: 1px solid {PALETTE['border']};
    border-radius: 7px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
    color: {PALETTE['muted']};
}}
QPushButton#RemoveBtn:hover {{
    background-color: {PALETTE['secondary']};
    color: {PALETTE['foreground']};
}}
QSlider::groove:horizontal {{
    height: 6px;
    background: {PALETTE['border']};
    border-radius: 3px;
}}
QSlider::sub-page:horizontal {{
    background: {PALETTE['primary']};
    border-radius: 3px;
}}
QSlider::handle:horizontal {{
    background: {PALETTE['primary']};
    border: 2px solid {PALETTE['card']};
    width: 15px;
    height: 15px;
    margin: -6px 0;
    border-radius: 9px;
}}
QSlider::handle:horizontal:hover {{
    background: #60a5fa;
}}
QProgressBar#ThinBar {{
    background-color: rgba(36, 48, 69, 0.80);
    border: none;
    border-radius: 3px;
    max-height: 6px;
    min-height: 6px;
}}
QProgressBar#ThinBar::chunk {{
    background-color: {PALETTE['primary']};
    border-radius: 3px;
}}
QProgressBar#ModelProg {{
    background-color: {PALETTE['content']};
    border: 1px solid {PALETTE['border']};
    border-radius: 7px;
    height: 15px;
    text-align: center;
    font-size: 11px;
    color: {PALETTE['foreground']};
}}
QProgressBar#ModelProg::chunk {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #22c55e, stop:1 #38bdf8);
    border-radius: 6px;
}}
QScrollArea {{
    background: transparent;
    border: none;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 2px 0;
}}
QScrollBar::handle:vertical {{
    background: {PALETTE['border']};
    min-height: 24px;
    border-radius: 3px;
}}
QScrollBar::handle:vertical:hover {{
    background: {PALETTE['accent']};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
"""


def _wrap_scroll(content: QWidget) -> QScrollArea:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.setStyleSheet(f"QScrollArea {{ background: {PALETTE['content']}; border: none; }}")
    scroll.setWidget(content)
    return scroll


def _clear_layout_keep_widgets(layout) -> None:
    while layout.count():
        layout.takeAt(0)


def _categorize_log(msg: str) -> str:
    low = msg.lower()
    if any(k in low for k in ("whisper", "dictat", "transcrib", "shortcut", "hotkey")):
        return "dictation"
    if any(k in low for k in ("connect", "disconnect", "relay", "network", "block", "unblock", "removed", "stream stopped", "error", "refresh")):
        return "network"
    return "audio"


def _make_divider() -> QFrame:
    div = QFrame()
    div.setObjectName("Divider")
    div.setFrameShape(QFrame.HLine)
    return div


class _WheelGuard(QObject):
    """Prevents accidental mouse-wheel changes on QComboBox/QSlider while scrolling."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Wheel and not obj.hasFocus():
            event.ignore()
            return True
        return super().eventFilter(obj, event)


class MainWindow(QMainWindow):
    sig_snapshot = pyqtSignal(object)
    sig_log = pyqtSignal(str)
    sig_auth_result = pyqtSignal(bool, str, object)
    sig_auth_lost = pyqtSignal(str)
    sig_whisper_progress = pyqtSignal(int, str)
    sig_whisper_download_done = pyqtSignal(bool, str, str)
    sig_dictation_status = pyqtSignal(str, str, float)
    sig_dictation_transcript = pyqtSignal(str, str)
    sig_device_action_done = pyqtSignal(bool, str)
    sig_show_window = pyqtSignal()
    sig_ram_status = pyqtSignal(str)

    def __init__(self, cfg: AppConfig):
        super().__init__()
        self.cfg = cfg
        self.auth_client = AuthClient()
        self.engine: ReceiverEngine | None = None
        self._force_quit = False
        self._muted = False
        self._downloading_model = False
        self._download_cancel = threading.Event()
        self._hud = DictationHud()
        self._wheel_guard = _WheelGuard(self)

        # Layout breakpoint caches (only reflow when crossing a threshold!)
        self._header_mode = ""
        self._body_mode = ""
        self._tele_mode = ""
        self._ctrl_mode = ""
        self._whisper_mode = ""

        # Performance caches to avoid redundant Qt stylesheet/DOM churn
        self._last_snapshot: ReceiverSnapshot | None = None
        self._last_vdev_key = None
        self._last_conn_key = None
        self._last_diag_vals: dict[str, str] = {}
        self._last_devices_sig = None
        self._last_meter_state_key = None
        self._active_tab = "mic"
        self._dict_state = "idle"
        self._log_expanded = True
        self._log_filter = "all"
        self._log_entries: list[tuple[str, str, str]] = []  # (HH:MM:SS, category, text)
        self._transcript_lines: list[tuple[str, str, str]] = []

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)
        self._save_timer.timeout.connect(lambda: save_config(self.cfg))

        self.dictation = DictationController(
            cfg=self.cfg,
            get_receiver_engine=lambda: self.engine,
            on_status=lambda s, m, lvl: self.sig_dictation_status.emit(s, m, lvl),
            on_transcript=lambda txt, det: self.sig_dictation_transcript.emit(txt, det),
            on_log=lambda m: self.sig_log.emit(m),
        )
        self.dictation.set_ram_callback(lambda mid: self.sig_ram_status.emit(mid or ""))
        self._is_windows = "windows" in platform.system().lower()
        self._win_hotkey = WindowsHotkeyManager(self.dictation.toggle) if self._is_windows else None
        self.ipc_server = DictationIpcServer(
            on_toggle=self.dictation.toggle,
            on_stop=self.dictation.stop_and_transcribe,
            on_show=lambda: self.sig_show_window.emit(),
        )
        self.ipc_server.start()

        self.setWindowTitle("Virtual Mic — Desktop Receiver")
        self.setWindowIcon(create_app_icon())
        self.setStyleSheet(DARK_STYLESHEET)

        # Open in balanced studio widescreen when space permits, shrink cleanly down to 360px
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            target_w = min(1180, max(440, int(avail.width() * 0.88)))
            target_h = min(820, max(500, int(avail.height() * 0.86)))
            self.setMinimumSize(min(360, max(320, avail.width() - 24)), min(440, max(360, avail.height() - 48)))
            self.resize(target_w, target_h)
            self.move(
                avail.x() + (avail.width() - target_w) // 2,
                avail.y() + (avail.height() - target_h) // 2,
            )
        else:
            self.setMinimumSize(360, 440)
            self.resize(1100, 760)

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        self.auth_page = self._build_auth_page()
        self.dash_page = self._build_dashboard_page()
        self.stack.addWidget(self.auth_page)
        self.stack.addWidget(self.dash_page)

        self.toast = ToastBanner(self)

        self.tray = TrayController(
            self,
            on_show=self._restore_from_tray,
            on_toggle_mute=self._toggle_mute_from_tray,
            on_quit=self._quit_app,
            on_toggle_dictation=self.dictation.toggle,
        )
        self.tray.show()

        self.sig_snapshot.connect(self._update_snapshot_ui)
        self.sig_log.connect(self._append_log)
        self.sig_auth_result.connect(self._on_auth_done)
        self.sig_auth_lost.connect(self._handle_auth_lost)
        self.sig_whisper_progress.connect(self._on_whisper_progress)
        self.sig_whisper_download_done.connect(self._on_whisper_download_done)
        self.sig_dictation_status.connect(self._on_dictation_status)
        self.sig_dictation_transcript.connect(self._on_dictation_transcript)
        self.sig_device_action_done.connect(self._on_device_action_done)
        self.sig_show_window.connect(self._restore_from_tray)
        self.sig_ram_status.connect(self._on_ram_status_changed)

        # Style every QComboBox popup palette explicitly (zero white-popup regression on Ubuntu/Windows!)
        self._apply_dark_combobox_palettes()

        self._apply_responsive_layouts(self.width())
        self._update_gain_ui()
        self._update_jitter_ui()
        self._refresh_whisper_models_ui()
        if self.cfg.dictation_enabled and is_model_downloaded(self.cfg.whisper_model):
            ok, msg = register_global_hotkey(self.cfg.dictation_hotkey, win_manager=self._win_hotkey)
            if ok:
                self.lbl_hotkey_status.setText(f"● Active: {self.cfg.dictation_hotkey}")
                self.lbl_hotkey_status.setStyleSheet(f"color: {PALETTE['success']}; font-weight: 600; font-size: 12px;")
            else:
                self.lbl_hotkey_status.setText(msg)

        if self.cfg.access_token and self.cfg.refresh_token:
            self._enter_dashboard()
        else:
            self.stack.setCurrentWidget(self.auth_page)

    # ------------------------------------------------------------------
    # AUTH PAGE
    # ------------------------------------------------------------------
    def _build_auth_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("ContentRoot")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(24, 28, 24, 28)

        center_row = QHBoxLayout()
        center_row.addStretch(1)

        col = QWidget()
        col.setMaximumWidth(460)
        col.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        col.setStyleSheet("background: transparent;")
        cl = QVBoxLayout(col)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(14)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(14)
        logo_lbl = QLabel()
        logo_pix = load_logo_pixmap(56)
        if not logo_pix.isNull():
            logo_lbl.setPixmap(logo_pix)
            logo_lbl.setFixedSize(56, 56)
            brand_row.addWidget(logo_lbl)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("Virtual Mic")
        title.setStyleSheet(f"font-size: 24px; font-weight: 700; color: {PALETTE['foreground']};")
        subtitle = QLabel("Sign in with the same account as your Android phone to receive live studio audio.")
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet(f"color: {PALETTE['muted']}; font-size: 12px;")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        brand_row.addLayout(title_col, 1)

        card = QFrame()
        card.setObjectName("Card")
        form = QVBoxLayout(card)
        form.setContentsMargins(20, 18, 20, 18)
        form.setSpacing(10)

        def add_field(label_txt: str, widget: QWidget) -> None:
            lbl = QLabel(label_txt)
            lbl.setStyleSheet(f"color: {PALETTE['foreground']}; font-size: 12px; font-weight: 600;")
            form.addWidget(lbl)
            form.addWidget(widget)

        self.in_server = QLineEdit(self.cfg.server_url)
        self.in_server.setPlaceholderText("https://mic.millatsakib.com")
        self.in_device_name = QLineEdit(self.cfg.device_name)
        self.in_email = QLineEdit(self.cfg.email)
        self.in_email.setPlaceholderText("you@example.com")
        self.in_password = QLineEdit()
        self.in_password.setEchoMode(QLineEdit.Password)
        self.in_password.setPlaceholderText("Minimum 6 characters")
        self.in_display_name = QLineEdit(self.cfg.display_name)
        self.in_display_name.setPlaceholderText("Optional (when creating account)")

        add_field("Server URL", self.in_server)
        add_field("This PC Name", self.in_device_name)
        add_field("Email", self.in_email)
        add_field("Password", self.in_password)
        add_field("Display Name", self.in_display_name)

        self.lbl_auth_status = QLabel("")
        self.lbl_auth_status.setWordWrap(True)
        self.lbl_auth_status.setStyleSheet(f"color: {PALETTE['error']}; font-size: 12px;")

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.btn_login = QPushButton("Sign In")
        self.btn_login.setObjectName("PrimaryBtn")
        self.btn_login.setCursor(Qt.PointingHandCursor)
        self.btn_login.clicked.connect(lambda: self._do_auth(is_register=False))

        self.btn_register = QPushButton("Create Account")
        self.btn_register.setCursor(Qt.PointingHandCursor)
        self.btn_register.clicked.connect(lambda: self._do_auth(is_register=True))

        btn_row.addWidget(self.btn_login, 1)
        btn_row.addWidget(self.btn_register, 1)

        cl.addLayout(brand_row)
        cl.addWidget(card)
        cl.addWidget(self.lbl_auth_status)
        cl.addLayout(btn_row)

        center_row.addWidget(col, 10)
        center_row.addStretch(1)

        outer.addStretch(1)
        outer.addLayout(center_row)
        outer.addStretch(2)
        return _wrap_scroll(page)

    # ------------------------------------------------------------------
    # DASHBOARD SHELL (HEADER + STACKED TABS)
    # ------------------------------------------------------------------
    def _build_dashboard_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("ContentRoot")
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Navigation & Account Header (matches HTML <header>)
        self.header_bar = QFrame()
        self.header_bar.setObjectName("HeaderBar")
        self.header_layout = QBoxLayout(QBoxLayout.LeftToRight, self.header_bar)
        self.header_layout.setContentsMargins(18, 10, 18, 10)
        self.header_layout.setSpacing(10)

        # Segmented Tab Nav
        self.nav_container = QFrame()
        self.nav_container.setObjectName("NavContainer")
        nav_l = QHBoxLayout(self.nav_container)
        nav_l.setContentsMargins(4, 4, 4, 4)
        nav_l.setSpacing(4)

        self.btn_tab_mic = QPushButton("  Mic && Active Nodes")
        self.btn_tab_mic.setObjectName("NavTabActive")
        self.btn_tab_mic.setIcon(QIcon(render_vector_icon("mic", PALETTE["foreground"], 14)))
        self.btn_tab_mic.setIconSize(QSize(14, 14))
        self.btn_tab_mic.setCursor(Qt.PointingHandCursor)
        self.btn_tab_mic.clicked.connect(lambda: self._switch_tab("mic"))

        self.lbl_nav_live_badge = QLabel("0")
        self.lbl_nav_live_badge.setFixedHeight(19)
        self.lbl_nav_live_badge.setAlignment(Qt.AlignCenter)
        self.lbl_nav_live_badge.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.lbl_nav_live_badge.setStyleSheet(
            f"background-color: rgba(34, 197, 94, 0.16); color: {PALETTE['success']};"
            f"border-radius: 9px; padding: 0px 7px; font-size: 11px; font-weight: 700;"
        )

        mic_tab_wrap = QHBoxLayout()
        mic_tab_wrap.setContentsMargins(0, 0, 0, 0)
        mic_tab_wrap.setSpacing(5)
        mic_tab_holder = QWidget()
        mic_tab_holder.setStyleSheet("background: transparent;")
        mic_tab_wrap.addWidget(self.btn_tab_mic)
        mic_tab_wrap.addWidget(self.lbl_nav_live_badge)
        mic_tab_holder.setLayout(mic_tab_wrap)

        self.btn_tab_dict = QPushButton("  Whisper Dictation")
        self.btn_tab_dict.setObjectName("NavTabIdle")
        self.btn_tab_dict.setIcon(QIcon(render_vector_icon("chat", PALETTE["muted"], 14)))
        self.btn_tab_dict.setIconSize(QSize(14, 14))
        self.btn_tab_dict.setCursor(Qt.PointingHandCursor)
        self.btn_tab_dict.clicked.connect(lambda: self._switch_tab("dictation"))

        self.dot_nav_dict = PulsingDot(PALETTE["placeholder"], pulsing=False, size=10)

        dict_tab_wrap = QHBoxLayout()
        dict_tab_wrap.setContentsMargins(0, 0, 4, 0)
        dict_tab_wrap.setSpacing(4)
        dict_tab_holder = QWidget()
        dict_tab_holder.setStyleSheet("background: transparent;")
        dict_tab_wrap.addWidget(self.btn_tab_dict)
        dict_tab_wrap.addWidget(self.dot_nav_dict)
        dict_tab_holder.setLayout(dict_tab_wrap)

        nav_l.addWidget(mic_tab_holder)
        nav_l.addWidget(dict_tab_holder)

        # Account Pill + Sign Out cluster
        self.account_cluster = QWidget()
        self.account_cluster.setStyleSheet("background: transparent;")
        acc_row = QHBoxLayout(self.account_cluster)
        acc_row.setContentsMargins(0, 0, 0, 0)
        acc_row.setSpacing(10)

        account_pill = QFrame()
        account_pill.setObjectName("AccountPill")
        ap_l = QHBoxLayout(account_pill)
        ap_l.setContentsMargins(6, 4, 12, 4)
        ap_l.setSpacing(8)
        self.avatar_badge = AvatarBadge("U", 24)
        user_col = QVBoxLayout()
        user_col.setContentsMargins(0, 0, 0, 0)
        user_col.setSpacing(0)
        self.lbl_user_name = QLabel("User")
        self.lbl_user_name.setStyleSheet(f"font-size: 12px; font-weight: 700; color: {PALETTE['foreground']};")
        self.lbl_user_host = QLabel("Host")
        self.lbl_user_host.setStyleSheet(f"font-size: 10px; color: {PALETTE['muted']};")
        user_col.addWidget(self.lbl_user_name)
        user_col.addWidget(self.lbl_user_host)
        ap_l.addWidget(self.avatar_badge)
        ap_l.addLayout(user_col)

        self.btn_logout = QPushButton("  Sign Out")
        self.btn_logout.setIcon(QIcon(render_vector_icon("logout", PALETTE["muted"], 14)))
        self.btn_logout.setIconSize(QSize(14, 14))
        self.btn_logout.setCursor(Qt.PointingHandCursor)
        self.btn_logout.setStyleSheet(
            f"QPushButton {{ background: transparent; border: 1px solid {PALETTE['border']};"
            f"border-radius: 8px; padding: 6px 12px; color: {PALETTE['foreground']}; font-weight: 600; }}"
            f"QPushButton:hover {{ background-color: {PALETTE['secondary']}; }}"
        )
        self.btn_logout.clicked.connect(self._logout)

        acc_row.addWidget(account_pill)
        acc_row.addStretch(1)
        acc_row.addWidget(self.btn_logout)

        root.addWidget(self.header_bar)

        # Tab pages inside stacked widget (scoped selector so child buttons keep their colors!)
        self.tab_stack = QStackedWidget()
        self.tab_stack.setStyleSheet(f"QStackedWidget {{ background-color: {PALETTE['content']}; }}")
        self.tab_stack.addWidget(self._build_mic_tab())
        self.tab_stack.addWidget(self._build_whisper_tab())
        root.addWidget(self.tab_stack, 1)

        return page

    # ------------------------------------------------------------------
    # TAB 1: MIC & ACTIVE NODES (12-COL RESPONSIVE STUDIO GRID)
    # ------------------------------------------------------------------
    def _build_mic_tab(self) -> QWidget:
        container = QWidget()
        container.setObjectName("ContentRoot")
        outer = QVBoxLayout(container)
        outer.setContentsMargins(18, 14, 18, 14)
        outer.setSpacing(12)

        # Centered max-width 1220px feel on ultra-wide displays
        self.mic_grid_host = QWidget()
        self.mic_grid_host.setStyleSheet("background: transparent;")
        self.mic_grid = QGridLayout(self.mic_grid_host)
        self.mic_grid.setContentsMargins(0, 0, 0, 0)
        self.mic_grid.setHorizontalSpacing(16)
        self.mic_grid.setVerticalSpacing(12)

        # --- LEFT COLUMN: Hero Live Monitor + Audio Processing ---
        self.left_col = QWidget()
        self.left_col.setStyleSheet("background: transparent;")
        left_l = QVBoxLayout(self.left_col)
        left_l.setContentsMargins(0, 0, 0, 0)
        left_l.setSpacing(12)

        left_l.addWidget(self._build_hero_card())
        left_l.addWidget(self._build_audio_controls_card())
        left_l.addStretch(1)

        # --- RIGHT COLUMN: Telemetry + Active Nodes & Devices ---
        self.right_col = QWidget()
        self.right_col.setStyleSheet("background: transparent;")
        right_l = QVBoxLayout(self.right_col)
        right_l.setContentsMargins(0, 0, 0, 0)
        right_l.setSpacing(12)

        right_l.addWidget(self._build_telemetry_card())
        right_l.addWidget(self._build_nodes_card())
        right_l.addStretch(1)

        outer.addWidget(self.mic_grid_host)
        outer.addWidget(self._build_activity_log_card())
        outer.addStretch(1)

        return _wrap_scroll(container)

    def _build_hero_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 13, 16, 13)
        cl.setSpacing(10)

        # Top row: Status pill + source title + OS chip | Mute Output button
        top = QHBoxLayout()
        top.setSpacing(10)

        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 0, 0, 0)
        info_col.setSpacing(6)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)

        self.badge_status = QFrame()
        self.badge_status.setObjectName("StatusPill")
        self.badge_status.setStyleSheet(
            "QFrame#StatusPill { background-color: rgba(143, 160, 184, 0.14); border-radius: 11px; border: none; }"
        )
        bs_l = QHBoxLayout(self.badge_status)
        bs_l.setContentsMargins(8, 3, 9, 3)
        bs_l.setSpacing(5)
        self.dot_stream = PulsingDot(PALETTE["muted"], pulsing=False, size=11)
        self.lbl_stream_badge = QLabel("IDLE")
        self.lbl_stream_badge.setStyleSheet(
            f"background: transparent; border: none; color: {PALETTE['muted']}; font-size: 11px; font-weight: 700; letter-spacing: 0.4px;"
        )
        bs_l.addWidget(self.dot_stream)
        bs_l.addWidget(self.lbl_stream_badge)

        self.lbl_source_heading = QLabel("Connecting...")
        self.lbl_source_heading.setStyleSheet(f"font-size: 16px; font-weight: 700; color: {PALETTE['foreground']};")
        self.lbl_source_heading.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)

        self.lbl_source_os = QLabel("")
        self.lbl_source_os.setVisible(False)
        self.lbl_source_os.setStyleSheet(
            f"background-color: {PALETTE['content']}; border: 1px solid {PALETTE['border']};"
            f"border-radius: 6px; padding: 2px 7px; font-size: 11px; color: {PALETTE['muted']}; font-weight: 500;"
        )

        title_row.addWidget(self.badge_status)
        title_row.addWidget(self.lbl_source_heading)
        title_row.addWidget(self.lbl_source_os)
        title_row.addStretch(1)

        # Routing tip row with clickable copy-device-name chip (reflows cleanly on narrow screens)
        self.tip_layout = QBoxLayout(QBoxLayout.LeftToRight)
        self.tip_layout.setContentsMargins(0, 0, 0, 0)
        self.tip_layout.setSpacing(6)
        tip_lead = QWidget()
        tip_lead.setStyleSheet("background: transparent;")
        tl_l = QHBoxLayout(tip_lead)
        tl_l.setContentsMargins(0, 0, 0, 0)
        tl_l.setSpacing(6)
        self.lbl_tip_prefix = QLabel("Select")
        self.lbl_tip_prefix.setStyleSheet(f"color: {PALETTE['muted']}; font-size: 12px;")
        self.btn_copy_vdev = QPushButton("Virtual Mic (Phone) ")
        self.btn_copy_vdev.setObjectName("CopyChipBtn")
        self.btn_copy_vdev.setLayoutDirection(Qt.RightToLeft)
        self.btn_copy_vdev.setIcon(QIcon(render_vector_icon("copy", PALETTE["link"], 12)))
        self.btn_copy_vdev.setIconSize(QSize(12, 12))
        self.btn_copy_vdev.setCursor(Qt.PointingHandCursor)
        self.btn_copy_vdev.setToolTip("Copy virtual microphone name")
        self.btn_copy_vdev.clicked.connect(self._copy_virtual_device_name)
        tl_l.addWidget(self.lbl_tip_prefix)
        tl_l.addWidget(self.btn_copy_vdev)
        tl_l.addStretch(1)
        self.lbl_tip_suffix = QLabel("in Meet, Discord, Zoom, or OBS")
        self.lbl_tip_suffix.setStyleSheet(f"color: {PALETTE['muted']}; font-size: 12px;")
        self.lbl_tip_suffix.setWordWrap(True)
        self._tip_lead_widget = tip_lead

        self.tip_layout.addWidget(tip_lead, 0)
        self.tip_layout.addWidget(self.lbl_tip_suffix, 1)

        info_col.addLayout(title_row)
        info_col.addLayout(self.tip_layout)

        self.btn_mute = QPushButton("  Mute Output")
        self.btn_mute.setObjectName("MuteBtnIdle")
        self.btn_mute.setIcon(QIcon(render_vector_icon("mic", PALETTE["foreground"], 14)))
        self.btn_mute.setIconSize(QSize(14, 14))
        self.btn_mute.setCursor(Qt.PointingHandCursor)
        self.btn_mute.clicked.connect(self._toggle_mute)

        top.addLayout(info_col, 1)
        top.addWidget(self.btn_mute, 0, Qt.AlignTop)
        cl.addLayout(top)

        # Input Level Monitor Box (matches HTML rounded-xl bg-content border)
        meter_box = QFrame()
        meter_box.setObjectName("SubCard")
        mb_l = QVBoxLayout(meter_box)
        mb_l.setContentsMargins(14, 12, 14, 10)
        mb_l.setSpacing(8)

        mh = QHBoxLayout()
        mh.setSpacing(8)
        lbl_m_title = QLabel("Input Level Monitor")
        lbl_m_title.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {PALETTE['foreground']};")
        self.lbl_peak_chip = QLabel("Idle")
        self.lbl_peak_chip.setStyleSheet(
            f"background-color: {PALETTE['card']}; border: 1px solid {PALETTE['border']};"
            f"border-radius: 5px; padding: 1px 7px; font-family: monospace; font-size: 11px; color: {PALETTE['muted']};"
        )
        self.lbl_db_readout = QLabel("— dB")
        self.lbl_db_readout.setStyleSheet(f"font-family: monospace; font-size: 11px; color: {PALETTE['muted']};")
        mh.addWidget(lbl_m_title)
        mh.addWidget(self.lbl_peak_chip)
        mh.addStretch(1)
        mh.addWidget(self.lbl_db_readout)

        self.vu_bar = VuMeterWidget()

        scale_row = QHBoxLayout()
        scale_row.setContentsMargins(2, 0, 2, 0)
        for idx, mark in enumerate(["-60", "-40", "-24", "-12", "-6", "0 dB"]):
            ml = QLabel(mark)
            ml.setStyleSheet(f"font-family: monospace; font-size: 10px; color: {PALETTE['muted']};")
            if idx > 0:
                scale_row.addStretch(1)
            scale_row.addWidget(ml)

        mb_l.addLayout(mh)
        mb_l.addWidget(self.vu_bar)
        mb_l.addLayout(scale_row)
        cl.addWidget(meter_box)

        # Stream format chips row
        chips = QHBoxLayout()
        chips.setSpacing(8)

        self.lbl_chip_backend = self._make_format_chip("Backend:", "initializing", dot=PALETTE["link"])
        self.lbl_chip_rate = self._make_format_chip("Sample Rate:", "16000 Hz")
        self.lbl_chip_ch = self._make_format_chip("Channels:", "Mono")

        chips.addWidget(self.lbl_chip_backend[0])
        chips.addWidget(self.lbl_chip_rate[0])
        chips.addWidget(self.lbl_chip_ch[0])
        chips.addStretch(1)
        cl.addLayout(chips)

        self.lbl_audio_err = QLabel("")
        self.lbl_audio_err.setWordWrap(True)
        self.lbl_audio_err.setVisible(False)
        self.lbl_audio_err.setStyleSheet(f"color: {PALETTE['error']}; font-size: 12px; font-weight: 600;")
        cl.addWidget(self.lbl_audio_err)

        return card

    def _make_format_chip(self, label_txt: str, val_txt: str, dot: str | None = None) -> tuple[QFrame, QLabel]:
        chip = QFrame()
        chip.setObjectName("FormatChip")
        l = QHBoxLayout(chip)
        l.setContentsMargins(9, 4, 9, 4)
        l.setSpacing(5)
        if dot:
            dl = QLabel("●")
            dl.setStyleSheet(f"color: {dot}; font-size: 8px;")
            l.addWidget(dl)
        k = QLabel(label_txt)
        k.setStyleSheet(f"color: {PALETTE['muted']}; font-size: 11px;")
        v = QLabel(val_txt)
        v.setStyleSheet(f"color: {PALETTE['foreground']}; font-family: monospace; font-size: 11px; font-weight: 600;")
        l.addWidget(k)
        l.addWidget(v)
        return chip, v

    def _build_audio_controls_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 13, 16, 13)
        cl.setSpacing(10)

        hdr = QHBoxLayout()
        t_col = QVBoxLayout()
        t_col.setSpacing(2)
        title = QLabel("Audio Processing")
        title.setStyleSheet(f"font-size: 14px; font-weight: 700; color: {PALETTE['foreground']};")
        sub = QLabel("Tune signal gain, buffering stability, and background behavior")
        sub.setWordWrap(True)
        sub.setStyleSheet(f"font-size: 12px; color: {PALETTE['muted']};")
        t_col.addWidget(title)
        t_col.addWidget(sub)
        btn_reset = QPushButton("Reset")
        btn_reset.setObjectName("GhostBtn")
        btn_reset.setCursor(Qt.PointingHandCursor)
        btn_reset.clicked.connect(self._reset_audio_controls)
        hdr.addLayout(t_col, 1)
        hdr.addWidget(btn_reset, 0, Qt.AlignTop)
        cl.addLayout(hdr)

        # Output Gain slider
        gain_top = QHBoxLayout()
        gain_lbl = QLabel("Output Gain")
        gain_lbl.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {PALETTE['foreground']};")
        self.lbl_gain_hint = QLabel("Unity (0.0 dB)")
        self.lbl_gain_hint.setStyleSheet(f"font-size: 11px; color: {PALETTE['muted']};")
        self.btn_gain_snap = QPushButton(f"{self.cfg.gain_percent}%")
        self.btn_gain_snap.setObjectName("ValuePillBtn")
        self.btn_gain_snap.setCursor(Qt.PointingHandCursor)
        self.btn_gain_snap.setToolTip("Click to snap to 100%")
        self.btn_gain_snap.clicked.connect(self._snap_gain_unity)
        gain_top.addWidget(gain_lbl)
        gain_top.addStretch(1)
        gain_top.addWidget(self.lbl_gain_hint)
        gain_top.addWidget(self.btn_gain_snap)
        cl.addLayout(gain_top)

        self.sl_gain = QSlider(Qt.Horizontal)
        self.sl_gain.setRange(0, 200)
        self.sl_gain.setValue(self.cfg.gain_percent)
        self.sl_gain.valueChanged.connect(self._on_gain_changed)
        cl.addWidget(self.sl_gain)

        gain_scale = QHBoxLayout()
        for i, txt in enumerate(["0%", "100%", "200%"]):
            if i > 0:
                gain_scale.addStretch(1)
            sl = QLabel(txt)
            sl.setStyleSheet(f"font-family: monospace; font-size: 10px; color: {PALETTE['muted']};")
            gain_scale.addWidget(sl)
        cl.addLayout(gain_scale)

        # Jitter Buffer slider (40..260 ms, default 120 ms for smooth cross-platform audio)
        jit_top = QHBoxLayout()
        jit_lbl = QLabel("Jitter Buffer")
        jit_lbl.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {PALETTE['foreground']};")
        self.lbl_jitter_hint = QLabel("Balanced")
        self.lbl_jitter_val = QLabel(f"{self.cfg.jitter_target_ms} ms")
        self.lbl_jitter_val.setStyleSheet(
            f"background-color: {PALETTE['content']}; border: 1px solid {PALETTE['border']};"
            f"border-radius: 6px; padding: 2px 8px; font-family: monospace; font-size: 11px; font-weight: 700;"
        )
        jit_top.addWidget(jit_lbl)
        jit_top.addStretch(1)
        jit_top.addWidget(self.lbl_jitter_hint)
        jit_top.addWidget(self.lbl_jitter_val)
        cl.addLayout(jit_top)

        self.sl_jitter = QSlider(Qt.Horizontal)
        self.sl_jitter.setRange(40, 260)
        self.sl_jitter.setSingleStep(5)
        self.sl_jitter.setValue(self.cfg.jitter_target_ms)
        self.sl_jitter.valueChanged.connect(self._on_jitter_changed)
        cl.addWidget(self.sl_jitter)

        jit_scale = QHBoxLayout()
        for i, txt in enumerate(["40 ms (Low)", "120 ms (Balanced)", "260 ms (Stable)"]):
            if i > 0:
                jit_scale.addStretch(1)
            jl = QLabel(txt)
            jl.setStyleSheet(f"font-family: monospace; font-size: 10px; color: {PALETTE['muted']};")
            jit_scale.addWidget(jl)
        cl.addLayout(jit_scale)

        # Responsive dropdown controls grid (Backend + Windows Cable / Active Rate)
        self.ctrl_dd_grid = QGridLayout()
        self.ctrl_dd_grid.setContentsMargins(0, 4, 0, 0)
        self.ctrl_dd_grid.setHorizontalSpacing(12)
        self.ctrl_dd_grid.setVerticalSpacing(10)

        self.dd_backend_box = QWidget()
        self.dd_backend_box.setStyleSheet("background: transparent;")
        bb_l = QVBoxLayout(self.dd_backend_box)
        bb_l.setContentsMargins(0, 0, 0, 0)
        bb_l.setSpacing(5)
        lbl_b = QLabel("Audio Backend")
        lbl_b.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {PALETTE['foreground']};")
        self.cmb_backend = QComboBox()
        self.cmb_backend.addItems(["auto", "windows"] if self._is_windows else ["auto", "pipewire", "pulse", "windows"])
        idx = self.cmb_backend.findText(self.cfg.backend)
        if idx >= 0:
            self.cmb_backend.setCurrentIndex(idx)
        self.cmb_backend.currentTextChanged.connect(self._on_backend_changed)
        bb_l.addWidget(lbl_b)
        bb_l.addWidget(self.cmb_backend)

        self.dd_second_box = QWidget()
        self.dd_second_box.setStyleSheet("background: transparent;")
        sb_l = QVBoxLayout(self.dd_second_box)
        sb_l.setContentsMargins(0, 0, 0, 0)
        sb_l.setSpacing(5)
        self.cmb_win_dev = QComboBox()
        if self._is_windows:
            lbl_s = QLabel("Windows Cable (VB-CABLE)")
            lbl_s.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {PALETTE['foreground']};")
            w_row = QHBoxLayout()
            w_row.setSpacing(6)
            self._populate_windows_devices()
            self.cmb_win_dev.currentTextChanged.connect(self._on_win_dev_changed)
            btn_ref = QPushButton("Refresh")
            btn_ref.clicked.connect(self._populate_windows_devices)
            w_row.addWidget(self.cmb_win_dev, 1)
            w_row.addWidget(btn_ref)
            sb_l.addWidget(lbl_s)
            sb_l.addLayout(w_row)
        else:
            lbl_s = QLabel("Active Stream Format")
            lbl_s.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {PALETTE['foreground']};")
            self.lbl_rate_box = QLabel("Auto from phone (16 / 48 kHz Mono)")
            self.lbl_rate_box.setStyleSheet(
                f"background-color: {PALETTE['content']}; border: 1px solid {PALETTE['border']};"
                f"border-radius: 8px; padding: 7px 11px; color: {PALETTE['muted']}; font-size: 12px;"
            )
            sb_l.addWidget(lbl_s)
            sb_l.addWidget(self.lbl_rate_box)

        cl.addLayout(self.ctrl_dd_grid)
        cl.addWidget(_make_divider())

        # Toggle switch rows matching HTML reference
        self.sw_gate = ToggleSwitch(self.cfg.noise_gate_enabled)
        self.sw_gate.toggled.connect(self._on_gate_toggled)
        cl.addLayout(self._make_switch_row(
            "Soft Noise Gate",
            "Suppress room hiss and phone static during silence",
            self.sw_gate,
        ))
        cl.addWidget(_make_divider())

        self.sw_tray = ToggleSwitch(self.cfg.minimize_to_tray)
        self.sw_tray.toggled.connect(self._on_tray_toggled)
        cl.addLayout(self._make_switch_row(
            "Keep Running in System Tray",
            "Stay active in the background when the window is closed",
            self.sw_tray,
        ))

        return card

    def _make_switch_row(self, title: str, subtitle: str, switch: ToggleSwitch) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(1)
        t = QLabel(title)
        t.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {PALETTE['foreground']};")
        s = QLabel(subtitle)
        s.setWordWrap(True)
        s.setStyleSheet(f"font-size: 11px; color: {PALETTE['muted']};")
        col.addWidget(t)
        col.addWidget(s)
        row.addLayout(col, 1)
        row.addWidget(switch, 0, Qt.AlignVCenter)
        return row

    def _build_telemetry_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(18, 16, 18, 16)
        cl.setSpacing(12)

        hdr = QHBoxLayout()
        title = QLabel("Stream Health & Telemetry")
        title.setStyleSheet(f"font-size: 14px; font-weight: 700; color: {PALETTE['foreground']};")
        self.lbl_health_badge = QLabel("Offline")
        self.lbl_health_badge.setStyleSheet(
            f"background-color: rgba(143, 160, 184, 0.14); color: {PALETTE['muted']};"
            f"border-radius: 10px; padding: 2px 9px; font-size: 11px; font-weight: 600;"
        )
        hdr.addWidget(title)
        hdr.addStretch(1)
        hdr.addWidget(self.lbl_health_badge)
        cl.addLayout(hdr)

        self.tele_grid = QGridLayout()
        self.tele_grid.setContentsMargins(0, 0, 0, 0)
        self.tele_grid.setHorizontalSpacing(10)
        self.tele_grid.setVerticalSpacing(10)

        self._metric_cells: list[QFrame] = []
        self._diag_labels: dict[str, QLabel] = {}

        # RTT
        c_rtt, v_rtt, sub_rtt = self._make_metric_cell("RTT", "-- ms", PALETTE["link"], "Waiting")
        self._diag_sub_rtt = sub_rtt
        # Buffer
        c_buf, v_buf, _ = self._make_metric_cell("BUFFER", f"0/{self.cfg.jitter_target_ms} ms", PALETTE["foreground"], "")
        self.buf_fill_bar = QProgressBar()
        self.buf_fill_bar.setObjectName("ThinBar")
        self.buf_fill_bar.setTextVisible(False)
        self.buf_fill_bar.setRange(0, 100)
        self.buf_fill_bar.setValue(0)
        c_buf.layout().addWidget(self.buf_fill_bar)
        # Frames
        c_frm, v_frm, _ = self._make_metric_cell("FRAMES", "0", PALETTE["foreground"], "")
        # Dropped
        c_drp, v_drp, sub_drp = self._make_metric_cell("DROPPED", "0", PALETTE["foreground"], "0.0%")
        self._dropped_card = c_drp
        self._dropped_title = c_drp.findChild(QLabel, "MetricTitle")
        self._dropped_rate_lbl = sub_drp
        # Mobiles
        c_mob, v_mob, _ = self._make_metric_cell("MOBILES", "0", PALETTE["link"], "active")
        # PCs
        c_pcs, v_pcs, _ = self._make_metric_cell("PCS", "0", PALETTE["link"], "online")

        self._metric_cells = [c_rtt, c_buf, c_frm, c_drp, c_mob, c_pcs]
        self._diag_labels = {
            "rtt": v_rtt,
            "buffer": v_buf,
            "frames": v_frm,
            "dropped": v_drp,
            "mobiles": v_mob,
            "pcs": v_pcs,
        }
        cl.addLayout(self.tele_grid)
        return card

    def _make_metric_cell(self, title: str, init_val: str, val_color: str, sub_txt: str) -> tuple[QFrame, QLabel, QLabel]:
        cell = QFrame()
        cell.setObjectName("MetricCard")
        cell.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        cell.setMinimumHeight(58)
        vl = QVBoxLayout(cell)
        vl.setContentsMargins(11, 8, 11, 8)
        vl.setSpacing(2)

        top = QHBoxLayout()
        tl = QLabel(title)
        tl.setObjectName("MetricTitle")
        tl.setStyleSheet(
            f"color: {PALETTE['muted']}; font-size: 10px; font-weight: 700; letter-spacing: 0.7px;"
        )
        sub = QLabel(sub_txt)
        sub.setStyleSheet(f"color: {PALETTE['muted']}; font-family: monospace; font-size: 10px;")
        top.addWidget(tl)
        top.addStretch(1)
        top.addWidget(sub)

        val = QLabel(init_val)
        val.setStyleSheet(f"color: {val_color}; font-size: 17px; font-weight: 700; font-family: monospace;")
        vl.addLayout(top)
        vl.addWidget(val)
        return cell, val, sub

    def _build_nodes_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(18, 16, 18, 16)
        cl.setSpacing(10)

        t_col = QVBoxLayout()
        t_col.setSpacing(2)
        title = QLabel("Active Nodes & Devices")
        title.setStyleSheet(f"font-size: 14px; font-weight: 700; color: {PALETTE['foreground']};")
        self.lbl_nodes_summary = QLabel("0 Mobiles • 0 PCs online")
        self.lbl_nodes_summary.setStyleSheet(f"font-size: 12px; color: {PALETTE['muted']};")
        t_col.addWidget(title)
        t_col.addWidget(self.lbl_nodes_summary)
        cl.addLayout(t_col)

        self.devices_container = QWidget()
        self.devices_container.setStyleSheet("background: transparent;")
        self.devices_layout = QVBoxLayout(self.devices_container)
        self.devices_layout.setContentsMargins(0, 2, 0, 0)
        self.devices_layout.setSpacing(6)
        empty = QLabel("Connecting to account presence...")
        empty.setStyleSheet(f"color: {PALETTE['muted']}; font-size: 12px;")
        self.devices_layout.addWidget(empty)
        cl.addWidget(self.devices_container)
        return card

    def _build_activity_log_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)

        hdr = QFrame()
        hdr.setObjectName("LogHeader")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(14, 8, 14, 8)
        hl.setSpacing(8)

        self.btn_toggle_log = QPushButton("  Activity Log")
        self.btn_toggle_log.setIcon(QIcon(render_vector_icon("chevron_down", PALETTE["muted"], 14)))
        self.btn_toggle_log.setIconSize(QSize(14, 14))
        self.btn_toggle_log.setCursor(Qt.PointingHandCursor)
        self.btn_toggle_log.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; color: {PALETTE['foreground']};"
            f"font-size: 12px; font-weight: 700; padding: 2px 4px; }}"
        )
        self.btn_toggle_log.clicked.connect(self._toggle_log_expanded)

        self.lbl_log_count = QLabel("0")
        self.lbl_log_count.setStyleSheet(
            f"background-color: {PALETTE['card']}; border: 1px solid {PALETTE['border']};"
            f"border-radius: 6px; padding: 1px 6px; font-family: monospace; font-size: 11px; color: {PALETTE['muted']};"
        )

        self.log_filters_wrap = QWidget()
        self.log_filters_wrap.setStyleSheet("background: transparent;")
        fl = QHBoxLayout(self.log_filters_wrap)
        fl.setContentsMargins(6, 0, 0, 0)
        fl.setSpacing(4)
        self._log_filter_btns: dict[str, QPushButton] = {}
        for key, label in (("all", "All"), ("audio", "Audio"), ("network", "Network"), ("dictation", "Dictation")):
            b = QPushButton(label)
            b.setObjectName("FilterActive" if key == "all" else "FilterIdle")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c, k=key: self._set_log_filter(k))
            self._log_filter_btns[key] = b
            fl.addWidget(b)

        btn_copy = QPushButton("  Copy")
        btn_copy.setObjectName("GhostBtn")
        btn_copy.setIcon(QIcon(render_vector_icon("copy", PALETTE["muted"], 12)))
        btn_copy.setIconSize(QSize(12, 12))
        btn_copy.setCursor(Qt.PointingHandCursor)
        btn_copy.clicked.connect(self._copy_logs)

        btn_clear = QPushButton("Clear")
        btn_clear.setObjectName("GhostBtn")
        btn_clear.setCursor(Qt.PointingHandCursor)
        btn_clear.clicked.connect(self._clear_logs)

        hl.addWidget(self.btn_toggle_log)
        hl.addWidget(self.lbl_log_count)
        hl.addWidget(self.log_filters_wrap)
        hl.addStretch(1)
        hl.addWidget(btn_copy)
        hl.addWidget(btn_clear)
        cl.addWidget(hdr)

        self.log_body_scroll = QScrollArea()
        self.log_body_scroll.setWidgetResizable(True)
        self.log_body_scroll.setFrameShape(QFrame.NoFrame)
        self.log_body_scroll.setMaximumHeight(190)
        self.log_body_scroll.setMinimumHeight(110)
        self.log_body_scroll.setStyleSheet(
            f"QScrollArea {{ background: {PALETTE['card']}; border: none;"
            f"border-bottom-left-radius: 12px; border-bottom-right-radius: 12px; }}"
        )

        self.log_list_widget = QWidget()
        self.log_list_widget.setObjectName("LogList")
        self.log_list_widget.setStyleSheet(f"QWidget#LogList {{ background: {PALETTE['card']}; }}")
        self.log_list_layout = QVBoxLayout(self.log_list_widget)
        self.log_list_layout.setContentsMargins(14, 8, 14, 8)
        self.log_list_layout.setSpacing(0)
        self.log_body_scroll.setWidget(self.log_list_widget)
        cl.addWidget(self.log_body_scroll)

        self._render_logs()
        return card

    # ------------------------------------------------------------------
    # TAB 2: WHISPER DICTATION (FULL REAL FEATURES, MATCHING STUDIO STYLE)
    # ------------------------------------------------------------------
    def _build_whisper_tab(self) -> QWidget:
        container = QWidget()
        container.setObjectName("ContentRoot")
        outer = QVBoxLayout(container)
        outer.setContentsMargins(18, 18, 18, 18)
        outer.setSpacing(16)

        # Primary dictation studio card
        top_card = QFrame()
        top_card.setObjectName("Card")
        tc = QVBoxLayout(top_card)
        tc.setContentsMargins(18, 16, 18, 16)
        tc.setSpacing(14)

        hdr = QHBoxLayout()
        h_left = QVBoxLayout()
        h_left.setSpacing(3)
        t_row = QHBoxLayout()
        t_row.setSpacing(8)
        lbl_t = QLabel("Whisper Dictation")
        lbl_t.setStyleSheet(f"font-size: 16px; font-weight: 700; color: {PALETTE['foreground']};")
        self.lbl_dict_badge = QLabel("● Standby")
        self.lbl_dict_badge.setStyleSheet(
            f"background-color: {PALETTE['content']}; border: 1px solid {PALETTE['border']};"
            f"border-radius: 10px; padding: 2px 9px; font-size: 11px; color: {PALETTE['muted']}; font-weight: 600;"
        )
        t_row.addWidget(lbl_t)
        t_row.addWidget(self.lbl_dict_badge)
        t_row.addStretch(1)
        lbl_sub = QLabel("Real-time on-device speech-to-text from your Phone Virtual Mic or PC mic")
        lbl_sub.setWordWrap(True)
        lbl_sub.setStyleSheet(f"font-size: 12px; color: {PALETTE['muted']};")
        h_left.addLayout(t_row)
        h_left.addWidget(lbl_sub)

        self.btn_test_dictate = QPushButton("  Start Live Dictation")
        self.btn_test_dictate.setObjectName("PrimaryBtn")
        self.btn_test_dictate.setIcon(QIcon(render_vector_icon("mic", "#ffffff", 14)))
        self.btn_test_dictate.setIconSize(QSize(14, 14))
        self.btn_test_dictate.setCursor(Qt.PointingHandCursor)
        self.btn_test_dictate.clicked.connect(self.dictation.toggle)

        hdr.addLayout(h_left, 1)
        hdr.addWidget(self.btn_test_dictate, 0, Qt.AlignTop)
        tc.addLayout(hdr)

        # Responsive 4-column control grid
        self.whisper_grid = QGridLayout()
        self.whisper_grid.setContentsMargins(0, 0, 0, 0)
        self.whisper_grid.setHorizontalSpacing(12)
        self.whisper_grid.setVerticalSpacing(10)

        self.cmb_whisper_model = QComboBox()
        self.cmb_whisper_model.currentIndexChanged.connect(self._on_whisper_model_changed)

        self.cmb_lang = QComboBox()
        self.cmb_lang.addItem("Auto Detect", "auto")
        self.cmb_lang.addItem("English (en)", "en")
        self.cmb_lang.addItem("Bengali (bn)", "bn")
        self.cmb_lang.addItem("Hindi (hi)", "hi")
        self.cmb_lang.addItem("Arabic (ar)", "ar")
        li = self.cmb_lang.findData(self.cfg.whisper_language)
        if li >= 0:
            self.cmb_lang.setCurrentIndex(li)
        self.cmb_lang.currentIndexChanged.connect(self._save_dictation_opts)

        self.cmb_input_src = QComboBox()
        self.cmb_input_src.addItem("Auto (Phone if live, else PC)", "auto")
        self.cmb_input_src.addItem("Phone Virtual Mic only", "phone")
        self.cmb_input_src.addItem("PC Local Microphone only", "local")
        si = self.cmb_input_src.findData(self.cfg.dictation_input_mode)
        if si >= 0:
            self.cmb_input_src.setCurrentIndex(si)
        self.cmb_input_src.currentIndexChanged.connect(self._save_dictation_opts)

        src_pill = QLabel("● Active: Auto-managed")
        src_pill.setStyleSheet(
            f"background-color: {PALETTE['content']}; border: 1px solid {PALETTE['border']};"
            f"border-radius: 8px; padding: 7px 11px; color: {PALETTE['success']}; font-size: 12px; font-weight: 600;"
        )
        self.lbl_whisper_state_inline = src_pill

        self._whisper_cells = [
            self._wrap_labeled_field("Whisper Model", self.cmb_whisper_model),
            self._wrap_labeled_field("Language", self.cmb_lang),
            self._wrap_labeled_field("Audio Source", self.cmb_input_src),
            self._wrap_labeled_field("Engine Status", src_pill),
        ]
        tc.addLayout(self.whisper_grid)

        # Model notes + download / RAM controls
        self.lbl_model_notes = QLabel("")
        self.lbl_model_notes.setWordWrap(True)
        self.lbl_model_notes.setStyleSheet(f"color: {PALETTE['muted']}; font-size: 12px;")
        tc.addWidget(self.lbl_model_notes)

        m_btns = QHBoxLayout()
        m_btns.setSpacing(8)
        self.btn_download_model = QPushButton("Download Model")
        self.btn_download_model.setObjectName("PrimaryBtn")
        self.btn_download_model.setCursor(Qt.PointingHandCursor)
        self.btn_download_model.clicked.connect(self._start_model_download)
        self.btn_delete_model = QPushButton("Delete Model")
        self.btn_delete_model.setCursor(Qt.PointingHandCursor)
        self.btn_delete_model.clicked.connect(self._delete_selected_model)
        self.btn_load_ram = QPushButton("Load in RAM")
        self.btn_load_ram.setCursor(Qt.PointingHandCursor)
        self.btn_load_ram.clicked.connect(lambda: self.dictation.preload_model(self.cfg.whisper_model))
        self.btn_unload_ram = QPushButton("Unload RAM")
        self.btn_unload_ram.setCursor(Qt.PointingHandCursor)
        self.btn_unload_ram.clicked.connect(self.dictation.unload_model)
        m_btns.addWidget(self.btn_download_model)
        m_btns.addWidget(self.btn_delete_model)
        m_btns.addStretch(1)
        m_btns.addWidget(self.btn_load_ram)
        m_btns.addWidget(self.btn_unload_ram)
        tc.addLayout(m_btns)

        self.lbl_ram_status = QLabel("○ RAM: Not loaded (auto-loads when dictation starts)")
        self.lbl_ram_status.setStyleSheet(f"color: {PALETTE['muted']}; font-size: 12px;")
        tc.addWidget(self.lbl_ram_status)

        self.whisper_prog = QProgressBar()
        self.whisper_prog.setObjectName("ModelProg")
        self.whisper_prog.setRange(0, 100)
        self.whisper_prog.setValue(0)
        self.whisper_prog.setVisible(False)
        self.lbl_whisper_dl_status = QLabel("")
        self.lbl_whisper_dl_status.setStyleSheet(f"color: {PALETTE['link']}; font-size: 12px;")
        tc.addWidget(self.whisper_prog)
        tc.addWidget(self.lbl_whisper_dl_status)

        # Transcript output card
        tr_box = QFrame()
        tr_box.setObjectName("SubCard")
        tr_l = QVBoxLayout(tr_box)
        tr_l.setContentsMargins(0, 0, 0, 0)
        tr_l.setSpacing(0)

        tr_hdr = QHBoxLayout()
        tr_hdr.setContentsMargins(14, 9, 14, 9)
        lbl_tr = QLabel("Transcript Output")
        lbl_tr.setStyleSheet(f"font-size: 12px; font-weight: 700; color: {PALETTE['foreground']};")
        btn_cp_tr = QPushButton("Copy Text")
        btn_cp_tr.setObjectName("GhostBtn")
        btn_cp_tr.setCursor(Qt.PointingHandCursor)
        btn_cp_tr.clicked.connect(self._copy_transcript)
        btn_cl_tr = QPushButton("Clear")
        btn_cl_tr.setObjectName("GhostBtn")
        btn_cl_tr.setCursor(Qt.PointingHandCursor)
        btn_cl_tr.clicked.connect(self._clear_transcript)
        tr_hdr.addWidget(lbl_tr)
        tr_hdr.addStretch(1)
        tr_hdr.addWidget(btn_cp_tr)
        tr_hdr.addWidget(btn_cl_tr)
        tr_l.addLayout(tr_hdr)
        tr_l.addWidget(_make_divider())

        self.txt_transcripts = QPlainTextEdit()
        self.txt_transcripts.setReadOnly(True)
        self.txt_transcripts.setMinimumHeight(180)
        self.txt_transcripts.setStyleSheet(
            f"background-color: {PALETTE['content']}; border: none;"
            f"border-bottom-left-radius: 10px; border-bottom-right-radius: 10px;"
            f"padding: 12px 14px; font-size: 13px; color: {PALETTE['foreground']};"
        )
        self.txt_transcripts.setPlaceholderText(
            "No active transcription yet. Press 'Start Live Dictation' or your global shortcut to begin."
        )
        tr_l.addWidget(self.txt_transcripts)
        tc.addWidget(tr_box)

        outer.addWidget(top_card)

        # Hotkey & Streaming options card
        opt_card = QFrame()
        opt_card.setObjectName("Card")
        oc = QVBoxLayout(opt_card)
        oc.setContentsMargins(18, 16, 18, 16)
        oc.setSpacing(12)

        hk_title = QLabel("Global Shortcut & Output Options")
        hk_title.setStyleSheet(f"font-size: 14px; font-weight: 700; color: {PALETTE['foreground']};")
        hk_desc = QLabel(
            "Press the shortcut in ANY app (Chrome, VS Code, Terminal, Discord) to start/stop speaking and auto-paste at cursor."
        )
        hk_desc.setWordWrap(True)
        hk_desc.setStyleSheet(f"font-size: 12px; color: {PALETTE['muted']};")

        hk_row = QHBoxLayout()
        hk_row.setSpacing(8)
        self.key_edit = QKeySequenceEdit(QKeySequence(self.cfg.dictation_hotkey))
        self.btn_apply_hotkey = QPushButton("Enable / Save Shortcut")
        self.btn_apply_hotkey.setObjectName("PrimaryBtn")
        self.btn_apply_hotkey.setCursor(Qt.PointingHandCursor)
        self.btn_apply_hotkey.clicked.connect(self._apply_dictation_hotkey)
        self.btn_remove_hotkey = QPushButton("Disable")
        self.btn_remove_hotkey.setCursor(Qt.PointingHandCursor)
        self.btn_remove_hotkey.clicked.connect(self._remove_dictation_hotkey)
        hk_row.addWidget(self.key_edit, 1)
        hk_row.addWidget(self.btn_apply_hotkey)
        hk_row.addWidget(self.btn_remove_hotkey)

        self.lbl_hotkey_status = QLabel("● Shortcut inactive")
        self.lbl_hotkey_status.setStyleSheet(f"color: {PALETTE['muted']}; font-size: 12px;")

        oc.addWidget(hk_title)
        oc.addWidget(hk_desc)
        oc.addLayout(hk_row)
        oc.addWidget(self.lbl_hotkey_status)
        oc.addWidget(_make_divider())

        pause_top = QHBoxLayout()
        plbl = QLabel("Chunk Pause Detection")
        plbl.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {PALETTE['foreground']};")
        self.lbl_pause = QLabel(f"{int(self.cfg.dictation_pause_ms)} ms")
        self.lbl_pause.setStyleSheet(
            f"background-color: {PALETTE['content']}; border: 1px solid {PALETTE['border']};"
            f"border-radius: 6px; padding: 2px 8px; font-family: monospace; font-size: 11px; font-weight: 700;"
        )
        pause_top.addWidget(plbl)
        pause_top.addStretch(1)
        pause_top.addWidget(self.lbl_pause)
        self.sl_pause = QSlider(Qt.Horizontal)
        self.sl_pause.setRange(350, 1500)
        self.sl_pause.setSingleStep(50)
        self.sl_pause.setValue(int(self.cfg.dictation_pause_ms))
        self.sl_pause.valueChanged.connect(self._on_pause_changed)
        oc.addLayout(pause_top)
        oc.addWidget(self.sl_pause)
        oc.addWidget(_make_divider())

        self.sw_realtime = ToggleSwitch(self.cfg.dictation_realtime_mode)
        self.sw_realtime.toggled.connect(self._save_dictation_opts)
        self.sw_auto_paste = ToggleSwitch(self.cfg.dictation_auto_paste)
        self.sw_auto_paste.toggled.connect(self._save_dictation_opts)
        self.sw_shift_paste = ToggleSwitch(self.cfg.dictation_shift_paste)
        self.sw_shift_paste.toggled.connect(self._save_dictation_opts)
        self.sw_restore_clip = ToggleSwitch(self.cfg.dictation_restore_clipboard)
        self.sw_restore_clip.toggled.connect(self._save_dictation_opts)

        oc.addLayout(self._make_switch_row(
            "Real-time Chunked Streaming",
            "Transcribe and type words continuously while speaking",
            self.sw_realtime,
        ))
        oc.addLayout(self._make_switch_row(
            "Auto-paste at Cursor",
            "Automatically insert transcribed text into the active app",
            self.sw_auto_paste,
        ))
        oc.addLayout(self._make_switch_row(
            "Terminal Paste Mode (Ctrl+Shift+V)",
            "Use terminal-friendly paste shortcut when enabled",
            self.sw_shift_paste,
        ))
        oc.addLayout(self._make_switch_row(
            "Restore Clipboard After Pasting",
            "Keep your previous clipboard contents intact",
            self.sw_restore_clip,
        ))

        outer.addWidget(opt_card)
        outer.addStretch(1)

        # Prevent accidental wheel edits inside scroll area
        for w in (
            self.cmb_backend,
            self.cmb_win_dev,
            self.cmb_whisper_model,
            self.cmb_lang,
            self.cmb_input_src,
            self.sl_gain,
            self.sl_jitter,
            self.sl_pause,
        ):
            w.setFocusPolicy(Qt.StrongFocus)
            w.installEventFilter(self._wheel_guard)

        return _wrap_scroll(container)

    def _wrap_labeled_field(self, label_txt: str, widget: QWidget) -> QWidget:
        box = QWidget()
        box.setStyleSheet("background: transparent;")
        l = QVBoxLayout(box)
        l.setContentsMargins(0, 0, 0, 0)
        l.setSpacing(5)
        lbl = QLabel(label_txt)
        lbl.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {PALETTE['foreground']};")
        l.addWidget(lbl)
        l.addWidget(widget)
        return box

    def _apply_dark_combobox_palettes(self) -> None:
        """Force dark QPalette onto every QComboBox & its popup view/container (Linux & Windows safe)."""
        app = QApplication.instance()
        if app is not None:
            pal = app.palette()
            pal.setColor(QPalette.Window, QColor(PALETTE["card"]))
            pal.setColor(QPalette.WindowText, QColor(PALETTE["foreground"]))
            pal.setColor(QPalette.Base, QColor(PALETTE["card"]))
            pal.setColor(QPalette.AlternateBase, QColor(PALETTE["content"]))
            pal.setColor(QPalette.Text, QColor(PALETTE["foreground"]))
            pal.setColor(QPalette.Button, QColor(PALETTE["content"]))
            pal.setColor(QPalette.ButtonText, QColor(PALETTE["foreground"]))
            pal.setColor(QPalette.Highlight, QColor(PALETTE["secondary"]))
            pal.setColor(QPalette.HighlightedText, QColor(PALETTE["foreground"]))
            app.setPalette(pal)

        for cmb in (
            self.cmb_backend,
            self.cmb_win_dev,
            self.cmb_whisper_model,
            self.cmb_lang,
            self.cmb_input_src,
        ):
            view = cmb.view()
            if view is not None:
                vpal = view.palette()
                vpal.setColor(QPalette.Base, QColor(PALETTE["card"]))
                vpal.setColor(QPalette.Window, QColor(PALETTE["card"]))
                vpal.setColor(QPalette.Text, QColor(PALETTE["foreground"]))
                vpal.setColor(QPalette.Highlight, QColor(PALETTE["secondary"]))
                vpal.setColor(QPalette.HighlightedText, QColor(PALETTE["foreground"]))
                view.setPalette(vpal)
                view.setAutoFillBackground(True)
                parent_popup = view.parentWidget()
                if parent_popup is not None:
                    ppal = parent_popup.palette()
                    ppal.setColor(QPalette.Window, QColor(PALETTE["card"]))
                    ppal.setColor(QPalette.Base, QColor(PALETTE["card"]))
                    parent_popup.setPalette(ppal)
                    parent_popup.setAutoFillBackground(True)

    # ------------------------------------------------------------------
    # RESPONSIVE BREAKPOINT ENGINE
    # ------------------------------------------------------------------
    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # Style every QComboBox popup palette explicitly (zero white-popup regression on Ubuntu/Windows!)
        self._apply_dark_combobox_palettes()

        self._apply_responsive_layouts(self.width())
        self.toast.reposition()

    def _apply_responsive_layouts(self, w: int) -> None:
        # 1. Header breakpoint (720px: single row vs account-top stacked)
        h_mode = "row" if w >= 720 else "stack"
        if h_mode != self._header_mode:
            self._header_mode = h_mode
            _clear_layout_keep_widgets(self.header_layout)
            if h_mode == "row":
                self.header_layout.setDirection(QBoxLayout.LeftToRight)
                self.header_layout.addWidget(self.nav_container, 0)
                self.header_layout.addStretch(1)
                self.header_layout.addWidget(self.account_cluster, 0)
            else:
                self.header_layout.setDirection(QBoxLayout.TopToBottom)
                self.header_layout.addWidget(self.account_cluster)
                self.header_layout.addWidget(self.nav_container)

        # 2. Main Mic 12-col breakpoint (900px: 7:5 side-by-side vs stacked 1 col)
        b_mode = "wide" if w >= 900 else "stack"
        if b_mode != self._body_mode:
            self._body_mode = b_mode
            _clear_layout_keep_widgets(self.mic_grid)
            if b_mode == "wide":
                self.mic_grid.addWidget(self.left_col, 0, 0)
                self.mic_grid.addWidget(self.right_col, 0, 1)
                self.mic_grid.setColumnStretch(0, 7)
                self.mic_grid.setColumnStretch(1, 5)
            else:
                self.mic_grid.addWidget(self.left_col, 0, 0)
                self.mic_grid.addWidget(self.right_col, 1, 0)
                self.mic_grid.setColumnStretch(0, 1)
                self.mic_grid.setColumnStretch(1, 0)

        # 3. Telemetry grid: 2x3 on wide (>=900), 3x2 on medium (540..899), 2x3 on compact (<540)
        t_mode = "3col" if 540 <= w < 900 else "2col"
        if t_mode != self._tele_mode:
            self._tele_mode = t_mode
            _clear_layout_keep_widgets(self.tele_grid)
            cols = 3 if t_mode == "3col" else 2
            for idx, cell in enumerate(self._metric_cells):
                self.tele_grid.addWidget(cell, idx // cols, idx % cols)
            for c in range(3):
                self.tele_grid.setColumnStretch(c, 1 if c < cols else 0)

        # 4. Audio controls dropdown grid: 2 col >= 520 else 1 col
        c_mode = "2col" if w >= 520 else "1col"
        if c_mode != self._ctrl_mode:
            self._ctrl_mode = c_mode
            _clear_layout_keep_widgets(self.ctrl_dd_grid)
            if c_mode == "2col":
                self.ctrl_dd_grid.addWidget(self.dd_backend_box, 0, 0)
                self.ctrl_dd_grid.addWidget(self.dd_second_box, 0, 1)
                self.ctrl_dd_grid.setColumnStretch(0, 1)
                self.ctrl_dd_grid.setColumnStretch(1, 1)
            else:
                self.ctrl_dd_grid.addWidget(self.dd_backend_box, 0, 0)
                self.ctrl_dd_grid.addWidget(self.dd_second_box, 1, 0)
                self.ctrl_dd_grid.setColumnStretch(0, 1)
                self.ctrl_dd_grid.setColumnStretch(1, 0)

        # 5. Whisper controls grid: 4 col >= 900, 2 col >= 560, 1 col < 560
        w_mode = "4col" if w >= 900 else ("2col" if w >= 560 else "1col")
        if w_mode != self._whisper_mode:
            self._whisper_mode = w_mode
            _clear_layout_keep_widgets(self.whisper_grid)
            cols = 4 if w_mode == "4col" else (2 if w_mode == "2col" else 1)
            for idx, cell in enumerate(self._whisper_cells):
                self.whisper_grid.addWidget(cell, idx // cols, idx % cols)
            for c in range(4):
                self.whisper_grid.setColumnStretch(c, 1 if c < cols else 0)

        # 6. Hide compact log category filter pills & stack routing tip on narrow screens
        self.log_filters_wrap.setVisible(w >= 540)
        self.tip_layout.setDirection(QBoxLayout.LeftToRight if w >= 580 else QBoxLayout.TopToBottom)

    # ------------------------------------------------------------------
    # TAB SWITCHING & KEYBOARD SHORTCUT
    # ------------------------------------------------------------------
    def _switch_tab(self, tab_id: str) -> None:
        self._active_tab = tab_id
        is_mic = tab_id == "mic"
        self.btn_tab_mic.setObjectName("NavTabActive" if is_mic else "NavTabIdle")
        self.btn_tab_dict.setObjectName("NavTabIdle" if is_mic else "NavTabActive")
        self.btn_tab_mic.setIcon(QIcon(render_vector_icon("mic", PALETTE["foreground"] if is_mic else PALETTE["muted"], 14)))
        self.btn_tab_dict.setIcon(QIcon(render_vector_icon("chat", PALETTE["muted"] if is_mic else PALETTE["foreground"], 14)))
        for btn in (self.btn_tab_mic, self.btn_tab_dict):
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self.tab_stack.setCurrentIndex(0 if is_mic else 1)

    def keyPressEvent(self, event) -> None:
        focus = QApplication.focusWidget()
        if event.key() == Qt.Key_M and not isinstance(focus, (QLineEdit, QPlainTextEdit, QKeySequenceEdit, QComboBox)):
            if self.stack.currentWidget() is self.dash_page:
                self._toggle_mute()
                return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------
    # AUTH FLOW
    # ------------------------------------------------------------------
    def _do_auth(self, is_register: bool) -> None:
        server = self.in_server.text().strip()
        dev_name = self.in_device_name.text().strip() or self.cfg.device_name
        email = self.in_email.text().strip()
        password = self.in_password.text()
        display_name = self.in_display_name.text().strip()

        if not server or not email or not password:
            self.lbl_auth_status.setText("Server URL, email, and password are required.")
            return

        self.cfg.server_url = server
        self.cfg.device_name = dev_name
        self.lbl_auth_status.setText("Connecting...")
        self.btn_login.setEnabled(False)
        self.btn_register.setEnabled(False)

        def worker():
            try:
                if is_register:
                    session = self.auth_client.register(self.cfg, email, password, display_name or email.split("@")[0])
                else:
                    session = self.auth_client.login(self.cfg, email, password)
                self.sig_auth_result.emit(True, "", session)
            except AuthError as exc:
                self.sig_auth_result.emit(False, str(exc), None)

        threading.Thread(target=worker, daemon=True).start()

    def _on_auth_done(self, ok: bool, err: str, session) -> None:
        self.btn_login.setEnabled(True)
        self.btn_register.setEnabled(True)
        if not ok:
            self.lbl_auth_status.setText(err)
            return

        self.cfg.email = session.email
        self.cfg.display_name = session.display_name
        self.cfg.access_token = session.access_token
        self.cfg.refresh_token = session.refresh_token
        save_config(self.cfg)
        self.in_password.clear()
        self.lbl_auth_status.setText("")
        self._enter_dashboard()

    def _enter_dashboard(self) -> None:
        who = self.cfg.display_name or self.cfg.email or "User"
        host_os = "Windows" if self._is_windows else "Ubuntu"
        self.avatar_badge.setText(who[:1].upper())
        self.lbl_user_name.setText(who)
        self.lbl_user_host.setText(f"{host_os} • Host")
        self.stack.setCurrentWidget(self.dash_page)
        self._restart_engine()

    def _restart_engine(self) -> None:
        if self.engine is not None:
            self.engine.stop()
            self.engine = None
        self.engine = ReceiverEngine(
            cfg=self.cfg,
            on_snapshot=lambda snap: self.sig_snapshot.emit(snap),
            on_auth_lost=lambda msg: self.sig_auth_lost.emit(msg),
            on_log=lambda msg: self.sig_log.emit(msg),
            on_stream_ended=self.dictation.notify_phone_stream_stopped,
        )
        self.engine.set_muted(self._muted)
        self.engine.set_ui_visible(self.isVisible())
        self.engine.start()

    # ------------------------------------------------------------------
    # LIVE SNAPSHOT UI UPDATES
    # ------------------------------------------------------------------
    def _update_snapshot_ui(self, snap: ReceiverSnapshot) -> None:
        self._last_snapshot = snap
        self.tray.set_state(snap.connected, snap.streaming, self._muted, snap.publisher_name)

        if not self.isVisible():
            return

        # Format chips & virtual device copy chip
        vdev_key = (snap.last_error, snap.virtual_device_name, snap.backend_name, snap.sample_rate)
        if vdev_key != self._last_vdev_key:
            self._last_vdev_key = vdev_key
            self.lbl_chip_backend[1].setText(snap.backend_name or "auto")
            self.lbl_chip_rate[1].setText(f"{snap.sample_rate} Hz")
            self.btn_copy_vdev.setText(f"{snap.virtual_device_name} ")
            if not self._is_windows and hasattr(self, "lbl_rate_box"):
                self.lbl_rate_box.setText(f"{snap.sample_rate} Hz • Mono PCM (from phone)")
            if snap.last_error:
                self.lbl_audio_err.setText(f"Audio error: {snap.last_error}")
                self.lbl_audio_err.setVisible(True)
            else:
                self.lbl_audio_err.setVisible(False)

        # Hero status badge + heading
        conn_key = (
            snap.connected,
            snap.streaming,
            snap.mic_allowed,
            self._muted,
            snap.publisher_name,
            snap.publisher_platform,
            snap.mobile_count,
        )
        if conn_key != self._last_conn_key:
            self._last_conn_key = conn_key
            if not snap.connected:
                self._set_hero_badge("CONNECTING", PALETTE["warning"], "rgba(245, 158, 11, 0.16)", True)
                self.lbl_source_heading.setText("Reconnecting to server...")
                self.lbl_source_os.setVisible(False)
            elif not snap.mic_allowed:
                self._set_hero_badge("PAUSED", PALETTE["warning"], "rgba(245, 158, 11, 0.16)", False)
                self.lbl_source_heading.setText("Mic listening paused")
                self.lbl_source_os.setVisible(False)
            elif snap.streaming and self._muted:
                self._set_hero_badge("MUTED", PALETTE["error"], "rgba(239, 68, 68, 0.16)", False)
                self.lbl_source_heading.setText(snap.publisher_name or "Mobile")
                self.lbl_source_os.setText((snap.publisher_platform or "android").capitalize())
                self.lbl_source_os.setVisible(True)
            elif snap.streaming:
                self._set_hero_badge("LIVE", PALETTE["success"], "rgba(34, 197, 94, 0.16)", True)
                self.lbl_source_heading.setText(snap.publisher_name or "Mobile")
                self.lbl_source_os.setText((snap.publisher_platform or "android").capitalize())
                self.lbl_source_os.setVisible(True)
            else:
                self._set_hero_badge("IDLE", PALETTE["muted"], "rgba(143, 160, 184, 0.15)", False)
                self.lbl_source_heading.setText(
                    "Ready for mobile stream" if snap.mobile_count > 0 else "No active source"
                )
                self.lbl_source_os.setVisible(False)

        # Meter & dB readout
        is_audio_live = snap.streaming and snap.mic_allowed and not self._muted
        if is_audio_live:
            self.vu_bar.set_level(snap.vu_level)
        else:
            self.vu_bar.reset()

        disp = max(self.vu_bar.display_level, snap.vu_level if is_audio_live else 0.0)
        if self._muted:
            m_key = ("muted", "")
        elif is_audio_live and disp > 0.01:
            db = 20.0 * math.log10(max(0.001, disp)) - 2.0
            m_key = ("active", f"{db:.1f} dB")
        else:
            m_key = ("idle", "— dB")

        if m_key != self._last_meter_state_key:
            self._last_meter_state_key = m_key
            mode, db_txt = m_key
            if mode == "muted":
                self.lbl_peak_chip.setText("Muted")
                self.lbl_peak_chip.setStyleSheet(
                    f"background-color: {PALETTE['card']}; border: 1px solid {PALETTE['border']};"
                    f"border-radius: 5px; padding: 1px 7px; font-family: monospace; font-size: 11px; color: {PALETTE['error']};"
                )
                self.lbl_db_readout.setText("-∞ dB")
            elif mode == "active":
                self.lbl_peak_chip.setText("Active")
                self.lbl_peak_chip.setStyleSheet(
                    f"background-color: {PALETTE['card']}; border: 1px solid {PALETTE['border']};"
                    f"border-radius: 5px; padding: 1px 7px; font-family: monospace; font-size: 11px; color: {PALETTE['success']};"
                )
                self.lbl_db_readout.setText(db_txt)
            else:
                self.lbl_peak_chip.setText("Idle")
                self.lbl_peak_chip.setStyleSheet(
                    f"background-color: {PALETTE['card']}; border: 1px solid {PALETTE['border']};"
                    f"border-radius: 5px; padding: 1px 7px; font-family: monospace; font-size: 11px; color: {PALETTE['muted']};"
                )
                self.lbl_db_readout.setText("— dB")

        # Telemetry metrics
        if snap.jitter:
            rx = snap.jitter.received_frames
            drp = snap.jitter.dropped_late_frames
            gaps = snap.jitter.seq_gaps
            total = rx + drp
            drop_pct = (drp / total * 100.0) if total > 0 else 0.0
            buf_ms = snap.jitter.buffered_ms
            tgt_ms = max(1, snap.jitter.target_ms)
            ext_ms = snap.jitter.backend_buffered_ms
            buf_pct = int(min(100, round((buf_ms / max(tgt_ms, 1)) * 100)))

            updates = {
                "rtt": f"{snap.rtt_ms} ms" if snap.connected else "-- ms",
                "buffer": f"{buf_ms:.0f}/{snap.jitter.target_ms} ms",
                "frames": f"{rx:,}",
                "dropped": f"{drp:,}",
                "mobiles": str(snap.mobile_count),
                "pcs": str(snap.desktop_count),
            }
            for key, val in updates.items():
                if self._last_diag_vals.get(key) != val:
                    self._last_diag_vals[key] = val
                    self._diag_labels[key].setText(val)

            self.buf_fill_bar.setValue(buf_pct)
            if buf_ms > tgt_ms * 2.1:
                bar_col = PALETTE["error"]
            elif buf_ms > tgt_ms * 1.45:
                bar_col = PALETTE["warning"]
            else:
                bar_col = PALETTE["primary"]
            if getattr(self, "_last_buf_bar_col", None) != bar_col:
                self._last_buf_bar_col = bar_col
                self.buf_fill_bar.setStyleSheet(
                    f"QProgressBar#ThinBar::chunk {{ background-color: {bar_col}; border-radius: 3px; }}"
                )
            self._diag_labels["buffer"].setToolTip(
                f"Jitter buffer: {buf_ms:.0f} ms (target {snap.jitter.target_ms} ms, cap {snap.jitter.max_ms} ms)\n"
                f"Backend cushion: {ext_ms:.0f} ms\n"
                f"Drift ratio: {snap.jitter.drift_ratio:.3f}x\n"
                f"Seq gaps (net): {gaps} | Underruns: {snap.jitter.underrun_frames}"
            )
            self._dropped_card.setToolTip(
                f"Buffer overflow drops: {drp}\nNetwork sequence gaps: {gaps}\nUnderruns: {snap.jitter.underrun_frames}"
            )

            if not snap.connected:
                self._diag_sub_rtt.setText("Offline")
                self._diag_sub_rtt.setStyleSheet(f"color: {PALETTE['muted']}; font-size: 10px;")
                self.lbl_health_badge.setText("Offline")
                self.lbl_health_badge.setStyleSheet(
                    f"background-color: rgba(143, 160, 184, 0.14); color: {PALETTE['muted']};"
                    f"border-radius: 10px; padding: 2px 9px; font-size: 11px; font-weight: 600;"
                )
            else:
                if snap.rtt_ms <= 45:
                    self._diag_sub_rtt.setText("Fast")
                    self._diag_sub_rtt.setStyleSheet(f"color: {PALETTE['success']}; font-size: 10px; font-weight: 600;")
                elif snap.rtt_ms <= 120:
                    self._diag_sub_rtt.setText("Good")
                    self._diag_sub_rtt.setStyleSheet(f"color: {PALETTE['link']}; font-size: 10px; font-weight: 600;")
                else:
                    self._diag_sub_rtt.setText("High")
                    self._diag_sub_rtt.setStyleSheet(f"color: {PALETTE['warning']}; font-size: 10px; font-weight: 600;")

                if drp > 0 and drop_pct >= 0.5:
                    self.lbl_health_badge.setText("Packet Drops")
                    self.lbl_health_badge.setStyleSheet(
                        f"background-color: rgba(245, 158, 11, 0.15); color: {PALETTE['warning']};"
                        f"border-radius: 10px; padding: 2px 9px; font-size: 11px; font-weight: 600;"
                    )
                    self._dropped_card.setObjectName("MetricCardWarn")
                    self._dropped_rate_lbl.setText(f"{drop_pct:.1f}%")
                    self._dropped_rate_lbl.setStyleSheet(f"color: {PALETTE['warning']}; font-family: monospace; font-size: 10px; font-weight: 700;")
                    if self._dropped_title:
                        self._dropped_title.setStyleSheet(f"color: {PALETTE['warning']}; font-size: 10px; font-weight: 700; letter-spacing: 0.7px;")
                else:
                    self.lbl_health_badge.setText("Healthy")
                    self.lbl_health_badge.setStyleSheet(
                        f"background-color: rgba(34, 197, 94, 0.15); color: {PALETTE['success']};"
                        f"border-radius: 10px; padding: 2px 9px; font-size: 11px; font-weight: 600;"
                    )
                    self._dropped_card.setObjectName("MetricCard")
                    self._dropped_rate_lbl.setText(f"{drop_pct:.1f}%")
                    self._dropped_rate_lbl.setStyleSheet(f"color: {PALETTE['muted']}; font-family: monospace; font-size: 10px;")
                    if self._dropped_title:
                        self._dropped_title.setStyleSheet(f"color: {PALETTE['muted']}; font-size: 10px; font-weight: 700; letter-spacing: 0.7px;")
                self._dropped_card.style().unpolish(self._dropped_card)
                self._dropped_card.style().polish(self._dropped_card)

        self._render_active_nodes(snap)

    def _set_hero_badge(self, text: str, fg: str, bg: str, pulsing: bool) -> None:
        self.badge_status.setStyleSheet(
            f"QFrame#StatusPill {{ background-color: {bg}; border-radius: 11px; border: none; }}"
        )
        self.dot_stream.set_state(fg, pulsing)
        self.lbl_stream_badge.setText(text)
        self.lbl_stream_badge.setStyleSheet(
            f"background: transparent; border: none; color: {fg}; font-size: 11px; font-weight: 700; letter-spacing: 0.4px;"
        )

    # ------------------------------------------------------------------
    # ACTIVE NODES & DEVICES (WITH ARGON NEON GLOW ON LIVE DEVICE)
    # ------------------------------------------------------------------
    def _render_active_nodes(self, snap: ReceiverSnapshot) -> None:
        summary_txt = (
            f"{snap.mobile_count} Mobile{'s' if snap.mobile_count != 1 else ''} • "
            f"{snap.desktop_count} PC{'s' if snap.desktop_count != 1 else ''} online"
        )
        devices = snap.all_devices
        if not devices and (snap.mobiles or snap.desktops):
            devices = [
                {**m, "role": "mobile", "online": True, "blocked": False} for m in snap.mobiles
            ] + [
                {**d, "role": "desktop", "online": True, "streaming": False, "blocked": False} for d in snap.desktops
            ]

        sig = (
            snap.connected,
            summary_txt,
            tuple(
                (
                    str(d.get("deviceId", "")),
                    str(d.get("deviceName", "")),
                    str(d.get("platform", "")),
                    str(d.get("role", "")),
                    bool(d.get("online", False)),
                    bool(d.get("streaming", False)),
                    bool(d.get("blocked", False)),
                    bool(d.get("micAllowed", True)),
                )
                for d in devices
            ),
        )
        if sig == self._last_devices_sig:
            return
        self._last_devices_sig = sig
        self.lbl_nodes_summary.setText(summary_txt)

        live_count = sum(1 for d in devices if d.get("streaming") and not d.get("blocked"))
        self.lbl_nav_live_badge.setText(str(live_count))

        while self.devices_layout.count():
            item = self.devices_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if not snap.connected:
            lbl = QLabel("Offline — waiting for server connection...")
            lbl.setStyleSheet(f"color: {PALETTE['muted']}; font-size: 12px;")
            self.devices_layout.addWidget(lbl)
            return

        if not devices:
            lbl = QLabel("No devices registered yet.")
            lbl.setStyleSheet(f"color: {PALETTE['placeholder']}; font-size: 12px;")
            self.devices_layout.addWidget(lbl)
            return

        # Sort self ("You") first, then LIVE devices, then online, then offline
        devices = sorted(
            devices,
            key=lambda d: (
                0 if str(d.get("deviceId", "")) == self.cfg.device_id else 1,
                0 if (d.get("streaming") and not d.get("blocked")) else (1 if d.get("online") else 2),
            ),
        )

        for d in devices:
            dev_id = str(d.get("deviceId", ""))
            dev_name = str(d.get("deviceName", "Device"))
            plat = str(d.get("platform", ""))
            role = str(d.get("role", "desktop"))
            online = bool(d.get("online", False))
            streaming = bool(d.get("streaming", False))
            blocked = bool(d.get("blocked", False))
            mic_allowed = bool(d.get("micAllowed", True))
            is_self = dev_id == self.cfg.device_id
            is_live = streaming and not blocked

            if blocked:
                dot_c, st_txt = PALETTE["error"], "Blocked"
            elif is_live:
                dot_c, st_txt = PALETTE["success"], "LIVE"
            elif role == "desktop" and not mic_allowed:
                dot_c, st_txt = PALETTE["warning"], "Mic OFF"
            elif online:
                dot_c, st_txt = PALETTE["link"], "Online"
            else:
                dot_c, st_txt = PALETTE["muted"], "Offline"

            card = ArgonGlowCard(is_live=is_live)
            row = card.content_layout

            # Device icon box (green tinted when LIVE!)
            icon_box = QLabel()
            icon_box.setFixedSize(34, 34)
            icon_box.setAlignment(Qt.AlignCenter)
            icon_kind = "phone" if role == "mobile" else "monitor"
            icon_color = PALETTE["success"] if is_live else PALETTE["muted"]
            icon_box.setPixmap(render_vector_icon(icon_kind, icon_color, 16))
            if is_live:
                icon_box.setStyleSheet(
                    f"background-color: rgba(34, 197, 94, 0.14);"
                    f"border: 1px solid rgba(34, 197, 94, 0.42); border-radius: 9px;"
                )
            else:
                icon_box.setStyleSheet(
                    f"background-color: {PALETTE['card']};"
                    f"border: 1px solid {PALETTE['border']}; border-radius: 9px;"
                )
            row.addWidget(icon_box)

            # Name + optional "You" pill + dot/os/status line
            info_col = QVBoxLayout()
            info_col.setContentsMargins(0, 0, 0, 0)
            info_col.setSpacing(2)

            name_row = QHBoxLayout()
            name_row.setSpacing(6)
            name_lbl = QLabel(dev_name)
            name_lbl.setStyleSheet(f"font-size: 12px; font-weight: 700; color: {PALETTE['foreground']};")
            name_row.addWidget(name_lbl)
            if is_self:
                you = QLabel("You")
                you.setStyleSheet(
                    f"background-color: {PALETTE['card']}; border: 1px solid {PALETTE['border']};"
                    f"border-radius: 5px; padding: 0px 6px; font-size: 10px; font-weight: 600; color: {PALETTE['muted']};"
                )
                name_row.addWidget(you)
            name_row.addStretch(1)

            meta_row = QHBoxLayout()
            meta_row.setSpacing(5)
            meta_dot = PulsingDot(dot_c, pulsing=is_live, size=10)
            os_lbl = QLabel(f"{plat or role} •")
            os_lbl.setStyleSheet(f"font-size: 11px; color: {PALETTE['muted']};")
            st_lbl = QLabel(st_txt)
            st_lbl.setStyleSheet(f"font-size: 11px; font-weight: 600; color: {dot_c};")
            meta_row.addWidget(meta_dot)
            meta_row.addWidget(os_lbl)
            meta_row.addWidget(st_lbl)
            meta_row.addStretch(1)

            info_col.addLayout(name_row)
            info_col.addLayout(meta_row)
            row.addLayout(info_col, 1)

            # Action buttons / Host badge
            if is_self:
                host_b = QLabel("Host")
                host_b.setStyleSheet(
                    f"background-color: rgba(59, 130, 246, 0.16); color: {PALETTE['primary']};"
                    f"border-radius: 6px; padding: 2px 8px; font-size: 11px; font-weight: 600;"
                )
                row.addWidget(host_b)
            elif dev_id:
                if not online and not is_live:
                    rm_btn = QPushButton("Remove")
                    rm_btn.setObjectName("RemoveBtn")
                    rm_btn.setCursor(Qt.PointingHandCursor)
                    rm_btn.clicked.connect(
                        lambda _c, did=dev_id, dname=dev_name, blk=blocked: self._remove_device(did, dname, blk)
                    )
                    row.addWidget(rm_btn)

                blk_btn = QPushButton("Unblock" if blocked else "Block")
                blk_btn.setObjectName("UnblockBtn" if blocked else "BlockBtn")
                blk_btn.setCursor(Qt.PointingHandCursor)
                blk_btn.clicked.connect(
                    lambda _c, did=dev_id, dname=dev_name, blk=blocked: self._toggle_device_block(did, dname, blk)
                )
                row.addWidget(blk_btn)

            self.devices_layout.addWidget(card)

    # ------------------------------------------------------------------
    # DEVICE ACTIONS
    # ------------------------------------------------------------------
    def _remove_device(self, device_id: str, device_name: str, currently_blocked: bool) -> None:
        note = "\n\nNote: This device will remain blocked." if currently_blocked else ""
        ans = QMessageBox.question(
            self,
            "Remove From List",
            f"Remove '{device_name}' from the device list?\nIt will stay hidden until it comes online again.{note}",
            QMessageBox.Yes | QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return

        def worker():
            try:
                self.auth_client.remove_device(self.cfg, device_id)
                self.sig_device_action_done.emit(True, f"Removed {device_name} from list (will reappear when online)")
            except AuthError as exc:
                self.sig_device_action_done.emit(False, f"Remove failed: {exc}")

        threading.Thread(target=worker, daemon=True).start()

    def _toggle_device_block(self, device_id: str, device_name: str, currently_blocked: bool) -> None:
        if not currently_blocked:
            ans = QMessageBox.question(
                self,
                "Block Device",
                f"Block '{device_name}' from this account?\nIt will be disconnected immediately until unblocked.",
                QMessageBox.Yes | QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                return

        def worker():
            try:
                if currently_blocked:
                    self.auth_client.unblock_device(self.cfg, device_id)
                    self.sig_device_action_done.emit(True, f"Unblocked {device_name}")
                else:
                    self.auth_client.block_device(self.cfg, device_id)
                    self.sig_device_action_done.emit(True, f"Blocked {device_name}")
            except AuthError as exc:
                self.sig_device_action_done.emit(False, f"Device action failed: {exc}")

        threading.Thread(target=worker, daemon=True).start()

    def _on_device_action_done(self, ok: bool, msg: str) -> None:
        self._append_log(msg)
        self.toast.show_message(msg, PALETTE["success"] if ok else PALETTE["error"])
        if not ok:
            QMessageBox.warning(self, "Device Control", msg)

    # ------------------------------------------------------------------
    # ACTIVITY LOG
    # ------------------------------------------------------------------
    def _append_log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        cat = _categorize_log(msg)
        self._log_entries.append((ts, cat, msg))
        if len(self._log_entries) > 120:
            self._log_entries.pop(0)
        self._render_logs()

    def _render_logs(self) -> None:
        while self.log_list_layout.count():
            item = self.log_list_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        filtered = (
            self._log_entries
            if self._log_filter == "all"
            else [e for e in self._log_entries if e[1] == self._log_filter]
        )
        self.lbl_log_count.setText(str(len(filtered)))

        if not filtered:
            empty = QLabel("No activity events match this filter yet.")
            empty.setAlignment(Qt.AlignCenter)
            empty.setStyleSheet(f"color: {PALETTE['muted']}; font-size: 12px; padding: 18px;")
            self.log_list_layout.addWidget(empty)
            return

        color_map = {
            "audio": PALETTE["success"],
            "network": PALETTE["warning"],
            "dictation": PALETTE["primary"],
        }
        for i, (ts, cat, text) in enumerate(filtered):
            row_w = QWidget()
            row_w.setStyleSheet(
                f"background: transparent; border: none;"
                + (f" border-top: 1px solid {PALETTE['card_border']};" if i > 0 else "")
            )
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(0, 5, 0, 5)
            rl.setSpacing(9)
            dot = QLabel("●")
            dot.setStyleSheet(f"color: {color_map.get(cat, PALETTE['muted'])}; font-size: 8px;")
            t_lbl = QLabel(ts)
            t_lbl.setStyleSheet(f"color: {PALETTE['muted']}; font-family: monospace; font-size: 11px;")
            m_lbl = QLabel(text)
            m_lbl.setWordWrap(True)
            m_lbl.setStyleSheet(f"color: {PALETTE['foreground']}; font-family: monospace; font-size: 11px;")
            rl.addWidget(dot, 0, Qt.AlignTop)
            rl.addWidget(t_lbl, 0, Qt.AlignTop)
            rl.addWidget(m_lbl, 1)
            self.log_list_layout.addWidget(row_w)

        self.log_list_layout.addStretch(1)
        QTimer.singleShot(0, lambda: self.log_body_scroll.verticalScrollBar().setValue(
            self.log_body_scroll.verticalScrollBar().maximum()
        ))

    def _set_log_filter(self, key: str) -> None:
        self._log_filter = key
        for k, b in self._log_filter_btns.items():
            b.setObjectName("FilterActive" if k == key else "FilterIdle")
            b.style().unpolish(b)
            b.style().polish(b)
        self._render_logs()

    def _toggle_log_expanded(self) -> None:
        self._log_expanded = not self._log_expanded
        self.log_body_scroll.setVisible(self._log_expanded)
        icon = "chevron_down" if self._log_expanded else "chevron_right"
        self.btn_toggle_log.setIcon(QIcon(render_vector_icon(icon, PALETTE["muted"], 14)))

    def _copy_logs(self) -> None:
        txt = "\n".join(f"[{ts}] {msg}" for ts, _c, msg in self._log_entries)
        QApplication.clipboard().setText(txt)
        self.toast.show_message("Activity log copied")

    def _clear_logs(self) -> None:
        self._log_entries.clear()
        self._render_logs()
        self.toast.show_message("Activity log cleared")

    # ------------------------------------------------------------------
    # AUDIO CONTROLS
    # ------------------------------------------------------------------
    def _update_gain_ui(self) -> None:
        val = int(self.sl_gain.value())
        self.btn_gain_snap.setText(f"{val}%")
        if val == 0:
            self.lbl_gain_hint.setText("Silent")
        elif val == 100:
            self.lbl_gain_hint.setText("Unity (0.0 dB)")
        else:
            db = 20.0 * math.log10(val / 100.0)
            self.lbl_gain_hint.setText(f"{'+' if db > 0 else ''}{db:.1f} dB")

    def _update_jitter_ui(self) -> None:
        ms = int(self.sl_jitter.value())
        self.lbl_jitter_val.setText(f"{ms} ms")
        if ms <= 75:
            txt, col, bg = "Low Latency", PALETTE["warning"], "rgba(245, 158, 11, 0.15)"
        elif ms <= 160:
            txt, col, bg = "Balanced", PALETTE["success"], "rgba(34, 197, 94, 0.15)"
        else:
            txt, col, bg = "High Stability", PALETTE["link"], "rgba(56, 189, 248, 0.15)"
        self.lbl_jitter_hint.setText(txt)
        self.lbl_jitter_hint.setStyleSheet(
            f"background-color: {bg}; color: {col}; border-radius: 6px; padding: 2px 7px; font-size: 11px; font-weight: 600;"
        )

    def _on_gain_changed(self, value: int) -> None:
        self._update_gain_ui()
        if self.engine:
            self.engine.set_gain(value)
        self._save_timer.start()

    def _snap_gain_unity(self) -> None:
        self.sl_gain.setValue(100)
        self.toast.show_message("Output gain snapped to 100%")

    def _on_jitter_changed(self, value: int) -> None:
        self._update_jitter_ui()
        if self.engine:
            self.engine.set_jitter_target_ms(value)
        self._save_timer.start()

    def _reset_audio_controls(self) -> None:
        self.sl_gain.setValue(100)
        self.sl_jitter.setValue(120)
        self.toast.show_message("Audio controls reset (100%, 120 ms)")

    def _on_gate_toggled(self, checked: bool) -> None:
        if self.engine:
            self.engine.set_noise_gate(checked)
        save_config(self.cfg)
        self.toast.show_message("Soft noise gate enabled" if checked else "Soft noise gate disabled")

    def _on_tray_toggled(self, checked: bool) -> None:
        self.cfg.minimize_to_tray = checked
        save_config(self.cfg)
        self.toast.show_message("System tray mode enabled" if checked else "App will quit on window close")

    def _on_backend_changed(self, backend: str) -> None:
        if backend != self.cfg.backend:
            self.cfg.backend = backend
            save_config(self.cfg)
            self.toast.show_message(f"Backend set to {backend}")
            if self.engine:
                self._restart_engine()

    def _populate_windows_devices(self) -> None:
        self.cmb_win_dev.blockSignals(True)
        self.cmb_win_dev.clear()
        devs = WindowsWasapiBackend.list_output_devices()
        if devs:
            self.cmb_win_dev.addItems(devs)
            if self.cfg.windows_output_device:
                widx = self.cmb_win_dev.findText(self.cfg.windows_output_device)
                if widx >= 0:
                    self.cmb_win_dev.setCurrentIndex(widx)
        else:
            self.cmb_win_dev.addItem("Install VB-CABLE first")
        self.cmb_win_dev.blockSignals(False)

    def _on_win_dev_changed(self, name: str) -> None:
        if not name or name == "Install VB-CABLE first":
            return
        self.cfg.windows_output_device = name
        save_config(self.cfg)
        if self.engine:
            self._restart_engine()

    def _copy_virtual_device_name(self) -> None:
        name = self._last_snapshot.virtual_device_name if self._last_snapshot else "Virtual Mic (Phone)"
        QApplication.clipboard().setText(name)
        self.toast.show_message(f'Copied "{name}"')

    def _toggle_mute(self) -> None:
        self._muted = not self._muted
        self.btn_mute.setText("  Unmute Output" if self._muted else "  Mute Output")
        self.btn_mute.setObjectName("MuteBtnActive" if self._muted else "MuteBtnIdle")
        self.btn_mute.setIcon(QIcon(render_vector_icon(
            "mic_off" if self._muted else "mic",
            PALETTE["error"] if self._muted else PALETTE["foreground"],
            14,
        )))
        self.btn_mute.style().unpolish(self.btn_mute)
        self.btn_mute.style().polish(self.btn_mute)
        self.vu_bar.set_muted(self._muted)
        if self.engine:
            self.engine.set_muted(self._muted)
        self._last_conn_key = None
        if self._last_snapshot is not None:
            self._update_snapshot_ui(self._last_snapshot)
        self.toast.show_message(
            "Virtual mic output muted" if self._muted else "Virtual mic output active",
            PALETTE["error"] if self._muted else PALETTE["success"],
        )

    def _toggle_mute_from_tray(self) -> None:
        self._toggle_mute()

    def _logout(self) -> None:
        if self.engine:
            self.engine.stop()
            self.engine = None
        threading.Thread(target=self.auth_client.logout, args=(self.cfg,), daemon=True).start()
        self.cfg.access_token = ""
        self.cfg.refresh_token = ""
        save_config(self.cfg)
        self.stack.setCurrentWidget(self.auth_page)

    def _handle_auth_lost(self, msg: str) -> None:
        if self.engine:
            self.engine.stop()
            self.engine = None
        self.cfg.access_token = ""
        self.cfg.refresh_token = ""
        save_config(self.cfg)
        self.lbl_auth_status.setText(msg)
        self.stack.setCurrentWidget(self.auth_page)
        QMessageBox.warning(self, "Session Expired", msg)

    def _restore_from_tray(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            if self.width() > avail.width() - 16 or self.height() > avail.height() - 32:
                self.resize(
                    min(self.width(), max(360, avail.width() - 24)),
                    min(self.height(), max(440, avail.height() - 48)),
                )
            x = max(avail.x(), min(self.x(), avail.x() + avail.width() - self.width()))
            y = max(avail.y(), min(self.y(), avail.y() + avail.height() - self.height()))
            self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()
        if self.engine is not None:
            self.engine.set_ui_visible(True)
        if self._last_snapshot is not None:
            self._update_snapshot_ui(self._last_snapshot)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.engine is not None:
            self.engine.set_ui_visible(True)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        if self.engine is not None:
            self.engine.set_ui_visible(False)

    # ------------------------------------------------------------------
    # WHISPER MODELS, HOTKEY & DICTATION
    # ------------------------------------------------------------------
    def _refresh_whisper_models_ui(self) -> None:
        self.cmb_whisper_model.blockSignals(True)
        self.cmb_whisper_model.clear()
        statuses = list_models_status()
        selected_idx = 0
        for i, m in enumerate(statuses):
            badge = f"✓ {m['size_text']}" if m["downloaded"] else f"{m['approx_size']}"
            self.cmb_whisper_model.addItem(f"{m['label']} ({badge})", m)
            if m["id"] == self.cfg.whisper_model:
                selected_idx = i
        self.cmb_whisper_model.setCurrentIndex(selected_idx)
        self.cmb_whisper_model.blockSignals(False)
        self._update_selected_model_controls()

    def _update_selected_model_controls(self) -> None:
        data = self.cmb_whisper_model.currentData()
        if not isinstance(data, dict):
            return
        downloaded = bool(data.get("downloaded"))
        self.lbl_model_notes.setText(f"{data.get('notes', '')}  •  Repo: {data.get('repo_id', '')}")
        self.btn_download_model.setEnabled(not downloaded and not self._downloading_model)
        self.btn_download_model.setText("Downloaded ✓" if downloaded else "Download Model")
        self.btn_delete_model.setEnabled(downloaded and not self._downloading_model)
        self.btn_apply_hotkey.setEnabled(downloaded)
        self.btn_test_dictate.setEnabled(downloaded)
        self.btn_load_ram.setEnabled(downloaded)
        self.btn_unload_ram.setEnabled(bool(self.dictation.engine.loaded_model_id))
        if not downloaded and not self.cfg.dictation_enabled:
            self.lbl_hotkey_status.setText("Download the selected Whisper model first to enable shortcut.")
            self.lbl_hotkey_status.setStyleSheet(f"color: {PALETTE['warning']}; font-size: 12px;")

    def _on_whisper_model_changed(self) -> None:
        data = self.cmb_whisper_model.currentData()
        if isinstance(data, dict):
            self.cfg.whisper_model = data["id"]
            save_config(self.cfg)
            self._update_selected_model_controls()

    def _start_model_download(self) -> None:
        data = self.cmb_whisper_model.currentData()
        if not isinstance(data, dict) or self._downloading_model:
            return
        model_id = data["id"]
        self._downloading_model = True
        self._download_cancel.clear()
        self.btn_download_model.setEnabled(False)
        self.btn_delete_model.setEnabled(False)
        self.whisper_prog.setVisible(True)
        self.whisper_prog.setValue(0)
        self.lbl_whisper_dl_status.setText(f"Starting download for {data['label']}...")

        def worker():
            try:
                download_model(
                    model_id,
                    on_progress=lambda pct, msg: self.sig_whisper_progress.emit(pct, msg),
                    cancel_event=self._download_cancel,
                )
                self.sig_whisper_download_done.emit(True, model_id, f"{data['label']} downloaded successfully!")
            except Exception as exc:
                self.sig_whisper_download_done.emit(False, model_id, f"Download failed: {exc}")

        threading.Thread(target=worker, name="vmic-whisper-dl", daemon=True).start()

    def _on_whisper_progress(self, pct: int, msg: str) -> None:
        self.whisper_prog.setValue(pct)
        self.lbl_whisper_dl_status.setText(msg)

    def _on_whisper_download_done(self, ok: bool, model_id: str, msg: str) -> None:
        self._downloading_model = False
        self.whisper_prog.setValue(100 if ok else 0)
        self.lbl_whisper_dl_status.setText(msg)
        self.lbl_whisper_dl_status.setStyleSheet(
            f"color: {PALETTE['success'] if ok else PALETTE['error']}; font-size: 12px;"
        )
        if ok:
            self.cfg.whisper_model = model_id
            save_config(self.cfg)
        self._refresh_whisper_models_ui()

    def _delete_selected_model(self) -> None:
        data = self.cmb_whisper_model.currentData()
        if not isinstance(data, dict) or not data.get("downloaded"):
            return
        reply = QMessageBox.question(
            self,
            "Delete Whisper Model",
            f"Delete '{data['label']}' ({data['size_text']}) from local cache?",
            QMessageBox.Yes | QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        if self.dictation.engine.loaded_model_id == data["id"]:
            self.dictation.engine.unload()
        delete_model(data["id"])
        self.lbl_whisper_dl_status.setText(f"Deleted {data['label']}.")
        self._refresh_whisper_models_ui()

    def _apply_dictation_hotkey(self) -> None:
        if not is_model_downloaded(self.cfg.whisper_model):
            self.lbl_hotkey_status.setText("Download a Whisper model first.")
            return
        seq_str = self.key_edit.keySequence().toString().strip()
        if not seq_str:
            self.lbl_hotkey_status.setText("Press a key combination first (e.g. Ctrl+Alt+Space).")
            self.lbl_hotkey_status.setStyleSheet(f"color: {PALETTE['error']}; font-size: 12px;")
            return
        ok, msg = register_global_hotkey(seq_str, win_manager=self._win_hotkey)
        if ok:
            self.cfg.dictation_hotkey = seq_str
            self.cfg.dictation_enabled = True
            save_config(self.cfg)
            self.lbl_hotkey_status.setText(f"● {msg}")
            self.lbl_hotkey_status.setStyleSheet(f"color: {PALETTE['success']}; font-weight: 600; font-size: 12px;")
            self._append_log(msg)
            self.toast.show_message(f"Shortcut saved: {seq_str}", PALETTE["success"])
        else:
            self.lbl_hotkey_status.setText(msg)
            self.lbl_hotkey_status.setStyleSheet(f"color: {PALETTE['error']}; font-size: 12px;")

    def _remove_dictation_hotkey(self) -> None:
        unregister_global_hotkey(win_manager=self._win_hotkey)
        self.cfg.dictation_enabled = False
        save_config(self.cfg)
        self.lbl_hotkey_status.setText("● Shortcut disabled")
        self.lbl_hotkey_status.setStyleSheet(f"color: {PALETTE['muted']}; font-size: 12px;")

    def _on_pause_changed(self, value: int) -> None:
        self.lbl_pause.setText(f"{value} ms")
        self.cfg.dictation_pause_ms = int(value)
        self._save_timer.start()

    def _save_dictation_opts(self, *_args) -> None:
        self.cfg.whisper_language = self.cmb_lang.currentData() or "auto"
        self.cfg.dictation_input_mode = self.cmb_input_src.currentData() or "auto"
        self.cfg.dictation_realtime_mode = self.sw_realtime.isChecked()
        self.cfg.dictation_auto_paste = self.sw_auto_paste.isChecked()
        self.cfg.dictation_shift_paste = self.sw_shift_paste.isChecked()
        self.cfg.dictation_restore_clipboard = self.sw_restore_clip.isChecked()
        save_config(self.cfg)

    def _on_ram_status_changed(self, loaded_id: str) -> None:
        if loaded_id:
            self.lbl_ram_status.setText(f"● Loaded in RAM: {loaded_id}")
            self.lbl_ram_status.setStyleSheet(f"color: {PALETTE['success']}; font-weight: 600; font-size: 12px;")
            self.btn_unload_ram.setEnabled(True)
        else:
            self.lbl_ram_status.setText("○ RAM: Not loaded (auto-loads when dictation starts)")
            self.lbl_ram_status.setStyleSheet(f"color: {PALETTE['muted']}; font-size: 12px;")
            self.btn_unload_ram.setEnabled(False)

    def _on_dictation_status(self, state: str, message: str, level: float) -> None:
        self._dict_state = state
        badge_map = {
            "listening": ("Listening...", PALETTE["success"], "rgba(34, 197, 94, 0.16)", True),
            "transcribing": ("Transcribing...", PALETTE["link"], "rgba(56, 189, 248, 0.16)", True),
            "done": ("Ready", PALETTE["success"], "rgba(34, 197, 94, 0.14)", False),
            "error": ("Attention", PALETTE["warning"], "rgba(245, 158, 11, 0.16)", False),
        }
        txt, fg, bg, pulse = badge_map.get(state, ("Standby", PALETTE["muted"], PALETTE["content"], False))
        self.lbl_dict_badge.setText(f"● {txt}")
        self.lbl_dict_badge.setStyleSheet(
            f"background-color: {bg}; border: 1px solid {PALETTE['border']};"
            f"border-radius: 10px; padding: 2px 9px; font-size: 11px; color: {fg}; font-weight: 600;"
        )
        self.dot_nav_dict.set_state(fg if state in ("listening", "transcribing") else PALETTE["placeholder"], pulse)
        self.lbl_whisper_state_inline.setText(f"● {message}")
        self.lbl_whisper_state_inline.setStyleSheet(
            f"background-color: {PALETTE['content']}; border: 1px solid {PALETTE['border']};"
            f"border-radius: 8px; padding: 7px 11px; color: {fg}; font-size: 12px; font-weight: 600;"
        )
        self.btn_test_dictate.setText("  Stop Dictation" if state == "listening" else "  Start Live Dictation")
        self._hud.show_state(state, message, level)

    def _on_dictation_transcript(self, text: str, detail: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self._transcript_lines.append((ts, detail, text))
        self.txt_transcripts.appendPlainText(f"[{ts}] ({detail}) {text}")

    def _copy_transcript(self) -> None:
        QApplication.clipboard().setText(self.txt_transcripts.toPlainText().strip())
        self.toast.show_message("Transcript copied")

    def _clear_transcript(self) -> None:
        self._transcript_lines.clear()
        self.txt_transcripts.clear()
        self.toast.show_message("Transcript cleared")

    # ------------------------------------------------------------------
    # SHUTDOWN
    # ------------------------------------------------------------------
    def _quit_app(self) -> None:
        self._force_quit = True
        self.close()

    def closeEvent(self, event) -> None:
        if not self._force_quit and self.cfg.minimize_to_tray and self.tray.tray.isVisible() and self.engine is not None:
            event.ignore()
            self.hide()
            return
        self._download_cancel.set()
        if self._win_hotkey is not None:
            self._win_hotkey.unregister()
        self.dictation.shutdown()
        self.ipc_server.stop()
        self._hud.hide()
        if self.engine is not None:
            self.engine.stop()
            self.engine = None
        self.tray.hide()
        super().closeEvent(event)
        QApplication.quit()
