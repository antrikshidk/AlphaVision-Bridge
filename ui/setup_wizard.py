from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

import requests
from PySide6.QtCore import QThread, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSlider,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

MATEENGINE_32_URL = (
    "https://github.com/LazyCodingKing/MateEngine-Sillytavern/releases/download/"
    "MateEngine3.2win/MateEngineWin3.2.7z"
)
EXT_MATEENGINE_URL = "https://github.com/LazyCodingKing/Extension-MateEngine"
CHAT_PLUGIN_URL = "https://github.com/LazyCodingKing/mateengine-chat-plugin"

STUDIO_ROOT = Path(__file__).resolve().parent.parent
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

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


def verify_modded_mateengine_dll(me_dir: str) -> tuple[bool, str]:
    """Verify Assembly-CSharp.dll exists and contains MateEngineBridge / ChatRequest markers."""
    if not me_dir:
        return False, "MateEngine directory is empty."
    dll = Path(me_dir) / "MateEngineX_Data" / "Managed" / "Assembly-CSharp.dll"
    if not dll.exists():
        return False, f"Missing DLL: {dll}"
    try:
        blob = dll.read_bytes()
    except OSError as exc:
        return False, f"Could not read DLL: {exc}"
    has_bridge = b"MateEngineBridge" in blob
    has_chatreq = b"ChatRequest" in blob
    if has_bridge and has_chatreq:
        return True, "Found MateEngineBridge & ChatRequest in Assembly-CSharp.dll."
    missing = []
    if not has_bridge:
        missing.append("MateEngineBridge")
    if not has_chatreq:
        missing.append("ChatRequest")
    return (
        False,
        f"Missing {', '.join(missing)} — this looks like vanilla MateEngine 4.0.0 or Steam 5.1.5+ (unsupported). "
        "Download LazyCodingKing/MateEngine-Sillytavern (MateEngine3.2win) instead.",
    )


class MateEngineDownloadThread(QThread):
    """Streams MateEngineWin3.2.7z (~186 MB) and extracts it off the GUI thread."""

    progress = Signal(int, str)
    finished_ok = Signal(bool, str)

    def __init__(self, target_dir: str, url: str = MATEENGINE_32_URL):
        super().__init__()
        self.target_dir = Path(target_dir)
        self.url = url

    def _extract_archive(self, archive_path: Path, out_dir: Path) -> None:
        out_dir.mkdir(parents=True, exist_ok=True)
        # 1. Preferred: pure-Python py7zr
        try:
            import py7zr  # type: ignore

            with py7zr.SevenZipFile(str(archive_path), mode="r") as zf:
                zf.extractall(path=str(out_dir))
            return
        except ImportError:
            pass

        # 2. Fallback: system 7z.exe
        seven_z = shutil.which("7z") or shutil.which("7za")
        if seven_z:
            res = subprocess.run(
                [seven_z, "x", "-y", f"-o{out_dir}", str(archive_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if res.returncode == 0:
                return
            raise RuntimeError(f"7z extraction failed: {res.stderr or res.stdout}")

        # 3. Fallback: Windows bsdtar / tar
        tar_bin = shutil.which("tar")
        if tar_bin:
            res = subprocess.run(
                [tar_bin, "-xf", str(archive_path), "-C", str(out_dir)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if res.returncode == 0:
                return
            raise RuntimeError(f"tar extraction failed: {res.stderr or res.stdout}")

        raise RuntimeError("No .7z extractor found. Install py7zr (`pip install py7zr`) or 7-Zip.")

    def run(self):
        try:
            with tempfile.TemporaryDirectory(prefix="av_me32_") as tmp_dir:
                archive = Path(tmp_dir) / "MateEngineWin3.2.7z"
                self.progress.emit(2, "Connecting to GitHub release (MateEngine3.2win)...")
                with requests.get(self.url, stream=True, timeout=30) as resp:
                    resp.raise_for_status()
                    total = int(resp.headers.get("content-length", 0))
                    done = 0
                    with archive.open("wb") as fh:
                        for chunk in resp.iter_content(chunk_size=1024 * 512):
                            if not chunk:
                                continue
                            fh.write(chunk)
                            done += len(chunk)
                            if total > 0:
                                pct = min(80, int(done * 80 / total))
                                self.progress.emit(pct, f"Downloading... {done / (1024*1024):.1f} / {total / (1024*1024):.1f} MB")
                            else:
                                self.progress.emit(40, f"Downloading... {done / (1024*1024):.1f} MB")

                self.progress.emit(85, "Extracting MateEngineWin3.2.7z (this may take a moment)...")
                self._extract_archive(archive, self.target_dir)

                # Locate actual folder containing MateEngineX.exe (archive may wrap a subfolder)
                resolved = self.target_dir
                if not (resolved / "MateEngineX.exe").exists():
                    exe_match = next(resolved.rglob("MateEngineX.exe"), None)
                    if exe_match is not None:
                        resolved = exe_match.parent

                ok_dll, msg = verify_modded_mateengine_dll(str(resolved))
                if ok_dll:
                    self.progress.emit(100, "Ready! MateEngine 3.2 verified.")
                    self.finished_ok.emit(True, str(resolved))
                else:
                    self.progress.emit(100, "Extracted, but DLL check failed.")
                    self.finished_ok.emit(False, msg)
        except Exception as exc:
            self.finished_ok.emit(False, f"Download/extract failed: {exc}")


class PatchWorkerThread(QThread):
    log_line = Signal(str)
    finished_ok = Signal(bool, str)

    def __init__(self, mateengine_dir: str, dnlib_path: str):
        super().__init__()
        self.mateengine_dir = mateengine_dir
        self.dnlib_path = dnlib_path

    def run(self):
        patcher = STUDIO_ROOT / "oss_patcher" / "patch_mateengine_dll.ps1"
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
                encoding="utf-8",
                errors="replace",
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
    """3-step onboarding wizard for AlphaVision // Bridge."""

    def __init__(self, config: Optional[StudioConfig] = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("AlphaVision // Bridge (MateEngine Community Mod)")
        self.resize(740, 560)
        self.config: StudioConfig = config or load_studio_config()
        self._rvc_models: List[Dict[str, str]] = list_rvc_models()
        self._patch_thread: Optional[PatchWorkerThread] = None
        self._dl_thread: Optional[MateEngineDownloadThread] = None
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

        hdr = QLabel("ALPHAVISION // BRIDGE — FIRST-RUN WIZARD")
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
        self.download_me_btn = QPushButton("Download MateEngine 3.2 (Modded)")
        self.download_me_btn.clicked.connect(self._on_download_mateengine)
        self.patch_btn = QPushButton("Verify / Apply Bridge Patch")
        self.patch_btn.setObjectName("PatchBtn")
        self.patch_btn.clicked.connect(self._on_apply_patch)
        btn_row1.addWidget(self.detect_btn)
        btn_row1.addWidget(self.download_me_btn)
        btn_row1.addWidget(self.patch_btn)
        f1.addRow(btn_row1)

        self.dl_progress = QProgressBar()
        self.dl_progress.setRange(0, 100)
        self.dl_progress.setValue(0)
        self.dl_progress.setVisible(False)
        f1.addRow("Download:", self.dl_progress)

        st_card = QLabel(
            "<b>Required SillyTavern Companions</b> (vanilla 4.0.0 &amp; Steam 5.1.5+ are unsupported):<br>"
            f"1. <a href='{EXT_MATEENGINE_URL}' style='color:#00f0ff'>Extension-MateEngine</a> "
            "→ <code>SillyTavern/public/scripts/extensions/third-party/Extension-MateEngine/</code><br>"
            f"2. <a href='{CHAT_PLUGIN_URL}' style='color:#00f0ff'>mateengine-chat-plugin</a> "
            "→ <code>SillyTavern/plugins/</code><br>"
            "3. <code>config.yaml</code> flags: "
            "<code>enableServerPlugins: true</code>, <code>disableCsrfProtection: true</code>, "
            "<code>whitelistMode: false</code><br>"
            "4. Local API check: MateEngine listens on <code>http://127.0.0.1:8787</code> "
            "(e.g. <code>POST /api/custom-animation</code>)."
        )
        st_card.setOpenExternalLinks(True)
        st_card.setWordWrap(True)
        st_card.setStyleSheet(
            "background: #0f172a; border: 1px solid #1e293b; border-radius: 6px; "
            "padding: 8px 10px; color: #cbd5e1; font-size: 11px;"
        )
        f1.addRow(st_card)

        self.patch_log = QTextEdit()
        self.patch_log.setReadOnly(True)
        self.patch_log.setMinimumHeight(110)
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
        self.voice_status = QLabel("Click 'Test Voice' to preview your neural voice live.")
        self.voice_status.setStyleSheet("color: #94a3b8;")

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

    def _on_download_mateengine(self):
        dest = QFileDialog.getExistingDirectory(
            self,
            "Choose Folder to Extract MateEngine 3.2 (Modded)",
            self.me_edit.text().strip() or str(STUDIO_ROOT.parent),
        )
        if not dest:
            return
        self.download_me_btn.setEnabled(False)
        self.patch_btn.setEnabled(False)
        self.dl_progress.setVisible(True)
        self.dl_progress.setValue(0)
        self.patch_log.append(f"[DOWNLOAD] Streaming MateEngineWin3.2.7z into {dest}...")
        self._dl_thread = MateEngineDownloadThread(dest, MATEENGINE_32_URL)
        self._dl_thread.progress.connect(self._on_dl_progress)
        self._dl_thread.finished_ok.connect(self._on_dl_done)
        self._dl_thread.start()

    def _on_dl_progress(self, pct: int, msg: str):
        self.dl_progress.setValue(pct)
        self.dl_progress.setFormat(f"{pct}% — {msg}")

    def _on_dl_done(self, ok: bool, payload: str):
        self.download_me_btn.setEnabled(True)
        if ok:
            self.me_edit.setText(payload)
            self.patch_btn.setEnabled(True)
            self.patch_log.append(f"[OK] Extracted and verified MateEngine 3.2 at: {payload}")
        else:
            self.patch_btn.setEnabled(True)
            self.patch_log.append(f"[ERROR] {payload}")

    def _on_apply_patch(self):
        me_dir = self.me_edit.text().strip()
        dn_path = self.dn_edit.text().strip()
        if not me_dir:
            self.patch_log.append("[ERROR] Select your MateEngine 3.2 (Modded) directory first.")
            return
        ok_dll, dll_msg = verify_modded_mateengine_dll(me_dir)
        if not ok_dll:
            self.patch_log.append(f"[BLOCKED] {dll_msg}")
            QMessageBox.warning(self, "Unsupported MateEngine Build", dll_msg)
            return
        self.patch_log.append(f"[CHECK] {dll_msg}")
        reply = QMessageBox.question(
            self,
            "Apply MateEngine Bridge Patch",
            f"Patch Assembly-CSharp.dll inside:\n{me_dir}\n\nA clean .orig backup will be preserved. Proceed?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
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

    def _on_test_voice(self):
        cfg = self._collect_config(mark_complete=False)
        self.test_voice_btn.setEnabled(False)
        self.voice_status.setStyleSheet("color: #00f0ff;")
        self.voice_status.setText("Synthesizing preview clip...")
        self._voice_thread = VoiceTestThread(
            cfg, "AlphaVision Bridge neural voice check. Ready when you are!"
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
