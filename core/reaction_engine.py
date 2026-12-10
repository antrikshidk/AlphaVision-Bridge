from __future__ import annotations

import asyncio
import ctypes
import io
import logging
import queue
import re
import subprocess
import sys
import tempfile
import threading
import uuid
import wave
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

from core.studio_config import STUDIO_ROOT, StudioConfig, load_studio_config

logger = logging.getLogger("alphavision.reaction_engine")

EDGE_VOICES: List[str] = [
    "en-US-AriaNeural",
    "en-US-AvaNeural",
    "en-US-AnaNeural",
    "ja-JP-NanamiNeural",
]

KOKORO_VOICES: List[str] = [
    "af_heart",
    "af_bella",
    "af_sky",
]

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


def list_rvc_models(voices_dir: Optional[Path] = None) -> List[Dict[str, str]]:
    """Discover local RVC voice models (.pth / .onnx) and matching .index files in voices/rvc."""
    root = voices_dir or (STUDIO_ROOT / "voices" / "rvc")
    if not root.exists():
        return []
    index_by_stem: Dict[str, str] = {
        p.stem.lower(): str(p) for p in root.rglob("*.index") if p.is_file()
    }
    models: List[Dict[str, str]] = []
    for ext in ("*.pth", "*.onnx"):
        for mpath in sorted(root.rglob(ext)):
            if not mpath.is_file():
                continue
            stem_low = mpath.stem.lower()
            idx_path = index_by_stem.get(stem_low, "")
            if not idx_path:
                same_dir_idx = list(mpath.parent.glob("*.index"))
                if same_dir_idx:
                    idx_path = str(same_dir_idx[0])
            models.append(
                {
                    "name": mpath.name,
                    "model_path": str(mpath),
                    "index_path": idx_path,
                    "format": mpath.suffix.lstrip(".").lower(),
                }
            )
    return models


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

    def synthesize_to_file(self, text: str, output_dir: Path) -> Optional[Path]:
        """Optional hook to synthesize speech to an audio file for RVC post-processing."""
        return None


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


def _play_wav_bytes(wav_bytes: bytes) -> float:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate() or 24000
        duration = frames / float(rate)

    if sys.platform == "win32":
        import winsound
        winsound.PlaySound(wav_bytes, winsound.SND_MEMORY)
    return duration


def _play_audio_file(audio_path: Path) -> float:
    """Play a local .wav or .mp3 audio file synchronously on Windows."""
    if not audio_path.exists():
        return 0.0
    if audio_path.suffix.lower() == ".wav":
        with wave.open(str(audio_path), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate() or 24000
            duration = frames / float(rate)
        if sys.platform == "win32":
            import winsound
            winsound.PlaySound(str(audio_path), winsound.SND_FILENAME)
        return duration

    if sys.platform == "win32":
        alias = f"av_tts_{uuid.uuid4().hex[:8]}"
        winmm = ctypes.windll.winmm
        buf = ctypes.create_unicode_buffer(128)
        open_cmd = f'open "{audio_path}" type mpegvideo alias {alias}'
        err = winmm.mciSendStringW(open_cmd, None, 0, None)
        if err == 0:
            try:
                winmm.mciSendStringW(f"set {alias} time format milliseconds", None, 0, None)
                winmm.mciSendStringW(f"status {alias} length", buf, len(buf), None)
                duration_ms = float(buf.value) if buf.value.isdigit() else 1000.0
                winmm.mciSendStringW(f"play {alias} wait", None, 0, None)
                return max(0.3, duration_ms / 1000.0)
            finally:
                winmm.mciSendStringW(f"close {alias}", None, 0, None)
    return 1.0


class EdgeTTSProvider(TTSProvider):
    """Fast neural cloud TTS via Microsoft Edge Neural Voices (edge-tts)."""

    def __init__(
        self,
        voice: str = "en-US-AriaNeural",
        speed: float = 1.0,
    ):
        self.voice = voice or "en-US-AriaNeural"
        self.speed = float(speed or 1.0)
        self._fallback = SAPITTSProvider()

    def _rate_str(self) -> str:
        pct = int(round((self.speed - 1.0) * 100))
        return f"{pct:+d}%"

    def synthesize_to_file(self, text: str, output_dir: Path) -> Optional[Path]:
        if not text:
            return None
        try:
            import edge_tts  # type: ignore
        except ImportError as exc:
            logger.warning("[TTS EDGE] edge-tts not installed (%s); falling back.", exc)
            return None

        output_dir.mkdir(parents=True, exist_ok=True)
        out_path = output_dir / f"edge_{uuid.uuid4().hex[:10]}.mp3"

        async def _save():
            comm = edge_tts.Communicate(text, voice=self.voice, rate=self._rate_str())
            await comm.save(str(out_path))

        try:
            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(_save())
            finally:
                loop.close()
            return out_path if out_path.exists() and out_path.stat().st_size > 0 else None
        except Exception as exc:
            logger.warning("[TTS EDGE] Synthesis failed (%s); falling back.", exc)
            if out_path.exists():
                out_path.unlink(missing_ok=True)
            return None

    def speak(self, text: str) -> float:
        if not text:
            return 0.0
        with tempfile.TemporaryDirectory(prefix="av_edge_") as tmp:
            out_path = self.synthesize_to_file(text, Path(tmp))
            if out_path is None:
                return self._fallback.speak(text)
            try:
                return _play_audio_file(out_path)
            except Exception as exc:
                logger.warning("[TTS EDGE] Playback error (%s); falling back to SAPI.", exc)
                return self._fallback.speak(text)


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
        self._edge_fallback = EdgeTTSProvider(voice="en-US-AriaNeural", speed=self.speed)
        self._sapi_fallback = SAPITTSProvider()

    def _resolve_model_paths(self) -> Tuple[str, str]:
        mp = self.model_path
        vp = self.voices_path
        kokoro_dir = STUDIO_ROOT / "voices" / "kokoro"
        if (not mp or not Path(mp).exists()) and kokoro_dir.exists():
            onnx_cands = sorted(kokoro_dir.glob("*.onnx"))
            if onnx_cands:
                mp = str(onnx_cands[0])
        if (not vp or not Path(vp).exists()) and kokoro_dir.exists():
            bin_cands = sorted(kokoro_dir.glob("*.bin")) + sorted(kokoro_dir.glob("*.json"))
            if bin_cands:
                vp = str(bin_cands[0])
        return mp, vp

    def _ensure_loaded(self) -> bool:
        if self._kokoro is not None:
            return True
        mp, vp = self._resolve_model_paths()
        if not mp or not vp:
            return False
        if not Path(mp).exists() or not Path(vp).exists():
            return False
        try:
            from kokoro_onnx import Kokoro  # type: ignore
            self._kokoro = Kokoro(mp, vp)
            return True
        except Exception as exc:
            logger.warning("[TTS KOKORO] Failed to initialize kokoro-onnx (%s); falling back.", exc)
            return False

    def synthesize_to_file(self, text: str, output_dir: Path) -> Optional[Path]:
        if not text or not self._ensure_loaded():
            return None
        try:
            import numpy as np
            samples, sample_rate = self._kokoro.create(text, voice=self.voice, speed=self.speed, lang="en-us")
            pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16)
            output_dir.mkdir(parents=True, exist_ok=True)
            wav_path = output_dir / f"kokoro_{uuid.uuid4().hex[:10]}.wav"
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(int(sample_rate or 24000))
                wf.writeframes(pcm.tobytes())
            return wav_path
        except Exception as exc:
            logger.warning("[TTS KOKORO] File synthesis failed (%s).", exc)
            return None

    def speak(self, text: str) -> float:
        if not text:
            return 0.0
        if not self._ensure_loaded():
            return self._edge_fallback.speak(text)
        try:
            import sounddevice as sd  # type: ignore
            samples, sample_rate = self._kokoro.create(text, voice=self.voice, speed=self.speed, lang="en-us")
            duration = len(samples) / float(sample_rate or 24000)
            sd.play(samples, sample_rate)
            sd.wait()
            return duration
        except Exception as exc:
            logger.warning("[TTS KOKORO] Playback error (%s); falling back.", exc)
            return self._sapi_fallback.speak(text)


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

    def synthesize_to_file(self, text: str, output_dir: Path) -> Optional[Path]:
        if not text:
            return None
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
            output_dir.mkdir(parents=True, exist_ok=True)
            wav_path = output_dir / f"openai_tts_{uuid.uuid4().hex[:10]}.wav"
            wav_path.write_bytes(resp.content)
            return wav_path
        except Exception as exc:
            logger.debug("[TTS OPENAI] Speech request failed (%s).", exc)
            return None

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
            return _play_wav_bytes(resp.content)
        except Exception as exc:
            logger.debug("[TTS OPENAI] Speech request failed (%s); falling back to SAPI.", exc)
            return self._fallback.speak(text)


class RVCVoiceConverter:
    """Optional Stage-2 RVC voice skin converter over base neural TTS audio."""

    def __init__(
        self,
        enabled: bool = False,
        model_path: str = "",
        index_path: str = "",
        pitch_shift: int = 0,
        index_rate: float = 0.75,
    ):
        self.enabled = bool(enabled)
        self.model_path = (model_path or "").strip()
        self.index_path = (index_path or "").strip()
        self.pitch_shift = int(pitch_shift or 0)
        self.index_rate = float(index_rate if index_rate is not None else 0.75)
        self._rvc = None
        self._warned_unavailable = False

    def _warn_once(self, message: str):
        if not self._warned_unavailable:
            logger.warning(message)
            self._warned_unavailable = True

    def convert(self, input_audio_path: Path, output_wav_path: Path) -> Optional[Path]:
        if not self.enabled or not self.model_path:
            return None
        model_file = Path(self.model_path)
        if not model_file.exists():
            self._warn_once(f"[TTS RVC] Model not found at '{model_file}'; playing raw base TTS audio.")
            return None

        if model_file.suffix.lower() != ".pth":
            self._warn_once(
                f"[TTS RVC] '{model_file.name}' is {model_file.suffix}; rvc-python requires .pth weights "
                f"(or external vcclient). Falling back to raw base TTS audio."
            )
            return None

        try:
            import torch  # type: ignore
            from rvc_python.infer import RVCInference  # type: ignore
        except ImportError:
            self._warn_once(
                "[TTS RVC] rvc-python / PyTorch not installed in .venv; falling back to raw base TTS audio."
            )
            return None

        try:
            if self._rvc is None:
                device = "cuda:0" if torch.cuda.is_available() else "cpu:0"
                self._rvc = RVCInference(device=device)
                self._rvc.load_model(str(model_file))
            self._rvc.set_params(
                f0up_key=self.pitch_shift,
                index_rate=self.index_rate,
            )
            if self.index_path and Path(self.index_path).exists():
                self._rvc.index_path = self.index_path
            self._rvc.infer_file(str(input_audio_path), str(output_wav_path))
            return output_wav_path if output_wav_path.exists() else None
        except Exception as exc:
            self._warn_once(f"[TTS RVC] Conversion failed ({exc}); falling back to raw base TTS audio.")
            return None


class TwoStageTTSProvider(TTSProvider):
    """Runs Stage 1 (Base Neural TTS) -> Stage 2 (Optional RVC Voice Skin) -> Audio Playback."""

    def __init__(self, base_provider: TTSProvider, rvc_converter: RVCVoiceConverter):
        self.base_provider = base_provider
        self.rvc_converter = rvc_converter

    def speak(self, text: str) -> float:
        if not text:
            return 0.0
        if not self.rvc_converter.enabled:
            return self.base_provider.speak(text)

        with tempfile.TemporaryDirectory(prefix="av_rvc_") as tmp:
            tmp_dir = Path(tmp)
            base_audio = self.base_provider.synthesize_to_file(text, tmp_dir)
            if base_audio is None:
                return self.base_provider.speak(text)
            rvc_out = tmp_dir / "rvc_converted.wav"
            converted = self.rvc_converter.convert(base_audio, rvc_out)
            target = converted if converted is not None else base_audio
            return _play_audio_file(target)


def create_tts_provider(config: Optional[StudioConfig] = None) -> TTSProvider:
    cfg = config or load_studio_config()
    kind = (cfg.tts.provider or "edge").strip().lower()
    base: TTSProvider
    if kind == "edge":
        base = EdgeTTSProvider(
            voice=cfg.tts.voice or "en-US-AriaNeural",
            speed=cfg.tts.speed,
        )
    elif kind == "kokoro":
        base = KokoroTTSProvider(
            model_path=cfg.tts.kokoro_model_path,
            voices_path=cfg.tts.kokoro_voices_path,
            voice=cfg.tts.voice or "af_heart",
            speed=cfg.tts.speed,
        )
    elif kind == "openai_speech":
        base = OpenAISpeechTTSProvider(
            endpoint_url=cfg.tts.openai_tts_url,
            model=cfg.tts.openai_tts_model,
            voice=cfg.tts.voice,
            speed=cfg.tts.speed,
        )
    elif kind == "sapi":
        base = SAPITTSProvider()
    else:
        return SilentTTSProvider()

    if cfg.tts.rvc_enabled and cfg.tts.rvc_model_path:
        converter = RVCVoiceConverter(
            enabled=True,
            model_path=cfg.tts.rvc_model_path,
            index_path=cfg.tts.rvc_index_path,
            pitch_shift=cfg.tts.rvc_pitch_shift,
            index_rate=cfg.tts.rvc_index_rate,
        )
        return TwoStageTTSProvider(base, converter)
    return base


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
        self._bridge_lock = threading.Lock()
        self._speech_q: queue.Queue[str] = queue.Queue(maxsize=8)
        self._stop = threading.Event()
        self._worker = threading.Thread(target=self._speech_loop, daemon=True, name="StudioTTSWorker")
        self._worker.start()

    def _post_bridge(self, route: str, payload: dict):
        url = f"http://127.0.0.1:{self.mateengine_port}{route}"
        try:
            with self._bridge_lock:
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
                try:
                    self._speech_q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self._speech_q.put_nowait(clean_text)
                except queue.Full:
                    pass
        return ReactionResult(raw_text=raw_text, clean_text=clean_text, expressions=expressions)

    def stop(self):
        self._stop.set()
