from __future__ import annotations

import asyncio
import ctypes
import io
import json
import logging
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
import wave
from abc import ABC, abstractmethod
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from core.privacy_shield import get_privacy_shield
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
    "af_aoede",
    "af_kore",
    "af_nicole",
    "af_nova",
    "af_sky",
    "bf_emma",
    "bf_isabella",
    "jf_alpha",
]

_KOKORO_TO_EDGE_FALLBACK: Dict[str, str] = {
    "af_heart": "en-US-AriaNeural",
    "af_bella": "en-US-AriaNeural",
    "af_aoede": "en-US-AvaNeural",
    "af_kore": "en-US-JennyNeural",
    "af_nicole": "en-US-MichelleNeural",
    "af_nova": "en-US-AriaNeural",
    "af_sky": "en-US-AvaNeural",
    "bf_emma": "en-GB-SoniaNeural",
    "bf_isabella": "en-GB-LibbyNeural",
    "jf_alpha": "ja-JP-NanamiNeural",
}

_HIGH_REGISTER_FEMALE_MODELS = ("amitaro", "kurage", "tsukuyomi", "gura", "yandere")

_SENTENCE_SPLIT_RE = re.compile(r"(?:(?<!\d)(?<=[.!?])(?!\d)\s+|\n+)")


def split_sentences(text: str) -> List[str]:
    """Split reply text into clean speakable sentence chunks for streamed synthesis."""
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    raw_chunks = [part.strip() for part in _SENTENCE_SPLIT_RE.split(cleaned) if part and part.strip()]
    merged: List[str] = []
    for chunk in raw_chunks:
        if merged and len(chunk) <= 3 and all(ch in ".!?,;:-" for ch in chunk):
            merged[-1] = f"{merged[-1]}{chunk}"
        else:
            merged.append(chunk)
    return merged or [cleaned]


_ORT_PRELOADED = False


def _ensure_ort_dlls_preloaded():
    """Load CUDA/cuDNN DLLs bundled via onnxruntime-gpu nvidia-* wheels when present."""
    global _ORT_PRELOADED
    if _ORT_PRELOADED:
        return
    try:
        import onnxruntime as ort  # type: ignore

        if hasattr(ort, "set_default_logger_severity"):
            ort.set_default_logger_severity(3)
        if hasattr(ort, "preload_dlls"):
            ort.preload_dlls()
    except Exception as exc:
        logger.debug("[ONNX PROVIDER] preload_dlls skipped: %s", exc)
    _ORT_PRELOADED = True


def get_onnx_execution_providers() -> Tuple[List[str], List[str]]:
    """Return (preferred_providers, available_providers) for ONNX Runtime."""
    _ensure_ort_dlls_preloaded()
    try:
        import onnxruntime as ort  # type: ignore

        avail = list(ort.get_available_providers() or [])
    except Exception:
        return ["CPUExecutionProvider"], []
    preferred: List[str] = []
    if "CUDAExecutionProvider" in avail:
        preferred.append("CUDAExecutionProvider")
    if "CPUExecutionProvider" in avail or not preferred:
        preferred.append("CPUExecutionProvider")
    return preferred, avail

_EXPR_PATTERN = re.compile(r"\[\[EXPR:\s*([a-zA-Z0-9_-]+)\s*\]\]", re.IGNORECASE)

SUPPORTED_EXPRESSIONS = {"smug", "annoyed", "blush", "shocked", "happy", "angry", "surprised", "sorrow", "neutral"}
_EXPRESSION_ALIASES = {
    "joy": "happy",
    "smile": "happy",
    "excited": "happy",
    "anger": "angry",
    "irritated": "annoyed",
    "jealous": "annoyed",
    "stunned": "shocked",
    "sad": "sorrow",
    "melancholy": "sorrow",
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
        """Optional hook to synthesize speech to an audio file for RVC post-processing or queued playback."""
        return None

    def synthesize_chunk(self, text: str, output_dir: Path) -> Optional[Path]:
        """Synthesize a single sentence chunk into a playable WAV/MP3 file without playing it."""
        return self.synthesize_to_file(text, output_dir)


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
        edge_voice = _KOKORO_TO_EDGE_FALLBACK.get(self.voice, "en-US-AriaNeural")
        self._edge_fallback = EdgeTTSProvider(voice=edge_voice, speed=self.speed)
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
            _ensure_ort_dlls_preloaded()
            from kokoro_onnx import Kokoro  # type: ignore
            self._kokoro = Kokoro(mp, vp)
            return True
        except Exception as exc:
            logger.warning("[TTS KOKORO] Failed to initialize kokoro-onnx (%s); falling back.", exc)
            return False

    def synthesize_to_file(self, text: str, output_dir: Path) -> Optional[Path]:
        if not text:
            return None
        if not self._ensure_loaded():
            return self._edge_fallback.synthesize_to_file(text, output_dir)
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
    """Optional Stage-2 RVC voice skin converter (.onnx via ONNX Runtime, or .pth via rvc-python)."""

    _shared_cv_sess = None
    _shared_rmvpe_sess = None
    _shared_voice_sessions: Dict[str, Tuple[object, int]] = {}
    _session_lock = threading.Lock()
    _provider_logged = False

    def __init__(
        self,
        enabled: bool = False,
        model_path: str = "",
        index_path: str = "",
        pitch_shift: int = 0,
        index_rate: float = 0.75,
        source_provider: str = "",
        auto_pitch_kokoro: bool = True,
    ):
        self.enabled = bool(enabled)
        self.model_path = (model_path or "").strip()
        self.index_path = (index_path or "").strip()
        self.pitch_shift = int(pitch_shift or 0)
        self.index_rate = float(index_rate if index_rate is not None else 0.75)
        self.source_provider = (source_provider or "").strip().lower()
        self.auto_pitch_kokoro = bool(auto_pitch_kokoro)
        self._rvc = None
        self._warned_unavailable = False

    def _effective_pitch_shift(self, model_file: Path) -> int:
        shift = int(self.pitch_shift or 0)
        if self.auto_pitch_kokoro and self.source_provider == "kokoro":
            low_name = model_file.stem.lower()
            if any(tag in low_name for tag in _HIGH_REGISTER_FEMALE_MODELS) and 0 <= shift < 4:
                return 5
        return shift

    def _warn_once(self, message: str):
        if not self._warned_unavailable:
            logger.warning(message)
            self._warned_unavailable = True

    @staticmethod
    def _find_module_onnx(candidates: List[str], model_file: Path) -> Optional[Path]:
        search_dirs = [
            STUDIO_ROOT / "voices" / "rvc" / "modules",
            STUDIO_ROOT / "voices" / "rvc",
            model_file.parent / "modules",
            model_file.parent,
        ]
        for d in search_dirs:
            if not d.exists():
                continue
            for name in candidates:
                p = d / name
                if p.is_file():
                    return p
        return None

    @staticmethod
    def _resample_bandlimited(arr, orig_sr: int, target_sr: int = 16000):
        import numpy as np

        if orig_sr == target_sr or len(arr) < 4:
            return arr.astype(np.float32)
        new_len = max(1, int(round(len(arr) * (float(target_sr) / float(orig_sr)))))
        spec = np.fft.rfft(arr.astype(np.float64))
        if new_len < len(arr):
            # Brickwall zero-phase anti-aliasing cutoff before downsampling
            max_bin = new_len // 2 + 1
            out_spec = spec[:max_bin]
        else:
            out_spec = np.zeros(new_len // 2 + 1, dtype=spec.dtype)
            copy_bins = min(len(spec), len(out_spec))
            out_spec[:copy_bins] = spec[:copy_bins]
        resampled = np.fft.irfft(out_spec, n=new_len) * (float(new_len) / float(len(arr)))
        return resampled.astype(np.float32)

    @staticmethod
    def _interpolate_voiced_f0(f0_1d, target_len: int):
        import numpy as np

        src_len = len(f0_1d)
        if src_len == 0 or target_len <= 0:
            return np.zeros((1, max(1, target_len)), dtype=np.float32)
        src_x = np.arange(src_len, dtype=np.float64)
        dst_x = np.linspace(0.0, max(0, src_len - 1), target_len, dtype=np.float64)
        nearest_idx = np.clip(np.round(dst_x).astype(np.int64), 0, src_len - 1)
        voiced_mask = f0_1d > 1.0
        if not np.any(voiced_mask):
            return np.zeros((1, target_len), dtype=np.float32)
        # Light 3-tap median cleanup on voiced pitch to remove RMVPE octave spikes
        clean_f0 = f0_1d.astype(np.float64).copy()
        for i in range(1, src_len - 1):
            if voiced_mask[i - 1] and voiced_mask[i] and voiced_mask[i + 1]:
                clean_f0[i] = float(np.median(clean_f0[i - 1 : i + 2]))
        interp_voiced = np.interp(dst_x, src_x[voiced_mask], clean_f0[voiced_mask])
        out = np.where(voiced_mask[nearest_idx], interp_voiced, 0.0).astype(np.float32)
        return out[None, :]

    @staticmethod
    def _load_audio_16k(input_audio_path: Path):
        import numpy as np

        ffmpeg_exe = shutil.which("ffmpeg")
        if ffmpeg_exe and input_audio_path.suffix.lower() != ".wav":
            with tempfile.TemporaryDirectory(prefix="av_ff_") as td:
                tmp_wav = Path(td) / "mono16k.wav"
                subprocess.run(
                    [ffmpeg_exe, "-y", "-i", str(input_audio_path), "-ac", "1", "-ar", "16000", "-f", "wav", str(tmp_wav)],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                with wave.open(str(tmp_wav), "rb") as wf:
                    raw = wf.readframes(wf.getnframes())
                    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0

        if input_audio_path.suffix.lower() == ".wav":
            with wave.open(str(input_audio_path), "rb") as wf:
                nch = wf.getnchannels() or 1
                sr = wf.getframerate() or 16000
                sampwidth = wf.getsampwidth()
                raw = wf.readframes(wf.getnframes())
            dtype = np.int16 if sampwidth == 2 else np.int32
            scale = 32768.0 if sampwidth == 2 else 2147483648.0
            arr = np.frombuffer(raw, dtype=dtype).astype(np.float32) / scale
            if nch > 1:
                arr = arr.reshape(-1, nch).mean(axis=1)
            if sr != 16000 and len(arr) > 1:
                arr = RVCVoiceConverter._resample_bandlimited(arr, sr, 16000)
            return arr

        raise RuntimeError(f"ffmpeg not found to decode non-WAV audio '{input_audio_path.name}'")

    @staticmethod
    def _create_ort_session(onnx_path: str, prefer_cuda: bool):
        import onnxruntime as ort  # type: ignore

        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        if prefer_cuda:
            cuda_providers = [
                (
                    "CUDAExecutionProvider",
                    {
                        "arena_extend_strategy": "kSameAsRequested",
                        "cudnn_conv_algo_search": "DEFAULT",
                        "cudnn_conv_use_max_workspace": "0",
                        "do_copy_in_default_stream": "1",
                    },
                ),
                "CPUExecutionProvider",
            ]
            try:
                return ort.InferenceSession(onnx_path, sess_options=opts, providers=cuda_providers)
            except Exception as exc:
                logger.warning(
                    "[ONNX PROVIDER] CUDA session init failed for %s (%s); falling back to CPUExecutionProvider.",
                    Path(onnx_path).name,
                    exc,
                )
        return ort.InferenceSession(onnx_path, sess_options=opts, providers=["CPUExecutionProvider"])

    @classmethod
    def _get_onnx_sessions(cls, model_file: Path):
        import gc

        _, avail = get_onnx_execution_providers()
        prefer_cuda = "CUDAExecutionProvider" in avail
        with cls._session_lock:
            if cls._shared_cv_sess is None:
                cv_path = cls._find_module_onnx(
                    ["contentvec-f.onnx", "vec-768-layer-12.onnx", "hubert_base.onnx"],
                    model_file,
                )
                if cv_path is None:
                    raise FileNotFoundError("contentvec-f.onnx not found in voices/rvc/modules")
                cls._shared_cv_sess = cls._create_ort_session(str(cv_path), prefer_cuda)

            if cls._shared_rmvpe_sess is None:
                rm_path = cls._find_module_onnx(
                    ["rmvpe_20231006.onnx", "rmvpe.onnx"],
                    model_file,
                )
                if rm_path is None:
                    raise FileNotFoundError("rmvpe_20231006.onnx not found in voices/rvc/modules")
                cls._shared_rmvpe_sess = cls._create_ort_session(str(rm_path), prefer_cuda)

            key = str(model_file.resolve())
            if key not in cls._shared_voice_sessions:
                # Evict previous voice session to prevent multi-model GPU VRAM exhaustion on 4GB GPUs
                if cls._shared_voice_sessions:
                    cls._shared_voice_sessions.clear()
                    gc.collect()
                sess = cls._create_ort_session(key, prefer_cuda)
                sr = 40000
                try:
                    meta_raw = sess.get_modelmeta().custom_metadata_map.get("metadata", "")
                    if meta_raw:
                        meta = json.loads(meta_raw)
                        sr = int(meta.get("samplingRate", 40000) or 40000)
                except Exception:
                    sr = 40000
                cls._shared_voice_sessions[key] = (sess, sr)
                active_ep = sess.get_providers()
                if not cls._provider_logged or active_ep:
                    cls._provider_logged = True
                    logger.info(
                        "[ONNX PROVIDER] Voice=%s | active=%s | available=%s",
                        model_file.name,
                        active_ep,
                        avail,
                    )

            voice_sess, sr = cls._shared_voice_sessions[key]
            return cls._shared_cv_sess, cls._shared_rmvpe_sess, voice_sess, sr

    def _convert_onnx(self, model_file: Path, input_audio_path: Path, output_wav_path: Path) -> Optional[Path]:
        import numpy as np

        cv_sess, rm_sess, voice_sess, out_sr = self._get_onnx_sessions(model_file)
        audio = self._load_audio_16k(input_audio_path)
        if len(audio) < 320:
            return None

        pad = (320 - (len(audio) % 320)) % 320
        ain = np.pad(audio, (0, pad)).astype(np.float32)

        cv_out = cv_sess.run(None, {cv_sess.get_inputs()[0].name: ain[None, :]})
        u12 = cv_out[1] if len(cv_out) > 1 else cv_out[0]
        feats = np.repeat(u12, 2, axis=1).astype(np.float32)
        T = int(feats.shape[1])
        if T <= 0:
            return None

        rm_inputs = {rm_sess.get_inputs()[0].name: ain[None, :]}
        if len(rm_sess.get_inputs()) > 1:
            rm_inputs[rm_sess.get_inputs()[1].name] = np.array([0.03], dtype=np.float32)
        f0_raw = rm_sess.run(None, rm_inputs)[0]
        f0_t = self._interpolate_voiced_f0(f0_raw[0], T)

        eff_pitch = self._effective_pitch_shift(model_file)
        if eff_pitch:
            f0_t = np.where(f0_t > 0.0, f0_t * (2.0 ** (float(eff_pitch) / 12.0)), 0.0).astype(np.float32)

        f0_mel = np.where(f0_t > 0.0, 1127.0 * np.log(1.0 + f0_t / 700.0), 0.0)
        f0_min = 1127.0 * np.log(1.0 + 50.0 / 700.0)
        f0_max = 1127.0 * np.log(1.0 + 1100.0 / 700.0)
        coarse = np.where(
            f0_mel > 0.0,
            np.clip(np.round((f0_mel - f0_min) * 254.0 / (f0_max - f0_min) + 1.0), 1, 255),
            1,
        ).astype(np.int64)

        in_names = {inp.name for inp in voice_sess.get_inputs()}
        if "feats" in in_names:
            out_wav = voice_sess.run(
                None,
                {
                    "feats": feats,
                    "p_len": np.array([T], dtype=np.int64),
                    "pitch": coarse,
                    "pitchf": f0_t,
                    "sid": np.array([0], dtype=np.int64),
                },
            )[0]
            out_wav = np.asarray(out_wav, dtype=np.float32).reshape(-1)
        else:
            # Fixed-window rvc-onnx schema (phone, phone_lengths, pitch, pitchf, ds, rnd; T=200 window)
            win = 200
            samples_per_frame = max(1, out_sr // 100)
            fade = min(400, samples_per_frame)
            rng = np.random.default_rng(42)
            out_wav = np.zeros(0, dtype=np.float32)
            for start in range(0, T, win):
                end = min(T, start + win)
                valid_frames = end - start
                pad_frames = win - valid_frames
                f_win = feats[:, start:end, :]
                c_win = coarse[:, start:end]
                p_win = f0_t[:, start:end]
                if pad_frames > 0:
                    f_win = np.pad(f_win, ((0, 0), (0, pad_frames), (0, 0)))
                    c_win = np.pad(c_win, ((0, 0), (0, pad_frames)), constant_values=1)
                    p_win = np.pad(p_win, ((0, 0), (0, pad_frames)))
                rnd_win = rng.standard_normal((1, 192, win)).astype(np.float32) * 0.66666
                seg = voice_sess.run(
                    None,
                    {
                        "phone": f_win,
                        "phone_lengths": np.array([win], dtype=np.int64),
                        "pitch": c_win,
                        "pitchf": p_win,
                        "ds": np.array([0], dtype=np.int64),
                        "rnd": rnd_win,
                    },
                )[0]
                seg = np.asarray(seg, dtype=np.float32).reshape(-1)[: valid_frames * samples_per_frame]
                if len(out_wav) == 0:
                    out_wav = seg
                else:
                    if fade > 0 and len(out_wav) >= fade and len(seg) >= fade:
                        w = np.linspace(0.0, 1.0, fade, dtype=np.float32)
                        out_wav[-fade:] = out_wav[-fade:] * (1.0 - w) + seg[:fade] * w
                        out_wav = np.concatenate([out_wav, seg[fade:]])
                    else:
                        out_wav = np.concatenate([out_wav, seg])

        if len(out_wav) == 0:
            return None
        peak = float(np.max(np.abs(out_wav)))
        if peak > 0.98:
            out_wav = out_wav * (0.95 / peak)
        pcm = (np.clip(out_wav, -1.0, 1.0) * 32767.0).astype(np.int16)
        output_wav_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(output_wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(int(out_sr))
            wf.writeframes(pcm.tobytes())
        return output_wav_path if output_wav_path.exists() else None

    def convert(self, input_audio_path: Path, output_wav_path: Path) -> Optional[Path]:
        if not self.enabled or not self.model_path:
            return None
        model_file = Path(self.model_path)
        if not model_file.exists():
            self._warn_once(f"[TTS RVC] Model not found at '{model_file}'; playing raw base TTS audio.")
            return None

        if model_file.suffix.lower() == ".onnx":
            try:
                return self._convert_onnx(model_file, input_audio_path, output_wav_path)
            except Exception as exc:
                self._warn_once(f"[TTS RVC] ONNX conversion failed ({exc}); falling back to raw base TTS audio.")
                return None

        if model_file.suffix.lower() != ".pth":
            self._warn_once(
                f"[TTS RVC] Unsupported model format '{model_file.suffix}'; falling back to raw base TTS audio."
            )
            return None

        try:
            import torch  # type: ignore
            from rvc_python.infer import RVCInference  # type: ignore
        except ImportError:
            self._warn_once(
                "[TTS RVC] rvc-python / PyTorch not installed in .venv; use an .onnx RVC model or install rvc-python."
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

    def synthesize_chunk(self, text: str, output_dir: Path) -> Optional[Path]:
        if not text:
            return None
        base_audio = self.base_provider.synthesize_to_file(text, output_dir)
        if base_audio is None:
            return None
        if not self.rvc_converter.enabled:
            return base_audio
        rvc_out = output_dir / f"rvc_{uuid.uuid4().hex[:8]}.wav"
        converted = self.rvc_converter.convert(base_audio, rvc_out)
        return converted if converted is not None else base_audio

    def speak(self, text: str) -> float:
        if not text:
            return 0.0
        if not self.rvc_converter.enabled:
            return self.base_provider.speak(text)

        with tempfile.TemporaryDirectory(prefix="av_rvc_") as tmp:
            target = self.synthesize_chunk(text, Path(tmp))
            if target is None:
                return self.base_provider.speak(text)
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

    bypass_for_kokoro = kind == "kokoro" and bool(getattr(cfg.tts, "rvc_bypass_kokoro", False))
    if cfg.tts.rvc_enabled and cfg.tts.rvc_model_path and not bypass_for_kokoro:
        converter = RVCVoiceConverter(
            enabled=True,
            model_path=cfg.tts.rvc_model_path,
            index_path=cfg.tts.rvc_index_path,
            pitch_shift=cfg.tts.rvc_pitch_shift,
            index_rate=cfg.tts.rvc_index_rate,
            source_provider=kind,
        )
        return TwoStageTTSProvider(base, converter)
    return base


class ReactionEngine:
    """Parses expression tags, dispatches MateEngine :8787 expressions, and streams sentence TTS + lip-sync."""

    def __init__(
        self,
        mateengine_port: int = 8787,
        tts_provider: Optional[TTSProvider] = None,
        lipsync_enabled: bool = True,
        default_expression: str = "neutral",
    ):
        self.mateengine_port = int(mateengine_port)
        self.tts_provider = tts_provider or SilentTTSProvider()
        self.lipsync_enabled = lipsync_enabled
        self.default_expression = normalize_expression(default_expression or "neutral")
        self.alife_orchestrator: Any = None
        self._session = requests.Session()
        self._bridge_lock = threading.Lock()
        self._synth_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="StudioTTSSynth")
        self._speech_q: queue.Queue[Tuple[str, bool, bool, Optional[Future], Optional[tempfile.TemporaryDirectory]]] = queue.Queue(maxsize=32)
        self._stop = threading.Event()
        self._worker = threading.Thread(target=self._speech_loop, daemon=True, name="StudioTTSWorker")
        self._worker.start()

    def set_expression_bias(self, tag: str):
        self.default_expression = normalize_expression(tag or "neutral")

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

    def _synthesize_sentence_bg(self, sentence: str, tmp_dir: Path) -> Optional[Path]:
        if self._stop.is_set():
            return None
        try:
            return self.tts_provider.synthesize_chunk(sentence, tmp_dir)
        except Exception as exc:
            logger.debug("[REACTION SYNTH] Chunk synthesis error: %s", exc)
            return None

    def _speech_loop(self):
        while not self._stop.is_set():
            try:
                text, is_first, is_last, fut, tmp_ctx = self._speech_q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                audio_path = fut.result(timeout=30.0) if fut is not None else None
                if self._stop.is_set():
                    continue
                if is_first and self.lipsync_enabled:
                    self._post_bridge("/api/lipsync", {"active": True, "text": text})
                if audio_path is not None and audio_path.exists():
                    _play_audio_file(audio_path)
                else:
                    self.tts_provider.speak(text)
            except Exception as exc:
                logger.debug("[REACTION TTS] Error: %s", exc)
            finally:
                if tmp_ctx is not None:
                    try:
                        tmp_ctx.cleanup()
                    except Exception:
                        pass
                if is_last and self.lipsync_enabled:
                    self._post_bridge("/api/lipsync", {"active": False, "text": ""})

    def process_reply(self, raw_text: str, speak: bool = True) -> ReactionResult:
        # Strip [[ALIFE_STATE: ...]] metadata first so it is never spoken by TTS
        alife_stripped = raw_text
        if raw_text and "ALIFE_STATE" in raw_text.upper():
            try:
                from core.alife.orchestrator import parse_alife_tags

                alife_stripped, _ = parse_alife_tags(raw_text)
            except Exception:
                pass
        clean_text, expressions = parse_expression_tags(alife_stripped)
        if not expressions and self.default_expression and self.default_expression != "neutral":
            expressions = [self.default_expression]
        for expr in expressions:
            self.dispatch_expression(expr)
        if speak and clean_text and not isinstance(self.tts_provider, SilentTTSProvider):
            chunks = split_sentences(clean_text)
            total = len(chunks)
            for idx, sentence in enumerate(chunks):
                is_first = idx == 0
                is_last = idx == (total - 1)
                tmp_ctx: Optional[tempfile.TemporaryDirectory] = None
                fut: Optional[Future] = None
                # Pre-synthesize every sentence in parallel if provider supports chunk synthesis
                if type(self.tts_provider).synthesize_chunk is not TTSProvider.synthesize_chunk or type(self.tts_provider).synthesize_to_file is not TTSProvider.synthesize_to_file:
                    tmp_ctx = tempfile.TemporaryDirectory(prefix="av_chunk_")
                    fut = self._synth_pool.submit(self._synthesize_sentence_bg, sentence, Path(tmp_ctx.name))
                item = (sentence, is_first, is_last, fut, tmp_ctx)
                try:
                    self._speech_q.put_nowait(item)
                except queue.Full:
                    try:
                        _old = self._speech_q.get_nowait()
                        if _old[4] is not None:
                            _old[4].cleanup()
                    except Exception:
                        pass
                    try:
                        self._speech_q.put_nowait(item)
                    except queue.Full:
                        if tmp_ctx is not None:
                            tmp_ctx.cleanup()
        return ReactionResult(raw_text=raw_text, clean_text=clean_text, expressions=expressions)

    def attach_alife(self, orchestrator: Any) -> None:
        """Attach an ALifeOrchestrator so Gemini is strictly gated by SPEAK_PROACTIVE."""
        self.alife_orchestrator = orchestrator

    def evaluate_alife_tick(
        self,
        telemetry: Any,
        *,
        now: Optional[float] = None,
        window_title: str = "",
        process_name: str = "",
    ) -> Optional[Dict[str, Any]]:
        """
        Advance the attached A-Life nervous system and route its decision:
          - Privacy block / Ctrl+Shift+P hard-pause -> mute cleanly, block LLM & screenshots.
          - EXPRESS_ONLY -> dispatch MateEngine :8787 expression directly (zero LLM cost).
          - SPEAK_PROACTIVE -> return VocalCortexPacket dict with should_call_llm=True.
          - SILENT_OBSERVE / REST_NAP -> return packet with should_call_llm=False.
        """
        if self.alife_orchestrator is None:
            return None

        privacy = get_privacy_shield().check(window_title, process_name)
        if privacy.blocked:
            from core.alife.perception import TelemetryEvent as _ALifeTelemetry

            tick_res = self.alife_orchestrator.tick(
                _ALifeTelemetry(
                    activity_tag="browsing",
                    app_category="private_browsing",
                    active_window="privacy_paused" if privacy.telemetry_event == "privacy_paused" else "private_browsing",
                    idle_seconds=0.0,
                    face_present=False,
                ),
                now=now,
            )
            return tick_res.vocal_packet.to_dict()

        tick_res = self.alife_orchestrator.tick(telemetry, now=now)
        if tick_res.expression_only and not tick_res.privacy_muted:
            self.dispatch_expression(tick_res.expression_bias)
        elif tick_res.should_call_llm:
            self.set_expression_bias(tick_res.expression_bias)
        return tick_res.vocal_packet.to_dict()

    def stop(self):
        self._stop.set()
        if self.alife_orchestrator is not None and hasattr(self.alife_orchestrator, "close"):
            try:
                self.alife_orchestrator.close()
            except Exception:
                pass
        try:
            self._synth_pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
