from __future__ import annotations

import datetime
import subprocess
import sys
from collections import deque
from pathlib import Path
from typing import Deque, Dict, List, Optional

import requests
from PySide6.QtCore import QPoint, QProcess, QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QColor, QDesktopServices, QMouseEvent, QPainter, QPainterPath, QPen, QTextCursor

try:
    from PySide6.QtWebEngineWidgets import QWebEngineView  # type: ignore

    _WEBENGINE_AVAILABLE = True
except Exception:
    QWebEngineView = None  # type: ignore
    _WEBENGINE_AVAILABLE = False
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

STUDIO_ROOT = Path(__file__).resolve().parent.parent
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from core.reaction_engine import (
    EDGE_VOICES,
    KOKORO_VOICES,
    ReactionEngine,
    create_tts_provider,
    list_rvc_models,
)
from core.studio_config import (
    StudioConfig,
    VOICE_PERSONA_PRESETS,
    apply_voice_persona_preset,
    load_studio_config,
    save_studio_config,
)
from core.vision_provider import BACKEND_PRESET_URLS
from ui.setup_wizard import PatchWorkerThread, SetupWizardDialog, detect_local_paths


MODERN_2026_QSS = """
QMainWindow, QWidget {
    background-color: #090b10;
    color: #e5e9f0;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
}
QFrame#Shell {
    background-color: #090b10;
    border: 1px solid #171c28;
    border-radius: 12px;
}
QFrame#TitleBar {
    background-color: #0c0f17;
    border: none;
    border-top-left-radius: 12px;
    border-top-right-radius: 12px;
}
QFrame#BottomBar {
    background-color: #0c0f17;
    border: none;
    border-bottom-left-radius: 12px;
    border-bottom-right-radius: 12px;
}
QFrame#Sidebar {
    background-color: #0c0f17;
    border: none;
}
QFrame#Card, QFrame#HeroCard {
    background-color: #121621;
    border: none;
    border-radius: 12px;
}
QFrame#FeedRow {
    background-color: #171c2a;
    border: none;
    border-radius: 8px;
}
QFrame#StatusPill {
    background-color: #151a27;
    border: none;
    border-radius: 12px;
}
QScrollArea {
    background-color: #090b10;
    border: none;
}
QScrollBar:vertical {
    background: transparent;
    width: 7px;
    margin: 2px 0px;
}
QScrollBar::handle:vertical {
    background: #232a3c;
    border-radius: 3px;
    min-height: 28px;
}
QScrollBar::handle:vertical:hover {
    background: #384461;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QLabel#PageTitle {
    font-size: 20px;
    font-weight: 700;
    color: #f8fafc;
    letter-spacing: -0.2px;
}
QLabel#PageSub {
    font-size: 12px;
    color: #6b7690;
}
QLabel#CardTitle {
    font-size: 10px;
    font-weight: 700;
    color: #6b7690;
    letter-spacing: 1.4px;
}
QLabel#HeroValue {
    font-size: 20px;
    font-weight: 700;
    color: #f8fafc;
    font-family: "Consolas", monospace;
}
QLabel#MetricValue {
    font-size: 15px;
    font-weight: 700;
    color: #f1f5f9;
    font-family: "Consolas", monospace;
}
QLabel#Muted {
    color: #6b7690;
    font-size: 12px;
}
QPushButton#WinBtn, QPushButton#WinCloseBtn {
    background-color: transparent;
    border: none;
    border-radius: 6px;
    color: #7c879f;
    font-size: 14px;
    font-weight: 500;
    padding: 0px;
    min-width: 30px;
    max-width: 30px;
    min-height: 26px;
    max-height: 26px;
}
QPushButton#WinBtn:hover {
    background-color: #1c2233;
    color: #f8fafc;
}
QPushButton#WinCloseBtn:hover {
    background-color: #e11d48;
    color: #ffffff;
}
QPushButton#NavBtn {
    background-color: transparent;
    border: none;
    border-radius: 8px;
    padding: 10px 12px;
    margin: 1px 10px;
    text-align: left;
    color: #7c879f;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#NavBtn:hover {
    background-color: #151a28;
    color: #e2e8f0;
}
QPushButton#NavBtn:checked {
    background-color: #192235;
    color: #f8fafc;
}
QLineEdit, QComboBox, QSpinBox {
    background-color: #0d1018;
    border: 1px solid #1d2434;
    border-radius: 8px;
    padding: 7px 11px;
    min-height: 20px;
    color: #f8fafc;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border: 1px solid #00e5ff;
}
QLineEdit:disabled {
    color: #525d75;
    background-color: #0a0c12;
}
QComboBox::drop-down {
    border: none;
    width: 24px;
}
/* Modern surface button hierarchy */
QPushButton {
    background-color: #181e2c;
    border: none;
    border-radius: 8px;
    padding: 8px 14px;
    color: #dbe3f0;
    font-weight: 600;
    font-size: 12px;
}
QPushButton:hover {
    background-color: #212a3d;
    color: #f8fafc;
}
QPushButton:disabled {
    color: #465066;
    background-color: #10141e;
}
QPushButton#PrimaryBtn {
    background-color: #00e5ff;
    color: #06090f;
    font-weight: 700;
    padding: 8px 18px;
}
QPushButton#PrimaryBtn:hover {
    background-color: #38ecff;
    color: #06090f;
}
QPushButton#DangerBtn {
    background-color: rgba(244, 63, 94, 0.14);
    color: #fb7185;
}
QPushButton#DangerBtn:hover {
    background-color: rgba(244, 63, 94, 0.28);
    color: #ffe4e6;
}
QPushButton#DangerBtn:disabled {
    background-color: #12151f;
    color: #465066;
}
QPushButton#PresetPill {
    border-radius: 14px;
    padding: 6px 14px;
    background-color: #191f2e;
    color: #cbd5e1;
    font-size: 12px;
}
QPushButton#PresetPill:hover {
    background-color: #222d44;
    color: #00e5ff;
}
QPushButton#LogsToggleBtn:checked {
    background-color: #1f2a40;
    color: #00e5ff;
}
QCheckBox {
    spacing: 10px;
    color: #e2e8f0;
    font-size: 13px;
    padding: 4px 0px;
}
QCheckBox::indicator {
    width: 17px;
    height: 17px;
    border-radius: 5px;
    border: none;
    background-color: #1d2436;
}
QCheckBox::indicator:checked {
    background-color: #00e5ff;
}
QSlider::groove:horizontal {
    height: 6px;
    background: #1a2030;
    border-radius: 3px;
}
QSlider::sub-page:horizontal {
    background: #00e5ff;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    width: 14px;
    height: 14px;
    margin: -4px 0;
    border-radius: 7px;
    background: #f8fafc;
}
QTextEdit {
    background-color: #0b0e15;
    border: none;
    border-radius: 8px;
    padding: 10px;
    color: #cbd5e1;
    font-family: "Consolas", monospace;
    font-size: 11px;
}
"""

CHEMICAL_SPECS = [
    ("dopamine", "DOPAMINE", "#00e5ff"),
    ("cortisol", "CORTISOL", "#f43f5e"),
    ("serotonin", "SEROTONIN", "#22c55e"),
    ("norepinephrine", "NOREPINEPHRINE", "#60a5fa"),
    ("boredom", "BOREDOM", "#f59e0b"),
    ("loneliness", "LONELINESS", "#e879f9"),
    ("curiosity", "CURIOSITY", "#38bdf8"),
    ("adenosine", "ADENOSINE", "#a78bfa"),
    ("melatonin", "MELATONIN", "#818cf8"),
]

TOP_DECK_DRIVES = [
    ("dopamine", "DOPAMINE", "#00e5ff"),
    ("cortisol", "CORTISOL", "#f43f5e"),
    ("curiosity", "CURIOSITY", "#38bdf8"),
    ("boredom", "BOREDOM", "#f59e0b"),
]


class BrainWaveformCanvas(QWidget):
    """Real-time antialiased QPainter sparkline canvas for all 9 chemical channels."""

    def __init__(self, parent: Optional[QWidget] = None, max_samples: int = 60):
        super().__init__(parent)
        self.max_samples = max(10, int(max_samples))
        self.history: Dict[str, Deque[float]] = {k: deque(maxlen=self.max_samples) for k, _, _ in CHEMICAL_SPECS}
        self._online = False
        self.setMinimumHeight(135)

    def push_sample(self, chemicals: Dict[str, float]):
        self._online = True
        for k, _, _ in CHEMICAL_SPECS:
            v = max(0.0, min(1.0, float(chemicals.get(k, 0.0))))
            self.history[k].append(v)
        self.update()

    def set_offline(self):
        self._online = False
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        pad_x, pad_y = 10, 10
        inner_w = max(1, w - 2 * pad_x)
        inner_h = max(1, h - 2 * pad_y)

        # Background card fill
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#0b0e15"))
        p.drawRoundedRect(0, 0, w, h, 8, 8)

        # Subtle horizontal grid lines
        grid_pen = QPen(QColor("#1a2030"))
        grid_pen.setWidth(1)
        p.setPen(grid_pen)
        for frac in (0.25, 0.5, 0.75):
            y = int(pad_y + inner_h * frac)
            p.drawLine(pad_x, y, w - pad_x, y)

        if not self._online or not any(len(dq) >= 2 for dq in self.history.values()):
            p.setPen(QColor("#525d75"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Waiting for live biochemical telemetry…")
            return

        for key, _title, hex_col in CHEMICAL_SPECS:
            dq = self.history[key]
            if len(dq) < 2:
                continue
            path = QPainterPath()
            n = len(dq)
            step_x = inner_w / float(max(1, self.max_samples - 1))
            start_x = pad_x + (self.max_samples - n) * step_x
            for i, val in enumerate(dq):
                x = start_x + i * step_x
                y = pad_y + inner_h * (1.0 - val)
                if i == 0:
                    path.moveTo(x, y)
                else:
                    path.lineTo(x, y)
            pen = QPen(QColor(hex_col))
            pen.setWidthF(1.75)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)


class StatusPill(QFrame):
    """Compact rounded status pill with a glowing 6px status dot."""

    def __init__(self, text: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("StatusPill")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 4, 10, 4)
        lay.setSpacing(6)

        self.dot = QLabel()
        self.dot.setFixedSize(6, 6)
        self.label = QLabel(text)
        self.label.setStyleSheet("color: #7c879f; font-family: Consolas; font-size: 10px; font-weight: 700; background: transparent;")
        lay.addWidget(self.dot)
        lay.addWidget(self.label)
        self.set_state("offline", text)

    def set_state(self, state: str, text: str):
        colors = {
            "online": ("#22c55e", "#d1fae5"),
            "muted": ("#f43f5e", "#fecdd3"),
            "offline": ("#64748b", "#7c879f"),
        }
        dot_col, text_col = colors.get(state, colors["offline"])
        self.dot.setStyleSheet(f"background-color: {dot_col}; border-radius: 3px;")
        self.label.setText(text)
        self.label.setStyleSheet(
            f"color: {text_col}; font-family: Consolas; font-size: 10px; font-weight: 700; background: transparent;"
        )


class TitleBar(QFrame):
    """Integrated frameless title bar with drag-to-move and double-click maximize."""

    def __init__(self, window: QMainWindow):
        super().__init__(window)
        self._win = window
        self._drag_pos: Optional[QPoint] = None
        self.setObjectName("TitleBar")
        self.setFixedHeight(48)

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton and not self._win.isMaximized():
            self._drag_pos = event.globalPosition().toPoint() - self._win.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent):
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._win.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, _event: QMouseEvent):
        self._drag_pos = None

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            if self._win.isMaximized():
                self._win.showNormal()
            else:
                self._win.showMaximized()
            event.accept()


class TelemetryPollThread(QThread):
    """Background polling worker so HTTP timeouts never stall the Qt main GUI thread."""

    alife_ready = Signal(dict)
    alife_offline = Signal()
    health_ready = Signal(bool, bool)

    def __init__(self, flask_port: int, mateengine_port: int, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.flask_port = int(flask_port)
        self.mateengine_port = int(mateengine_port)
        self._stop = False
        self._session = requests.Session()

    def stop(self):
        self._stop = True

    def run(self):
        tick = 0
        while not self._stop:
            # Poll A-Life state every ~1.2s off the GUI thread
            try:
                r = self._session.get(f"http://127.0.0.1:{self.flask_port}/api/alife/state", timeout=0.4)
                if r.status_code == 200:
                    self.alife_ready.emit(r.json())
                else:
                    self.alife_offline.emit()
            except Exception:
                self.alife_offline.emit()

            # Poll health badges every ~3.6s
            if tick % 3 == 0:
                b_ok = False
                m_ok = False
                try:
                    b_ok = self._session.get(f"http://127.0.0.1:{self.flask_port}/health", timeout=0.35).status_code < 500
                except Exception:
                    pass
                try:
                    m_ok = self._session.get(f"http://127.0.0.1:{self.mateengine_port}/api/status", timeout=0.35).status_code < 500
                except Exception:
                    pass
                self.health_ready.emit(b_ok, m_ok)

            tick += 1
            for _ in range(12):
                if self._stop:
                    break
                self.msleep(100)


class AlphaVisionStudioWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AlphaVision // Studio")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        # Avoid WA_TranslucentBackground so Windows DWM moves/scrolls/switches smoothly
        self.setMinimumSize(1020, 680)
        self.resize(1160, 740)
        self.setStyleSheet(MODERN_2026_QSS)

        self.config: StudioConfig = load_studio_config()
        self._proc: Optional[QProcess] = None
        self._patch_thread: Optional[PatchWorkerThread] = None
        self._reaction_tester: Optional[ReactionEngine] = None
        self._last_ticker_sig: Optional[tuple] = None
        self._alife_bars: Dict[str, QProgressBar] = {}
        self._deck_drive_bars: Dict[str, QProgressBar] = {}
        self._feed_entries: Deque[str] = deque(maxlen=8)
        self._feed_rows: List[QLabel] = []

        self._auto_fill_paths()
        self._build_ui()
        self._load_into_ui()

        self._poll_thread = TelemetryPollThread(
            self.config.ports.flask_port,
            self.config.ports.mateengine_port,
            self,
        )
        self._poll_thread.alife_ready.connect(self._apply_alife_data)
        self._poll_thread.alife_offline.connect(self._set_alife_offline)
        self._poll_thread.health_ready.connect(self._apply_health_badges)
        self._poll_thread.start()

        if not self.config.setup_complete:
            QTimer.singleShot(150, self._on_open_wizard)

    def _auto_fill_paths(self):
        me_dir, st_dir, dn_path = detect_local_paths()
        if not self.config.paths.mateengine_dir and me_dir:
            self.config.paths.mateengine_dir = me_dir
        if not self.config.paths.sillytavern_dir and st_dir:
            self.config.paths.sillytavern_dir = st_dir
        if not self.config.paths.dnlib_path and dn_path:
            self.config.paths.dnlib_path = dn_path

    # ------------------------------------------------------------------
    # Reusable Card & Scroll Page Builders
    # ------------------------------------------------------------------
    @staticmethod
    def _make_card(object_name: str = "Card", margins: tuple = (20, 18, 20, 18), spacing: int = 12) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName(object_name)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(*margins)
        lay.setSpacing(spacing)
        return card, lay

    @staticmethod
    def _make_scroll_page(title: str, subtitle: str) -> tuple[QScrollArea, QVBoxLayout]:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        inner.setStyleSheet("background-color: #090b10;")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(16)

        header = QVBoxLayout()
        header.setSpacing(2)
        t_lbl = QLabel(title)
        t_lbl.setObjectName("PageTitle")
        s_lbl = QLabel(subtitle)
        s_lbl.setObjectName("PageSub")
        header.addWidget(t_lbl)
        header.addWidget(s_lbl)
        lay.addLayout(header)

        scroll.setWidget(inner)
        return scroll, lay

    @staticmethod
    def _section_label(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("CardTitle")
        return lbl

    # ------------------------------------------------------------------
    # Main Shell Construction
    # ------------------------------------------------------------------
    def _build_ui(self):
        shell = QFrame()
        shell.setObjectName("Shell")
        self.setCentralWidget(shell)
        outer = QVBoxLayout(shell)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Frameless Custom Integrated Title Bar
        title_bar = TitleBar(self)
        top_lay = QHBoxLayout(title_bar)
        top_lay.setContentsMargins(18, 0, 12, 0)
        top_lay.setSpacing(10)

        brand_mark = QLabel("◆")
        brand_mark.setStyleSheet("color: #00e5ff; font-size: 14px; background: transparent;")
        brand = QLabel("ALPHAVISION")
        brand.setStyleSheet("color: #f8fafc; font-size: 13px; font-weight: 800; letter-spacing: 2px; background: transparent;")
        brand_sub = QLabel("// STUDIO")
        brand_sub.setStyleSheet("color: #56627a; font-size: 11px; font-weight: 600; letter-spacing: 1.5px; background: transparent;")
        top_lay.addWidget(brand_mark)
        top_lay.addWidget(brand)
        top_lay.addWidget(brand_sub)
        top_lay.addStretch(1)

        self.bridge_pill = StatusPill("BRIDGE :5001")
        self.avatar_pill = StatusPill("AVATAR :8787")
        self.privacy_pill = StatusPill("PRIVACY")
        top_lay.addWidget(self.bridge_pill)
        top_lay.addWidget(self.avatar_pill)
        top_lay.addWidget(self.privacy_pill)
        top_lay.addSpacing(8)

        min_btn = QPushButton("–")
        min_btn.setObjectName("WinBtn")
        min_btn.clicked.connect(self.showMinimized)
        max_btn = QPushButton("□")
        max_btn.setObjectName("WinBtn")
        max_btn.clicked.connect(self._toggle_maximize)
        cls_btn = QPushButton("×")
        cls_btn.setObjectName("WinCloseBtn")
        cls_btn.clicked.connect(self.close)
        top_lay.addWidget(min_btn)
        top_lay.addWidget(max_btn)
        top_lay.addWidget(cls_btn)
        outer.addWidget(title_bar)

        # Center Body: Slim Sidebar + Stacked Pages
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(158)
        side_lay = QVBoxLayout(sidebar)
        side_lay.setContentsMargins(0, 14, 0, 14)
        side_lay.setSpacing(3)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        nav_items = [
            "◈   Deck",
            "◎   Brain",
            "♪   Voice",
            "◉   Perception",
            "⚙   Setup",
        ]
        self._nav_buttons: List[QPushButton] = []
        for idx, label in enumerate(nav_items):
            btn = QPushButton(label)
            btn.setObjectName("NavBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _chk=False, i=idx: self._stack.setCurrentIndex(i))
            self._nav_group.addButton(btn, idx)
            self._nav_buttons.append(btn)
            side_lay.addWidget(btn)
        side_lay.addStretch(1)

        local_lbl = QLabel("LOCALHOST ONLY\n127.0.0.1")
        local_lbl.setStyleSheet("color: #475569; font-family: Consolas; font-size: 10px; padding: 8px 18px; background: transparent;")
        side_lay.addWidget(local_lbl)
        body.addWidget(sidebar)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_deck_page())
        self._stack.addWidget(self._build_brain_page())
        self._stack.addWidget(self._build_voice_page())
        self._stack.addWidget(self._build_perception_page())
        self._stack.addWidget(self._build_setup_page())
        body.addWidget(self._stack, stretch=1)

        self._nav_buttons[0].setChecked(True)
        self._stack.setCurrentIndex(0)
        outer.addLayout(body, stretch=1)

        # Collapsible Console Drawer (Hidden by Default)
        self._log_drawer = QFrame()
        self._log_drawer.setStyleSheet("background-color: #090b10;")
        drawer_lay = QVBoxLayout(self._log_drawer)
        drawer_lay.setContentsMargins(18, 6, 18, 8)
        drawer_lay.setSpacing(4)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFixedHeight(165)
        drawer_lay.addWidget(self.log_view)
        self._log_drawer.setVisible(False)
        outer.addWidget(self._log_drawer)

        # Persistent Bottom Action Bar (ONE primary button hierarchy)
        bot_bar = QFrame()
        bot_bar.setObjectName("BottomBar")
        bot_bar.setFixedHeight(58)
        bot_lay = QHBoxLayout(bot_bar)
        bot_lay.setContentsMargins(18, 0, 18, 0)
        bot_lay.setSpacing(8)

        self.save_btn = QPushButton("Save Config")
        self.save_btn.clicked.connect(self._save_from_ui)
        self.logs_toggle_btn = QPushButton("LOGS")
        self.logs_toggle_btn.setObjectName("LogsToggleBtn")
        self.logs_toggle_btn.setCheckable(True)
        self.logs_toggle_btn.setChecked(False)
        self.logs_toggle_btn.toggled.connect(self._log_drawer.setVisible)

        self.start_btn = QPushButton("START BRIDGE")
        self.start_btn.clicked.connect(self._on_start)
        self.launch_me_btn = QPushButton("LAUNCH AVATAR")
        self.launch_me_btn.clicked.connect(self._on_launch_mateengine)
        self.launch_all_btn = QPushButton("LAUNCH ALL")
        self.launch_all_btn.setObjectName("PrimaryBtn")
        self.launch_all_btn.clicked.connect(self._on_launch_all)
        self.stop_btn = QPushButton("STOP")
        self.stop_btn.setObjectName("DangerBtn")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._on_stop)

        bot_lay.addWidget(self.save_btn)
        bot_lay.addWidget(self.logs_toggle_btn)
        bot_lay.addStretch(1)
        bot_lay.addWidget(self.start_btn)
        bot_lay.addWidget(self.launch_me_btn)
        bot_lay.addWidget(self.launch_all_btn)
        bot_lay.addWidget(self.stop_btn)
        outer.addWidget(bot_bar)

    def _toggle_maximize(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    # ------------------------------------------------------------------
    # Page 1: DECK — 2-Column Bento Grid
    # ------------------------------------------------------------------
    def _build_deck_page(self) -> QScrollArea:
        page, lay = self._make_scroll_page(
            "Live A-Life Node Graph",
            "Interactive ComfyUI-style signal graph across sensors, privacy gates, 9 chemicals, memory, and avatar output.",
        )

        # Embedded Hardware-Accelerated ComfyUI-Style Interactive Node Graph
        graph_card, g_lay = self._make_card(margins=(12, 12, 12, 12), spacing=8)
        g_head = QHBoxLayout()
        g_head.addWidget(self._section_label("REAL-TIME INTERACTIVE SIGNAL GRAPH (5 COLUMNS · 27 NODES)"))
        g_head.addStretch(1)
        open_browser_btn = QPushButton("Open :5001/graph ↗")
        open_browser_btn.setFixedHeight(26)
        open_browser_btn.setStyleSheet("padding: 2px 10px; font-size: 11px;")
        open_browser_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(f"http://127.0.0.1:{self.config.ports.flask_port}/graph"))
        )
        g_head.addWidget(open_browser_btn)
        g_lay.addLayout(g_head)

        graph_html = STUDIO_ROOT / "ui" / "graph" / "index.html"
        if _WEBENGINE_AVAILABLE and graph_html.exists():
            self._graph_view = QWebEngineView()
            self._graph_view.setMinimumHeight(460)
            self._graph_view.setStyleSheet("background-color: #090b10; border-radius: 8px;")
            try:
                from PySide6.QtWebEngineCore import QWebEngineSettings  # type: ignore

                self._graph_view.settings().setAttribute(
                    QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True
                )
            except Exception:
                pass
            self._graph_view.load(QUrl.fromLocalFile(str(graph_html)))
            g_lay.addWidget(self._graph_view)
        else:
            fallback = QLabel(
                "Interactive node graph ready at http://127.0.0.1:5001/graph — click 'Open :5001/graph' above."
            )
            fallback.setAlignment(Qt.AlignmentFlag.AlignCenter)
            fallback.setMinimumHeight(120)
            fallback.setStyleSheet("color: #7c879f; font-family: Consolas; font-size: 12px;")
            g_lay.addWidget(fallback)
        lay.addWidget(graph_card)

        bento = QHBoxLayout()
        bento.setSpacing(16)

        # LEFT COLUMN: Hero Status + Top Drives + Quick Presets
        left_col = QVBoxLayout()
        left_col.setSpacing(14)

        hero_card, h_lay = self._make_card("HeroCard", margins=(22, 20, 22, 20), spacing=14)
        h_lay.addWidget(self._section_label("COMPANION STATUS"))

        status_grid = QGridLayout()
        status_grid.setHorizontalSpacing(18)
        status_grid.setVerticalSpacing(6)

        m_lbl = QLabel("MOOD")
        m_lbl.setObjectName("CardTitle")
        s_lbl = QLabel("SLEEP STATE")
        s_lbl.setObjectName("CardTitle")
        p_lbl = QLabel("PRIVACY SHIELD")
        p_lbl.setObjectName("CardTitle")

        self.deck_mood_val = QLabel("OFFLINE")
        self.deck_mood_val.setObjectName("HeroValue")
        self.deck_sleep_val = QLabel("OFFLINE")
        self.deck_sleep_val.setObjectName("HeroValue")

        priv_row = QHBoxLayout()
        priv_row.setSpacing(8)
        self.deck_privacy_dot = QLabel()
        self.deck_privacy_dot.setFixedSize(8, 8)
        self.deck_privacy_dot.setStyleSheet("background-color: #64748b; border-radius: 4px;")
        self.deck_privacy_val = QLabel("OFFLINE")
        self.deck_privacy_val.setObjectName("HeroValue")
        priv_row.addWidget(self.deck_privacy_dot)
        priv_row.addWidget(self.deck_privacy_val)
        priv_row.addStretch(1)

        status_grid.addWidget(m_lbl, 0, 0)
        status_grid.addWidget(s_lbl, 0, 1)
        status_grid.addWidget(p_lbl, 0, 2)
        status_grid.addWidget(self.deck_mood_val, 1, 0)
        status_grid.addWidget(self.deck_sleep_val, 1, 1)
        status_grid.addLayout(priv_row, 1, 2)
        h_lay.addLayout(status_grid)

        self.deck_sub_lbl = QLabel("Waiting for bridge telemetry on 127.0.0.1:5001")
        self.deck_sub_lbl.setObjectName("Muted")
        h_lay.addWidget(self.deck_sub_lbl)

        quick_row = QHBoxLayout()
        quick_row.setSpacing(10)
        self.deck_pause_btn = QPushButton("Pause Shield (Ctrl+Shift+P)")
        self.deck_pause_btn.setObjectName("DangerBtn")
        self.deck_pause_btn.clicked.connect(self._on_toggle_privacy_shield)
        self.test_react_btn = QPushButton("Test Expression + TTS")
        self.test_react_btn.clicked.connect(self._on_test_reaction)
        quick_row.addWidget(self.deck_pause_btn)
        quick_row.addWidget(self.test_react_btn)
        quick_row.addStretch(1)
        h_lay.addLayout(quick_row)
        left_col.addWidget(hero_card)

        # Top 4 Drives mini-bars card
        drives_card, d_lay = self._make_card(margins=(22, 18, 22, 18), spacing=12)
        d_lay.addWidget(self._section_label("TOP BIOCHEMICAL DRIVES"))
        d_grid = QGridLayout()
        d_grid.setHorizontalSpacing(18)
        d_grid.setVerticalSpacing(10)
        for idx, (key, title, color) in enumerate(TOP_DECK_DRIVES):
            r, c = divmod(idx, 2)
            box = QVBoxLayout()
            box.setSpacing(5)
            lbl = QLabel(title)
            lbl.setStyleSheet("color: #7c879f; font-family: Consolas; font-size: 10px; font-weight: 700; background: transparent;")
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(0)
            bar.setFixedHeight(10)
            bar.setTextVisible(False)
            bar.setStyleSheet(
                f"QProgressBar {{ background: #1a2030; border: none; border-radius: 5px; }}"
                f"QProgressBar::chunk {{ background-color: {color}; border-radius: 5px; }}"
            )
            box.addWidget(lbl)
            box.addWidget(bar)
            d_grid.addLayout(box, r, c)
            self._deck_drive_bars[key] = bar
        d_lay.addLayout(d_grid)
        left_col.addWidget(drives_card)

        # Quick Persona Presets card
        preset_card, pr_lay = self._make_card(margins=(22, 16, 22, 16), spacing=10)
        pr_lay.addWidget(self._section_label("PERSONA PRESETS"))
        pill_row = QHBoxLayout()
        pill_row.setSpacing(8)
        self.preset_buttons: Dict[str, QPushButton] = {}
        for p_name, p_spec in VOICE_PERSONA_PRESETS.items():
            btn = QPushButton(str(p_spec.get("short_label", p_name)))
            btn.setObjectName("PresetPill")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(
                f"{p_name}: {p_spec['kokoro_voice']} + {p_spec['rvc_models'][0]} "
                f"({p_spec['rvc_pitch_shift']:+d} st, Bias: {p_spec['expression_bias']})"
            )
            btn.clicked.connect(lambda _chk=False, name=p_name: self._on_apply_voice_preset(name))
            pill_row.addWidget(btn)
            self.preset_buttons[p_name] = btn
        pill_row.addStretch(1)
        pr_lay.addLayout(pill_row)
        left_col.addWidget(preset_card)

        # RIGHT COLUMN: Live Activity / Impulse Feed (8 rows)
        feed_card, f_lay = self._make_card(margins=(20, 18, 20, 18), spacing=10)
        f_head = QHBoxLayout()
        f_head.addWidget(self._section_label("LIVE IMPULSE FEED"))
        f_head.addStretch(1)
        self.feed_count_lbl = QLabel("8-EVENT RING")
        self.feed_count_lbl.setStyleSheet("color: #475569; font-family: Consolas; font-size: 9px; font-weight: 700; background: transparent;")
        f_head.addWidget(self.feed_count_lbl)
        f_lay.addLayout(f_head)

        self._feed_rows = []
        for _ in range(8):
            row_f = QFrame()
            row_f.setObjectName("FeedRow")
            r_lay = QHBoxLayout(row_f)
            r_lay.setContentsMargins(12, 8, 12, 8)
            txt = QLabel("—  Waiting for live impulse…")
            txt.setStyleSheet("color: #525d75; font-family: Consolas; font-size: 11px; background: transparent;")
            r_lay.addWidget(txt)
            f_lay.addWidget(row_f)
            self._feed_rows.append(txt)
        f_lay.addStretch(1)

        bento.addLayout(left_col, stretch=3)
        bento.addWidget(feed_card, stretch=2)
        lay.addLayout(bento)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Page 2: BRAIN (Full 9-Channel A-Life Dashboard)
    # ------------------------------------------------------------------
    def _build_brain_page(self) -> QScrollArea:
        page, lay = self._make_scroll_page(
            "A-Life Nervous System",
            "Full 9-channel homeostatic biochemistry, neural attention decisions, and reward history.",
        )

        metrics_card, met_lay = self._make_card(margins=(20, 16, 20, 16), spacing=10)
        met_row = QHBoxLayout()
        met_row.setSpacing(22)
        self.brain_action_val = self._add_metric(met_row, "LAST ACTION", "OFFLINE")
        self.brain_speaks_val = self._add_metric(met_row, "SPEAKS / HR", "--")
        self.brain_cooldown_val = self._add_metric(met_row, "COOLDOWN BONUS", "--")
        self.brain_reward_val = self._add_metric(met_row, "LAST REWARD", "--")
        met_row.addStretch(1)
        self.alife_reset_btn = QPushButton("Reset Brain State")
        self.alife_reset_btn.setObjectName("DangerBtn")
        self.alife_reset_btn.clicked.connect(self._on_reset_alife_state)
        met_row.addWidget(self.alife_reset_btn)
        met_lay.addLayout(met_row)
        lay.addWidget(metrics_card)

        chem_card, chem_lay = self._make_card(margins=(20, 18, 20, 18), spacing=14)
        chem_lay.addWidget(self._section_label("BIOCHEMICAL CHANNELS (0–100%)"))
        bars_grid = QGridLayout()
        bars_grid.setHorizontalSpacing(22)
        bars_grid.setVerticalSpacing(12)
        for idx, (key, title, color) in enumerate(CHEMICAL_SPECS):
            r, c = divmod(idx, 3)
            col_box = QVBoxLayout()
            col_box.setSpacing(5)
            name_lbl = QLabel(title)
            name_lbl.setStyleSheet("color: #7c879f; font-family: Consolas; font-size: 10px; font-weight: 700; background: transparent;")
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(0)
            bar.setFixedHeight(14)
            bar.setFormat("%v%")
            bar.setStyleSheet(
                f"QProgressBar {{ background: #1a2030; border: none; border-radius: 5px; "
                f"color: #f8fafc; font-family: Consolas; font-size: 10px; text-align: center; }}"
                f"QProgressBar::chunk {{ background-color: {color}; border-radius: 5px; }}"
            )
            col_box.addWidget(name_lbl)
            col_box.addWidget(bar)
            bars_grid.addLayout(col_box, r, c)
            self._alife_bars[key] = bar
        chem_lay.addLayout(bars_grid)
        lay.addWidget(chem_card)

        # Live 9-channel QPainter waveform canvas
        wave_card, w_lay = self._make_card(margins=(20, 16, 20, 16), spacing=10)
        w_head = QHBoxLayout()
        w_head.addWidget(self._section_label("LIVE BIOCHEMICAL WAVEFORM (60 SAMPLES)"))
        w_head.addStretch(1)
        self.brain_goal_lbl = QLabel("GOAL: OFFLINE")
        self.brain_goal_lbl.setStyleSheet(
            "color: #00e5ff; font-family: Consolas; font-size: 10px; font-weight: 700; "
            "background: #0a2533; padding: 3px 9px; border-radius: 8px;"
        )
        w_head.addWidget(self.brain_goal_lbl)
        w_lay.addLayout(w_head)
        self.brain_waveform = BrainWaveformCanvas()
        w_lay.addWidget(self.brain_waveform)
        lay.addWidget(wave_card)

        # Retained episodic memory snippets card (hidden cleanly when offline)
        self.brain_mem_card, m_lay = self._make_card(margins=(20, 14, 20, 14), spacing=8)
        m_head = QHBoxLayout()
        m_head.addWidget(self._section_label("RETAINED EPISODIC MEMORY (TOP 3)"))
        m_head.addStretch(1)
        self.brain_mem_count_lbl = QLabel("0 traces")
        self.brain_mem_count_lbl.setStyleSheet("color: #6b7690; font-family: Consolas; font-size: 10px; background: transparent;")
        m_head.addWidget(self.brain_mem_count_lbl)
        m_lay.addLayout(m_head)
        self._brain_mem_labels: List[QLabel] = []
        for _ in range(3):
            ml = QLabel("—")
            ml.setStyleSheet("color: #94a3b8; font-family: Consolas; font-size: 11px; background: transparent;")
            m_lay.addWidget(ml)
            self._brain_mem_labels.append(ml)
        self.brain_mem_card.setVisible(False)
        lay.addWidget(self.brain_mem_card)

        ticker_card, tk_lay = self._make_card(margins=(20, 16, 20, 16), spacing=10)
        tk_head = QHBoxLayout()
        tk_head.addWidget(self._section_label("TRANSITION LOG"))
        tk_head.addStretch(1)
        clr_btn = QPushButton("Clear")
        clr_btn.setFixedHeight(26)
        clr_btn.setStyleSheet("padding: 2px 10px; font-size: 11px;")
        tk_head.addWidget(clr_btn)
        tk_lay.addLayout(tk_head)

        self.brain_ticker = QTextEdit()
        self.brain_ticker.setReadOnly(True)
        self.brain_ticker.setMinimumHeight(145)
        self.brain_ticker.setPlaceholderText("Action and reward transitions will appear here when bridge is online...")
        clr_btn.clicked.connect(self.brain_ticker.clear)
        tk_lay.addWidget(self.brain_ticker)
        lay.addWidget(ticker_card)
        lay.addStretch(1)
        return page

    @staticmethod
    def _add_metric(row: QHBoxLayout, label_text: str, value_text: str) -> QLabel:
        box = QVBoxLayout()
        box.setSpacing(2)
        lbl = QLabel(label_text)
        lbl.setStyleSheet("color: #6b7690; font-size: 10px; font-weight: 700; letter-spacing: 1px; background: transparent;")
        val = QLabel(value_text)
        val.setObjectName("MetricValue")
        box.addWidget(lbl)
        box.addWidget(val)
        row.addLayout(box)
        return val

    # ------------------------------------------------------------------
    # Page 3: VOICE
    # ------------------------------------------------------------------
    def _build_voice_page(self) -> QScrollArea:
        page, lay = self._make_scroll_page(
            "Voice & Persona",
            "Configure TTS synthesis, optional RVC voice skin, expression bias, and companion identity.",
        )

        tts_card, t_lay = self._make_card(margins=(22, 20, 22, 20), spacing=14)
        t_lay.addWidget(self._section_label("TTS & RVC PIPELINE"))
        form = QFormLayout()
        form.setVerticalSpacing(14)
        form.setHorizontalSpacing(18)

        self.tts_combo = QComboBox()
        self.tts_combo.setMinimumHeight(34)
        self.tts_combo.addItems(["edge", "kokoro", "openai_speech", "sapi", "none"])
        self.tts_combo.currentTextChanged.connect(self._on_tts_provider_changed)

        self.voice_combo = QComboBox()
        self.voice_combo.setEditable(True)
        self.voice_combo.setMinimumHeight(34)

        self.chk_rvc = QCheckBox("Enable RVC Voice Skin")
        self.chk_rvc_bypass_kokoro = QCheckBox("Bypass RVC for Kokoro")

        self.rvc_combo = QComboBox()
        self.rvc_combo.setMinimumHeight(34)

        self.rvc_pitch_spin = QSpinBox()
        self.rvc_pitch_spin.setMinimumHeight(34)
        self.rvc_pitch_spin.setRange(-12, 12)
        self.rvc_pitch_spin.setSuffix(" st")

        form.addRow("TTS Engine:", self.tts_combo)
        form.addRow("Voice:", self.voice_combo)
        form.addRow("", self.chk_rvc)
        form.addRow("", self.chk_rvc_bypass_kokoro)
        form.addRow("RVC Model:", self.rvc_combo)
        form.addRow("RVC Pitch Shift:", self.rvc_pitch_spin)
        t_lay.addLayout(form)
        lay.addWidget(tts_card)

        persona_card, p_lay = self._make_card(margins=(22, 20, 22, 20), spacing=14)
        p_lay.addWidget(self._section_label("PERSONA & IDENTITY"))
        p_form = QFormLayout()
        p_form.setVerticalSpacing(14)
        p_form.setHorizontalSpacing(18)

        self.persona_combo = QComboBox()
        self.persona_combo.setMinimumHeight(34)
        self.persona_combo.addItems(
            list(VOICE_PERSONA_PRESETS.keys())
            + ["Playful Companion", "Tsundere Dev", "Study Coach", "Unfiltered"]
        )
        self.expr_bias_combo = QComboBox()
        self.expr_bias_combo.setMinimumHeight(34)
        self.expr_bias_combo.addItems(["Happy", "Angry", "Surprised", "Sorrow", "Neutral"])
        self.user_name_edit = QLineEdit()
        self.user_name_edit.setMinimumHeight(34)

        p_form.addRow("Persona Preset:", self.persona_combo)
        p_form.addRow("Expression Bias:", self.expr_bias_combo)
        p_form.addRow("User Name:", self.user_name_edit)
        p_lay.addLayout(p_form)
        lay.addWidget(persona_card)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Page 4: PERCEPTION & PRIVACY
    # ------------------------------------------------------------------
    def _build_perception_page(self) -> QScrollArea:
        page, lay = self._make_scroll_page(
            "Perception & Privacy",
            "Sensors, spontaneous remark triggers, sensitivity, and the whole-bridge privacy shield.",
        )

        sensor_card, s_lay = self._make_card(margins=(22, 20, 22, 20), spacing=10)
        s_lay.addWidget(self._section_label("SENSORS & VOLITION"))
        self.chk_screen = QCheckBox("Desktop Screen Capture (in-memory only, zero disk writes)")
        self.chk_webcam = QCheckBox("Webcam Vision (640×480, low-light CLAHE)")
        self.chk_spontaneous = QCheckBox("Spontaneous Remarks (gated by A-Life SPEAK_PROACTIVE)")
        self.chk_lipsync = QCheckBox("MateEngine Lip-Sync (:8787)")
        for chk in (self.chk_screen, self.chk_webcam, self.chk_spontaneous, self.chk_lipsync):
            chk.stateChanged.connect(self._on_live_sync)
            s_lay.addWidget(chk)

        sens_row = QHBoxLayout()
        sens_row.setSpacing(14)
        self.sens_label = QLabel("Delta Sensitivity: 0.08")
        self.sens_label.setFixedWidth(165)
        self.sens_label.setStyleSheet("color: #cbd5e1; font-family: Consolas; background: transparent;")
        self.sens_slider = QSlider(Qt.Orientation.Horizontal)
        self.sens_slider.setRange(2, 25)
        self.sens_slider.valueChanged.connect(self._on_sens_changed)
        sens_row.addWidget(self.sens_label)
        sens_row.addWidget(self.sens_slider, 1)
        s_lay.addSpacing(6)
        s_lay.addLayout(sens_row)
        lay.addWidget(sensor_card)

        shield_card, sh_lay = self._make_card(margins=(22, 20, 22, 20), spacing=12)
        sh_head = QHBoxLayout()
        sh_head.addWidget(self._section_label("WHOLE-BRIDGE PRIVACY SHIELD"))
        sh_head.addStretch(1)
        self.perc_privacy_pill = StatusPill("OFFLINE")
        sh_head.addWidget(self.perc_privacy_pill)
        sh_lay.addLayout(sh_head)

        info = QLabel(
            "• Pre-capture window & process blocklist runs BEFORE raw BGR grabs (banking, UPI, passwords, Incognito, .env, id_rsa).\n"
            "• Local PII scrubber strips Luhn-verified cards, PAN, Aadhaar, and cvv/otp/pin/password/api_key before prompts.\n"
            "• Global hard-pause hotkey: Ctrl + Shift + P freezes capture, skips Gemini, and mutes A-Life silently."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #8b95ad; font-size: 12px; line-height: 1.5; background: transparent;")
        sh_lay.addWidget(info)

        sh_btn_row = QHBoxLayout()
        self.perc_pause_btn = QPushButton("Pause Shield (Ctrl+Shift+P)")
        self.perc_pause_btn.setObjectName("DangerBtn")
        self.perc_pause_btn.clicked.connect(self._on_toggle_privacy_shield)
        sh_btn_row.addWidget(self.perc_pause_btn)
        sh_btn_row.addStretch(1)
        sh_lay.addLayout(sh_btn_row)
        lay.addWidget(shield_card)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Page 5: SETUP
    # ------------------------------------------------------------------
    def _build_setup_page(self) -> QScrollArea:
        page, lay = self._make_scroll_page(
            "Setup & Runtime",
            "Local paths, external MateEngine DLL patcher, and cloud or local vision backend settings.",
        )

        paths_card, p_lay = self._make_card(margins=(22, 20, 22, 20), spacing=14)
        p_lay.addWidget(self._section_label("LOCAL RUNTIME PATHS & BRIDGE PATCH"))
        form = QFormLayout()
        form.setVerticalSpacing(12)
        form.setHorizontalSpacing(16)

        self.me_edit = QLineEdit()
        self.me_edit.setMinimumHeight(34)
        self.st_edit = QLineEdit()
        self.st_edit.setMinimumHeight(34)
        self.dn_edit = QLineEdit()
        self.dn_edit.setMinimumHeight(34)

        form.addRow("MateEngine Dir:", self._browse_row(self.me_edit, directory=True))
        form.addRow("SillyTavern Dir:", self._browse_row(self.st_edit, directory=True))
        form.addRow("dnlib.dll Path:", self._browse_row(self.dn_edit, directory=False))
        p_lay.addLayout(form)

        p_btns = QHBoxLayout()
        p_btns.setSpacing(10)
        self.detect_btn = QPushButton("Auto-Detect Paths")
        self.detect_btn.clicked.connect(self._on_auto_detect)
        self.patch_btn = QPushButton("Verify / Apply Bridge Patch")
        self.patch_btn.setObjectName("DangerBtn")
        self.patch_btn.clicked.connect(self._on_apply_patch)
        self.wizard_btn = QPushButton("Setup Wizard")
        self.wizard_btn.clicked.connect(self._on_open_wizard)
        p_btns.addWidget(self.detect_btn)
        p_btns.addWidget(self.patch_btn)
        p_btns.addWidget(self.wizard_btn)
        p_btns.addStretch(1)
        p_lay.addLayout(p_btns)
        lay.addWidget(paths_card)

        vision_card, v_lay = self._make_card(margins=(22, 20, 22, 20), spacing=14)
        v_lay.addWidget(self._section_label("VISION BACKEND (GEMINI OR LOCAL VLM)"))
        v_form = QFormLayout()
        v_form.setVerticalSpacing(12)
        v_form.setHorizontalSpacing(16)

        self.backend_combo = QComboBox()
        self.backend_combo.setMinimumHeight(34)
        self.backend_combo.addItems(["gemini", "ollama", "lmstudio", "custom"])
        self.backend_combo.currentTextChanged.connect(self._on_backend_changed)

        self.endpoint_edit = QLineEdit()
        self.endpoint_edit.setMinimumHeight(34)
        self.model_edit = QLineEdit()
        self.model_edit.setMinimumHeight(34)
        self.apikey_edit = QLineEdit()
        self.apikey_edit.setMinimumHeight(34)

        v_form.addRow("Backend:", self.backend_combo)
        v_form.addRow("Endpoint URL:", self.endpoint_edit)
        v_form.addRow("Model ID:", self.model_edit)
        v_form.addRow("API Key:", self.apikey_edit)
        v_lay.addLayout(v_form)
        lay.addWidget(vision_card)
        lay.addStretch(1)
        return page

    def _browse_row(self, line_edit: QLineEdit, directory: bool) -> QWidget:
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        btn = QPushButton("...")
        btn.setMinimumWidth(36)
        btn.setFixedWidth(40)
        btn.setMinimumHeight(34)
        btn.clicked.connect(lambda: self._pick_path(line_edit, directory))
        lay.addWidget(line_edit, 1)
        lay.addWidget(btn)
        return w

    def _pick_path(self, target: QLineEdit, directory: bool):
        if directory:
            chosen = QFileDialog.getExistingDirectory(self, "Select Directory", target.text() or str(STUDIO_ROOT))
        else:
            chosen, _ = QFileDialog.getOpenFileName(self, "Select File", target.text() or str(STUDIO_ROOT))
        if chosen:
            target.setText(chosen)

    # ------------------------------------------------------------------
    # Config Load / Save & Backend Hooks (Preserved 100%)
    # ------------------------------------------------------------------
    def _load_into_ui(self):
        c = self.config
        self.me_edit.setText(c.paths.mateengine_dir)
        self.st_edit.setText(c.paths.sillytavern_dir)
        self.dn_edit.setText(c.paths.dnlib_path)

        idx = self.backend_combo.findText(c.vision_backend)
        if idx >= 0:
            self.backend_combo.setCurrentIndex(idx)
        self._sync_backend_fields()

        self.chk_screen.setChecked(c.vision.screen_enabled)
        self.chk_webcam.setChecked(c.vision.webcam_enabled)
        self.chk_spontaneous.setChecked(c.vision.spontaneous_enabled)
        self.chk_lipsync.setChecked(c.tts.lipsync_enabled)
        self.sens_slider.setValue(int(round(c.vision.delta_sensitivity * 100)))

        t_idx = self.tts_combo.findText(c.tts.provider)
        if t_idx >= 0:
            self.tts_combo.setCurrentIndex(t_idx)
        self._populate_voice_combo(self.tts_combo.currentText(), c.tts.voice)

        self.chk_rvc.setChecked(c.tts.rvc_enabled)
        self.chk_rvc_bypass_kokoro.setChecked(bool(getattr(c.tts, "rvc_bypass_kokoro", False)))
        self._rvc_models = list_rvc_models()
        self.rvc_combo.clear()
        self.rvc_combo.addItem("(None)", "")
        rvc_root = STUDIO_ROOT / "voices" / "rvc"
        for item in self._rvc_models:
            try:
                rel_label = str(Path(item["model_path"]).relative_to(rvc_root)).replace("\\", "/")
            except ValueError:
                rel_label = item["name"]
            self.rvc_combo.addItem(f"{rel_label} ({item['format']})", item["model_path"])
        if c.tts.rvc_model_path:
            r_idx = self.rvc_combo.findData(c.tts.rvc_model_path)
            if r_idx >= 0:
                self.rvc_combo.setCurrentIndex(r_idx)
            else:
                self.rvc_combo.addItem(Path(c.tts.rvc_model_path).name, c.tts.rvc_model_path)
                self.rvc_combo.setCurrentIndex(self.rvc_combo.count() - 1)
        self.rvc_pitch_spin.setValue(int(c.tts.rvc_pitch_shift))

        p_idx = self.persona_combo.findText(c.persona.preset)
        if p_idx >= 0:
            self.persona_combo.setCurrentIndex(p_idx)
        eb_idx = self.expr_bias_combo.findText(getattr(c.persona, "expression_bias", "Happy"))
        if eb_idx >= 0:
            self.expr_bias_combo.setCurrentIndex(eb_idx)
        self.user_name_edit.setText(c.persona.user_name)

    def _populate_voice_combo(self, provider: str, current_voice: str = ""):
        self.voice_combo.clear()
        if provider == "edge":
            self.voice_combo.addItems(EDGE_VOICES)
        elif provider in ("kokoro", "openai_speech"):
            self.voice_combo.addItems(KOKORO_VOICES)
        else:
            self.voice_combo.addItem(current_voice or "default")
        if current_voice:
            idx = self.voice_combo.findText(current_voice)
            if idx >= 0:
                self.voice_combo.setCurrentIndex(idx)
            else:
                self.voice_combo.setCurrentText(current_voice)

    def _on_tts_provider_changed(self, provider: str):
        self._populate_voice_combo(provider)

    def _on_open_wizard(self):
        dlg = SetupWizardDialog(config=self.config, parent=self)
        if dlg.exec():
            self.config = load_studio_config()
            self._load_into_ui()
            self._append_log("[WIZARD] Setup completed and saved to studio_config.json.")

    def _sync_backend_fields(self):
        b = self.backend_combo.currentText()
        if b == "gemini":
            self.endpoint_edit.setText("https://generativelanguage.googleapis.com/v1beta")
            self.endpoint_edit.setEnabled(False)
            self.model_edit.setText(self.config.gemini.model)
            self.apikey_edit.setText(self.config.gemini.api_key)
        else:
            self.endpoint_edit.setEnabled(True)
            preset = BACKEND_PRESET_URLS.get(b, self.config.openai_compatible.base_url)
            self.endpoint_edit.setText(preset)
            self.model_edit.setText(self.config.openai_compatible.model)
            self.apikey_edit.setText(self.config.openai_compatible.api_key)

    def _on_backend_changed(self, _text: str):
        self._sync_backend_fields()

    def _on_sens_changed(self, val: int):
        self.sens_label.setText(f"Delta Sensitivity: {val / 100.0:.2f}")

    def _save_from_ui(self) -> StudioConfig:
        c = self.config
        c.paths.mateengine_dir = self.me_edit.text().strip()
        c.paths.sillytavern_dir = self.st_edit.text().strip()
        c.paths.dnlib_path = self.dn_edit.text().strip()

        b = self.backend_combo.currentText()
        c.vision_backend = b
        if b == "gemini":
            c.gemini.model = self.model_edit.text().strip() or "gemini-3.5-flash-lite"
            c.gemini.api_key = self.apikey_edit.text().strip()
        else:
            c.openai_compatible.base_url = self.endpoint_edit.text().strip()
            c.openai_compatible.model = self.model_edit.text().strip() or "qwen2.5vl:7b"
            c.openai_compatible.api_key = self.apikey_edit.text().strip() or "not-needed"

        c.vision.screen_enabled = self.chk_screen.isChecked()
        c.vision.webcam_enabled = self.chk_webcam.isChecked()
        c.vision.spontaneous_enabled = self.chk_spontaneous.isChecked()
        c.vision.delta_sensitivity = self.sens_slider.value() / 100.0

        c.tts.provider = self.tts_combo.currentText()
        c.tts.voice = self.voice_combo.currentText().strip() or "af_heart"
        c.tts.lipsync_enabled = self.chk_lipsync.isChecked()
        c.tts.rvc_enabled = self.chk_rvc.isChecked()
        c.tts.rvc_bypass_kokoro = self.chk_rvc_bypass_kokoro.isChecked()
        chosen_rvc = str(self.rvc_combo.currentData() or "").strip()
        c.tts.rvc_model_path = chosen_rvc
        for item in getattr(self, "_rvc_models", []):
            if item["model_path"] == chosen_rvc:
                c.tts.rvc_index_path = item["index_path"]
                break
        c.tts.rvc_pitch_shift = int(self.rvc_pitch_spin.value())
        c.persona.preset = self.persona_combo.currentText()
        c.persona.expression_bias = self.expr_bias_combo.currentText()
        c.persona.user_name = self.user_name_edit.text().strip() or "User"

        saved_path = save_studio_config(c)
        self._append_log(f"[CONFIG] Saved settings to {saved_path}")
        return c

    def _on_apply_voice_preset(self, preset_name: str):
        self.config = apply_voice_persona_preset(self.config, preset_name)
        save_studio_config(self.config)
        self._load_into_ui()
        model_label = Path(self.config.tts.rvc_model_path).name if self.config.tts.rvc_model_path else "None"
        self._append_log(
            f"[PRESET] {preset_name} -> voice={self.config.tts.voice} | "
            f"rvc={model_label} ({self.config.tts.rvc_pitch_shift:+d} st) | "
            f"expr_bias={self.config.persona.expression_bias}"
        )
        if self._proc and self._proc.state() == QProcess.ProcessState.Running:
            try:
                requests.post(
                    f"http://127.0.0.1:{self.config.ports.flask_port}/api/config",
                    json={
                        "persona_preset": self.config.persona.preset,
                        "expression_bias": self.config.persona.expression_bias,
                    },
                    timeout=1.0,
                )
            except requests.RequestException:
                pass

    def _on_live_sync(self):
        if self._proc and self._proc.state() == QProcess.ProcessState.Running:
            try:
                requests.post(
                    f"http://127.0.0.1:{self.config.ports.flask_port}/api/config",
                    json={"spontaneousPokesEnabled": self.chk_spontaneous.isChecked()},
                    timeout=1.0,
                )
            except requests.RequestException:
                pass

    def _on_auto_detect(self):
        me_dir, st_dir, dn_path = detect_local_paths()
        if me_dir:
            self.me_edit.setText(me_dir)
        if st_dir:
            self.st_edit.setText(st_dir)
        if dn_path:
            self.dn_edit.setText(dn_path)
        self._append_log(
            f"[DETECT] MateEngine={me_dir or 'Not found'} | SillyTavern={st_dir or 'Not found'} | dnlib={dn_path or 'Not found'}"
        )

    def _on_apply_patch(self):
        me_dir = self.me_edit.text().strip()
        dn_path = self.dn_edit.text().strip()
        if not me_dir:
            self._append_log("[PATCH ERROR] Select your local MateEngine directory first.")
            return
        self.patch_btn.setEnabled(False)
        self._append_log(f"[PATCH] Invoking oss_patcher on {me_dir}...")
        self._patch_thread = PatchWorkerThread(me_dir, dn_path)
        self._patch_thread.log_line.connect(self._append_log)
        self._patch_thread.finished_ok.connect(self._on_patch_done)
        self._patch_thread.start()

    def _on_patch_done(self, ok: bool, msg: str):
        self.patch_btn.setEnabled(True)
        self._append_log(f"[PATCH {'OK' if ok else 'FAILED'}] {msg}")

    def _on_test_reaction(self):
        cfg = self._save_from_ui()
        if self._reaction_tester is not None:
            self._reaction_tester.stop()
        self._reaction_tester = ReactionEngine(
            mateengine_port=cfg.ports.mateengine_port,
            tts_provider=create_tts_provider(cfg),
            lipsync_enabled=cfg.tts.lipsync_enabled,
            default_expression=getattr(cfg.persona, "expression_bias", "Happy"),
        )
        expr_tag = (getattr(cfg.persona, "expression_bias", "happy") or "happy").lower()
        res = self._reaction_tester.process_reply(
            f"[[EXPR: {expr_tag}]] AlphaVision Bridge expression and voice link online."
        )
        self._append_log(f"[TEST REACTION] Expr={res.expressions} | Text='{res.clean_text}'")

    @staticmethod
    def _find_mateengine_exe(mateengine_dir: str) -> Optional[Path]:
        if not mateengine_dir:
            return None
        base = Path(mateengine_dir)
        if not base.exists() or not base.is_dir():
            return None
        preferred = base / "MateEngineX.exe"
        if preferred.exists():
            return preferred
        matches = sorted(base.glob("MateEngine*.exe"))
        return matches[0] if matches else None

    @staticmethod
    def _is_process_running(exe_name: str) -> bool:
        try:
            res = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            target = exe_name.lower()
            for line in res.stdout.splitlines():
                if f'"{target}"' in line.lower() or "mateengine" in line.lower():
                    return True
        except Exception:
            pass
        return False

    def _on_launch_mateengine(self):
        cfg = self._save_from_ui()
        me_dir = cfg.paths.mateengine_dir.strip()
        exe_path = self._find_mateengine_exe(me_dir)
        if exe_path is None:
            self._append_log(f"[ERROR] MateEngine executable not found in '{me_dir}'. Set MateEngine Dir in SETUP.")
            return
        if self._is_process_running(exe_path.name):
            self._append_log(f"[PROCESS] MateEngine is already running ({exe_path.name}).")
            return
        ok, pid = QProcess.startDetached(str(exe_path), [], str(exe_path.parent))
        if ok:
            self._append_log(f"[PROCESS] Launched {exe_path.name} (pid={pid})")
        else:
            self._append_log(f"[ERROR] Failed to launch {exe_path}")

    def _on_launch_all(self):
        self._on_launch_mateengine()
        self._on_start()

    def _on_start(self):
        cfg = self._save_from_ui()
        if self._proc and self._proc.state() == QProcess.ProcessState.Running:
            return
        py_exe = STUDIO_ROOT / ".venv" / "Scripts" / "python.exe"
        if not py_exe.exists():
            py_exe = Path(sys.executable)
        script = STUDIO_ROOT / "core" / "AnimeVision.py"

        self._proc = QProcess(self)
        self._proc.setWorkingDirectory(str(STUDIO_ROOT / "core"))
        env = self._proc.processEnvironment()
        env.insert("PYTHONPATH", f"{STUDIO_ROOT};{STUDIO_ROOT / 'core'}")
        env.insert("USER_NAME", cfg.persona.user_name)
        if cfg.gemini.api_key:
            env.insert("GEMINI_API_KEY", cfg.gemini.api_key)
        env.insert("FLASK_PORT", str(cfg.ports.flask_port))
        env.insert("MATEENGINE_PORT", str(cfg.ports.mateengine_port))
        env.insert("SILLYTAVERN_PORT", str(cfg.ports.sillytavern_port))
        self._proc.setProcessEnvironment(env)
        self._proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self._proc.readyReadStandardOutput.connect(self._read_proc_output)
        self._proc.finished.connect(self._on_proc_finished)
        self._proc.start(str(py_exe), [str(script)])

        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self._append_log(f"[PROCESS] Started {script.name} via {py_exe}")

    def _on_stop(self):
        if self._proc and self._proc.state() == QProcess.ProcessState.Running:
            self._append_log("[PROCESS] Stopping AlphaVision bridge...")
            self._proc.terminate()
            if not self._proc.waitForFinished(3000):
                self._proc.kill()
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)

    def _read_proc_output(self):
        if not self._proc:
            return
        data = bytes(self._proc.readAllStandardOutput()).decode("utf-8", errors="replace")
        for line in data.splitlines():
            self._append_log(line)

    def _on_proc_finished(self, code: int, _status):
        self._append_log(f"[PROCESS] Bridge exited (code={code}).")
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)

    # ------------------------------------------------------------------
    # Live Health & A-Life Telemetry Polling
    # ------------------------------------------------------------------
    def _apply_health_badges(self, bridge_online: bool, avatar_online: bool):
        self.bridge_pill.set_state("online" if bridge_online else "offline", "BRIDGE :5001")
        self.avatar_pill.set_state("online" if avatar_online else "offline", "AVATAR :8787")

    def _poll_health(self):
        # Polling runs asynchronously in TelemetryPollThread
        pass

    def _poll_alife_state(self):
        # Polling runs asynchronously in TelemetryPollThread
        pass

    def _apply_alife_data(self, data: dict):

        mood = str(data.get("dominant_mood", "unknown")).upper()
        sleep_state = str(data.get("sleep_state", "unknown")).upper()
        priv_paused = bool(data.get("privacy_paused", False))
        priv_reason = str(data.get("privacy_reason", "ok"))
        last_action = str(data.get("last_action", "SILENT_OBSERVE"))
        speaks_hr = int(data.get("speaks_last_hour", 0))
        cooldown_bonus = float(data.get("dismissal_cooldown_bonus_sec", 0.0))
        last_reward = str(data.get("last_reward_event", "none"))

        # Deck hero card
        self.deck_mood_val.setText(mood)
        self.deck_mood_val.setStyleSheet("font-size: 20px; font-weight: 700; color: #00e5ff; font-family: Consolas; background: transparent;")
        self.deck_sleep_val.setText(sleep_state)
        self.deck_sleep_val.setStyleSheet("font-size: 20px; font-weight: 700; color: #a5b4fc; font-family: Consolas; background: transparent;")
        self.deck_sub_lbl.setText(
            f"Last action: {last_action}  •  Speaks/hr: {speaks_hr}  •  Cooldown bonus: {cooldown_bonus:.0f}s"
        )

        if priv_paused:
            self.deck_privacy_dot.setStyleSheet("background-color: #f43f5e; border-radius: 4px;")
            self.deck_privacy_val.setText("MUTED")
            self.deck_privacy_val.setStyleSheet("font-size: 20px; font-weight: 700; color: #fb7185; font-family: Consolas; background: transparent;")
            self.privacy_pill.set_state("muted", "PRIVACY MUTED")
            self.perc_privacy_pill.set_state("muted", f"MUTED ({priv_reason})")
            self.deck_pause_btn.setText("Resume Shield (Ctrl+Shift+P)")
            self.perc_pause_btn.setText("Resume Shield (Ctrl+Shift+P)")
        else:
            self.deck_privacy_dot.setStyleSheet("background-color: #22c55e; border-radius: 4px;")
            self.deck_privacy_val.setText("ACTIVE")
            self.deck_privacy_val.setStyleSheet("font-size: 20px; font-weight: 700; color: #22c55e; font-family: Consolas; background: transparent;")
            self.privacy_pill.set_state("online", "PRIVACY")
            self.perc_privacy_pill.set_state("online", "ACTIVE")
            self.deck_pause_btn.setText("Pause Shield (Ctrl+Shift+P)")
            self.perc_pause_btn.setText("Pause Shield (Ctrl+Shift+P)")

        # Brain metrics + chemical bars
        self.brain_action_val.setText(last_action)
        self.brain_speaks_val.setText(str(speaks_hr))
        self.brain_cooldown_val.setText(f"{cooldown_bonus:.0f}s")
        self.brain_reward_val.setText(last_reward)

        chemicals = data.get("chemicals") or {}
        for key, bar in self._alife_bars.items():
            bar.setValue(int(round(max(0.0, min(1.0, float(chemicals.get(key, 0.0)))) * 100.0)))
        for key, bar in self._deck_drive_bars.items():
            bar.setValue(int(round(max(0.0, min(1.0, float(chemicals.get(key, 0.0)))) * 100.0)))
        self.brain_waveform.push_sample(chemicals)

        active_goal = str(data.get("active_goal", "none"))
        goal_sup = bool(data.get("goal_suppressed", False))
        self.brain_goal_lbl.setText(f"GOAL: {active_goal.upper()}" + (" (DEFERRED)" if goal_sup else ""))
        self.brain_goal_lbl.setStyleSheet(
            "color: #fb7185; font-family: Consolas; font-size: 10px; font-weight: 700; background: #2e0d1e; padding: 3px 9px; border-radius: 8px;"
            if goal_sup
            else "color: #00e5ff; font-family: Consolas; font-size: 10px; font-weight: 700; background: #0a2533; padding: 3px 9px; border-radius: 8px;"
        )

        mem_info = data.get("recent_memories") or {}
        mem_items = mem_info.get("items") or []
        self.brain_mem_count_lbl.setText(f"{int(mem_info.get('count', 0))} traces")
        self.brain_mem_card.setVisible(True)
        for i, lbl in enumerate(self._brain_mem_labels):
            if i < len(mem_items):
                it = mem_items[i]
                lbl.setText(
                    f"[{it.get('category', 'idle')}/{it.get('mood', 'calm')}]  {it.get('summary', '')}  "
                    f"(sal={it.get('salience', 0):.2f}, ret={it.get('retention', 0):.2f})"
                )
            else:
                lbl.setText("—")

        # Update Bento feed + Brain transition log on state change
        sig = (last_action, last_reward, mood, priv_paused)
        if sig != self._last_ticker_sig:
            self._last_ticker_sig = sig
            ts = datetime.datetime.now().strftime("%H:%M:%S")
            priv_txt = f"MUTED({priv_reason})" if priv_paused else "ACTIVE"
            self.brain_ticker.append(
                f"[{ts}]  action={last_action:<15s}  reward={last_reward:<14s}  mood={mood:<9s}  privacy={priv_txt}"
            )
            cursor = self.brain_ticker.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            self.brain_ticker.setTextCursor(cursor)

            entry = f"{ts}  •  {last_action}  ({last_reward})"
            self._feed_entries.appendleft(entry)
            self._refresh_feed_rows()

    def _refresh_feed_rows(self):
        items = list(self._feed_entries)
        for i, lbl in enumerate(self._feed_rows):
            if i < len(items):
                lbl.setText(items[i])
                col = "#e2e8f0" if i == 0 else "#94a3b8"
                lbl.setStyleSheet(f"color: {col}; font-family: Consolas; font-size: 11px; background: transparent;")
            else:
                lbl.setText("—")
                lbl.setStyleSheet("color: #3f485e; font-family: Consolas; font-size: 11px; background: transparent;")

    def _set_alife_offline(self):
        dim_hero = "font-size: 20px; font-weight: 700; color: #475569; font-family: Consolas; background: transparent;"
        self.deck_mood_val.setText("OFFLINE")
        self.deck_mood_val.setStyleSheet(dim_hero)
        self.deck_sleep_val.setText("OFFLINE")
        self.deck_sleep_val.setStyleSheet(dim_hero)
        self.deck_privacy_dot.setStyleSheet("background-color: #64748b; border-radius: 4px;")
        self.deck_privacy_val.setText("OFFLINE")
        self.deck_privacy_val.setStyleSheet(dim_hero)
        self.deck_sub_lbl.setText("Waiting for bridge telemetry on 127.0.0.1:5001")

        self.privacy_pill.set_state("offline", "PRIVACY")
        self.perc_privacy_pill.set_state("offline", "OFFLINE")
        self.deck_pause_btn.setText("Pause Shield (Ctrl+Shift+P)")
        self.perc_pause_btn.setText("Pause Shield (Ctrl+Shift+P)")

        self.brain_action_val.setText("OFFLINE")
        self.brain_speaks_val.setText("--")
        self.brain_cooldown_val.setText("--")
        self.brain_reward_val.setText("--")
        for bar in self._alife_bars.values():
            bar.setValue(0)
        for bar in self._deck_drive_bars.values():
            bar.setValue(0)
        self.brain_waveform.set_offline()
        self.brain_goal_lbl.setText("GOAL: OFFLINE")
        self.brain_goal_lbl.setStyleSheet(
            "color: #64748b; font-family: Consolas; font-size: 10px; font-weight: 700; "
            "background: #131926; padding: 3px 9px; border-radius: 8px;"
        )
        self.brain_mem_card.setVisible(False)
        self._last_ticker_sig = None

    def _on_toggle_privacy_shield(self):
        url = f"http://127.0.0.1:{self.config.ports.flask_port}/api/privacy/toggle"
        try:
            requests.post(url, timeout=0.6)
            self._poll_alife_state()
        except requests.RequestException:
            self._append_log("[PRIVACY] Bridge offline — cannot toggle live shield.")

    def _on_reset_alife_state(self):
        reply = QMessageBox.question(
            self,
            "Reset A-Life Brain State",
            "Reset biochemistry, circadian clock, and learned neural weights to default genome state?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        url = f"http://127.0.0.1:{self.config.ports.flask_port}/api/alife/reset"
        try:
            r = requests.post(url, timeout=1.0)
            if r.status_code == 200:
                self._append_log("[A-LIFE] Brain state reset to baseline genome.")
                self.brain_ticker.append("[RESET] Brain state restored to default genome.")
            self._poll_alife_state()
        except requests.RequestException:
            self._append_log("[A-LIFE] Bridge offline — cannot reset live brain state.")

    def _append_log(self, text: str):
        self.log_view.append(text)
        cursor = self.log_view.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.log_view.setTextCursor(cursor)

    def closeEvent(self, event):
        if hasattr(self, "_poll_thread") and self._poll_thread.isRunning():
            self._poll_thread.stop()
            self._poll_thread.wait(1000)
        self._on_stop()
        if self._reaction_tester is not None:
            self._reaction_tester.stop()
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    win = AlphaVisionStudioWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
