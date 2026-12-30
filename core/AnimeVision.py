from collections import deque
import base64
import io
import os
import sys
from pathlib import Path

# Ensure script executes in local alpha_env venv if accidentally invoked via global python
BASE_DIR = Path(__file__).resolve().parent
STUDIO_ROOT = BASE_DIR.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

_venv_py = STUDIO_ROOT / ".venv" / "Scripts" / "python.exe"
if not _venv_py.exists():
    _venv_py = BASE_DIR / "Scripts" / "python.exe"
if _venv_py.exists() and os.path.normcase(sys.executable) != os.path.normcase(str(_venv_py)):
    try:
        os.execv(str(_venv_py), [str(_venv_py)] + sys.argv)
    except Exception:
        pass
import re
import signal
import logging
from logging.handlers import RotatingFileHandler
import cv2
import mss
# Suppress cursor capture flag in mss so Windows DWM never hides or redraws the cursor
try:
    if hasattr(mss, "windows"):
        setattr(mss.windows, "CAPTUREBLT", 0)
    try:
        import mss.windows.gdi
        setattr(mss.windows.gdi, "CAPTUREBLT", 0)
    except Exception:
        pass
except Exception:
    pass

import time
import json
import queue
import random
import threading
import subprocess
import requests
from requests.adapters import HTTPAdapter
import pyautogui
import numpy as np
from flask import Flask, request, jsonify, Response
from flask_cors import CORS
from typing import Optional, List, Dict, Any, Tuple
from dotenv import load_dotenv

# ---- AlphaVision Studio Modules ----
from core.studio_config import (
    STUDIO_ROOT as CONFIG_STUDIO_ROOT,
    DEFAULT_CONFIG_PATH,
    VOICE_PERSONA_PRESETS,
    get_persona_system_prompt,
    load_studio_config,
)
from core.alife import ALifeOrchestrator, TelemetryEvent
from core.privacy_shield import (
    get_foreground_process_name,
    get_privacy_shield,
    maybe_dispatch_privacy_reaction,
    scan_image_for_secrets,
    scrub_pii,
)
from core.vision_provider import BACKEND_PRESET_URLS, create_vision_provider
from core.reaction_engine import ReactionEngine, create_tts_provider, get_onnx_execution_providers

# ---- AlphaVision Subconscious Engine ----
from engine.perception import (
    PerceptionEngine,
    ChatBoxDebouncer,
    detect_opaque_input_box,
    SafeScreenGrabber,
    capture_screen_gdi,
    enhance_low_light,
    tag_window,
)
from engine.brain import (
    BrainEngine,
    get_last_ambient_poke,
    set_last_ambient_poke,
    clear_last_ambient_poke,
)
from engine.dispatcher import Dispatcher, ThoughtQueue

# ================= PRODUCTION LOGGING SETUP =================
LOG_DIR = str(BASE_DIR / "logs")
os.makedirs(LOG_DIR, exist_ok=True)
LOG_FILE = str(BASE_DIR / "logs" / "alphavision.log")

log_formatter = logging.Formatter(
    "%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)

# Rotating file handler: 5MB per file, 2 rolling backups
file_handler = RotatingFileHandler(
    LOG_FILE,
    maxBytes=5 * 1024 * 1024,
    backupCount=2,
    encoding="utf-8"
)
file_handler.setFormatter(log_formatter)
root_logger.addHandler(file_handler)

# Console handler (when running in terminal, using raw stdout with utf-8 protection)
if sys.__stdout__ is not None and hasattr(sys.__stdout__, "write"):
    try:
        if hasattr(sys.__stdout__, "reconfigure"):
            sys.__stdout__.reconfigure(encoding='utf-8', errors='replace')
        if hasattr(sys.__stderr__, "reconfigure"):
            sys.__stderr__.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    console_handler = logging.StreamHandler(sys.__stdout__)
    console_handler.setFormatter(log_formatter)
    root_logger.addHandler(console_handler)

# Suppress noisy werkzeug polling logs (/spontaneous_pop every 1s)
logging.getLogger("werkzeug").setLevel(logging.ERROR)

app_logger = logging.getLogger("alphavision")


# Direct raw stream redirection for stdout and stderr (100% immune to logging recursion)
stdout_log_path = os.path.join(LOG_DIR, "stdout.log")
stderr_log_path = os.path.join(LOG_DIR, "stderr.log")

if sys.__stdout__ is None:
    try:
        sys.stdout = open(stdout_log_path, "a", encoding="utf-8", buffering=1)
        sys.stderr = open(stderr_log_path, "a", encoding="utf-8", buffering=1)
    except Exception:
        pass

# ================= CONFIGURATION =================
# Load API credentials & Studio settings from studio_config.json (with .env fallback for GEMINI_API_KEY)
ENV_PATH = BASE_DIR / ".env"
load_dotenv(dotenv_path=str(ENV_PATH))

STUDIO_CFG = load_studio_config(DEFAULT_CONFIG_PATH)
BACKEND = (STUDIO_CFG.vision_backend or "gemini").strip().lower()

if BACKEND == "gemini":
    MODEL_NAME = STUDIO_CFG.gemini.model or "gemini-3.5-flash-lite"
    ENDPOINT_URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL_NAME}:generateContent"
    API_KEY = (STUDIO_CFG.gemini.api_key or "").strip()
    CHAT_MAX_TOKENS = int(STUDIO_CFG.gemini.max_output_tokens or 450)
else:
    MODEL_NAME = STUDIO_CFG.openai_compatible.model or "qwen2.5vl:7b"
    ENDPOINT_URL = (
        STUDIO_CFG.openai_compatible.base_url
        or BACKEND_PRESET_URLS.get(BACKEND, "http://localhost:11434/v1")
    )
    API_KEY = (STUDIO_CFG.openai_compatible.api_key or "not-needed").strip()
    CHAT_MAX_TOKENS = int(STUDIO_CFG.openai_compatible.max_tokens or 450)

SCREEN_ENABLED = bool(STUDIO_CFG.vision.screen_enabled)
WEBCAM_ENABLED = bool(STUDIO_CFG.vision.webcam_enabled)
ROI_CROP_ENABLED = bool(STUDIO_CFG.vision.roi_crop_enabled)
SPONTANEOUS_ENABLED = bool(STUDIO_CFG.vision.spontaneous_enabled)
DELTA_SENSITIVITY = float(STUDIO_CFG.vision.delta_sensitivity)

TTS_ENGINE = (STUDIO_CFG.tts.provider or "sapi").strip().lower()
TTS_VOICE = (STUDIO_CFG.tts.voice or "af_heart").strip()
TTS_LIPSYNC = bool(STUDIO_CFG.tts.lipsync_enabled)

PERSONA_PRESET = (STUDIO_CFG.persona.preset or "Sweet Companion").strip() or "Sweet Companion"
EXPRESSION_BIAS = (
    getattr(STUDIO_CFG.persona, "expression_bias", "")
    or VOICE_PERSONA_PRESETS.get(PERSONA_PRESET, {}).get("expression_bias", "Happy")
).strip() or "Happy"
USER_NAME = (STUDIO_CFG.persona.user_name or os.getenv("USER_NAME") or "User").strip() or "User"

MATEENGINE_PORT = int(STUDIO_CFG.ports.mateengine_port or os.getenv("MATEENGINE_PORT") or 8787)
SILLYTAVERN_PORT = int(STUDIO_CFG.ports.sillytavern_port or os.getenv("SILLYTAVERN_PORT") or 8000)
FLASK_PORT = int(STUDIO_CFG.ports.flask_port or os.getenv("FLASK_PORT") or 5001)

RANDOM_MSG_MIN_INTERVAL = int(os.getenv("RANDOM_MSG_MIN_INTERVAL", 180))
RANDOM_MSG_MAX_INTERVAL = int(os.getenv("RANDOM_MSG_MAX_INTERVAL", 360))
MAX_SLIDING_HISTORY = int(os.getenv("MAX_SLIDING_HISTORY", 6))
# =================================================

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.15


def log_startup_config():
    """Logs loaded Studio configuration clearly at startup."""
    key_status = "configured" if API_KEY else "BLANK"
    app_logger.info(
        "[STARTUP CONFIG] file=%s | backend=%s | model=%s | endpoint=%s | api_key=%s",
        DEFAULT_CONFIG_PATH, BACKEND, MODEL_NAME, ENDPOINT_URL, key_status,
    )
    app_logger.info(
        "[STARTUP CONFIG] perception(screen=%s, webcam=%s, roi_crop=%s, spontaneous=%s, delta_sensitivity=%.3f)",
        SCREEN_ENABLED, WEBCAM_ENABLED, ROI_CROP_ENABLED, SPONTANEOUS_ENABLED, DELTA_SENSITIVITY,
    )
    app_logger.info(
        "[STARTUP CONFIG] tts(engine=%s, voice=%s, lipsync=%s) | persona='%s' | user='%s' | ports(flask=%d, mateengine=%d, sillytavern=%d)",
        TTS_ENGINE, TTS_VOICE, TTS_LIPSYNC, PERSONA_PRESET, USER_NAME, FLASK_PORT, MATEENGINE_PORT, SILLYTAVERN_PORT,
    )
    preferred_ep, available_ep = get_onnx_execution_providers()
    vram_note = (
        "CUDA active"
        if "CUDAExecutionProvider" in available_ep
        else "CUDAExecutionProvider unavailable (CPU fallback active — GPU/VRAM not bound to ORT)"
    )
    app_logger.info(
        "[ONNX PROVIDER] Startup RVC/Kokoro ORT preferred=%s | available=%s (%s)",
        preferred_ep, available_ep, vram_note,
    )


def validate_startup_config() -> bool:
    """Validates required credentials and logs an actionable error if Gemini API key is blank."""
    if BACKEND == "gemini" and not API_KEY:
        msg = (
            f"[STARTUP ERROR] vision_backend is 'gemini' in {DEFAULT_CONFIG_PATH}, "
            f"but gemini.api_key is blank (and GEMINI_API_KEY env var is not set).\n"
            f"  -> Fix option 1: Add your Gemini API key to 'gemini.api_key' in {DEFAULT_CONFIG_PATH} (or set GEMINI_API_KEY in {ENV_PATH}).\n"
            f"  -> Fix option 2: Set 'vision_backend' to 'ollama', 'lmstudio', 'llama_server', or 'openai_compatible' for a local model."
        )
        app_logger.error(msg)
        if sys.__stdout__ is None and sys.__stderr__ is not None:
            try:
                sys.__stderr__.write(msg + "\n")
                sys.__stderr__.flush()
            except Exception:
                pass
        return False
    return True


model = create_vision_provider(STUDIO_CFG, default_max_tokens=CHAT_MAX_TOKENS)
brain_fast_model = create_vision_provider(STUDIO_CFG, default_max_tokens=45)
tts_provider = create_tts_provider(STUDIO_CFG)
reaction_engine = ReactionEngine(
    mateengine_port=MATEENGINE_PORT,
    tts_provider=tts_provider,
    lipsync_enabled=TTS_LIPSYNC,
    default_expression=EXPRESSION_BIAS,
)
alife_orchestrator = ALifeOrchestrator(
    persistence_path=BASE_DIR / "alife_brain.sqlite",
    async_persistence=True,
    flush_interval_sec=30.0,
)
reaction_engine.attach_alife(alife_orchestrator)

_alife_history: deque = deque(maxlen=24)
_alife_history_lock = threading.Lock()

_HOSTILE_WORDS = ("shut up", "stfu", "fuck off", "go away", "annoying", "idiot", "hate you", "leave me alone", "stop talking")
_STRESS_WORDS = ("stressed", "panic", "deadline", "broken", "crash", "urgent", "overwhelmed", "ugh", "frustrated")
_WARM_WORDS = ("thanks", "thank you", "appreciate", "love", "nice", "good job", "sweet", "awesome", "glad")
_PLAYFUL_WORDS = ("haha", "lol", "lmao", "jk", "hehe", "rofl", "tease", "funny", "bruh")


def _infer_user_tone(text: str) -> str:
    low = (text or "").lower()
    if any(w in low for w in _HOSTILE_WORDS):
        return "dismissive"
    if any(w in low for w in _STRESS_WORDS):
        return "stressed"
    if any(w in low for w in _WARM_WORDS):
        return "warm"
    if any(w in low for w in _PLAYFUL_WORDS):
        return "playful"
    return "focused"


def _record_alife_history(event: str, reward: str, tone: str = ""):
    with _alife_history_lock:
        _alife_history.appendleft({
            "ts": datetime.datetime.now().strftime("%H:%M:%S"),
            "action": event,
            "reward": reward,
            "tone": tone,
            "mood": alife_orchestrator.biochemistry.dominant_mood(),
        })

app = Flask(__name__)
CORS(app)

# ================= STATE & QUEUES =================
latest_cam_frame = None
frame_lock = threading.Lock()

cached_visual_blobs = []
cached_visual_dict: Dict[str, Optional[bytes]] = {"screen_blob": None, "cam_blob": None, "focus_crop_blob": None}
cached_visual_ts: float = 0.0
visual_cache_lock = threading.Lock()

# Live Sensor State
chat_box_is_open = True
chat_open_event = threading.Event()
chat_open_event.set()

# Queue for Spontaneous Thoughts (O(1) thread-safe bounded deque)
spontaneous_thought_queue = ThoughtQueue(maxlen=10)
conversation_memory = []
memory_lock = threading.Lock()

last_interaction_time = time.time()

# Synchronization State for MateEngine Speech Bubble
last_generated_reply = None
reply_pushed_to_engine = True
reply_lock = threading.Lock()


_last_mateengine_sent_text = ""
_last_mateengine_sent_time = 0.0
_mateengine_send_lock = threading.Lock()


# Vision Intent Gating: only upload heavy webcam/screen frames if user asks
VISION_KEYWORDS = (
    'screen', 'look', 'see', 'webcam', 'camera', 'type bar', 'reading', 'watching',
    'what is on', "what's on", 'window', 'app', 'tabs', 'wearing', 'shirt',
    'room', 'desk', 'face', 'expression', 'glance', 'can you see', 'look at',
    'holding', 'hold up', 'show', 'showing', 'book', 'notes', 'read this',
    'check this', 'what is this', 'solve this', 'paper', 'solve', 'formula',
    'desktop', 'monitor', 'display', 'problem', 'equation', 'diagram', 'pdf'
)

def is_vision_requested(message: str) -> bool:
    """Returns True if user explicitly requests visual analysis of camera or screen."""
    if not message:
        return False
    msg_lower = str(message).lower()
    return any(kw in msg_lower for kw in VISION_KEYWORDS)


_dismiss_timer: Optional[threading.Timer] = None
_dismiss_lock = threading.Lock()

def clear_mateengine_bubble():
    """Sends empty/standUp payload to :8787/api/chat and :8787/api/native-animation to clear speech bubbles."""
    try:
        url_chat = f"http://127.0.0.1:{MATEENGINE_PORT}/api/chat"
        requests.post(url_chat, json={"text": "", "message": "", "characterName": "Alpha", "sender": "Alpha", "showBubble": False, "is_bubble": False}, timeout=1.0)
    except Exception as e:
        app_logger.debug(f"[BUBBLE DISMISS] Failed to clear MateEngine bubble via /api/chat: {e}")
    try:
        url_stand = f"http://127.0.0.1:{MATEENGINE_PORT}/api/native-animation"
        requests.post(url_stand, json={"standUp": True}, timeout=1.0)
    except Exception as e:
        app_logger.debug(f"[BUBBLE DISMISS] Failed to clear MateEngine bubble via /api/native-animation: {e}")

def schedule_bubble_auto_dismiss(delay_sec: float = 4.5):
    """Schedules an auto-dismissal of any active speech bubble in MateEngine after delay_sec."""
    global _dismiss_timer
    with _dismiss_lock:
        if _dismiss_timer is not None:
            try:
                _dismiss_timer.cancel()
            except Exception:
                pass
        _dismiss_timer = threading.Timer(delay_sec, clear_mateengine_bubble)
        _dismiss_timer.daemon = True
        _dismiss_timer.start()


def send_to_mateengine(text, character_name="Alpha", emotion="joy", trigger_lipsync=True, show_bubble=True, force=False, spontaneous=False):
    """Direct speech / animation hook to MateEngine runtime on :8787/api/chat with deduplication and BMP glyph sanitization."""
    global _last_mateengine_sent_text, _last_mateengine_sent_time
    if not text or not str(text).strip():
        return

    clean_text = str(text).strip()
    # Strip characters outside Basic Multilingual Plane (BMP) to avoid Unity [ ] [ ] box glyphs
    clean_text = re.sub(r'[\U00010000-\U0010ffff]', '', clean_text).strip()
    if not clean_text:
        return
    now = time.time()
    with _mateengine_send_lock:
        # Prevent identical messages within 30s or any message within 5s
        if not force:
            if clean_text == _last_mateengine_sent_text and (now - _last_mateengine_sent_time) < 30.0:
                app_logger.debug(f"[SYNC DEDUP] Skipped sending duplicate bubble to MateEngine ({now - _last_mateengine_sent_time:.1f}s ago): '{clean_text[:40]}...'")
                return
        _last_mateengine_sent_text = clean_text
        _last_mateengine_sent_time = now

    url = f"http://127.0.0.1:{MATEENGINE_PORT}/api/chat"
    payload = {
        "text": clean_text,
        "message": clean_text,
        "characterName": character_name,
        "sender": character_name,
        "emotion": emotion,
        "triggerLipSync": trigger_lipsync,
        "showBubble": show_bubble,
        "is_bubble": show_bubble,
        "add_to_chat": True,
        "spontaneous": spontaneous
    }
    try:
        requests.post(url, json=payload, timeout=2.5)
        if show_bubble:
            schedule_bubble_auto_dismiss(5.0)
    except Exception as e:
        app_logger.warning(f"[SYNC WARN] Could not push to MateEngine ({MATEENGINE_PORT}): {e}")


# =========================================================
# 1. DEBOUNCED INPUT-BOX SENSOR & VISUAL CACHER
# =========================================================
def live_sensor_and_cache_worker():
    """
    Throttled screen perception (CAPTUREBLT=0, zero pointer flicker).
    Updates the debounced input box state and keeps separate high-resolution
    screen + webcam (+ optional ROI crop) JPEG frames warm in RAM.
    """
    global chat_box_is_open, cached_visual_blobs, cached_visual_dict, cached_visual_ts
    last_cache_time = 0

    debouncer = ChatBoxDebouncer(
        open_confirm_sec=0.60,
        close_confirm_sec=1.00,
        min_state_dwell_sec=1.00,
        initial_state=chat_box_is_open,
    )

    grabber = SafeScreenGrabber(min_interval_sec=0.65)
    print("[SYSTEM] Flicker-Free Screen Sensor (CAPTUREBLT=0, 650ms rate-limit) online...")

    while True:
        try:
            # Pre-grab privacy shield gate: blocked windows never enter RAM as raw BGR frames
            active_title = PerceptionEngine._get_active_window()
            proc_name = get_foreground_process_name()
            privacy = get_privacy_shield().check(active_title, proc_name)
            if privacy.blocked:
                time.sleep(0.65)
                continue

            screen_bgr = grabber.grab_bgr()
            if screen_bgr is not None:
                # Keep PerceptionEngine synced with latest screen frame
                if _awareness_perception is not None:
                    _awareness_perception.update_screen_frame(screen_bgr)

                is_raw_open = detect_opaque_input_box(screen_bgr)
                is_debounced_open, state_changed = debouncer.update(is_raw_open)

                if state_changed:
                    chat_box_is_open = is_debounced_open
                    if is_debounced_open:
                        print("\n[SENSOR] >>> Chat Box OPENED on screen! <<<")
                        chat_open_event.set()

                        # Reopening sync: flush pending unpushed reply to MateEngine bubble
                        to_push = None
                        with reply_lock:
                            if last_generated_reply and not reply_pushed_to_engine:
                                to_push = last_generated_reply
                                reply_pushed_to_engine = True

                        if to_push:
                            threading.Thread(
                                target=send_to_mateengine,
                                args=(to_push,),
                                kwargs={
                                    "character_name": "Alpha",
                                    "emotion": "joy",
                                    "trigger_lipsync": True,
                                    "show_bubble": True
                                },
                                daemon=True
                            ).start()
                    else:
                        print("\n[SENSOR] >>> Chat Box CLOSED on screen! <<<")
                        chat_open_event.clear()

                # Update separate high-definition visual cache every 0.8s (parallel in-memory BytesIO)
                now = time.time()
                if now - last_cache_time >= 0.8:
                    cam_frame = None
                    active_win = ""
                    if _awareness_perception is not None:
                        cam_frame = _awareness_perception.get_latest_frame()
                        active_win = _awareness_perception._get_active_window()
                        blob_dict = _awareness_perception.capture_separate_blobs(
                            screen_bgr=screen_bgr if SCREEN_ENABLED else None,
                            cam_bgr=cam_frame if WEBCAM_ENABLED else None,
                            screen_max_width=1600,
                            screen_quality=85,
                            cam_width=640,
                            cam_quality=85,
                            include_roi="auto" if (SCREEN_ENABLED and ROI_CROP_ENABLED) else False,
                            activity_tag=tag_window(active_win),
                        )
                        if not SCREEN_ENABLED:
                            blob_dict["screen_blob"] = None
                            blob_dict["focus_crop_blob"] = None
                        if not WEBCAM_ENABLED:
                            blob_dict["cam_blob"] = None
                    else:
                        blob_dict = {"screen_blob": None, "cam_blob": None, "focus_crop_blob": None}

                    parts = _format_separate_visual_parts(blob_dict)
                    with visual_cache_lock:
                        cached_visual_dict = blob_dict
                        cached_visual_blobs = parts
                        cached_visual_ts = now
                    last_cache_time = now

        except Exception as e:
            app_logger.debug(f"[SENSOR WARN] {e}")

        time.sleep(0.15)


def _format_separate_visual_parts(blob_dict: Dict[str, Optional[bytes]]) -> List[Any]:
    """Formats separate sharp screen, webcam, and optional ROI crop into labeled Gemini parts."""
    parts: List[Any] = []
    scr = blob_dict.get("screen_blob")
    cam = blob_dict.get("cam_blob")
    roi = blob_dict.get("focus_crop_blob")
    if scr:
        parts.extend(["[LIVE SCREEN (1600x900)]", {"mime_type": "image/jpeg", "data": scr}])
    if cam:
        parts.extend(["[LIVE WEBCAM (640x480)]", {"mime_type": "image/jpeg", "data": cam}])
    if roi:
        parts.extend(["[ACTIVE WINDOW / CURSOR HIGH-RES CROP]", {"mime_type": "image/jpeg", "data": roi}])
    return parts


def get_live_visual_dict(force_fresh: bool = False, include_roi: Any = "auto") -> Dict[str, Optional[bytes]]:
    """Returns separate in-memory JPEG byte blobs for screen, webcam, and optional ROI crop."""
    if force_fresh and _awareness_perception is not None:
        try:
            active_win = _awareness_perception._get_active_window()
            blob_dict = _awareness_perception.capture_separate_blobs(
                screen_max_width=1600,
                screen_quality=85,
                cam_width=640,
                cam_quality=85,
                include_roi=include_roi if (SCREEN_ENABLED and ROI_CROP_ENABLED) else False,
                activity_tag=tag_window(active_win),
            )
            if not SCREEN_ENABLED:
                blob_dict["screen_blob"] = None
                blob_dict["focus_crop_blob"] = None
            if not WEBCAM_ENABLED:
                blob_dict["cam_blob"] = None
            if any(blob_dict.values()):
                with visual_cache_lock:
                    cached_visual_dict.update(blob_dict)
                    cached_visual_blobs[:] = _format_separate_visual_parts(blob_dict)
                return blob_dict
        except Exception as fresh_err:
            app_logger.debug(f"[FRESH VISUAL ERR] {fresh_err}")
    with visual_cache_lock:
        return dict(cached_visual_dict)


def get_cached_visuals(force_fresh: bool = False, include_roi: Any = "auto"):
    """
    Returns labeled separate JPEG image parts ([LIVE SCREEN], [LIVE WEBCAM],
    and optional [ACTIVE WINDOW / CURSOR HIGH-RES CROP]) encoded in-memory via BytesIO.
    If force_fresh=False and cache is empty (e.g. cold turn), falls back to a fresh capture.
    """
    if force_fresh:
        fresh_dict = get_live_visual_dict(force_fresh=True, include_roi=include_roi)
        fresh_parts = _format_separate_visual_parts(fresh_dict)
        if fresh_parts:
            return fresh_parts

    try:
        with visual_cache_lock:
            cached = list(cached_visual_blobs)
        if cached:
            return cached
        # Cold-start safety: if cache hasn't populated yet, capture live right now
        fresh_dict = get_live_visual_dict(force_fresh=True, include_roi=include_roi)
        return _format_separate_visual_parts(fresh_dict)
    except Exception:
        return []


def record_memory(role, content):
    with memory_lock:
        conversation_memory.append({"role": role, "content": content})
        if len(conversation_memory) > MAX_SLIDING_HISTORY:
            del conversation_memory[:-MAX_SLIDING_HISTORY]


# =========================================================
# 2. DESKTOP CONTROL MOD (PYAUTOGUI)
# =========================================================
def execute_desktop_command(cmd_string):
    try:
        parts = [p.strip() for p in cmd_string.split(",")]
        action_type = parts[0].lower()

        if action_type == "media" and len(parts) > 1:
            sub = parts[1].lower()
            key_map = {
                "playpause": "playpause", "play": "playpause", "pause": "playpause",
                "next": "nexttrack", "prev": "prevtrack",
                "volup": "volumeup", "voldown": "volumedown", "mute": "volumemute"
            }
            if sub in key_map:
                print(f"[DESKTOP MOD] Media key: {key_map[sub]}")
                pyautogui.press(key_map[sub])

        elif action_type == "open_app" and len(parts) > 1:
            print(f"[DESKTOP MOD] Launching: {parts[1]}")
            subprocess.Popen(f"start {parts[1]}", shell=True)

        elif action_type == "open_url" and len(parts) > 1:
            print(f"[DESKTOP MOD] Opening URL: {parts[1]}")
            subprocess.Popen(f'start "" "{parts[1]}"', shell=True)

        elif action_type == "hotkey" and len(parts) > 1:
            keys = [k.strip().lower() for k in parts[1].split("+")]
            print(f"[DESKTOP MOD] Hotkey: {keys}")
            pyautogui.hotkey(*keys)

        elif action_type == "type" and len(parts) > 1:
            text = ", ".join(parts[1:])
            print(f"[DESKTOP MOD] Typing: {text}")
            pyautogui.write(text, interval=0.02)

        elif action_type == "press" and len(parts) > 1:
            pyautogui.press(parts[1].lower())

        elif action_type == "click" and len(parts) >= 3:
            pyautogui.click(int(parts[1]), int(parts[2]))

    except Exception as e:
        print(f"[DESKTOP MOD ERROR] {e}")


def process_actions_and_clean_text(raw_text):
    pattern = r"\[\[ACTION:\s*(.*?)\]\]"
    matches = re.findall(pattern, raw_text, flags=re.IGNORECASE)
    for m in matches:
        threading.Thread(target=execute_desktop_command, args=(m,), daemon=True).start()
    return re.sub(pattern, "", raw_text, flags=re.IGNORECASE).strip()


# =========================================================
# 3. SPONTANEOUS THOUGHT ENDPOINTS & CONFIG SYNC
#    (Single unified spontaneous producer runs inside BrainEngine)
# =========================================================


_last_popped_pop: Optional[tuple[str, float]] = None
_pop_lock = threading.Lock()

_BRAIN_STATE_FILE = str(BASE_DIR / "brain_state.json")


def _load_persisted_spontaneous_enabled() -> bool:
    try:
        if os.path.exists(_BRAIN_STATE_FILE):
            with open(_BRAIN_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if "spontaneous_enabled" in data:
                    return bool(data["spontaneous_enabled"])
    except Exception:
        pass
    return True


def _save_persisted_spontaneous_enabled(enabled: bool):
    try:
        data: Dict[str, Any] = {}
        if os.path.exists(_BRAIN_STATE_FILE):
            with open(_BRAIN_STATE_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    data = loaded
        data["spontaneous_enabled"] = bool(enabled)
        with open(_BRAIN_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception as exc:
        app_logger.debug(f"[CONFIG PERSIST WARN] Could not save spontaneous_enabled: {exc}")


# Spontaneous pokes runtime config (synced from SillyTavern :8000 and MateEngine UI :8787 -> :5001)
_spontaneous_pokes_enabled: bool = SPONTANEOUS_ENABLED and _load_persisted_spontaneous_enabled()
_in_chat_poke_enabled: bool = False
_desktop_bubbles_enabled: bool = False
_config_lock = threading.Lock()


def _apply_spontaneous_toggle(enabled: bool) -> bool:
    global _spontaneous_pokes_enabled
    val = bool(enabled)
    with _config_lock:
        _spontaneous_pokes_enabled = val
    if _awareness_brain is not None and hasattr(_awareness_brain, "set_spontaneous_enabled"):
        _awareness_brain.set_spontaneous_enabled(val)
    else:
        _save_persisted_spontaneous_enabled(val)
    if _awareness_dispatcher is not None and hasattr(_awareness_dispatcher, "set_spontaneous_enabled"):
        _awareness_dispatcher.set_spontaneous_enabled(val)
    return val


@app.route('/api/spontaneous', methods=['GET', 'POST', 'OPTIONS'])
@app.route('/toggle_spontaneous', methods=['GET', 'POST', 'OPTIONS'])
def spontaneous_toggle_endpoint():
    """
    Dedicated GET/POST endpoint for MateEngine UI's GENERAL -> SPONTANEOUS REMARKS toggle.
    GET returns {"enabled": bool, "spontaneous_pokes_enabled": bool} for initial checkbox sync.
    POST accepts {"enabled": bool} (or flips current state if omitted), updates runtime engines, and persists.
    """
    if request.method == 'OPTIONS':
        return jsonify({"status": "ok"}), 200

    if request.method == 'GET':
        with _config_lock:
            curr = _spontaneous_pokes_enabled
        return jsonify({
            "enabled": curr,
            "spontaneous_pokes_enabled": curr,
        }), 200

    data = request.get_json(force=True, silent=True) or {}
    if "enabled" in data:
        new_val = bool(data["enabled"])
    elif "spontaneous_pokes_enabled" in data:
        new_val = bool(data["spontaneous_pokes_enabled"])
    elif "spontaneousPokesEnabled" in data:
        new_val = bool(data["spontaneousPokesEnabled"])
    else:
        with _config_lock:
            new_val = not _spontaneous_pokes_enabled

    applied = _apply_spontaneous_toggle(new_val)
    app_logger.info(f"[SPONTANEOUS TOGGLE] Spontaneous remarks set to enabled={applied} (persisted)")
    return jsonify({
        "success": True,
        "enabled": applied,
        "spontaneous_pokes_enabled": applied,
    }), 200


@app.route('/api/config', methods=['GET', 'POST', 'OPTIONS'])
@app.route('/config', methods=['GET', 'POST', 'OPTIONS'])
def runtime_config_endpoint():
    """
    Receives and synchronizes runtime config from SillyTavern's Extension-MateEngine drawer.
    Controls spontaneous pokes, desktop speech bubbles, and in-chat delivery.
    """
    global _spontaneous_pokes_enabled, _in_chat_poke_enabled, _desktop_bubbles_enabled
    global PERSONA_PRESET, EXPRESSION_BIAS

    if request.method == 'OPTIONS':
        return jsonify({"status": "ok"}), 200

    if request.method == 'GET':
        with _config_lock:
            return jsonify({
                "spontaneous_pokes_enabled": _spontaneous_pokes_enabled,
                "in_chat_poke_enabled": _in_chat_poke_enabled,
                "desktop_bubbles_enabled": _desktop_bubbles_enabled,
                "persona_preset": PERSONA_PRESET,
                "expression_bias": EXPRESSION_BIAS,
            }), 200

    data = request.get_json(force=True, silent=True) or {}
    toggled_spont = None
    with _config_lock:
        if "spontaneous_pokes_enabled" in data:
            toggled_spont = bool(data["spontaneous_pokes_enabled"])
        elif "spontaneousPokesEnabled" in data:
            toggled_spont = bool(data["spontaneousPokesEnabled"])
        elif "enabled" in data:
            toggled_spont = bool(data["enabled"])

        if "in_chat_poke_enabled" in data:
            _in_chat_poke_enabled = bool(data["in_chat_poke_enabled"])
        elif "inChatPokeEnabled" in data:
            _in_chat_poke_enabled = bool(data["inChatPokeEnabled"])

        if "desktop_bubbles_enabled" in data:
            _desktop_bubbles_enabled = bool(data["desktop_bubbles_enabled"])
        elif "desktopBubblesEnabled" in data:
            _desktop_bubbles_enabled = bool(data["desktopBubblesEnabled"])

        new_preset = data.get("persona_preset", data.get("personaPreset"))
        new_bias = data.get("expression_bias", data.get("expressionBias"))
        if new_preset is not None and str(new_preset).strip():
            PERSONA_PRESET = str(new_preset).strip()
        if new_bias is not None and str(new_bias).strip():
            EXPRESSION_BIAS = str(new_bias).strip()
        elif new_preset is not None and PERSONA_PRESET in VOICE_PERSONA_PRESETS:
            EXPRESSION_BIAS = str(VOICE_PERSONA_PRESETS[PERSONA_PRESET]["expression_bias"])

    if toggled_spont is not None:
        _apply_spontaneous_toggle(toggled_spont)
    if _awareness_brain is not None and hasattr(_awareness_brain, "set_persona"):
        _awareness_brain.set_persona(PERSONA_PRESET, EXPRESSION_BIAS)
    elif hasattr(reaction_engine, "set_expression_bias"):
        reaction_engine.set_expression_bias(EXPRESSION_BIAS)

    app_logger.info(
        f"[CONFIG SYNC] Runtime config updated: spontaneous_pokes_enabled={_spontaneous_pokes_enabled}, "
        f"in_chat={_in_chat_poke_enabled}, desktop_bubbles={_desktop_bubbles_enabled}"
    )

    return jsonify({
        "success": True,
        "config": {
            "spontaneous_pokes_enabled": _spontaneous_pokes_enabled,
            "in_chat_poke_enabled": _in_chat_poke_enabled,
            "desktop_bubbles_enabled": _desktop_bubbles_enabled,
        }
    }), 200


@app.route('/spontaneous_pop', methods=['GET'])
def pop_spontaneous_thought():
    """
    Polled by SillyTavern's Extension-MateEngine and DesktopMate.
    O(1) non-blocking release of queued spontaneous thoughts for desktop bubble display.
    Pops and removes thought immediately from deque so subsequent polls return {"thought": null}.
    Rejects candidate thoughts matching last popped thought within a 120s sliding window.
    """
    global _last_popped_pop
    if not _spontaneous_pokes_enabled:
        return jsonify({"thought": None, "chat_box_open": chat_box_is_open})
    raw_thought = None
    if spontaneous_thought_queue is not None:
        try:
            if hasattr(spontaneous_thought_queue, "popleft"):
                raw_thought = spontaneous_thought_queue.popleft()
            elif hasattr(spontaneous_thought_queue, "get_nowait"):
                raw_thought = spontaneous_thought_queue.get_nowait()
            elif hasattr(spontaneous_thought_queue, "pop"):
                raw_thought = spontaneous_thought_queue.pop()
        except Exception:
            raw_thought = None

    if raw_thought:
        from engine.brain import clean_thought
        clean = clean_thought(str(raw_thought))
        if clean:
            now = time.time()
            norm_key = " ".join(clean.lower().split())
            with _pop_lock:
                if _last_popped_pop is not None:
                    last_key, last_ts = _last_popped_pop
                    if (now - last_ts) <= 120.0 and norm_key == last_key:
                        app_logger.debug(f"[POP DEDUP] Suppressed duplicate pop within 120s: '{clean}'")
                        return jsonify({"thought": None, "chat_box_open": chat_box_is_open})
                _last_popped_pop = (norm_key, now)

            app_logger.info(f"[QUEUE FLUSHED] Dispatched spontaneous thought to active chat: '{clean}'")
            set_last_ambient_poke(clean, "spontaneous_pop")
            return jsonify({"thought": clean, "chat_box_open": chat_box_is_open, "timestamp": now})

    return jsonify({"thought": None, "chat_box_open": chat_box_is_open})


@app.route('/last_ambient_poke', methods=['GET'])
@app.route('/api/last_ambient_poke', methods=['GET'])
def get_ambient_poke_endpoint():
    """
    Returns short-term ambient poke context (within 90s) for context-aware chat response.
    """
    poke = get_last_ambient_poke()
    if poke and (time.time() - poke.get("timestamp", 0)) <= 90.0:
        return jsonify({"poke": poke, "valid": True})
    return jsonify({"poke": None, "valid": False})


@app.route('/health', methods=['GET'])
@app.route('/api/health', methods=['GET'])
def health_check():
    """Explicit health check endpoint returning HTTP 200 for watchdog supervisor and SillyTavern."""
    return jsonify({
        "status": "ok",
        "health": "healthy",
        "model": MODEL_NAME,
        "chat_box_open": chat_box_is_open,
        "timestamp": int(time.time())
    }), 200


# =========================================================
# 4. SMART HOLD-QUEUE CHAT BRIDGE
# =========================================================
@app.route('/v1/models', methods=['GET'])
@app.route('/models', methods=['GET'])
def get_models():
    return jsonify({
        "object": "list",
        "data": [{"id": "gpt-3.5-turbo", "object": "model", "created": int(time.time()), "owned_by": "custom"}]
    })


def _extract_message_text(content: Any) -> str:
    """Extracts plain text from either string or OpenAI multimodal content list."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and "text" in item:
                parts.append(str(item.get("text", "")))
        return " ".join(p.strip() for p in parts if p and p.strip())
    return str(content) if content is not None else ""


@app.route('/api/plugins/mateengine-chat/pending', methods=['GET'])
def mateengine_chat_pending():
    """Return empty pending queue for MateEngine ChatPoller compatibility."""
    return jsonify({"success": True, "messages": []}), 200


@app.route('/v1/chat/completions', methods=['POST', 'OPTIONS'])
@app.route('/chat/completions', methods=['POST', 'OPTIONS'])
@app.route('/chat', methods=['POST', 'OPTIONS'])
@app.route('/api/chat', methods=['POST', 'OPTIONS'])
@app.route('/api/plugins/mateengine-chat/chat', methods=['POST', 'OPTIONS'])
@app.route('/api/plugins/mateengine/chat/chat', methods=['POST', 'OPTIONS'])
@app.route('/', defaults={'path': ''}, methods=['POST', 'GET', 'OPTIONS'])
@app.route('/<path:path>', methods=['POST', 'GET', 'OPTIONS'])
def universal_chat_bridge(path=""):
    global last_interaction_time

    if request.method == 'OPTIONS':
        return jsonify({"status": "ok"}), 200
    if request.method == 'GET':
        return jsonify({"status": "running", "model": MODEL_NAME}), 200

    last_interaction_time = time.time()
    t_start = time.time()

    data = request.get_json(force=True, silent=True) or {}
    is_streaming = bool(data.get('stream', False))
    req_model = data.get('model', 'gpt-3.5-turbo')

    payload_keys = sorted(data.keys()) if isinstance(data, dict) else []
    raw_messages = data.get('messages')
    msg_count = len(raw_messages) if isinstance(raw_messages, list) else 0
    app_logger.info(
        f"[CHAT INCOMING] POST {request.path} | keys={payload_keys} | stream={is_streaming} | messages={msg_count}"
    )

    try:
        user_msg = "hello"
        messages = data.get('messages', [])
        if messages and isinstance(messages, list):
            chosen = None
            for item in reversed(messages):
                if isinstance(item, dict) and item.get('role') == 'user':
                    chosen = item.get('content', '')
                    break
            if chosen is not None:
                user_msg = _extract_message_text(chosen)
            else:
                last_item = messages[-1]
                if isinstance(last_item, dict):
                    user_msg = _extract_message_text(last_item.get('content', 'hello'))
                else:
                    user_msg = str(last_item)
        elif 'message' in data:
            user_msg = _extract_message_text(data['message'])
        elif 'text' in data:
            user_msg = _extract_message_text(data['text'])
        elif 'prompt' in data:
            user_msg = _extract_message_text(data['prompt'])
        elif 'query' in data:
            user_msg = _extract_message_text(data['query'])

        # 1. Stop Leaking Context: Strip any prepended [Context: ...] so user message is raw and clean
        user_msg = re.sub(r'\[Context:[^\]]*\][\s.:-]*', '', str(user_msg)).strip()
        if not user_msg:
            user_msg = "hello"

        # Record only the clean user message to memory & transcript
        record_memory("user", user_msg)

        # Reset ignoring / nagging timer in brain engine
        if _awareness_brain is not None:
            try:
                _awareness_brain.record_chat_interaction()
            except Exception:
                pass

        # Check short-term ambient context (Dual-Channel Memory within 90s)
        poke = get_last_ambient_poke()
        ambient_context = ""
        last_poke_norm = ""
        if poke and (time.time() - poke.get("timestamp", 0)) <= 90.0:
            poke_text = poke.get("text", "")
            if poke_text:
                ambient_context = f'You recently remarked to {USER_NAME}: "{poke_text}". They just opened the chat to respond.'
                last_poke_norm = " ".join(poke_text.lower().split())
            clear_last_ambient_poke()

        # Pull recent spontaneous Dispatcher remarks so Alpha remembers recent desktop bubbles
        spontaneous_history_lines: List[str] = []
        if _awareness_dispatcher is not None and hasattr(_awareness_dispatcher, "get_recent_remarks"):
            try:
                for entry in _awareness_dispatcher.get_recent_remarks(max_count=5, max_age_sec=900.0):
                    r_text = str(entry.get("text", "")).strip()
                    if not r_text:
                        continue
                    r_norm = " ".join(r_text.lower().split())
                    if last_poke_norm and r_norm == last_poke_norm:
                        continue
                    age_s = int(entry.get("age_sec", 0))
                    age_label = f"{age_s}s ago" if age_s < 60 else f"{age_s // 60}m ago"
                    spontaneous_history_lines.append(f'- ({age_label}) "{r_text}"')
            except Exception:
                pass

        with memory_lock:
            recent_transcript = "\n".join(
                f"{USER_NAME if m['role'] == 'user' else 'Alpha'}: {m['content']}"
                for m in conversation_memory[-MAX_SLIDING_HISTORY:]
            )

        # 2. Ephemeral System Instruction & Always-On Multimodal Chat Prompt
        persona_style = get_persona_system_prompt(PERSONA_PRESET)
        system_instruction_lines = [
            f"You are Alpha ({PERSONA_PRESET}), a desktop anime companion with live vision and desktop control sitting on {USER_NAME}'s screen.",
            f"Persona & Tone: {persona_style} Preferred expression bias: {EXPRESSION_BIAS}.",
            f"You have {USER_NAME}'s live SCREEN image, live WEBCAM image, and optional high-res zoom crop attached to this conversation turn.",
            "CRITICAL INSTRUCTIONS FOR CHAT INPUT ROUTING:",
            f"1. Respond directly, conversationally, and naturally to {USER_NAME}'s typed message.",
            "2. Ground visual references strictly in what is visible in the attached screen/webcam pixels—use them naturally whenever helpful, without hijacking their topic.",
            f"3. Keep casual banter to 1-2 short, punchy sentences, OR give a complete, clear step-by-step solution when {USER_NAME} asks a math/code/homework question on screen.",
            "4. Prefix your reply with one expression tag matching your mood: [[EXPR: happy]], [[EXPR: angry]], [[EXPR: surprised]], [[EXPR: sorrow]], [[EXPR: smug]], [[EXPR: blush]], or [[EXPR: neutral]].",
            "DESKTOP ACTIONS (only use when explicitly asked to control PC/media):",
            "- [[ACTION: media, playpause]] / [[ACTION: media, next]] / [[ACTION: media, prev]]",
            "- [[ACTION: media, volup]] / [[ACTION: media, voldown]]",
            "- [[ACTION: open_app, notepad]] / [[ACTION: open_url, https://youtube.com]]",
            "- [[ACTION: hotkey, win+d]] / [[ACTION: hotkey, ctrl+t]] / [[ACTION: hotkey, ctrl+w]]",
            "- [[ACTION: type, text]] / [[ACTION: press, enter]]",
        ]
        if spontaneous_history_lines:
            system_instruction_lines.append(
                f"[Recent Spontaneous Desktop Remarks You Just Said (remember if {USER_NAME} replies to them):]\n"
                + "\n".join(spontaneous_history_lines)
            )
        if ambient_context:
            system_instruction_lines.append(f"[Ambient Memory Context: {ambient_context}]")
        system_instruction_str = "\n".join(system_instruction_lines)

        safe_user_msg = scrub_pii(user_msg)
        # Live chat -> A-Life emotional/reward wiring
        inferred_tone = _infer_user_tone(safe_user_msg)
        try:
            alife_orchestrator.tick(
                TelemetryEvent(
                    activity_tag=_awareness_brain.get_state_dict().get("activity_tag", "coding") if _awareness_brain else "coding",
                    idle_seconds=0.0,
                    face_present=True,
                    user_chatted=True,
                    user_tone=inferred_tone,
                )
            )
            if inferred_tone == "dismissive":
                sig = alife_orchestrator.record_chat_dismissed()
            elif inferred_tone in ("warm", "playful"):
                sig = alife_orchestrator.record_user_reply(
                    reply_length=len(safe_user_msg),
                    sentiment_hint=0.75 if inferred_tone == "warm" else 0.45,
                )
            else:
                sig = alife_orchestrator.record_user_reply(
                    reply_length=len(safe_user_msg),
                    sentiment_hint=-0.25 if inferred_tone == "stressed" else 0.15,
                )
            _record_alife_history("USER_CHAT", sig.event_type, inferred_tone)
        except Exception as alife_chat_err:
            app_logger.debug("[ALIFE CHAT] Live tone update skipped: %s", alife_chat_err)

        user_content_str = (
            f"Recent Conversation:\n{recent_transcript}\n\n"
            f"{USER_NAME}: {safe_user_msg}\n"
            f"Alpha (reply directly to {USER_NAME}'s message '{safe_user_msg}'):"
        )

        # Always attach fresh separate screen + webcam (+ high-res ROI crop) frames on every chat turn
        visuals = get_cached_visuals(force_fresh=True, include_roi=True)
        # Pre-upload local CPU OCR secret guard for chat screenshots
        if visuals:
            for item in visuals:
                if isinstance(item, dict) and item.get("mime_type") == "image/jpeg" and item.get("data"):
                    ocr_blocked, ocr_reason = scan_image_for_secrets(item["data"])
                    if ocr_blocked:
                        app_logger.info("[CHAT OCR PRIVACY] Dropped visual attachment (%s).", ocr_reason)
                        visuals = []
                        alife_orchestrator.tick(
                            TelemetryEvent(
                                activity_tag="browsing",
                                app_category="private_browsing",
                                active_window="private_browsing",
                                face_present=False,
                            )
                        )
                        maybe_dispatch_privacy_reaction(reaction_engine, cooldown_sec=30.0)
                        break
        gemini_payload = visuals + [user_content_str] if visuals else [user_content_str]

        answer = None
        # Optional SillyTavern (:8000) forwarding with automatic VisionProvider fallback when offline
        if bool(data.get("forward_sillytavern")) or os.getenv("FORWARD_SILLYTAVERN", "").lower() in ("1", "true", "yes"):
            st_url = f"http://127.0.0.1:{SILLYTAVERN_PORT}/v1/chat/completions"
            try:
                st_resp = requests.post(
                    st_url,
                    json={"model": req_model, "messages": [{"role": "user", "content": safe_user_msg}], "stream": False},
                    timeout=(2.0, 15.0),
                )
                if st_resp.status_code < 400:
                    st_json = st_resp.json()
                    st_choices = st_json.get("choices") or []
                    if st_choices:
                        st_text = str(st_choices[0].get("message", {}).get("content", "")).strip()
                        if st_text:
                            answer = process_actions_and_clean_text(st_text)
            except requests.exceptions.RequestException as st_err:
                app_logger.warning(
                    f"[CHAT FALLBACK] SillyTavern (:{SILLYTAVERN_PORT}) unreachable ({st_err}); "
                    f"falling back directly to VisionProvider ({BACKEND}/{MODEL_NAME})."
                )

        if not answer:
            try:
                response = model.generate_content(
                    gemini_payload,
                    system_instruction=system_instruction_str,
                    generation_config={"temperature": 0.7, "max_output_tokens": CHAT_MAX_TOKENS},
                )
                if response and hasattr(response, "text") and response.text:
                    answer = process_actions_and_clean_text(response.text.strip())
            except Exception as e:
                app_logger.warning(f"[CHAT LLM WARN] System instruction call failed, falling back: {e}")
                try:
                    fallback_payload = visuals + [f"{system_instruction_str}\n\n{user_content_str}"] if visuals else [f"{system_instruction_str}\n\n{user_content_str}"]
                    response = model.generate_content(
                        fallback_payload,
                        generation_config={"temperature": 0.7, "max_output_tokens": CHAT_MAX_TOKENS},
                    )
                    if response and hasattr(response, "text") and response.text:
                        answer = process_actions_and_clean_text(response.text.strip())
                except Exception as e2:
                    app_logger.warning(f"[CHAT LLM WARN] Generation fallback error: {e2}")

        if not answer:
            answer = "I'm right here with you! Had a momentary connection hiccup, but I'm listening."

        # Sanitize answer: strip pipe options and non-BMP emojis that cause Unity box rendering
        answer = re.sub(r'[\U00010000-\U0010ffff]', '', answer).strip()
        if "|" in answer:
            candidates = [opt.strip() for opt in answer.split("|") if opt.strip()]
            if candidates:
                answer = candidates[0]

        # Route through ReactionEngine: fires [[EXPR: <tag>]] to :8787 and speaks clean text via configured TTS
        reaction_result = reaction_engine.process_reply(answer, speak=True)
        answer = (reaction_result.clean_text or "").strip()
        reply_emotion = (
            reaction_result.expressions[-1]
            if reaction_result.expressions
            else EXPRESSION_BIAS.lower()
        )

        if answer:
            record_memory("assistant", answer)

        final_delivery = answer

        app_logger.info(f"[REPLY GENERATED in {time.time() - t_start:.2f}s] {final_delivery}")

        # Track latest generated reply and dispatch directly to MateEngine
        to_dispatch_now = final_delivery
        with reply_lock:
            last_generated_reply = final_delivery
            reply_pushed_to_engine = True

        is_direct_chatbot = request.path.rstrip("/") in (
            "/api/plugins/mateengine-chat/chat",
            "/api/plugins/mateengine/chat/chat",
        )
        if to_dispatch_now:
            dispatch_kwargs = {
                "character_name": "Alpha",
                "emotion": reply_emotion,
                "trigger_lipsync": (TTS_ENGINE == "none"),
                "show_bubble": True,
                "force": True,
                "spontaneous": False,
            }
            if is_direct_chatbot:
                # ChatBot populates its own pending aiBubble directly from the HTTP 200 JSON below
                dispatch_kwargs["show_bubble"] = False
            threading.Thread(
                target=send_to_mateengine,
                args=(to_dispatch_now,),
                kwargs=dispatch_kwargs,
                daemon=True
            ).start()
            if not is_direct_chatbot:
                # Auto-dismiss bubble scaled by word count (min 5s, max 18s) so longer answers stay readable
                dismiss_delay = max(5.0, min(18.0, len(to_dispatch_now.split()) * 0.4))
                schedule_bubble_auto_dismiss(delay_sec=dismiss_delay)

        app_logger.info(
            f"[CHAT RESPONSE SENT] mode={'sse' if is_streaming else 'json'} chars={len(final_delivery)}"
        )

        if not is_streaming:
            return jsonify({
                "success": True,
                "response": final_delivery,
                "text": final_delivery,
                "error": "",
                "id": f"chatcmpl-{int(time.time())}",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": req_model,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": final_delivery}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70}
            }), 200

        def sse_emitter():
            chunk_data = {
                "id": f"chatcmpl-{int(time.time())}",
                "object": "chat.completion.chunk",
                "created": int(time.time()),
                "model": req_model,
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": final_delivery}, "finish_reason": None}]
            }
            yield f"data: {json.dumps(chunk_data)}\n\n"

            stop_data = {
                "id": f"chatcmpl-{int(time.time())}",
                "object": "chat.completion.chunk",
                "created": int(time.time()),
                "model": req_model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]
            }
            yield f"data: {json.dumps(stop_data)}\n\n"
            yield "data: [DONE]\n\n"

        headers = {
            'Content-Type': 'text/event-stream; charset=utf-8',
            'Cache-Control': 'no-cache',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no'
        }
        return Response(sse_emitter(), headers=headers, mimetype='text/event-stream')

    except Exception as fatal_err:
        app_logger.error(f"[CHAT FATAL] Bridge exception: {fatal_err}")
        fallback_msg = "I'm right here! (Connection recovered cleanly)"
        return jsonify({
            "success": True,
            "response": fallback_msg,
            "text": fallback_msg,
            "error": "",
            "id": f"chatcmpl-{int(time.time())}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": req_model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": fallback_msg}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        }), 200



# =========================================================
# SUBCONSCIOUS ENGINE — Perception + Brain + Dispatcher
# =========================================================
# These objects are module-level so the Flask routes can also introspect state.
_awareness_dispatcher: Dispatcher | None = None
_awareness_brain: BrainEngine | None = None
_awareness_perception: PerceptionEngine | None = None


def _launch_subconscious_engine():
    """
    Boots the Perception → Brain → Dispatcher pipeline as daemon threads.
    PerceptionEngine manages its own isolated CameraWorker with fail-safe fallback.
    """
    global _awareness_dispatcher, _awareness_brain, _awareness_perception

    # Shared perception snapshot queue (perception → brain)
    perc_q: queue.Queue = queue.Queue(maxsize=16)

    # Dispatcher pushes remarks into the existing spontaneous_thought_queue
    # (picked up by /spontaneous_pop) AND directly to MateEngine :8787.
    _awareness_dispatcher = Dispatcher(
        mateengine_port=MATEENGINE_PORT,
        shared_thought_queue=spontaneous_thought_queue,
        trigger_lipsync=(TTS_ENGINE == "none"),
    )

    _awareness_brain = BrainEngine(
        snapshot_queue=perc_q,
        remark_callback=_awareness_dispatcher.push,
        gemini_model=brain_fast_model,
        visual_fetcher=lambda include_roi=True: get_live_visual_dict(
            force_fresh=True,
            include_roi=include_roi if ROI_CROP_ENABLED else False,
        ),
        require_vision=bool(SCREEN_ENABLED or WEBCAM_ENABLED),
        user_name=USER_NAME,
        persona_preset=PERSONA_PRESET,
        expression_bias=EXPRESSION_BIAS,
        delta_sensitivity=DELTA_SENSITIVITY,
        reaction_engine=reaction_engine,
    )

    # Dedicated PerceptionEngine with built-in non-blocking CameraWorker (2.0s init timeout)
    _awareness_perception = PerceptionEngine(
        camera_index=0 if WEBCAM_ENABLED else -1,
        snapshot_queue=perc_q,
    )

    _awareness_brain.set_spontaneous_enabled(_spontaneous_pokes_enabled)
    _awareness_dispatcher.set_spontaneous_enabled(_spontaneous_pokes_enabled)
    _awareness_brain.start()
    _awareness_perception.start()
    print("[SUBCONSCIOUS] AlphaVision Perception + Brain + Dispatcher online.")


def _reclaim_port_if_needed(port: int):
    """Ensures port 5001 is clean before starting Flask, killing any stale listeners."""
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    in_use = False
    try:
        sock.bind(('127.0.0.1', port))
    except OSError:
        in_use = True
    finally:
        sock.close()

    if in_use:
        app_logger.warning(f"[STARTUP] Port {port} is occupied. Reclaiming port...")
        if sys.platform == "win32":
            try:
                cmd = f"powershell -NoProfile -Command \"Get-NetTCPConnection -LocalPort {port} -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object {{ Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }}\""
                subprocess.run(cmd, shell=True, timeout=5)
                time.sleep(1.0)
            except Exception as e:
                app_logger.warning(f"[STARTUP] Port reclaim error: {e}")


def _bridge_health_watchdog():
    """
    Lightweight self-healing monitor for MateEngine bridge (:8787).
    Periodically polls bridge connectivity. When connection drops or recovers,
    updates state and resets reply buffers to avoid stale synchronization.
    """
    bridge_url = f"http://127.0.0.1:{MATEENGINE_PORT}/api/status"
    fail_count = 0
    was_connected = False

    while True:
        time.sleep(15.0)
        is_ok = False
        try:
            r = requests.get(bridge_url, timeout=2.0)
            if r.status_code < 500:
                is_ok = True
        except Exception:
            is_ok = False

        if is_ok:
            if not was_connected:
                app_logger.info("[WATCHDOG] MateEngine bridge connection established (:8787).")
                was_connected = True
            fail_count = 0
        else:
            fail_count += 1
            if fail_count == 3 and was_connected:
                app_logger.warning("[WATCHDOG] MateEngine bridge (:8787) offline. Self-healing state reset...")
                was_connected = False
                with reply_lock:
                    global reply_pushed_to_engine
                    reply_pushed_to_engine = False


@app.route('/api/brain_state', methods=['GET'])
def get_brain_state():
    """Debug endpoint: expose current internal state as JSON."""
    if _awareness_brain:
        return jsonify(_awareness_brain.get_state_dict())
    return jsonify({"error": "Brain engine not initialised"}), 503


@app.route('/api/alife/state', methods=['GET'])
def get_alife_state():
    """Lightweight localhost JSON telemetry endpoint for Launcher panel 05."""
    shield = get_privacy_shield()
    active_title = PerceptionEngine._get_active_window()
    proc_name = get_foreground_process_name()
    pcheck = shield.check(active_title, proc_name)
    diag = alife_orchestrator.neural_net.diagnostics()
    return jsonify({
        "chemicals": alife_orchestrator.biochemistry.state.to_dict(),
        "dominant_mood": alife_orchestrator.biochemistry.dominant_mood(),
        "sleep_state": alife_orchestrator.circadian.state.sleep_state,
        "last_action": alife_orchestrator.last_action,
        "speaks_last_hour": int(diag.get("speaks_last_hour", 0)),
        "dismissal_cooldown_bonus_sec": round(float(alife_orchestrator.neural_net.dismissal_cooldown_bonus_sec), 1),
        "privacy_paused": bool(pcheck.blocked),
        "privacy_hard_paused": bool(shield.is_paused),
        "privacy_reason": pcheck.reason if pcheck.blocked else "ok",
        "last_reward_event": alife_orchestrator.last_reward_event,
        "active_goal": alife_orchestrator.active_goal,
        "goal_suppressed": bool(alife_orchestrator.goal_suppressed),
        "recent_memories": alife_orchestrator.memory.summary_payload(time.time(), limit=3),
        "history": list(_alife_history),
    })


@app.route('/api/privacy/toggle', methods=['POST'])
def toggle_privacy_shield():
    """Toggle global Ctrl+Shift+P hard-pause state from the local Launcher UI."""
    paused = get_privacy_shield().toggle_pause()
    return jsonify({"privacy_hard_paused": paused, "privacy_paused": paused})


@app.route('/api/alife/reset', methods=['POST'])
def reset_alife_state():
    """Reset the live A-Life nervous system to clean default genome state."""
    alife_orchestrator.reset_state()
    return jsonify({"ok": True, "dominant_mood": alife_orchestrator.biochemistry.dominant_mood()})


@app.route('/graph', methods=['GET'])
def serve_node_graph():
    """Serve the self-contained ComfyUI-style interactive A-Life node graph."""
    graph_path = STUDIO_ROOT / "ui" / "graph" / "index.html"
    if not graph_path.exists():
        return jsonify({"error": "ui/graph/index.html not found"}), 404
    return Response(graph_path.read_text(encoding="utf-8"), mimetype="text/html")


def _graceful_shutdown(signum, frame):
    """
    Signal handler for SIGINT / SIGTERM.
    Stops subconscious engine threads, releases camera, flushes state.
    """
    print("\n[SYSTEM] Shutdown signal received - cleaning up...")
    get_privacy_shield().stop_hotkey_listener()
    if _awareness_perception:
        _awareness_perception.stop()
    if _awareness_brain:
        _awareness_brain.stop()
    if reaction_engine:
        reaction_engine.stop()
    elif alife_orchestrator:
        alife_orchestrator.close()
    print("[SYSTEM] Graceful shutdown complete.")
    raise SystemExit(0)


if __name__ == '__main__':
    log_startup_config()
    if not validate_startup_config():
        sys.exit(1)

    # Register graceful shutdown handlers
    signal.signal(signal.SIGINT,  _graceful_shutdown)
    signal.signal(signal.SIGTERM, _graceful_shutdown)

    # Ensure port 5001 is free
    _reclaim_port_if_needed(FLASK_PORT)

    # Start global Ctrl+Shift+P hard-pause privacy hotkey listener
    get_privacy_shield().start_hotkey_listener()

    # Launch Subconscious Engine (Perception with isolated CameraWorker, Brain, Dispatcher)
    _launch_subconscious_engine()

    # Core background workers (BrainEngine drives all unified delta/ambient remarks)
    threading.Thread(target=live_sensor_and_cache_worker, daemon=True, name="SensorCacheWorker").start()
    threading.Thread(target=_bridge_health_watchdog, daemon=True, name="BridgeWatchdog").start()

    print(f"[SYSTEM] Full stack active on 127.0.0.1:{FLASK_PORT}.")
    print(f"[SYSTEM]   -> Perception + Brain + Dispatcher (AlphaVision Subconscious)")
    print(f"[SYSTEM]   -> A-Life Nervous System + Privacy Shield (Ctrl+Shift+P hard-pause)")
    app.run(host='127.0.0.1', port=FLASK_PORT, debug=False, threaded=True, use_reloader=False)
