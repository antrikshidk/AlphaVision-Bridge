from __future__ import annotations

import base64
import io
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter

from core.studio_config import StudioConfig, load_studio_config

logger = logging.getLogger("alphavision.vision_provider")

BACKEND_PRESET_URLS: Dict[str, str] = {
    "ollama": "http://localhost:11434/v1",
    "lmstudio": "http://localhost:1234/v1",
    "llama_server": "http://localhost:8080/v1",
}


@dataclass
class ProviderResponse:
    """Lightweight duck-typed response matching genai.GenerateContentResponse.text."""
    text: str


def _encode_image_b64(item: Any) -> Optional[Tuple[str, str]]:
    """Convert raw JPEG dict, bytes, or PIL Image to (mime_type, base64_str)."""
    if isinstance(item, dict) and "data" in item:
        raw = item["data"]
        mime = str(item.get("mime_type", "image/jpeg"))
        if isinstance(raw, (bytes, bytearray)):
            return mime, base64.b64encode(bytes(raw)).decode("ascii")
        if isinstance(raw, str):
            return mime, raw
    if isinstance(item, (bytes, bytearray)):
        return "image/jpeg", base64.b64encode(bytes(item)).decode("ascii")
    if hasattr(item, "save"):
        buf = io.BytesIO()
        item.save(buf, format="JPEG", quality=85)
        return "image/jpeg", base64.b64encode(buf.getvalue()).decode("ascii")
    return None


class VisionProvider(ABC):
    """Unified multimodal vision interface over cloud Gemini and local OpenAI-compatible VLMs."""

    @abstractmethod
    def generate_content(
        self,
        parts: List[Any],
        system_instruction: Optional[str] = None,
        generation_config: Optional[Dict[str, Any]] = None,
    ) -> ProviderResponse:
        raise NotImplementedError


class GeminiVisionProvider(VisionProvider):
    """Persistent keep-alive REST client for Google Gemini generateContent."""

    def __init__(
        self,
        api_key: str,
        model_name: str = "gemini-3.5-flash-lite",
        default_max_tokens: int = 450,
        thinking_level: str = "MINIMAL",
        timeout: Tuple[float, float] = (5.0, 25.0),
    ):
        self.api_key = api_key
        self.model_name = model_name.replace("models/", "")
        self.default_max_tokens = default_max_tokens
        self.thinking_level = thinking_level
        self.timeout = timeout
        self.endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model_name}:generateContent"
        )
        self._session = requests.Session()
        adapter = HTTPAdapter(pool_connections=4, pool_maxsize=8)
        self._session.mount("https://", adapter)

    def _is_gemini_35_or_newer(self) -> bool:
        return "gemini-3" in self.model_name.lower() or "gemini-4" in self.model_name.lower()

    def generate_content(
        self,
        parts: List[Any],
        system_instruction: Optional[str] = None,
        generation_config: Optional[Dict[str, Any]] = None,
    ) -> ProviderResponse:
        if not self.api_key:
            raise ValueError("Gemini API key is missing in studio_config.json / GEMINI_API_KEY.")

        api_parts: List[Dict[str, Any]] = []
        for item in parts:
            if isinstance(item, str):
                api_parts.append({"text": item})
            else:
                encoded = _encode_image_b64(item)
                if encoded is not None:
                    mime, b64 = encoded
                    api_parts.append({"inline_data": {"mime_type": mime, "data": b64}})

        gen_cfg: Dict[str, Any] = {
            "maxOutputTokens": int((generation_config or {}).get("max_output_tokens", self.default_max_tokens)),
        }
        if self._is_gemini_35_or_newer():
            gen_cfg["thinkingConfig"] = {"thinkingLevel": self.thinking_level}
        else:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
            if generation_config and "temperature" in generation_config:
                gen_cfg["temperature"] = generation_config["temperature"]

        payload: Dict[str, Any] = {
            "contents": [{"role": "user", "parts": api_parts}],
            "generationConfig": gen_cfg,
        }
        if system_instruction:
            payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}

        resp = self._session.post(
            self.endpoint,
            params={"key": self.api_key},
            json=payload,
            timeout=self.timeout,
        )
        if resp.status_code >= 400:
            logger.error("[GEMINI HTTP %s] %s", resp.status_code, resp.text)
            resp.raise_for_status()

        data = resp.json()
        text_chunks: List[str] = []
        for cand in data.get("candidates", []):
            content = cand.get("content", {})
            for part in content.get("parts", []):
                if "text" in part:
                    text_chunks.append(part["text"])
        return ProviderResponse(text="".join(text_chunks).strip())


class OpenAICompatibleVisionProvider(VisionProvider):
    """Client for Ollama, LM Studio, llama-server.exe, and custom /v1/chat/completions VLMs."""

    def __init__(
        self,
        base_url: str = "http://localhost:11434/v1",
        model_name: str = "qwen2.5vl:7b",
        api_key: str = "not-needed",
        default_max_tokens: int = 450,
        timeout: Tuple[float, float] = (5.0, 45.0),
    ):
        self.base_url = base_url.rstrip("/")
        self.endpoint = (
            self.base_url if self.base_url.endswith("/chat/completions") else f"{self.base_url}/chat/completions"
        )
        self.model_name = model_name
        self.api_key = api_key or "not-needed"
        self.default_max_tokens = default_max_tokens
        self.timeout = timeout
        self._session = requests.Session()
        adapter = HTTPAdapter(pool_connections=4, pool_maxsize=8)
        self._session.mount("http://", adapter)
        self._session.mount("https://", adapter)

    def generate_content(
        self,
        parts: List[Any],
        system_instruction: Optional[str] = None,
        generation_config: Optional[Dict[str, Any]] = None,
    ) -> ProviderResponse:
        content_items: List[Dict[str, Any]] = []
        for item in parts:
            if isinstance(item, str):
                content_items.append({"type": "text", "text": item})
            else:
                encoded = _encode_image_b64(item)
                if encoded is not None:
                    mime, b64 = encoded
                    content_items.append(
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}
                    )

        messages: List[Dict[str, Any]] = []
        if system_instruction:
            messages.append({"role": "system", "content": system_instruction})
        messages.append({"role": "user", "content": content_items})

        max_tokens = int((generation_config or {}).get("max_output_tokens", self.default_max_tokens))
        payload: Dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if generation_config and "temperature" in generation_config:
            payload["temperature"] = generation_config["temperature"]

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        resp = self._session.post(self.endpoint, json=payload, headers=headers, timeout=self.timeout)
        if resp.status_code >= 400:
            logger.error("[OPENAI-VLM HTTP %s] %s", resp.status_code, resp.text)
            resp.raise_for_status()

        data = resp.json()
        choices = data.get("choices", [])
        text = ""
        if choices:
            msg = choices[0].get("message", {})
            text = str(msg.get("content", "")).strip()
        return ProviderResponse(text=text)


def create_vision_provider(
    config: Optional[StudioConfig] = None,
    default_max_tokens: Optional[int] = None,
) -> VisionProvider:
    cfg = config or load_studio_config()
    backend = (cfg.vision_backend or "gemini").strip().lower()

    if backend == "gemini":
        return GeminiVisionProvider(
            api_key=cfg.gemini.api_key,
            model_name=cfg.gemini.model,
            default_max_tokens=default_max_tokens or cfg.gemini.max_output_tokens,
            thinking_level=cfg.gemini.thinking_level,
        )

    base_url = cfg.openai_compatible.base_url or BACKEND_PRESET_URLS.get(backend, "http://localhost:11434/v1")
    return OpenAICompatibleVisionProvider(
        base_url=base_url,
        model_name=cfg.openai_compatible.model,
        api_key=cfg.openai_compatible.api_key,
        default_max_tokens=default_max_tokens or cfg.openai_compatible.max_tokens,
    )
