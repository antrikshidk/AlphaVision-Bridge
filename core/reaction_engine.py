from __future__ import annotations

import io
import logging
import queue
import re
import subprocess
import sys
import threading
import wave
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

import requests

from core.studio_config import StudioConfig, load_studio_config

logger = logging.getLogger("alphavision.reaction_engine")

_EXPR_PATTERN = re.compile(r"\[\[EXPR:\s*([a-zA-Z0-9_-]+)\s*\]\]", re.IGNORECASE)

SUPPORTED_EXPRESSIONS = {"smug", "annoyed", "blush", "shocked", "happy", "neutral"}
_EXPRESSION_ALIASES = {
    "joy": "happy",
    "smile": "happy",
    "excited": "happy",
    "angry": "annoyed",
    "irritated": "annoyed",
    "jealous": "annoyed",
    "surprised": "shocked",
    "stunned": "shocked",
    "embarrassed": "blush",
    "shy": "blush",
    "teasing": "smug",
    "calm": "neutral",
}


def normalize_expression(tag: str) -> str:
    cleaned = tag.strip().lower()
    if cleaned in SUPPORTED_EXPRESSIONS:
        return cleaned
    return _EXPRESSION_ALIASES.get(cleaned, "neutral")


def parse_expression_tags(raw_text: str) -> Tuple[str, List[str]]:
    """Extract [[EXPR: <tag>]] tokens, normalize tags, and return clean text."""
    if not raw_text:
        return "", []
    matches = _EXPR_PATTERN.findall(raw_text)
    expressions = [normalize_expression(m) for m in matches]
    clean_text = _EXPR_PATTERN.sub("", raw_text)
    clean_text = re.sub(r"[ \t]{2,}", " ", clean_text).strip()
    return clean_text, expressions


@dataclass
class ReactionResult:
    raw_text: str
    clean_text: str
    expressions: List[str] = field(default_factory=list)


class TTSProvider(ABC):
    """Modular text-to-speech provider interface."""

    @abstractmethod
    def speak(self, text: str) -> float:
        """Speak text synchronously and return estimated duration in seconds."""
        raise NotImplementedError


class SilentTTSProvider(TTSProvider):
    """Zero-audio fallback when TTS is disabled."""

    def speak(self, text: str) -> float:
        return 0.0


class SAPITTSProvider(TTSProvider):
    """Windows native System.Speech fallback requiring zero external model weights."""

    def speak(self, text: str) -> float:
        if not text or sys.platform != "win32":
            return 0.0
        escaped = text.replace("'", "''")
        ps = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.Speak('{escaped}')"
        )
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                check=False,
                timeout=20,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception as exc:
            logger.debug("[TTS SAPI] Playback skipped: %s", exc)
        return max(0.5, len(text.split()) * 0.35)


class KokoroTTSProvider(TTSProvider):
    """Local CPU Kokoro ONNX TTS adapter with graceful fallback if models are absent."""

    def __init__(
        self,
        model_path: str = "",
        voices_path: str = "",
        voice: str = "af_heart",
        speed: float = 1.0,
    ):
        self.model_path = model_path
        self.voices_path = voices_path
        self.voice = voice or "af_heart"
        self.speed = float(speed or 1.0)
        self._kokoro = None
        self._fallback = SAPITTSProvider()

    def _ensure_loaded(self) -> bool:
        if self._kokoro is not None:
            return True
        if not self.model_path or not self.voices_path:
            return False
        if not Path(self.model_path).exists() or not Path(self.voices_path).exists():
            return False
        try:
            from kokoro_onnx import Kokoro  # type: ignore
            self._kokoro = Kokoro(self.model_path, self.voices_path)
            return True
        except Exception as exc:
            logger.warning("[TTS KOKORO] Failed to initialize kokoro-onnx (%s); falling back to SAPI.", exc)
            return False

    def speak(self, text: str) -> float:
        if not text:
            return 0.0
        if not self._ensure_loaded():
            return self._fallback.speak(text)
        try:
            import sounddevice as sd  # type: ignore
            samples, sample_rate = self._kokoro.create(text, voice=self.voice, speed=self.speed, lang="en-us")
            duration = len(samples) / float(sample_rate or 24000)
            sd.play(samples, sample_rate)
            sd.wait()
            return duration
        except Exception as exc:
            logger.warning("[TTS KOKORO] Playback error (%s); falling back to SAPI.", exc)
            return self._fallback.speak(text)


class OpenAISpeechTTSProvider(TTSProvider):
    """Adapter for OpenAI-compatible /v1/audio/speech endpoints (e.g., Kokoro-FastAPI)."""

    def __init__(
        self,
        endpoint_url: str = "http://localhost:8880/v1/audio/speech",
        model: str = "kokoro",
        voice: str = "af_heart",
        speed: float = 1.0,
    ):
        self.endpoint_url = endpoint_url
        self.model = model
        self.voice = voice
        self.speed = float(speed or 1.0)
        self._session = requests.Session()
        self._fallback = SAPITTSProvider()

    def speak(self, text: str) -> float:
        if not text:
            return 0.0
        try:
            resp = self._session.post(
                self.endpoint_url,
                json={
                    "model": self.model,
                    "input": text,
                    "voice": self.voice,
                    "speed": self.speed,
                    "response_format": "wav",
                },
                timeout=(3.0, 20.0),
            )
            resp.raise_for_status()
            wav_bytes = resp.content
            return _play_wav_bytes(wav_bytes)
        except Exception as exc:
            logger.debug("[TTS OPENAI] Speech request failed (%s); falling back to SAPI.", exc)
            return self._fallback.speak(text)


def _play_wav_bytes(wav_bytes: bytes) -> float:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate() or 24000
        duration = frames / float(rate)

    if sys.platform == "win32":
        import winsound
        winsound.PlaySound(wav_bytes, winsound.SND_MEMORY)
    return duration


def create_tts_provider(config: Optional[StudioConfig] = None) -> TTSProvider:
    cfg = config or load_studio_config()
    kind = (cfg.tts.provider or "sapi").strip().lower()
    if kind == "kokoro":
        return KokoroTTSProvider(
            model_path=cfg.tts.kokoro_model_path,
            voices_path=cfg.tts.kokoro_voices_path,
            voice=cfg.tts.voice,
            speed=cfg.tts.speed,
        )
    if kind == "openai_speech":
        return OpenAISpeechTTSProvider(
            endpoint_url=cfg.tts.openai_tts_url,
            model=cfg.tts.openai_tts_model,
            voice=cfg.tts.voice,
            speed=cfg.tts.speed,
        )
    if kind == "sapi":
        return SAPITTSProvider()
    return SilentTTSProvider()


class ReactionEngine:
    """Parses expression tags, dispatches MateEngine :8787 expressions, and runs TTS + lip-sync."""

    def __init__(
        self,
        mateengine_port: int = 8787,
        tts_provider: Optional[TTSProvider] = None,
        lipsync_enabled: bool = True,
    ):
        self.mateengine_port = int(mateengine_port)
        self.tts_provider = tts_provider or SilentTTSProvider()
        self.lipsync_enabled = lipsync_enabled
        self._session = requests.Session()
        self._speech_q: queue.Queue[str] = queue.Queue(maxsize=8)
        self._stop = threading.Event()
        self._worker = threading.Thread(target=self._speech_loop, daemon=True, name="StudioTTSWorker")
        self._worker.start()

    def _post_bridge(self, route: str, payload: dict):
        url = f"http://127.0.0.1:{self.mateengine_port}{route}"
        try:
            self._session.post(url, json=payload, timeout=1.5)
        except requests.RequestException:
            pass

    def dispatch_expression(self, tag: str):
        expr = normalize_expression(tag)
        threading.Thread(
            target=self._post_bridge,
            args=("/api/expression", {"expression": expr}),
            daemon=True,
        ).start()

    def _speech_loop(self):
        while not self._stop.is_set():
            try:
                text = self._speech_q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                if self.lipsync_enabled:
                    self._post_bridge("/api/lipsync", {"active": True, "text": text})
                self.tts_provider.speak(text)
            except Exception as exc:
                logger.debug("[REACTION TTS] Error: %s", exc)
            finally:
                if self.lipsync_enabled:
                    self._post_bridge("/api/lipsync", {"active": False, "text": ""})

    def process_reply(self, raw_text: str, speak: bool = True) -> ReactionResult:
        clean_text, expressions = parse_expression_tags(raw_text)
        for expr in expressions:
            self.dispatch_expression(expr)
        if speak and clean_text and not isinstance(self.tts_provider, SilentTTSProvider):
            try:
                self._speech_q.put_nowait(clean_text)
            except queue.Full:
                pass
        return ReactionResult(raw_text=raw_text, clean_text=clean_text, expressions=expressions)

    def stop(self):
        self._stop.set()
