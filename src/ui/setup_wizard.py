from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

import requests
from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

SRC_DIR = Path(__file__).resolve().parent.parent
STUDIO_ROOT = SRC_DIR.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from core.reaction_engine import (
    EDGE_VOICES,
    KOKORO_VOICES,
    create_tts_provider,
    list_rvc_models,
)
from core.studio_config import StudioConfig, load_studio_config, save_studio_config
from core.vision_provider import BACKEND_PRESET_URLS


def detect_local_paths() -> tuple[str, str, str]:
    """Auto-detect local MateEngine, optional SillyTavern, and bundled dnlib.dll paths."""
    drive_root = STUDIO_ROOT.parent
    me_candidates = [
        drive_root / "MateEngineWin3.2 modded",
        drive_root / "MateEngine",
        drive_root / "mate_engine",
        Path.home() / "Desktop" / "MateEngine",
    ]
    st_candidates = [
        drive_root / "mate_engine" / "SillyTavern-Launcher" / "SillyTavern",
        drive_root / "SillyTavern-Launcher" / "SillyTavern",
        drive_root / "SillyTavern",
    ]
    dnlib_candidates = [
        STUDIO_ROOT / "bin" / "dnlib.dll",
        STUDIO_ROOT / "unity_bridge_mod" / "dnlib.dll",
        STUDIO_ROOT / "oss_patcher" / "dnlib.dll",
        drive_root / "dnSpy-netframework" / "bin" / "dnlib.dll",
    ]

    me_found = next(
        (str(p) for p in me_candidates if (p / "MateEngineX.exe").exists() or list(p.glob("MateEngine*.exe"))),
        "",
    )
    st_found = next((str(p) for p in st_candidates if (p / "server.js").exists()), "")
    dn_found = next((str(p) for p in dnlib_candidates if p.exists()), "")
    return me_found, st_found, dn_found


class PatchWorkerThread(QThread):
    log_line = Signal(str)
    finished_ok = Signal(bool, str)

    def __init__(self, mateengine_dir: str, dnlib_path: str):
        super().__init__()
        self.mateengine_dir = mateengine_dir
        self.dnlib_path = dnlib_path

    def run(self):
        patcher = SRC_DIR / "unity_bridge_mod" / "patch_mateengine_dll.ps1"
        if not patcher.exists():
            patcher = SRC_DIR / "oss_patcher" / "patch_mateengine_dll.ps1"
        if not patcher.exists():
            self.finished_ok.emit(False, f"Patch script missing: {patcher}")
            return
        cmd = [
            "powershell.exe",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(patcher),
            "-MateEngineDir",
            self.mateengine_dir,
        ]
        if self.dnlib_path:
            cmd.extend(["-DnlibPath", self.dnlib_path])
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            assert proc.stdout is not None
            for line in proc.stdout:
                self.log_line.emit(line.rstrip())
            code = proc.wait()
            if code == 0:
                self.finished_ok.emit(True, "Bridge patch verified and applied cleanly.")
            else:
                self.finished_ok.emit(False, f"Patcher exited with code {code}.")
        except Exception as exc:
            self.finished_ok.emit(False, f"Patch execution failed: {exc}")


class GeminiVerifyThread(QThread):
    result_ready = Signal(bool, str)

    def __init__(self, api_key: str, model_id: str):
        super().__init__()
        self.api_key = api_key.strip()
        self.model_id = (model_id or "gemini-3.5-flash-lite").strip().replace("models/", "")

    def run(self):
        if not self.api_key:
            self.result_ready.emit(False, "Enter a Gemini API key first.")
            return
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model_id}"
        try:
            resp = requests.get(url, params={"key": self.api_key}, timeout=8.0)
            if resp.status_code == 200:
                self.result_ready.emit(True, f"Verified! Model '{self.model_id}' is reachable.")
            else:
                detail = resp.text[:160].replace("\n", " ")
                self.result_ready.emit(False, f"HTTP {resp.status_code}: {detail}")
        except requests.RequestException as exc:
            self.result_ready.emit(False, f"Connection error: {exc}")


class LocalVLMProbeThread(QThread):
    probe_done = Signal(bool, str, str, str)

    def run(self):
        candidates = [
            ("ollama", "http://localhost:11434/v1"),
            ("lmstudio", "http://localhost:1234/v1"),
            ("llama_server", "http://localhost:8080/v1"),
        ]
        for backend, base_url in candidates:
            try:
                resp = requests.get(f"{base_url}/models", timeout=1.5)
                if resp.status_code == 200:
                    data = resp.json()
                    items = data.get("data", []) if isinstance(data, dict) else []
                    ids = [str(m.get("id", "")) for m in items if isinstance(m, dict) and m.get("id")]
                    chosen = next(
                        (m for m in ids if any(k in m.lower() for k in ("vl", "vision", "llava", "gemma"))),
                        ids[0] if ids else "qwen2.5vl:7b",
                    )
                    self.probe_done.emit(True, backend, base_url, chosen)
                    return
            except requests.RequestException:
                continue
        self.probe_done.emit(
            False,
            "ollama",
            "http://localhost:11434/v1",
            "No local VLM server responded on :11434, :1234, or :8080.",
        )


class VoiceTestThread(QThread):
    test_done = Signal(bool, str)

    def __init__(self, cfg: StudioConfig, sample_text: str):
        super().__init__()
        self.cfg = cfg
        self.sample_text = sample_text

    def run(self):
        try:
            provider = create_tts_provider(self.cfg)
            dur = provider.speak(self.sample_text)
            self.test_done.emit(True, f"Playback finished ({dur:.2f}s).")
        except Exception as exc:
            self.test_done.emit(False, f"Voice test failed: {exc}")


class SetupWizardDialog(QDialog):
    """3-step onboarding wizard for AlphaVision Studio."""

    def __init__(self, config: Optional[StudioConfig] = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("ALPHAVISION // 3-STEP SETUP WIZARD")
        self.resize(740, 560)
        self.config: StudioConfig = config or load_studio_config()
        self._rvc_models: List[Dict[str, str]] = list_rvc_models()
        self._patch_thread: Optional[PatchWorkerThread] = None
        self._verify_thread: Optional[GeminiVerifyThread] = None
        self._probe_thread: Optional[LocalVLMProbeThread] = None
        self._voice_thread: Optional[VoiceTestThread] = None

        self._build_ui()
        self._load_values()
        self._update_step_ui()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 16)
        outer.setSpacing(12)

        hdr = QLabel("ALPHAVISION STUDIO // FIRST-RUN WIZARD")
        hdr.setFont(QFont("Consolas", 15, QFont.Weight.Bold))
        hdr.setStyleSheet("color: #00f0ff; letter-spacing: 1px;")
        outer.addWidget(hdr)

        step_bar = QHBoxLayout()
        self._step_pills: List[QLabel] = []
        for idx, title in enumerate(
            ["1. AVATAR & PATCH", "2. VISION BRAIN", "3. NEURAL VOICE + RVC"], start=1
        ):
            lbl = QLabel(title)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet(
                "padding: 6px 10px; border-radius: 5px; border: 1px solid #334155; "
                "background: #111827; font-family: Consolas; font-size: 12px;"
            )
            step_bar.addWidget(lbl)
            self._step_pills.append(lbl)
        outer.addLayout(step_bar)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, stretch=1)

        # ---- Step 1: MateEngine + Patch ----
        s1 = QWidget()
        s1_lay = QVBoxLayout(s1)
        g1 = QGroupBox("STEP 1 // MATEENGINE AVATAR & BUNDLED BRIDGE PATCH")
        f1 = QFormLayout(g1)

        self.me_edit = QLineEdit()
        self.st_edit = QLineEdit()
        self.dn_edit = QLineEdit()
        f1.addRow("MateEngine Dir:", self._browse_row(self.me_edit, directory=True))
        f1.addRow("SillyTavern (Opt):", self._browse_row(self.st_edit, directory=True))
        f1.addRow("Bundled dnlib.dll:", self._browse_row(self.dn_edit, directory=False))

        btn_row1 = QHBoxLayout()
        self.detect_btn = QPushButton("Auto-Detect Paths")
        self.detect_btn.clicked.connect(self._on_auto_detect)
        self.patch_btn = QPushButton("Verify / Apply Bridge Patch")
        self.patch_btn.setObjectName("PatchBtn")
        self.patch_btn.clicked.connect(self._on_apply_patch)
        btn_row1.addWidget(self.detect_btn)
        btn_row1.addWidget(self.patch_btn)
        f1.addRow(btn_row1)

        self.patch_log = QTextEdit()
        self.patch_log.setReadOnly(True)
        self.patch_log.setMinimumHeight(140)
        f1.addRow(self.patch_log)
        s1_lay.addWidget(g1)
        self.stack.addWidget(s1)

        # ---- Step 2: Vision Brain ----
        s2 = QWidget()
        s2_lay = QVBoxLayout(s2)
        g2 = QGroupBox("STEP 2 // VISION BRAIN (GEMINI CLOUD OR LOCAL VLM)")
        f2 = QFormLayout(g2)

        self.backend_combo = QComboBox()
        self.backend_combo.addItems(["gemini", "ollama", "lmstudio", "llama_server", "openai_compatible"])
        self.backend_combo.currentTextChanged.connect(self._on_backend_changed)

        self.endpoint_edit = QLineEdit()
        self.model_edit = QLineEdit()
        self.apikey_edit = QLineEdit()
        self.apikey_edit.setEchoMode(QLineEdit.EchoMode.Password)

        f2.addRow("Vision Backend:", self.backend_combo)
        f2.addRow("Endpoint URL:", self.endpoint_edit)
        f2.addRow("Model ID:", self.model_edit)
        f2.addRow("API Key:", self.apikey_edit)

        btn_row2 = QHBoxLayout()
        self.verify_gem_btn = QPushButton("Verify Gemini Key")
        self.verify_gem_btn.clicked.connect(self._on_verify_gemini)
        self.probe_vlm_btn = QPushButton("Auto-Detect Local VLM")
        self.probe_vlm_btn.clicked.connect(self._on_probe_vlm)
        btn_row2.addWidget(self.verify_gem_btn)
        btn_row2.addWidget(self.probe_vlm_btn)
        f2.addRow(btn_row2)

        self.brain_status = QLabel("Ready to verify Gemini API key or probe localhost VLM.")
        self.brain_status.setWordWrap(True)
        self.brain_status.setStyleSheet("color: #94a3b8; padding: 6px;")
        f2.addRow(self.brain_status)
        s2_lay.addWidget(g2)
        self.stack.addWidget(s2)

        # ---- Step 3: Neural Voice + RVC ----
        s3 = QWidget()
        s3_lay = QVBoxLayout(s3)
        g3 = QGroupBox("STEP 3 // NEURAL VOICE TTS + OPTIONAL RVC VOICE SKIN")
        f3 = QFormLayout(g3)

        self.tts_combo = QComboBox()
        self.tts_combo.addItems(["edge", "kokoro", "openai_speech", "sapi", "none"])
        self.tts_combo.currentTextChanged.connect(self._on_tts_changed)

        self.voice_combo = QComboBox()
        self.voice_combo.setEditable(True)

        self.chk_rvc = QCheckBox("Enable Stage-2 RVC Voice Conversion (requires .pth + rvc-python)")
        self.rvc_model_combo = QComboBox()
        self.rvc_index_edit = QLineEdit()
        self.rvc_index_edit.setPlaceholderText("Optional .index file path")

        pitch_row = QHBoxLayout()
        self.pitch_lbl = QLabel("Pitch Shift: +0 st")
        self.pitch_slider = QSlider(Qt.Orientation.Horizontal)
        self.pitch_slider.setRange(-12, 12)
        self.pitch_slider.valueChanged.connect(lambda v: self.pitch_lbl.setText(f"Pitch Shift: {v:+d} st"))
        pitch_row.addWidget(self.pitch_lbl)
        pitch_row.addWidget(self.pitch_slider)

        self.test_voice_btn = QPushButton("Test Voice")
        self.test_voice_btn.clicked.connect(self._on_test_voice)
        self.hw_status = QLabel(self._detect_hardware_summary())
        self.hw_status.setStyleSheet("color: #00f0ff; font-family: Consolas; font-size: 12px;")
        self.voice_status = QLabel("Click 'Test Voice' to preview your neural voice live.")
        self.voice_status.setStyleSheet("color: #94a3b8;")

        f3.addRow("Hardware Check:", self.hw_status)
        f3.addRow("Base TTS Engine:", self.tts_combo)
        f3.addRow("Voice Preset:", self.voice_combo)
        f3.addRow(self.chk_rvc)
        f3.addRow("RVC Model (voices/rvc):", self.rvc_model_combo)
        f3.addRow("RVC Index Path:", self._browse_row(self.rvc_index_edit, directory=False))
        f3.addRow(pitch_row)
        f3.addRow(self.test_voice_btn)
        f3.addRow(self.voice_status)
        s3_lay.addWidget(g3)
        self.stack.addWidget(s3)

        # ---- Footer Nav ----
        nav = QHBoxLayout()
        self.back_btn = QPushButton("← Back")
        self.back_btn.clicked.connect(self._on_back)
        self.next_btn = QPushButton("Next →")
        self.next_btn.clicked.connect(self._on_next)
        self.finish_btn = QPushButton("Finish & Save")
        self.finish_btn.setObjectName("StartBtn")
        self.finish_btn.clicked.connect(self._on_finish)

        nav.addWidget(self.back_btn)
        nav.addStretch()
        nav.addWidget(self.next_btn)
        nav.addWidget(self.finish_btn)
        outer.addLayout(nav)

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

    def _load_values(self):
        me_dir, st_dir, dn_path = detect_local_paths()
        c = self.config
        self.me_edit.setText(c.paths.mateengine_dir or me_dir)
        self.st_edit.setText(c.paths.sillytavern_dir or st_dir)
        self.dn_edit.setText(c.paths.dnlib_path or dn_path)

        b_idx = self.backend_combo.findText(c.vision_backend)
        if b_idx >= 0:
            self.backend_combo.setCurrentIndex(b_idx)
        self._on_backend_changed(self.backend_combo.currentText())

        t_idx = self.tts_combo.findText(c.tts.provider)
        if t_idx >= 0:
            self.tts_combo.setCurrentIndex(t_idx)
        self._populate_voice_choices(self.tts_combo.currentText(), c.tts.voice)

        self.chk_rvc.setChecked(c.tts.rvc_enabled)
        self.rvc_model_combo.clear()
        self.rvc_model_combo.addItem("(None)", "")
        for item in self._rvc_models:
            label = f"{item['name']} ({item['format']})"
            self.rvc_model_combo.addItem(label, item["model_path"])
        if c.tts.rvc_model_path:
            idx = self.rvc_model_combo.findData(c.tts.rvc_model_path)
            if idx >= 0:
                self.rvc_model_combo.setCurrentIndex(idx)
            else:
                self.rvc_model_combo.addItem(Path(c.tts.rvc_model_path).name, c.tts.rvc_model_path)
                self.rvc_model_combo.setCurrentIndex(self.rvc_model_combo.count() - 1)
        self.rvc_model_combo.currentIndexChanged.connect(self._on_rvc_model_changed)
        self.rvc_index_edit.setText(c.tts.rvc_index_path)
        self.pitch_slider.setValue(int(c.tts.rvc_pitch_shift))

    def _populate_voice_choices(self, provider: str, current_voice: str = ""):
        self.voice_combo.clear()
        if provider == "edge":
            self.voice_combo.addItems(EDGE_VOICES)
        elif provider == "kokoro":
            self.voice_combo.addItems(KOKORO_VOICES)
        elif provider == "openai_speech":
            self.voice_combo.addItems(KOKORO_VOICES)
        else:
            self.voice_combo.addItem(current_voice or "default")
        if current_voice:
            idx = self.voice_combo.findText(current_voice)
            if idx >= 0:
                self.voice_combo.setCurrentIndex(idx)
            else:
                self.voice_combo.setCurrentText(current_voice)

    def _on_tts_changed(self, provider: str):
        self._populate_voice_choices(provider)

    def _on_rvc_model_changed(self, _idx: int):
        chosen_path = self.rvc_model_combo.currentData() or ""
        for item in self._rvc_models:
            if item["model_path"] == chosen_path and item["index_path"]:
                self.rvc_index_edit.setText(item["index_path"])
                return

    def _on_auto_detect(self):
        me_dir, st_dir, dn_path = detect_local_paths()
        if me_dir:
            self.me_edit.setText(me_dir)
        if st_dir:
            self.st_edit.setText(st_dir)
        if dn_path:
            self.dn_edit.setText(dn_path)
        self.patch_log.append(f"[DETECT] MateEngine={me_dir or 'Not found'} | dnlib={dn_path or 'Not found'}")

    def _on_apply_patch(self):
        me_dir = self.me_edit.text().strip()
        dn_path = self.dn_edit.text().strip()
        if not me_dir:
            self.patch_log.append("[ERROR] Select your MateEngine directory first.")
            return
        self.patch_btn.setEnabled(False)
        self.patch_log.append(f"[PATCH] Applying bridge patch to {me_dir}...")
        self._patch_thread = PatchWorkerThread(me_dir, dn_path)
        self._patch_thread.log_line.connect(self.patch_log.append)
        self._patch_thread.finished_ok.connect(self._on_patch_done)
        self._patch_thread.start()

    def _on_patch_done(self, ok: bool, msg: str):
        self.patch_btn.setEnabled(True)
        self.patch_log.append(f"[{'OK' if ok else 'FAILED'}] {msg}")

    def _on_backend_changed(self, backend: str):
        if backend == "gemini":
            self.endpoint_edit.setText("https://generativelanguage.googleapis.com/v1beta")
            self.endpoint_edit.setEnabled(False)
            self.model_edit.setText(self.config.gemini.model)
            self.apikey_edit.setText(self.config.gemini.api_key)
        else:
            self.endpoint_edit.setEnabled(True)
            self.endpoint_edit.setText(BACKEND_PRESET_URLS.get(backend, self.config.openai_compatible.base_url))
            self.model_edit.setText(self.config.openai_compatible.model)
            self.apikey_edit.setText(self.config.openai_compatible.api_key)

    def _on_verify_gemini(self):
        self.verify_gem_btn.setEnabled(False)
        self.brain_status.setText("Verifying Gemini API key...")
        self._verify_thread = GeminiVerifyThread(self.apikey_edit.text(), self.model_edit.text())
        self._verify_thread.result_ready.connect(self._on_verify_done)
        self._verify_thread.start()

    def _on_verify_done(self, ok: bool, msg: str):
        self.verify_gem_btn.setEnabled(True)
        color = "#3fffa8" if ok else "#ff2a6d"
        self.brain_status.setStyleSheet(f"color: {color}; padding: 6px;")
        self.brain_status.setText(msg)

    def _on_probe_vlm(self):
        self.probe_vlm_btn.setEnabled(False)
        self.brain_status.setText("Probing local Ollama / LM Studio / llama-server...")
        self._probe_thread = LocalVLMProbeThread()
        self._probe_thread.probe_done.connect(self._on_probe_done)
        self._probe_thread.start()

    def _on_probe_done(self, ok: bool, backend: str, base_url: str, model_or_msg: str):
        self.probe_vlm_btn.setEnabled(True)
        if ok:
            idx = self.backend_combo.findText(backend)
            if idx >= 0:
                self.backend_combo.setCurrentIndex(idx)
            self.endpoint_edit.setText(base_url)
            self.model_edit.setText(model_or_msg)
            self.brain_status.setStyleSheet("color: #3fffa8; padding: 6px;")
            self.brain_status.setText(f"Detected {backend} at {base_url} (model: {model_or_msg})")
        else:
            self.brain_status.setStyleSheet("color: #ff2a6d; padding: 6px;")
            self.brain_status.setText(model_or_msg)

    def _collect_config(self, mark_complete: bool = False) -> StudioConfig:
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

        c.tts.provider = self.tts_combo.currentText()
        c.tts.voice = self.voice_combo.currentText().strip() or "en-US-AriaNeural"
        c.tts.rvc_enabled = self.chk_rvc.isChecked()
        c.tts.rvc_model_path = str(self.rvc_model_combo.currentData() or "").strip()
        c.tts.rvc_index_path = self.rvc_index_edit.text().strip()
        c.tts.rvc_pitch_shift = int(self.pitch_slider.value())
        if mark_complete:
            c.setup_complete = True
        return c

    @staticmethod
    def _detect_hardware_summary() -> str:
        cam_str = "Camera: Not detected"
        try:
            import cv2  # type: ignore
            cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)
            if cap is not None and cap.isOpened():
                cam_str = "Camera: Index 0 Ready"
            if cap is not None:
                cap.release()
        except Exception:
            pass
        mon_str = "Monitor: Primary"
        try:
            scr = QApplication.primaryScreen()
            if scr is not None:
                sz = scr.size()
                mon_str = f"Monitor: {sz.width()}x{sz.height()}"
        except Exception:
            pass
        return f"{cam_str}  |  {mon_str}"

    def _on_test_voice(self):
        cfg = self._collect_config(mark_complete=False)
        self.test_voice_btn.setEnabled(False)
        self.voice_status.setStyleSheet("color: #00f0ff;")
        self.voice_status.setText("Synthesizing preview clip...")
        self._voice_thread = VoiceTestThread(
            cfg, "AlphaVision Studio neural voice check. Ready when you are!"
        )
        self._voice_thread.test_done.connect(self._on_voice_test_done)
        self._voice_thread.start()

    def _on_voice_test_done(self, ok: bool, msg: str):
        self.test_voice_btn.setEnabled(True)
        self.voice_status.setStyleSheet(f"color: {'#3fffa8' if ok else '#ff2a6d'};")
        self.voice_status.setText(msg)

    def _update_step_ui(self):
        idx = self.stack.currentIndex()
        for i, lbl in enumerate(self._step_pills):
            if i == idx:
                lbl.setStyleSheet(
                    "padding: 6px 10px; border-radius: 5px; border: 1px solid #00f0ff; "
                    "background: #162032; color: #00f0ff; font-family: Consolas; font-size: 12px; font-weight: bold;"
                )
            else:
                lbl.setStyleSheet(
                    "padding: 6px 10px; border-radius: 5px; border: 1px solid #334155; "
                    "background: #111827; color: #94a3b8; font-family: Consolas; font-size: 12px;"
                )
        self.back_btn.setEnabled(idx > 0)
        self.next_btn.setVisible(idx < 2)
        self.finish_btn.setVisible(idx == 2)

    def _on_back(self):
        if self.stack.currentIndex() > 0:
            self.stack.setCurrentIndex(self.stack.currentIndex() - 1)
            self._update_step_ui()

    def _on_next(self):
        if self.stack.currentIndex() < 2:
            self.stack.setCurrentIndex(self.stack.currentIndex() + 1)
            self._update_step_ui()

    def _on_finish(self):
        cfg = self._collect_config(mark_complete=True)
        save_studio_config(cfg)
        self.accept()
