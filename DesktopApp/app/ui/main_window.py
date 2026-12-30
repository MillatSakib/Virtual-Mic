"""Modern dark PyQt5 GUI for Virtual Mic Desktop (Ubuntu-first, Windows-ready)."""

from __future__ import annotations

from datetime import datetime
import html
import platform
import threading

from PyQt5.QtCore import QEvent, QObject, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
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
    QTabWidget,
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
from .tray import TrayController, create_app_icon, load_logo_pixmap
from .vu_meter import VuMeterWidget

DARK_STYLESHEET = """
QWidget {
    background-color: #060A13;
    color: #E2E8F0;
    font-family: "Inter", "Ubuntu", "Segoe UI", sans-serif;
    font-size: 13px;
}
QFrame#Card {
    background-color: #0D1424;
    border: 1px solid #1E2B45;
    border-radius: 14px;
}
QFrame#SubCard {
    background-color: #131C30;
    border: 1px solid #243352;
    border-radius: 10px;
}
QLabel#SectionLabel {
    color: #64748B;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1px;
    background: transparent;
}
QLineEdit, QComboBox, QPlainTextEdit, QKeySequenceEdit {
    background-color: #111A2E;
    border: 1px solid #283858;
    border-radius: 9px;
    padding: 7px 11px;
    color: #F8FAFC;
}
QLineEdit:focus, QComboBox:focus, QKeySequenceEdit:focus {
    border: 1px solid #38BDF8;
}
QComboBox::drop-down {
    border: none;
    width: 24px;
}
QPushButton {
    background-color: #182338;
    border: 1px solid #2A3B5C;
    border-radius: 9px;
    padding: 7px 14px;
    font-weight: 600;
    color: #E2E8F0;
}
QPushButton:hover {
    background-color: #22324F;
}
QPushButton:disabled {
    color: #64748B;
    background-color: #111827;
    border-color: #1E293B;
}
QPushButton#PrimaryBtn {
    background-color: #2563EB;
    border: none;
    color: #FFFFFF;
}
QPushButton#PrimaryBtn:hover {
    background-color: #3B82F6;
}
QPushButton#PrimaryBtn:disabled {
    background-color: #1E3A5F;
    color: #94A3B8;
}
QPushButton#DangerBtn {
    background-color: #B91C1C;
    border: none;
    color: #FFFFFF;
}
QPushButton#DangerBtn:hover {
    background-color: #DC2626;
}
QSlider::groove:horizontal {
    height: 6px;
    background: #1E2B45;
    border-radius: 3px;
}
QSlider::sub-page:horizontal {
    background: #3B82F6;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #F8FAFC;
    border: 2px solid #3B82F6;
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 8px;
}
QProgressBar {
    background-color: #131C30;
    border: 1px solid #1E2B45;
    border-radius: 7px;
    height: 14px;
    text-align: center;
    font-size: 11px;
    color: #E2E8F0;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #10B981, stop:1 #38BDF8);
    border-radius: 6px;
}
QTabWidget::pane {
    border: none;
}
QTabBar {
    background: transparent;
}
QTabBar::tab {
    background-color: #0D1424;
    color: #94A3B8;
    border: 1px solid #1E2B45;
    border-radius: 9px;
    padding: 7px 16px;
    min-width: 130px;
    margin-right: 6px;
    margin-bottom: 4px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #1A2742;
    color: #F8FAFC;
    border: 1px solid #38BDF8;
}
QScrollArea {
    background: transparent;
    border: none;
}
QScrollBar:vertical {
    background: #060A13;
    width: 7px;
    margin: 0px;
}
QScrollBar::handle:vertical {
    background: #253452;
    min-height: 24px;
    border-radius: 3px;
}
QScrollBar::handle:vertical:hover {
    background: #38BDF8;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
"""


def _wrap_scroll(content: QWidget) -> QScrollArea:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.setWidget(content)
    return scroll


class _WheelGuard(QObject):
    """Prevents accidental mouse-wheel changes on QComboBox/QSlider while scrolling a QScrollArea."""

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

        # Performance caches to prevent redundant Qt stylesheet & layout churn
        self._last_snapshot: ReceiverSnapshot | None = None
        self._last_vdev_key = None
        self._last_conn_key = None
        self._last_vu_pct = -1
        self._last_diag_vals: dict[str, str] = {}
        self._last_devices_sig = None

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

        # Adapt window size gracefully to any screen (720p HD, 768p, 1080p, 4K, scaled)
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            target_w = min(600, max(420, int(avail.width() * 0.90)))
            target_h = min(720, max(460, int(avail.height() * 0.88)))
            self.setMinimumSize(min(400, max(320, avail.width() - 24)), min(420, max(360, avail.height() - 48)))
            self.resize(target_w, target_h)
            self.move(
                avail.x() + (avail.width() - target_w) // 2,
                avail.y() + (avail.height() - target_h) // 2,
            )
        else:
            self.setMinimumSize(400, 420)
            self.resize(560, 640)

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        self.auth_page = self._build_auth_page()
        self.dash_page = self._build_dashboard_page()
        self.stack.addWidget(self.auth_page)
        self.stack.addWidget(self.dash_page)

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

        self._refresh_whisper_models_ui()
        if self.cfg.dictation_enabled and is_model_downloaded(self.cfg.whisper_model):
            ok, msg = register_global_hotkey(self.cfg.dictation_hotkey, win_manager=self._win_hotkey)
            if ok:
                self.lbl_hotkey_status.setText(f"● Active: {self.cfg.dictation_hotkey}")
                self.lbl_hotkey_status.setStyleSheet("color: #22C55E; font-weight: 600;")
            else:
                self.lbl_hotkey_status.setText(msg)

        if self.cfg.access_token and self.cfg.refresh_token:
            self._enter_dashboard()
        else:
            self.stack.setCurrentWidget(self.auth_page)

    def _build_auth_page(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(28, 28, 28, 28)
        outer.setSpacing(14)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(14)
        logo_lbl = QLabel()
        logo_pix = load_logo_pixmap(64)
        if not logo_pix.isNull():
            logo_lbl.setPixmap(logo_pix)
            logo_lbl.setFixedSize(64, 64)
            brand_row.addWidget(logo_lbl)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("Virtual Mic")
        title.setStyleSheet("font-size: 28px; font-weight: 700; color: #F8FAFC;")
        subtitle = QLabel("Sign in with the same account as your Android phone to receive live mic audio.")
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet("color: #94A3B8; font-size: 13px;")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        brand_row.addLayout(title_col, 1)

        card = QFrame()
        card.setObjectName("Card")
        form = QFormLayout(card)
        form.setContentsMargins(20, 20, 20, 20)
        form.setSpacing(12)

        self.in_server = QLineEdit(self.cfg.server_url)
        self.in_server.setPlaceholderText("https://mic.millatsakib.com")
        self.in_device_name = QLineEdit(self.cfg.device_name)
        self.in_email = QLineEdit(self.cfg.email)
        self.in_email.setPlaceholderText("you@example.com")
        self.in_password = QLineEdit()
        self.in_password.setEchoMode(QLineEdit.Password)
        self.in_password.setPlaceholderText("Minimum 6 characters")
        self.in_display_name = QLineEdit(self.cfg.display_name)
        self.in_display_name.setPlaceholderText("Optional (used when creating account)")

        form.addRow("Server URL", self.in_server)
        form.addRow("This PC Name", self.in_device_name)
        form.addRow("Email", self.in_email)
        form.addRow("Password", self.in_password)
        form.addRow("Display Name", self.in_display_name)

        self.lbl_auth_status = QLabel("")
        self.lbl_auth_status.setWordWrap(True)
        self.lbl_auth_status.setStyleSheet("color: #F87171;")

        btn_row = QHBoxLayout()
        self.btn_login = QPushButton("Sign In")
        self.btn_login.setObjectName("PrimaryBtn")
        self.btn_login.clicked.connect(lambda: self._do_auth(is_register=False))

        self.btn_register = QPushButton("Create Account")
        self.btn_register.clicked.connect(lambda: self._do_auth(is_register=True))

        btn_row.addWidget(self.btn_login)
        btn_row.addWidget(self.btn_register)

        outer.addStretch(1)
        outer.addLayout(brand_row)
        outer.addWidget(card)
        outer.addWidget(self.lbl_auth_status)
        outer.addLayout(btn_row)
        outer.addStretch(2)
        return _wrap_scroll(page)

    def _build_dashboard_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        # Top header
        header = QHBoxLayout()
        header.setSpacing(10)
        mini_logo = QLabel()
        mini_pix = load_logo_pixmap(34)
        if not mini_pix.isNull():
            mini_logo.setPixmap(mini_pix)
            mini_logo.setFixedSize(34, 34)
            header.addWidget(mini_logo)
        self.lbl_user = QLabel("")
        self.lbl_user.setStyleSheet("font-weight: 700; font-size: 15px;")
        self.btn_logout = QPushButton("Sign Out")
        self.btn_logout.clicked.connect(self._logout)
        header.addWidget(self.lbl_user)
        header.addStretch(1)
        header.addWidget(self.btn_logout)
        layout.addLayout(header)

        tabs = QTabWidget()
        tabs.setUsesScrollButtons(False)
        tabs.tabBar().setElideMode(Qt.ElideNone)
        tabs.tabBar().setExpanding(False)
        mic_tab = QWidget()
        mic_layout = QVBoxLayout(mic_tab)
        mic_layout.setContentsMargins(2, 8, 6, 6)
        mic_layout.setSpacing(9)

        # Status card
        status_card = QFrame()
        status_card.setObjectName("Card")
        sc_layout = QVBoxLayout(status_card)
        sc_layout.setContentsMargins(16, 14, 16, 14)
        sc_layout.setSpacing(8)

        self.lbl_conn_badge = QLabel("Connecting...")
        self.lbl_conn_badge.setWordWrap(True)
        self.lbl_conn_badge.setStyleSheet("font-size: 16px; font-weight: 700; color: #FBBF24;")
        self.lbl_stream_info = QLabel("Waiting for mobile mic stream...")
        self.lbl_stream_info.setWordWrap(True)
        self.lbl_stream_info.setStyleSheet("color: #94A3B8;")
        self.lbl_vdev = QLabel("Virtual Mic: initializing...")
        self.lbl_vdev.setWordWrap(True)
        self.lbl_vdev.setStyleSheet("color: #38BDF8; font-weight: 600;")

        self.vu_bar = VuMeterWidget()

        sc_layout.addWidget(self.lbl_conn_badge)
        sc_layout.addWidget(self.lbl_stream_info)
        sc_layout.addWidget(self.lbl_vdev)
        sc_layout.addWidget(self.vu_bar)
        mic_layout.addWidget(status_card)

        # Audio controls card
        ctrl_card = QFrame()
        ctrl_card.setObjectName("Card")
        form = QFormLayout(ctrl_card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setSpacing(10)

        gain_row = QHBoxLayout()
        self.sl_gain = QSlider(Qt.Horizontal)
        self.sl_gain.setRange(0, 200)
        self.sl_gain.setValue(self.cfg.gain_percent)
        self.lbl_gain = QLabel(f"{self.cfg.gain_percent}%")
        self.lbl_gain.setMinimumWidth(42)
        self.sl_gain.valueChanged.connect(self._on_gain_changed)
        gain_row.addWidget(self.sl_gain)
        gain_row.addWidget(self.lbl_gain)

        jit_row = QHBoxLayout()
        self.sl_jitter = QSlider(Qt.Horizontal)
        self.sl_jitter.setRange(20, 160)
        self.sl_jitter.setValue(self.cfg.jitter_target_ms)
        self.lbl_jitter = QLabel(f"{self.cfg.jitter_target_ms} ms")
        self.lbl_jitter.setMinimumWidth(48)
        self.sl_jitter.valueChanged.connect(self._on_jitter_changed)
        jit_row.addWidget(self.sl_jitter)
        jit_row.addWidget(self.lbl_jitter)

        self.cb_gate = QCheckBox("Enable soft noise gate")
        self.cb_gate.setChecked(self.cfg.noise_gate_enabled)
        self.cb_gate.toggled.connect(self._on_gate_toggled)

        self.cb_tray = QCheckBox("Keep running in system tray when window is closed")
        self.cb_tray.setChecked(self.cfg.minimize_to_tray)
        self.cb_tray.toggled.connect(self._on_tray_toggled)

        self.cmb_backend = QComboBox()
        self.cmb_backend.addItems(["auto", "windows"] if self._is_windows else ["auto", "pipewire", "pulse", "windows"])
        idx = self.cmb_backend.findText(self.cfg.backend)
        if idx >= 0:
            self.cmb_backend.setCurrentIndex(idx)
        elif self._is_windows:
            self.cmb_backend.setCurrentIndex(0)
        self.cmb_backend.currentTextChanged.connect(self._on_backend_changed)

        self.cmb_win_dev = QComboBox()
        win_dev_row = QHBoxLayout()
        if self._is_windows:
            self._populate_windows_devices()
            self.cmb_win_dev.currentTextChanged.connect(self._on_win_dev_changed)
            btn_refresh_dev = QPushButton("Refresh")
            btn_refresh_dev.setFixedWidth(74)
            btn_refresh_dev.clicked.connect(self._populate_windows_devices)
            win_dev_row.addWidget(self.cmb_win_dev, 1)
            win_dev_row.addWidget(btn_refresh_dev)

        form.addRow("Output Gain", gain_row)
        form.addRow("Jitter Buffer", jit_row)
        form.addRow("Audio Backend", self.cmb_backend)
        if self._is_windows:
            form.addRow("Windows Cable", win_dev_row)
        form.addRow("", self.cb_gate)
        form.addRow("", self.cb_tray)

        self.btn_mute = QPushButton("Mute Output")
        self.btn_mute.clicked.connect(self._toggle_mute)
        form.addRow("", self.btn_mute)
        mic_layout.addWidget(ctrl_card)

        # Active Nodes & Device Security card (connected mobiles/PCs + Block/Unblock)
        nodes_card = QFrame()
        nodes_card.setObjectName("Card")
        nodes_layout = QVBoxLayout(nodes_card)
        nodes_layout.setContentsMargins(16, 12, 16, 12)
        nodes_layout.setSpacing(6)
        self.lbl_nodes_header = QLabel("Active Nodes & Devices (0 Mobiles • 0 PCs)")
        self.lbl_nodes_header.setStyleSheet("font-size: 14px; font-weight: 700; color: #F8FAFC;")
        self.devices_container = QWidget()
        self.devices_layout = QVBoxLayout(self.devices_container)
        self.devices_layout.setContentsMargins(0, 2, 0, 0)
        self.devices_layout.setSpacing(6)
        self.lbl_nodes_empty = QLabel("Connecting to account presence...")
        self.lbl_nodes_empty.setStyleSheet("color: #94A3B8; font-size: 12px;")
        self.devices_layout.addWidget(self.lbl_nodes_empty)
        nodes_layout.addWidget(self.lbl_nodes_header)
        nodes_layout.addWidget(self.devices_container)
        mic_layout.addWidget(nodes_card)

        # Diagnostics card — fixed equal-column grid so changing digits NEVER jitter the layout!
        diag_card = QFrame()
        diag_card.setObjectName("Card")
        diag_grid = QGridLayout(diag_card)
        diag_grid.setContentsMargins(14, 10, 14, 10)
        diag_grid.setHorizontalSpacing(10)
        diag_grid.setVerticalSpacing(6)
        self._diag_labels: dict[str, QLabel] = {}
        diag_specs = [
            ("rtt", "RTT", "-- ms", "#38BDF8"),
            ("buffer", "BUFFER", "-- ms", "#E2E8F0"),
            ("frames", "FRAMES", "0", "#E2E8F0"),
            ("dropped", "DROPPED", "0", "#CBD5E1"),
            ("mobiles", "MOBILES", "0", "#38BDF8"),
            ("pcs", "PCS", "0", "#60A5FA"),
        ]
        for idx, (key, title_txt, init_val, val_color) in enumerate(diag_specs):
            cell = QWidget()
            cell.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            cell.setFixedHeight(32)
            cell.setStyleSheet("background: transparent;")
            cv = QVBoxLayout(cell)
            cv.setContentsMargins(0, 0, 0, 0)
            cv.setSpacing(1)
            tl = QLabel(title_txt)
            tl.setStyleSheet("color: #64748B; font-size: 9px; font-weight: 700; letter-spacing: 0.8px; background: transparent;")
            vl = QLabel(init_val)
            vl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            vl.setFixedHeight(16)
            vl.setStyleSheet(
                f"color: {val_color}; font-family: monospace; font-size: 12px; font-weight: 700; background: transparent;"
            )
            cv.addWidget(tl)
            cv.addWidget(vl)
            self._diag_labels[key] = vl
            diag_grid.addWidget(cell, idx // 3, idx % 3)
            diag_grid.setColumnStretch(idx % 3, 1)
        mic_layout.addWidget(diag_card)

        # Event log
        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setMaximumBlockCount(120)
        self.txt_log.setMinimumHeight(80)
        self.txt_log.setPlaceholderText("Connection & audio events appear here...")
        mic_layout.addWidget(self.txt_log, 1)

        whisper_tab = self._build_whisper_tab()
        tabs.addTab(_wrap_scroll(mic_tab), "Mic && Active Nodes")
        tabs.addTab(_wrap_scroll(whisper_tab), "Whisper Dictation")
        layout.addWidget(tabs, 1)

        return page

    def _build_whisper_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(2, 8, 6, 6)
        layout.setSpacing(9)

        # 1. Model download & selection card
        model_card = QFrame()
        model_card.setObjectName("Card")
        m_layout = QVBoxLayout(model_card)
        m_layout.setContentsMargins(16, 14, 16, 14)
        m_layout.setSpacing(10)

        m_title = QLabel("Local Whisper Model (Speech-to-Text)")
        m_title.setStyleSheet("font-size: 15px; font-weight: 700; color: #F8FAFC;")
        self.cmb_whisper_model = QComboBox()
        self.cmb_whisper_model.currentIndexChanged.connect(self._on_whisper_model_changed)

        self.lbl_model_notes = QLabel("")
        self.lbl_model_notes.setWordWrap(True)
        self.lbl_model_notes.setStyleSheet("color: #94A3B8; font-size: 12px;")

        m_btn_row = QHBoxLayout()
        self.btn_download_model = QPushButton("Download Model")
        self.btn_download_model.setObjectName("PrimaryBtn")
        self.btn_download_model.clicked.connect(self._start_model_download)
        self.btn_delete_model = QPushButton("Delete Model")
        self.btn_delete_model.clicked.connect(self._delete_selected_model)
        m_btn_row.addWidget(self.btn_download_model)
        m_btn_row.addWidget(self.btn_delete_model)

        self.whisper_prog = QProgressBar()
        self.whisper_prog.setRange(0, 100)
        self.whisper_prog.setValue(0)
        self.whisper_prog.setVisible(False)
        self.lbl_whisper_dl_status = QLabel("")
        self.lbl_whisper_dl_status.setStyleSheet("color: #38BDF8; font-size: 12px;")

        m_layout.addWidget(m_title)
        m_layout.addWidget(self.cmb_whisper_model)
        m_layout.addWidget(self.lbl_model_notes)
        m_layout.addLayout(m_btn_row)

        ram_row = QHBoxLayout()
        self.lbl_ram_status = QLabel("○ RAM: Not loaded (auto-loads when dictation starts)")
        self.lbl_ram_status.setStyleSheet("color: #94A3B8; font-size: 12px;")
        self.btn_load_ram = QPushButton("Load in RAM")
        self.btn_load_ram.setFixedHeight(30)
        self.btn_load_ram.clicked.connect(lambda: self.dictation.preload_model(self.cfg.whisper_model))
        self.btn_unload_ram = QPushButton("Unload")
        self.btn_unload_ram.setFixedHeight(30)
        self.btn_unload_ram.clicked.connect(self.dictation.unload_model)
        ram_row.addWidget(self.lbl_ram_status, 1)
        ram_row.addWidget(self.btn_load_ram)
        ram_row.addWidget(self.btn_unload_ram)
        m_layout.addLayout(ram_row)

        m_layout.addWidget(self.whisper_prog)
        m_layout.addWidget(self.lbl_whisper_dl_status)
        layout.addWidget(model_card)

        # 2. Global shortcut key card
        hk_card = QFrame()
        hk_card.setObjectName("Card")
        hk_layout = QVBoxLayout(hk_card)
        hk_layout.setContentsMargins(16, 14, 16, 14)
        hk_layout.setSpacing(10)

        hk_title = QLabel("Global Dictation Shortcut Key")
        hk_title.setStyleSheet("font-size: 15px; font-weight: 700; color: #F8FAFC;")
        hk_desc = QLabel(
            "Press the shortcut in ANY app (Chrome, VS Code, Terminal, Discord) to start speaking. "
            "Press it again to transcribe and type your words directly at the cursor."
        )
        hk_desc.setWordWrap(True)
        hk_desc.setStyleSheet("color: #94A3B8; font-size: 12px;")

        hk_row = QHBoxLayout()
        self.key_edit = QKeySequenceEdit(QKeySequence(self.cfg.dictation_hotkey))
        self.btn_apply_hotkey = QPushButton("Enable / Save Shortcut")
        self.btn_apply_hotkey.setObjectName("PrimaryBtn")
        self.btn_apply_hotkey.clicked.connect(self._apply_dictation_hotkey)
        self.btn_remove_hotkey = QPushButton("Disable")
        self.btn_remove_hotkey.clicked.connect(self._remove_dictation_hotkey)
        hk_row.addWidget(self.key_edit, 1)
        hk_row.addWidget(self.btn_apply_hotkey)
        hk_row.addWidget(self.btn_remove_hotkey)

        self.lbl_hotkey_status = QLabel("● Shortcut inactive")
        self.lbl_hotkey_status.setStyleSheet("color: #94A3B8; font-size: 12px;")

        hk_layout.addWidget(hk_title)
        hk_layout.addWidget(hk_desc)
        hk_layout.addLayout(hk_row)
        hk_layout.addWidget(self.lbl_hotkey_status)
        layout.addWidget(hk_card)

        # 3. Dictation options card
        opt_card = QFrame()
        opt_card.setObjectName("Card")
        opt_form = QFormLayout(opt_card)
        opt_form.setContentsMargins(16, 12, 16, 12)
        opt_form.setSpacing(8)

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
        self.cmb_input_src.addItem("Auto (Phone Virtual Mic if live, else PC Mic)", "auto")
        self.cmb_input_src.addItem("Phone Virtual Mic only", "phone")
        self.cmb_input_src.addItem("PC Local Microphone only", "local")
        si = self.cmb_input_src.findData(self.cfg.dictation_input_mode)
        if si >= 0:
            self.cmb_input_src.setCurrentIndex(si)
        self.cmb_input_src.currentIndexChanged.connect(self._save_dictation_opts)

        self.cb_auto_paste = QCheckBox("Auto-paste transcribed text at cursor")
        self.cb_auto_paste.setChecked(self.cfg.dictation_auto_paste)
        self.cb_auto_paste.toggled.connect(self._save_dictation_opts)

        self.cb_shift_paste = QCheckBox("Terminal paste mode (Ctrl+Shift+V)")
        self.cb_shift_paste.setChecked(self.cfg.dictation_shift_paste)
        self.cb_shift_paste.toggled.connect(self._save_dictation_opts)

        self.cb_restore_clip = QCheckBox("Restore previous clipboard after pasting")
        self.cb_restore_clip.setChecked(self.cfg.dictation_restore_clipboard)
        self.cb_restore_clip.toggled.connect(self._save_dictation_opts)

        self.cb_realtime = QCheckBox("Real-time chunked streaming (transcribe & type while speaking)")
        self.cb_realtime.setChecked(self.cfg.dictation_realtime_mode)
        self.cb_realtime.toggled.connect(self._save_dictation_opts)

        pause_row = QHBoxLayout()
        self.sl_pause = QSlider(Qt.Horizontal)
        self.sl_pause.setRange(350, 1500)
        self.sl_pause.setSingleStep(50)
        self.sl_pause.setValue(int(self.cfg.dictation_pause_ms))
        self.lbl_pause = QLabel(f"{int(self.cfg.dictation_pause_ms)} ms")
        self.lbl_pause.setMinimumWidth(52)
        self.sl_pause.valueChanged.connect(self._on_pause_changed)
        pause_row.addWidget(self.sl_pause)
        pause_row.addWidget(self.lbl_pause)

        self.btn_test_dictate = QPushButton("Start / Stop Dictation Now")
        self.btn_test_dictate.clicked.connect(self.dictation.toggle)

        opt_form.addRow("Language", self.cmb_lang)
        opt_form.addRow("Audio Source", self.cmb_input_src)
        opt_form.addRow("Chunk Pause", pause_row)
        opt_form.addRow("", self.cb_realtime)
        opt_form.addRow("", self.cb_auto_paste)
        opt_form.addRow("", self.cb_shift_paste)
        opt_form.addRow("", self.cb_restore_clip)
        opt_form.addRow("", self.btn_test_dictate)
        layout.addWidget(opt_card)

        # Prevent mouse wheel from accidentally changing combo/slider values while scrolling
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

        # 4. Transcript history
        self.lbl_dict_state = QLabel("Status: Idle")
        self.lbl_dict_state.setStyleSheet("color: #38BDF8; font-weight: 600;")
        layout.addWidget(self.lbl_dict_state)

        self.txt_transcripts = QPlainTextEdit()
        self.txt_transcripts.setReadOnly(True)
        self.txt_transcripts.setMinimumHeight(85)
        self.txt_transcripts.setPlaceholderText("Transcribed text history will appear here...")
        layout.addWidget(self.txt_transcripts, 1)

        return tab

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
        self.lbl_user.setText(f"{self.cfg.display_name or self.cfg.email}  •  {self.cfg.device_name} (You)")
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

    def _update_snapshot_ui(self, snap: ReceiverSnapshot) -> None:
        self._last_snapshot = snap
        # Always keep tray updated (dirty-guarded inside TrayController -> 0 D-Bus spam!)
        self.tray.set_state(snap.connected, snap.streaming, self._muted, snap.publisher_name)

        # Skip ALL Qt widget/stylesheet/layout updates while minimized in system tray!
        if not self.isVisible():
            return

        vdev_key = (snap.last_error, snap.virtual_device_name, snap.backend_name, snap.sample_rate)
        if vdev_key != self._last_vdev_key:
            self._last_vdev_key = vdev_key
            if snap.last_error:
                self.lbl_vdev.setText(f"Audio error: {snap.last_error}")
                self.lbl_vdev.setStyleSheet("color: #F87171; font-weight: 600;")
            else:
                self.lbl_vdev.setText(f"Virtual Mic: {snap.virtual_device_name} [{snap.backend_name} • {snap.sample_rate} Hz]")
                self.lbl_vdev.setStyleSheet("color: #38BDF8; font-weight: 600;")

        conn_key = (snap.connected, snap.streaming, snap.mic_allowed, snap.publisher_name, snap.publisher_platform, snap.mobile_count, snap.virtual_device_name)
        if conn_key != self._last_conn_key:
            self._last_conn_key = conn_key
            if not snap.connected:
                self.lbl_conn_badge.setText("● Reconnecting to Server...")
                self.lbl_conn_badge.setStyleSheet("font-size: 16px; font-weight: 700; color: #FBBF24;")
                self.lbl_stream_info.setText(f"Server: {self.cfg.server_url}")
            elif not snap.mic_allowed:
                self.lbl_conn_badge.setText("● Connected — Mic Listening Paused")
                self.lbl_conn_badge.setStyleSheet("font-size: 16px; font-weight: 700; color: #F59E0B;")
                self.lbl_stream_info.setText("Disabled from your mobile app. Enable 'Mic ON' on phone to resume audio.")
            elif snap.streaming:
                src_plat = f" ({snap.publisher_platform})" if snap.publisher_platform else ""
                self.lbl_conn_badge.setText(f"● LIVE — Streaming from {snap.publisher_name}{src_plat}")
                self.lbl_conn_badge.setStyleSheet("font-size: 16px; font-weight: 700; color: #22C55E;")
                self.lbl_stream_info.setText(f"Select \"{snap.virtual_device_name}\" in Meet / Discord / Zoom / OBS")
            else:
                self.lbl_conn_badge.setText("● Connected — Ready")
                self.lbl_conn_badge.setStyleSheet("font-size: 16px; font-weight: 700; color: #3B82F6;")
                if snap.mobile_count > 0:
                    self.lbl_stream_info.setText(f"{snap.mobile_count} mobile(s) connected — tap Mic on phone to start streaming.")
                else:
                    self.lbl_stream_info.setText("No mobile connected yet. Sign in with the same account on your phone.")

        self._render_active_nodes(snap)

        if snap.streaming and snap.mic_allowed:
            self.vu_bar.set_level(snap.vu_level)
        else:
            self.vu_bar.reset()

        if snap.jitter:
            updates = {
                "rtt": f"{snap.rtt_ms} ms",
                "buffer": f"{snap.jitter.buffered_ms:.0f}/{snap.jitter.target_ms} ms",
                "frames": str(snap.jitter.received_frames),
                "dropped": str(snap.jitter.dropped_late_frames),
                "mobiles": str(snap.mobile_count),
                "pcs": str(snap.desktop_count),
            }
            for key, val in updates.items():
                if self._last_diag_vals.get(key) != val:
                    self._last_diag_vals[key] = val
                    lbl = self._diag_labels.get(key)
                    if lbl is not None:
                        lbl.setText(val)

    def _render_active_nodes(self, snap: ReceiverSnapshot) -> None:
        header_txt = (
            f"Active Nodes & Devices ({snap.mobile_count} Mobile{'s' if snap.mobile_count != 1 else ''} "
            f"• {snap.desktop_count} PC{'s' if snap.desktop_count != 1 else ''})"
        )
        devices = snap.all_devices
        if not devices and (snap.mobiles or snap.desktops):
            devices = [
                {**m, "role": "mobile", "online": True, "blocked": False}
                for m in snap.mobiles
            ] + [
                {**d, "role": "desktop", "online": True, "streaming": False, "blocked": False}
                for d in snap.desktops
            ]

        # Rebuild rows ONLY when device state actually changes (zero flicker, zero CPU waste)
        sig = (
            snap.connected,
            header_txt,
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
        self.lbl_nodes_header.setText(header_txt)

        while self.devices_layout.count():
            item = self.devices_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if not snap.connected:
            lbl = QLabel("Offline — waiting for server connection...")
            lbl.setStyleSheet("color: #94A3B8; font-size: 12px;")
            self.devices_layout.addWidget(lbl)
            return

        if not devices:
            lbl = QLabel("No devices registered yet.")
            lbl.setStyleSheet("color: #64748B; font-size: 12px;")
            self.devices_layout.addWidget(lbl)
            return

        # Sort current PC ("You") to the top for instant clarity
        devices = sorted(
            devices,
            key=lambda d: (0 if str(d.get("deviceId", "")) == self.cfg.device_id else 1),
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

            if blocked:
                dot_color, badge = "#EF4444", "BLOCKED"
            elif streaming:
                dot_color, badge = "#10B981", "LIVE"
            elif role == "desktop" and not mic_allowed:
                dot_color, badge = "#F59E0B", "Mic OFF"
            elif online:
                dot_color, badge = ("#38BDF8" if role == "mobile" else "#60A5FA"), "Online"
            else:
                dot_color, badge = "#64748B", "Offline"

            self_tag = " <span style='background-color:#152C47;color:#7DD3FC;font-weight:700;'>&nbsp;You&nbsp;</span>" if is_self else ""
            row_frame = QFrame()
            row_frame.setObjectName("SubCard")
            row = QHBoxLayout(row_frame)
            row.setContentsMargins(10, 7, 10, 7)
            row.setSpacing(8)

            lbl = QLabel(
                f"<span style='color:{dot_color};'>●</span> <b>{html.escape(dev_name)}</b>{self_tag} "
                f"<span style='color:#64748B;'>• {html.escape(plat)}</span> "
                f"<span style='color:{dot_color};font-weight:600;'>— {badge}</span>"
            )
            lbl.setTextFormat(Qt.RichText)
            lbl.setWordWrap(True)
            lbl.setStyleSheet("font-size: 12px; background: transparent; border: none;")
            row.addWidget(lbl, 1)

            if not is_self and dev_id:
                if not online:
                    rm_btn = QPushButton("Remove")
                    rm_btn.setFixedHeight(26)
                    rm_btn.setStyleSheet(
                        "padding: 2px 11px; font-size: 11px; border-radius: 7px; "
                        "background-color: #1E293B; border: 1px solid #334155; color: #CBD5E1;"
                    )
                    rm_btn.clicked.connect(
                        lambda _c, did=dev_id, dname=dev_name, blk=blocked: self._remove_device(did, dname, blk)
                    )
                    row.addWidget(rm_btn)

                btn = QPushButton("Unblock" if blocked else "Block")
                btn.setFixedHeight(26)
                btn.setStyleSheet(
                    "padding: 2px 11px; font-size: 11px; border-radius: 7px; background-color: #047857; border: none; color: #ECFDF5;"
                    if blocked
                    else "padding: 2px 11px; font-size: 11px; border-radius: 7px; background-color: #991B1B; border: none; color: #FEF2F2;"
                )
                btn.clicked.connect(lambda _c, did=dev_id, dname=dev_name, blk=blocked: self._toggle_device_block(did, dname, blk))
                row.addWidget(btn)

            self.devices_layout.addWidget(row_frame)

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
        if not ok:
            QMessageBox.warning(self, "Device Control", msg)

    def _append_log(self, msg: str) -> None:
        self.txt_log.appendPlainText(msg)

    def _on_gain_changed(self, value: int) -> None:
        self.lbl_gain.setText(f"{value}%")
        if self.engine:
            self.engine.set_gain(value)
        self._save_timer.start()

    def _on_jitter_changed(self, value: int) -> None:
        self.lbl_jitter.setText(f"{value} ms")
        if self.engine:
            self.engine.set_jitter_target_ms(value)
        self._save_timer.start()

    def _on_gate_toggled(self, checked: bool) -> None:
        if self.engine:
            self.engine.set_noise_gate(checked)
        save_config(self.cfg)

    def _on_tray_toggled(self, checked: bool) -> None:
        self.cfg.minimize_to_tray = checked
        save_config(self.cfg)

    def _on_backend_changed(self, backend: str) -> None:
        if backend != self.cfg.backend:
            self.cfg.backend = backend
            save_config(self.cfg)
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

    def _toggle_mute(self) -> None:
        self._muted = not self._muted
        self.btn_mute.setText("Unmute Output" if self._muted else "Mute Output")
        self.btn_mute.setObjectName("DangerBtn" if self._muted else "")
        self.btn_mute.style().unpolish(self.btn_mute)
        self.btn_mute.style().polish(self.btn_mute)
        if self.engine:
            self.engine.set_muted(self._muted)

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
        # Re-clamp window to the active screen (handles monitor switching / HD projectors)
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            if self.width() > avail.width() - 16 or self.height() > avail.height() - 32:
                self.resize(
                    min(self.width(), max(400, avail.width() - 24)),
                    min(self.height(), max(420, avail.height() - 48)),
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

    def _refresh_whisper_models_ui(self) -> None:
        self.cmb_whisper_model.blockSignals(True)
        self.cmb_whisper_model.clear()
        statuses = list_models_status()
        selected_idx = 0
        for i, m in enumerate(statuses):
            badge = f"✓ Downloaded ({m['size_text']})" if m["downloaded"] else f"Not downloaded ({m['approx_size']})"
            self.cmb_whisper_model.addItem(f"{m['label']} — {badge}", m)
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

        # Only allow enabling dictation shortcut after selected Whisper model is downloaded
        self.btn_apply_hotkey.setEnabled(downloaded)
        self.btn_test_dictate.setEnabled(downloaded)
        self.btn_load_ram.setEnabled(downloaded)
        self.btn_unload_ram.setEnabled(bool(self.dictation.engine.loaded_model_id))
        if not downloaded and not self.cfg.dictation_enabled:
            self.lbl_hotkey_status.setText("Download the selected Whisper model first to enable shortcut.")
            self.lbl_hotkey_status.setStyleSheet("color: #FBBF24; font-size: 12px;")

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
            f"color: {'#22C55E' if ok else '#F87171'}; font-size: 12px;"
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
            self.lbl_hotkey_status.setStyleSheet("color: #F87171; font-size: 12px;")
            return
        ok, msg = register_global_hotkey(seq_str, win_manager=self._win_hotkey)
        if ok:
            self.cfg.dictation_hotkey = seq_str
            self.cfg.dictation_enabled = True
            save_config(self.cfg)
            self.lbl_hotkey_status.setText(f"● {msg}")
            self.lbl_hotkey_status.setStyleSheet("color: #22C55E; font-weight: 600; font-size: 12px;")
            self._append_log(msg)
        else:
            self.lbl_hotkey_status.setText(msg)
            self.lbl_hotkey_status.setStyleSheet("color: #F87171; font-size: 12px;")

    def _remove_dictation_hotkey(self) -> None:
        unregister_global_hotkey(win_manager=self._win_hotkey)
        self.cfg.dictation_enabled = False
        save_config(self.cfg)
        self.lbl_hotkey_status.setText("● Shortcut disabled")
        self.lbl_hotkey_status.setStyleSheet("color: #94A3B8; font-size: 12px;")

    def _on_pause_changed(self, value: int) -> None:
        self.lbl_pause.setText(f"{value} ms")
        self.cfg.dictation_pause_ms = int(value)
        self._save_timer.start()

    def _save_dictation_opts(self) -> None:
        self.cfg.whisper_language = self.cmb_lang.currentData() or "auto"
        self.cfg.dictation_input_mode = self.cmb_input_src.currentData() or "auto"
        self.cfg.dictation_realtime_mode = self.cb_realtime.isChecked()
        self.cfg.dictation_auto_paste = self.cb_auto_paste.isChecked()
        self.cfg.dictation_shift_paste = self.cb_shift_paste.isChecked()
        self.cfg.dictation_restore_clipboard = self.cb_restore_clip.isChecked()
        save_config(self.cfg)

    def _on_ram_status_changed(self, loaded_id: str) -> None:
        if loaded_id:
            self.lbl_ram_status.setText(f"● Loaded in RAM: {loaded_id}")
            self.lbl_ram_status.setStyleSheet("color: #22C55E; font-weight: 600; font-size: 12px;")
            self.btn_unload_ram.setEnabled(True)
        else:
            self.lbl_ram_status.setText("○ RAM: Not loaded (auto-loads when dictation starts)")
            self.lbl_ram_status.setStyleSheet("color: #94A3B8; font-size: 12px;")
            self.btn_unload_ram.setEnabled(False)

    def _on_dictation_status(self, state: str, message: str, level: float) -> None:
        self.lbl_dict_state.setText(f"Status: {message}")
        color = {
            "listening": "#EF4444",
            "transcribing": "#38BDF8",
            "done": "#22C55E",
            "error": "#F59E0B",
        }.get(state, "#94A3B8")
        self.lbl_dict_state.setStyleSheet(f"color: {color}; font-weight: 600;")
        self.btn_test_dictate.setText("Stop && Transcribe" if state == "listening" else "Start / Stop Dictation Now")
        self._hud.show_state(state, message, level)

    def _on_dictation_transcript(self, text: str, detail: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.txt_transcripts.appendPlainText(f"[{ts}] ({detail}) {text}")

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
