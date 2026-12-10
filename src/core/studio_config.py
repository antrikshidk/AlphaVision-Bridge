from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict

STUDIO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_CONFIG_PATH = STUDIO_ROOT / "studio_config.json"


@dataclass
class GeminiSettings:
    api_key: str = ""
    model: str = "gemini-3.5-flash-lite"
    thinking_level: str = "MINIMAL"
    max_output_tokens: int = 450


@dataclass
class OpenAICompatibleSettings:
    base_url: str = "http://localhost:11434/v1"
    api_key: str = "not-needed"
    model: str = "qwen2.5vl:7b"
    max_tokens: int = 450


@dataclass
class VisionSettings:
    screen_enabled: bool = True
    webcam_enabled: bool = True
    roi_crop_enabled: bool = True
    spontaneous_enabled: bool = True
    delta_sensitivity: float = 0.08


@dataclass
class TTSSettings:
    provider: str = "edge"  # edge | kokoro | openai_speech | sapi | none
    voice: str = "en-US-AriaNeural"
    speed: float = 1.0
    kokoro_model_path: str = ""
    kokoro_voices_path: str = ""
    openai_tts_url: str = "http://localhost:8880/v1/audio/speech"
    openai_tts_model: str = "kokoro"
    lipsync_enabled: bool = True
    rvc_enabled: bool = False
    rvc_model_path: str = ""
    rvc_index_path: str = ""
    rvc_pitch_shift: int = 0
    rvc_index_rate: float = 0.75


@dataclass
class PersonaSettings:
    preset: str = "Playful Companion"
    user_name: str = "User"


@dataclass
class PathSettings:
    mateengine_dir: str = ""
    sillytavern_dir: str = ""
    dnlib_path: str = ""


@dataclass
class PortSettings:
    flask_port: int = 5001
    mateengine_port: int = 8787
    sillytavern_port: int = 8000


@dataclass
class StudioConfig:
    setup_complete: bool = False
    vision_backend: str = "gemini"  # gemini | ollama | lmstudio | llama_server | openai_compatible
    gemini: GeminiSettings = field(default_factory=GeminiSettings)
    openai_compatible: OpenAICompatibleSettings = field(default_factory=OpenAICompatibleSettings)
    vision: VisionSettings = field(default_factory=VisionSettings)
    tts: TTSSettings = field(default_factory=TTSSettings)
    persona: PersonaSettings = field(default_factory=PersonaSettings)
    paths: PathSettings = field(default_factory=PathSettings)
    ports: PortSettings = field(default_factory=PortSettings)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "StudioConfig":
        if not isinstance(data, dict):
            return cls()
        return cls(
            setup_complete=bool(data.get("setup_complete", False)),
            vision_backend=str(data.get("vision_backend", "gemini")),
            gemini=_merge_dc(GeminiSettings, data.get("gemini")),
            openai_compatible=_merge_dc(OpenAICompatibleSettings, data.get("openai_compatible")),
            vision=_merge_dc(VisionSettings, data.get("vision")),
            tts=_merge_dc(TTSSettings, data.get("tts")),
            persona=_merge_dc(PersonaSettings, data.get("persona")),
            paths=_merge_dc(PathSettings, data.get("paths")),
            ports=_merge_dc(PortSettings, data.get("ports")),
        )


def _merge_dc(dc_cls, raw: Any):
    if not isinstance(raw, dict):
        return dc_cls()
    valid = {k: v for k, v in raw.items() if k in dc_cls.__dataclass_fields__}
    return dc_cls(**valid)


def load_studio_config(config_path: Path | str | None = None) -> StudioConfig:
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            cfg = StudioConfig.from_dict(data)
        except Exception:
            cfg = StudioConfig()
    else:
        cfg = StudioConfig()

    if not cfg.gemini.api_key:
        cfg.gemini.api_key = os.getenv("GEMINI_API_KEY", "")
    bundled_dnlib = STUDIO_ROOT / "bin" / "dnlib.dll"
    if (not cfg.paths.dnlib_path or not Path(cfg.paths.dnlib_path).exists()) and bundled_dnlib.exists():
        cfg.paths.dnlib_path = str(bundled_dnlib)
    return cfg


def save_studio_config(cfg: StudioConfig, config_path: Path | str | None = None) -> Path:
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg.to_dict(), indent=2), encoding="utf-8")
    return path
