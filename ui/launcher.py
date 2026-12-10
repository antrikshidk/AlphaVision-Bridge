from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

import requests
from PySide6.QtCore import QProcess, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QSlider,
    QSpinBox,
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
from core.studio_config import StudioConfig, load_studio_config, save_studio_config
from core.vision_provider import BACKEND_PRESET_URLS
from ui.setup_wizard import PatchWorkerThread, SetupWizardDialog, detect_local_paths


CYBERPUNK_QSS = """
QMainWindow, QWidget {
    background-color: #07090f;
    color: #e2e8f0;
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
}
QGroupBox {
    background-color: #0d121d;
    border: 1px solid #1e293b;
    border-top: 2px solid #00f0ff;
    border-radius: 8px;
    margin-top: 14px;
    padding: 12px;
    font-weight: 600;
    color: #00f0ff;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
    letter-spacing: 1px;
}
QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox {
    background-color: #111827;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 6px 8px;
    color: #f8fafc;
}
QLineEdit:focus, QComboBox:focus {
    border: 1px solid #00f0ff;
}
QPushButton {
    background-color: #162032;
    border: 1px solid #00f0ff;
    border-radius: 6px;
    padding: 7px 14px;
    color: #00f0ff;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #00f0ff;
    color: #07090f;
}
QPushButton#StartBtn, QPushButton#LaunchAllBtn {
    border-color: #3fffa8;
    color: #3fffa8;
}
QPushButton#StartBtn:hover, QPushButton#LaunchAllBtn:hover {
    background-color: #3fffa8;
    color: #07090f;
}
QPushButton#StopBtn, QPushButton#PatchBtn {
    border-color: #ff2a6d;
    color: #ff2a6d;
}
QPushButton#StopBtn:hover, QPushButton#PatchBtn:hover {
    background-color: #ff2a6d;
    color: #ffffff;
}
QCheckBox {
    spacing: 8px;
    color: #e2e8f0;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid #475569;
    border-radius: 4px;
    background: #111827;
}
QCheckBox::indicator:checked {
    background: #00f0ff;
    border-color: #00f0ff;
}
QTextEdit {
    background-color: #05070c;
    border: 1px solid #1e293b;
    border-radius: 6px;
    font-family: "Consolas", monospace;
    font-size: 12px;
    color: #cbd5e1;
}
"""


# Imported from ui.setup_wizard: detect_local_paths, PatchWorkerThread


class AlphaVisionStudioWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ALPHAVISION // STUDIO CONTROL DECK")
        self.resize(1040, 780)
        self.setStyleSheet(CYBERPUNK_QSS)

        self.config: StudioConfig = load_studio_config()
        self._proc: Optional[QProcess] = None
        self._patch_thread: Optional[PatchWorkerThread] = None
        self._reaction_tester: Optional[ReactionEngine] = None

        self._auto_fill_paths()
        self._build_ui()
        self._load_into_ui()

        self._health_timer = QTimer(self)
        self._health_timer.timeout.connect(self._poll_health)
        self._health_timer.start(3000)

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

    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(10)

        # Header Telemetry Strip
        header = QHBoxLayout()
        title = QLabel("ALPHAVISION // STUDIO")
        title.setFont(QFont("Consolas", 18, QFont.Weight.Bold))
        title.setStyleSheet("color: #00f0ff; letter-spacing: 2px;")
        header.addWidget(title)
        header.addStretch()

        self.wizard_btn = QPushButton("SETUP WIZARD")
        self.wizard_btn.clicked.connect(self._on_open_wizard)
        header.addWidget(self.wizard_btn)

        self.bridge_badge = QLabel("BRIDGE :5001 OFFLINE")
        self.mate_badge = QLabel("MATEENGINE :8787 OFFLINE")
        for lbl in (self.bridge_badge, self.mate_badge):
            lbl.setStyleSheet(
                "padding: 4px 10px; border-radius: 4px; background: #111827; "
                "border: 1px solid #334155; font-family: Consolas; font-size: 12px;"
            )
            header.addWidget(lbl)
        outer.addLayout(header)

        # Grid of Controls
        grid = QGridLayout()
        grid.setSpacing(10)
        outer.addLayout(grid)

        # 1. Runtime Paths & OSS Patcher Card
        paths_box = QGroupBox("01 // LOCAL RUNTIME PATHS & EXTERNAL BRIDGE PATCH")
        p_form = QFormLayout(paths_box)

        self.me_edit = QLineEdit()
        self.st_edit = QLineEdit()
        self.dn_edit = QLineEdit()
        p_form.addRow("MateEngine Dir:", self._browse_row(self.me_edit, directory=True))
        p_form.addRow("SillyTavern Dir:", self._browse_row(self.st_edit, directory=True))
        p_form.addRow("dnlib.dll Path:", self._browse_row(self.dn_edit, directory=False))

        patch_row = QHBoxLayout()
        self.detect_btn = QPushButton("Auto-Detect Paths")
        self.detect_btn.clicked.connect(self._on_auto_detect)
        self.patch_btn = QPushButton("Verify / Apply Bridge Patch")
        self.patch_btn.setObjectName("PatchBtn")
        self.patch_btn.clicked.connect(self._on_apply_patch)
        patch_row.addWidget(self.detect_btn)
        patch_row.addWidget(self.patch_btn)
        p_form.addRow(patch_row)
        grid.addWidget(paths_box, 0, 0)

        # 2. Vision Backend Card
        vision_box = QGroupBox("02 // VISION BACKEND (CLOUD GEMINI OR LOCAL VLM)")
        v_form = QFormLayout(vision_box)

        self.backend_combo = QComboBox()
        self.backend_combo.addItems(["gemini", "ollama", "lmstudio", "llama_server", "openai_compatible"])
        self.backend_combo.currentTextChanged.connect(self._on_backend_changed)

        self.endpoint_edit = QLineEdit()
        self.model_edit = QLineEdit()
        self.apikey_edit = QLineEdit()
        self.apikey_edit.setEchoMode(QLineEdit.EchoMode.Password)

        v_form.addRow("Backend:", self.backend_combo)
        v_form.addRow("Endpoint URL:", self.endpoint_edit)
        v_form.addRow("Model ID:", self.model_edit)
        v_form.addRow("API Key:", self.apikey_edit)
        grid.addWidget(vision_box, 0, 1)

        # 3. Perception & Sensitivity Toggles
        perc_box = QGroupBox("03 // LIVE PERCEPTION & DELTA TRIGGERS")
        perc_layout = QVBoxLayout(perc_box)

        self.chk_screen = QCheckBox("Screen Vision (1600x900 + ROI)")
        self.chk_webcam = QCheckBox("Webcam Vision (640x480 CLAHE)")
        self.chk_spontaneous = QCheckBox("Spontaneous Remarks (BrainEngine)")
        self.chk_lipsync = QCheckBox("MateEngine Lip-Sync (:8787)")
        for chk in (self.chk_screen, self.chk_webcam, self.chk_spontaneous, self.chk_lipsync):
            chk.stateChanged.connect(self._on_live_sync)
            perc_layout.addWidget(chk)

        sens_row = QHBoxLayout()
        self.sens_label = QLabel("Delta Sensitivity: 0.08")
        self.sens_slider = QSlider(Qt.Orientation.Horizontal)
        self.sens_slider.setRange(2, 25)
        self.sens_slider.valueChanged.connect(self._on_sens_changed)
        sens_row.addWidget(self.sens_label)
        sens_row.addWidget(self.sens_slider)
        perc_layout.addLayout(sens_row)
        grid.addWidget(perc_box, 1, 0)

        # 4. TTS Voice & Persona Presets
        tts_box = QGroupBox("04 // VOICE TTS, RVC SKIN & PERSONA")
        t_form = QFormLayout(tts_box)

        self.tts_combo = QComboBox()
        self.tts_combo.addItems(["edge", "kokoro", "openai_speech", "sapi", "none"])
        self.tts_combo.currentTextChanged.connect(self._on_tts_provider_changed)

        self.voice_combo = QComboBox()
        self.voice_combo.setEditable(True)

        self.chk_rvc = QCheckBox("Enable RVC Voice Skin")
        self.rvc_combo = QComboBox()
        self.rvc_pitch_spin = QSpinBox()
        self.rvc_pitch_spin.setRange(-12, 12)
        self.rvc_pitch_spin.setSuffix(" st")

        self.persona_combo = QComboBox()
        self.persona_combo.addItems(["Playful Companion", "Tsundere Dev", "Study Coach", "Unfiltered"])
        self.user_name_edit = QLineEdit()

        t_form.addRow("TTS Engine:", self.tts_combo)
        t_form.addRow("TTS Voice:", self.voice_combo)
        t_form.addRow(self.chk_rvc)
        t_form.addRow("RVC Model:", self.rvc_combo)
        t_form.addRow("RVC Pitch:", self.rvc_pitch_spin)
        t_form.addRow("Persona:", self.persona_combo)
        t_form.addRow("User Name:", self.user_name_edit)
        grid.addWidget(tts_box, 1, 1)

        # Action Controls Row
        ctrl_row = QHBoxLayout()
        self.save_btn = QPushButton("Save Config")
        self.save_btn.clicked.connect(self._save_from_ui)
        self.test_react_btn = QPushButton("Test Expression + TTS")
        self.test_react_btn.clicked.connect(self._on_test_reaction)
        self.launch_me_btn = QPushButton("LAUNCH MATEENGINE")
        self.launch_me_btn.clicked.connect(self._on_launch_mateengine)
        self.launch_all_btn = QPushButton("LAUNCH ALL (AVATAR + BRIDGE)")
        self.launch_all_btn.setObjectName("LaunchAllBtn")
        self.launch_all_btn.clicked.connect(self._on_launch_all)
        self.start_btn = QPushButton("START BRIDGE")
        self.start_btn.setObjectName("StartBtn")
        self.start_btn.clicked.connect(self._on_start)
        self.stop_btn = QPushButton("STOP")
        self.stop_btn.setObjectName("StopBtn")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._on_stop)

        ctrl_row.addWidget(self.save_btn)
        ctrl_row.addWidget(self.test_react_btn)
        ctrl_row.addStretch()
        ctrl_row.addWidget(self.launch_me_btn)
        ctrl_row.addWidget(self.launch_all_btn)
        ctrl_row.addWidget(self.start_btn)
        ctrl_row.addWidget(self.stop_btn)
        outer.addLayout(ctrl_row)

        # Live Telemetry Log Console
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(180)
        outer.addWidget(self.log_view, stretch=1)

    def _browse_row(self, line_edit: QLineEdit, directory: bool) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        btn = QPushButton("...")
        btn.setFixedWidth(36)
        btn.clicked.connect(lambda: self._pick_path(line_edit, directory))
        lay.addWidget(line_edit)
        lay.addWidget(btn)
        return w

    def _pick_path(self, target: QLineEdit, directory: bool):
        if directory:
            chosen = QFileDialog.getExistingDirectory(self, "Select Directory", target.text() or str(STUDIO_ROOT))
        else:
            chosen, _ = QFileDialog.getOpenFileName(self, "Select File", target.text() or str(STUDIO_ROOT))
        if chosen:
            target.setText(chosen)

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
        self._rvc_models = list_rvc_models()
        self.rvc_combo.clear()
        self.rvc_combo.addItem("(None)", "")
        for item in self._rvc_models:
            self.rvc_combo.addItem(f"{item['name']} ({item['format']})", item["model_path"])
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
        c.tts.voice = self.voice_combo.currentText().strip() or "en-US-AriaNeural"
        c.tts.lipsync_enabled = self.chk_lipsync.isChecked()
        c.tts.rvc_enabled = self.chk_rvc.isChecked()
        chosen_rvc = str(self.rvc_combo.currentData() or "").strip()
        c.tts.rvc_model_path = chosen_rvc
        for item in getattr(self, "_rvc_models", []):
            if item["model_path"] == chosen_rvc:
                c.tts.rvc_index_path = item["index_path"]
                break
        c.tts.rvc_pitch_shift = int(self.rvc_pitch_spin.value())
        c.persona.preset = self.persona_combo.currentText()
        c.persona.user_name = self.user_name_edit.text().strip() or "User"

        saved_path = save_studio_config(c)
        self._append_log(f"[CONFIG] Saved settings to {saved_path}")
        return c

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
        )
        res = self._reaction_tester.process_reply(
            "[[EXPR: smug]] AlphaVision Studio expression and voice link online."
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
            self._append_log(
                f"[ERROR] MateEngine executable not found in '{me_dir}'. Set MateEngine Dir in Section 01."
            )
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
            py_exe = STUDIO_ROOT / "Scripts" / "python.exe"
        if not py_exe.exists():
            py_exe = Path(sys.executable)
        script = STUDIO_ROOT / "AnimeVision.py"

        self._proc = QProcess(self)
        self._proc.setWorkingDirectory(str(STUDIO_ROOT))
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

    def _poll_health(self):
        self._set_badge(self.bridge_badge, f"http://127.0.0.1:{self.config.ports.flask_port}/health", "BRIDGE :5001")
        self._set_badge(self.mate_badge, f"http://127.0.0.1:{self.config.ports.mateengine_port}/api/status", "MATEENGINE :8787")

    def _set_badge(self, label: QLabel, url: str, prefix: str):
        online = False
        try:
            r = requests.get(url, timeout=0.6)
            online = r.status_code < 500
        except requests.RequestException:
            online = False
        if online:
            label.setText(f"{prefix} ONLINE")
            label.setStyleSheet(
                "padding: 4px 10px; border-radius: 4px; background: #052e22; "
                "border: 1px solid #3fffa8; color: #3fffa8; font-family: Consolas; font-size: 12px;"
            )
        else:
            label.setText(f"{prefix} OFFLINE")
            label.setStyleSheet(
                "padding: 4px 10px; border-radius: 4px; background: #111827; "
                "border: 1px solid #334155; color: #94a3b8; font-family: Consolas; font-size: 12px;"
            )

    def _append_log(self, text: str):
        self.log_view.append(text)
        cursor = self.log_view.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.log_view.setTextCursor(cursor)

    def closeEvent(self, event):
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
