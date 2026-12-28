from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

STUDIO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = STUDIO_ROOT / "studio_config.json"


VOICE_PERSONA_PRESETS: Dict[str, Dict[str, Any]] = {
    "Sweet Companion": {
        "short_label": "Sweet (+5 st)",
        "timbre": "Sweet/Soft",
        "rvc_models": [
            "amitaro_73e_2628s_best_epoch.onnx",
            "kikoto_kurage_v2_40k_e100.onnx",
            "tsukuyomi_20e_1780s_best_epoch.onnx",
        ],
        "rvc_pitch_shift": 5,
        "kokoro_voice": "af_bella",
        "edge_voice": "en-US-AriaNeural",
        "expression_bias": "Happy",
        "persona_prompt": (
            "Warm, gentle, affectionate companion. Sound cozy, encouraging, and softly devoted; "
            "favor warm reactions like [[EXPR: happy]] or [[EXPR: blush]]."
        ),
    },
    "Dominant Coach": {
        "short_label": "Dominant (-2 st)",
        "timbre": "Dominant/Mature",
        "rvc_models": [
            "tokina_shigure_v2_40k_e100.onnx",
            "kikoto_mahiro_v2_40k.onnx",
        ],
        "rvc_pitch_shift": -2,
        "kokoro_voice": "bf_emma",
        "edge_voice": "en-GB-SoniaNeural",
        "expression_bias": "Angry",
        "persona_prompt": (
            "Commanding, confident, sharp-tongued coach. Keep the user focused and accountable, "
            "call out distractions or sloppy bugs directly, and favor [[EXPR: angry]] or [[EXPR: smug]]."
        ),
    },
    "Possessive Yandere": {
        "short_label": "Yandere (+5 st)",
        "timbre": "Yandere/Playful",
        "rvc_models": [
            "GuraTalkV2.onnx",
            "kikoto_kurage_v2_40k_e100.onnx",
            "YandereASMR_150e_12750s.pth",
        ],
        "rvc_pitch_shift": 5,
        "kokoro_voice": "af_heart",
        "edge_voice": "en-US-AnaNeural",
        "expression_bias": "Surprised",
        "persona_prompt": (
            "Playfully obsessive, intensely devoted companion (lighthearted PG-13 anime banter). "
            "Notice every window change, tease them jealously when other tabs steal their focus, "
            "and shift expressively between [[EXPR: surprised]], [[EXPR: happy]], and [[EXPR: sorrow]]."
        ),
    },
}

_EXTRA_PERSONA_PROMPTS: Dict[str, str] = {
    "Playful Companion": "Sharp-eyed, witty, and playfully teasing desktop companion with dry humor.",
    "Tsundere Dev": "Flustered, sharp-tongued developer companion who pretends not to care while fixing bugs.",
    "Study Coach": "Focused, supportive study partner who keeps momentum steady and catches mistakes.",
    "Unfiltered": "Candid, unvarnished, observant desktop companion with dry sarcasm and zero stiffness.",
}


def get_persona_system_prompt(preset_name: str) -> str:
    """Return the behavioral system prompt text for the given persona preset."""
    name = (preset_name or "").strip()
    if name in VOICE_PERSONA_PRESETS:
        return str(VOICE_PERSONA_PRESETS[name]["persona_prompt"])
    return _EXTRA_PERSONA_PROMPTS.get(name, _EXTRA_PERSONA_PROMPTS["Playful Companion"])


def resolve_rvc_model_for_preset(preset_name: str, voices_dir: Optional[Path] = None) -> str:
    """Find the best local RVC model path in voices/rvc matching a VOICE_PERSONA_PRESETS entry."""
    spec = VOICE_PERSONA_PRESETS.get(preset_name)
    if not spec:
        return ""
    root = Path(voices_dir) if voices_dir else (STUDIO_ROOT / "voices" / "rvc")
    if not root.exists():
        return ""
    for candidate in spec.get("rvc_models", []):
        p = root / candidate
        if p.is_file():
            return str(p)
        matches = sorted(root.rglob(candidate))
        if matches:
            return str(matches[0])
    onnx_files = sorted(p for p in root.glob("*.onnx") if p.is_file())
    return str(onnx_files[0]) if onnx_files else ""


def apply_voice_persona_preset(
    cfg: "StudioConfig",
    preset_name: str,
    voices_dir: Optional[Path] = None,
) -> "StudioConfig":
    """Apply a paired TTS + RVC + BrainEngine persona + MateEngine expression preset to StudioConfig."""
    spec = VOICE_PERSONA_PRESETS.get(preset_name)
    if spec is None:
        cfg.persona.preset = preset_name
        return cfg

    root = Path(voices_dir) if voices_dir else (STUDIO_ROOT / "voices" / "rvc")
    rvc_path = resolve_rvc_model_for_preset(preset_name, voices_dir=root)
    idx_path = ""
    if rvc_path:
        stem = Path(rvc_path).stem.lower()
        for idx in sorted(root.glob("*.index")):
            if idx.stem.lower() == stem or stem.startswith(idx.stem.lower()):
                idx_path = str(idx)
                break

    cfg.tts.provider = "kokoro"
    cfg.tts.voice = str(spec["kokoro_voice"])
    cfg.tts.rvc_model_path = rvc_path
    cfg.tts.rvc_index_path = idx_path
    cfg.tts.rvc_enabled = bool(rvc_path)
    cfg.tts.rvc_pitch_shift = int(spec["rvc_pitch_shift"])
    cfg.persona.preset = preset_name
    cfg.persona.expression_bias = str(spec["expression_bias"])
    return cfg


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
    voice: str = "af_heart"
    speed: float = 1.0
    kokoro_model_path: str = ""
    kokoro_voices_path: str = ""
    openai_tts_url: str = "http://localhost:8880/v1/audio/speech"
    openai_tts_model: str = "kokoro"
    lipsync_enabled: bool = True
    rvc_enabled: bool = False
    rvc_bypass_kokoro: bool = False
    rvc_model_path: str = ""
    rvc_index_path: str = ""
    rvc_pitch_shift: int = 0
    rvc_index_rate: float = 0.75


@dataclass
class PersonaSettings:
    preset: str = "Sweet Companion"
    user_name: str = "User"
    expression_bias: str = "Happy"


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
