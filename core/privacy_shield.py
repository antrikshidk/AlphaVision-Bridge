"""
core/privacy_shield.py — Whole-Bridge Local Privacy Shield
========================================================
Zero-dependency, CPU-only privacy gate executed BEFORE any screen capture
encoding (mss / OpenCV) or external Gemini API call.

Protections:
  1. Window-title & process blocklist (banking/payment, password/auth tools,
     private/incognito browsers, and local secret files).
  2. Local PII scrubber for window titles, OCR text, and clipboard snippets:
       - Luhn-verified 13-19 digit payment card numbers
       - Indian PAN ([A-Z]{5}[0-9]{4}[A-Z])
       - 12-digit Aadhaar numbers (plain or grouped 4-4-4)
       - Sensitive labels near secrets (cvv, otp, pin, password, api_key)
  3. Global hard-pause hotkey (Ctrl + Shift + P) freezing capture, LLM calls,
     and placing A-Life into quiet/idle mode until toggled back on.
"""

from __future__ import annotations

import logging
import re
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional, Tuple

logger = logging.getLogger("alphavision.privacy_shield")

# ---------------------------------------------------------------------------
# Pre-capture blocklist rules (lowercase substring match — zero regex overhead)
# ---------------------------------------------------------------------------
_BANKING_KEYWORDS: Tuple[str, ...] = (
    "checkout",
    "payment",
    "razorpay",
    "netbanking",
    "paytm",
    "upi",
    "bank",
    "sbi",
    "hdfc",
    "icici",
    "axis",
)

_AUTH_KEYWORDS: Tuple[str, ...] = (
    "bitwarden",
    "1password",
    "keepass",
    "passwords",
    "login",
    "otp",
)

_PRIVATE_BROWSER_KEYWORDS: Tuple[str, ...] = (
    "incognito",
    "inprivate",
    "private browsing",
    "private window",
    "tor browser",
)

_SECRET_FILE_KEYWORDS: Tuple[str, ...] = (
    ".env",
    "id_rsa",
    "credentials",
)

_BLOCKLIST_GROUPS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("banking_payment", _BANKING_KEYWORDS),
    ("auth_password", _AUTH_KEYWORDS),
    ("private_browsing", _PRIVATE_BROWSER_KEYWORDS),
    ("local_secret", _SECRET_FILE_KEYWORDS),
)

# ---------------------------------------------------------------------------
# PII Scrubber regex patterns
# ---------------------------------------------------------------------------
_CARD_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_PAN_RE = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
_AADHAAR_RE = re.compile(r"(?<!\d)(?<!\d[- ])(?:\d{4}[ -]?\d{4}[ -]?\d{4})(?!\d|[- ]\d)")
_SENSITIVE_LABEL_RE = re.compile(
    r"(?i)\b(cvv|cvc|otp|pin|password|passwd|pwd|api[_ -]?key|secret[_ -]?key)\b"
    r"(\s*[:=\-is]{0,4}\s*)([^\s,;\"']{3,64})"
)


def passes_luhn(digits: str) -> bool:
    """Return True iff the numeric string passes the Luhn mod-10 checksum."""
    if not digits.isdigit() or not (13 <= len(digits) <= 19):
        return False
    total = 0
    alt = False
    for ch in reversed(digits):
        n = ord(ch) - 48
        if alt:
            n *= 2
            if n > 9:
                n -= 9
        total += n
        alt = not alt
    return (total % 10) == 0


def _scrub_card(match: re.Match[str]) -> str:
    raw = match.group(0)
    digits = re.sub(r"[ -]", "", raw)
    if passes_luhn(digits):
        return "[REDACTED_CARD]"
    return raw


def scrub_pii(text: str) -> str:
    """Scrub Luhn card numbers, PAN, Aadhaar, and sensitive key/label values locally."""
    if not text:
        return ""
    out = _SENSITIVE_LABEL_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", text)
    out = _CARD_CANDIDATE_RE.sub(_scrub_card, out)
    out = _PAN_RE.sub("[REDACTED_PAN]", out)
    out = _AADHAAR_RE.sub("[REDACTED_AADHAAR]", out)
    return out


@dataclass(frozen=True)
class PrivacyCheckResult:
    """Decision returned by the pre-capture / pre-LLM privacy gate."""

    blocked: bool
    reason: str
    rule_group: str
    app_category: str
    telemetry_event: str


def check_window_privacy(
    window_title: str = "",
    process_name: str = "",
    *,
    hard_paused: bool = False,
) -> PrivacyCheckResult:
    """
    Zero-overhead pre-capture check evaluated before mss/OpenCV encodes frames
    or Gemini is called.
    """
    if hard_paused:
        return PrivacyCheckResult(
            blocked=True,
            reason="hard_pause_hotkey",
            rule_group="hard_pause",
            app_category="private_browsing",
            telemetry_event="privacy_paused",
        )

    haystack = f"{window_title or ''} {process_name or ''}".lower()
    if haystack.strip():
        for group_name, keywords in _BLOCKLIST_GROUPS:
            for kw in keywords:
                if kw in haystack:
                    return PrivacyCheckResult(
                        blocked=True,
                        reason=f"matched:{kw}",
                        rule_group=group_name,
                        app_category="private_browsing",
                        telemetry_event="private_browsing",
                    )

    return PrivacyCheckResult(
        blocked=False,
        reason="ok",
        rule_group="none",
        app_category="",
        telemetry_event="",
    )


def get_foreground_process_name() -> str:
    """Best-effort active window executable name on Windows (returns '' off-Windows)."""
    if sys.platform != "win32":
        return ""
    try:
        import ctypes
        import win32gui  # type: ignore

        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = ctypes.c_ulong(0)
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == 0:
            return ""
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = ctypes.c_ulong(512)
            ok = ctypes.windll.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
            if ok and buf.value:
                return buf.value.replace("\\", "/").rsplit("/", 1)[-1]
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return ""
    return ""


class PrivacyShield:
    """
    Thread-safe whole-bridge privacy controller combining:
      - Pre-capture window/process blocklist
      - Local PII scrubbing
      - Global Ctrl + Shift + P hard-pause hotkey toggle
    """

    def __init__(self, *, on_pause_change: Optional[Callable[[bool], None]] = None):
        self._lock = threading.Lock()
        self._hard_paused = False
        self._on_pause_change = on_pause_change
        self._stop_hotkey = threading.Event()
        self._hotkey_thread: Optional[threading.Thread] = None

    @property
    def is_paused(self) -> bool:
        with self._lock:
            return self._hard_paused

    def set_paused(self, paused: bool) -> bool:
        paused_bool = bool(paused)
        changed = False
        with self._lock:
            if self._hard_paused != paused_bool:
                self._hard_paused = paused_bool
                changed = True
        if changed:
            logger.info("[PRIVACY SHIELD] Hard-pause %s (Ctrl+Shift+P).", "ENABLED" if paused_bool else "DISABLED")
            if self._on_pause_change is not None:
                try:
                    self._on_pause_change(paused_bool)
                except Exception as exc:
                    logger.debug("[PRIVACY SHIELD] on_pause_change callback error: %s", exc)
        return paused_bool

    def toggle_pause(self) -> bool:
        with self._lock:
            new_state = not self._hard_paused
            self._hard_paused = new_state
        logger.info("[PRIVACY SHIELD] Hard-pause toggled -> %s.", "PAUSED" if new_state else "ACTIVE")
        if self._on_pause_change is not None:
            try:
                self._on_pause_change(new_state)
            except Exception as exc:
                logger.debug("[PRIVACY SHIELD] on_pause_change callback error: %s", exc)
        return new_state

    def check(self, window_title: str = "", process_name: str = "") -> PrivacyCheckResult:
        return check_window_privacy(
            window_title=window_title,
            process_name=process_name,
            hard_paused=self.is_paused,
        )

    def scrub_text(self, text: str) -> str:
        return scrub_pii(text)

    def start_hotkey_listener(self, poll_interval_sec: float = 0.08) -> bool:
        """Start lightweight Windows Ctrl+Shift+P polling listener (no-op off Windows)."""
        if sys.platform != "win32":
            return False
        if self._hotkey_thread is not None and self._hotkey_thread.is_alive():
            return True
        self._stop_hotkey.clear()
        self._hotkey_thread = threading.Thread(
            target=self._hotkey_loop,
            args=(max(0.03, float(poll_interval_sec)),),
            daemon=True,
            name="AlphaVisionPrivacyHotkey",
        )
        self._hotkey_thread.start()
        return True

    def stop_hotkey_listener(self) -> None:
        self._stop_hotkey.set()
        if self._hotkey_thread is not None and self._hotkey_thread.is_alive():
            self._hotkey_thread.join(timeout=1.0)

    def _hotkey_loop(self, poll_interval_sec: float) -> None:
        import ctypes

        VK_CONTROL = 0x11
        VK_SHIFT = 0x10
        VK_P = 0x50
        user32 = ctypes.windll.user32
        was_down = False
        while not self._stop_hotkey.is_set():
            ctrl = (user32.GetAsyncKeyState(VK_CONTROL) & 0x8000) != 0
            shift = (user32.GetAsyncKeyState(VK_SHIFT) & 0x8000) != 0
            key_p = (user32.GetAsyncKeyState(VK_P) & 0x8000) != 0
            combo = ctrl and shift and key_p
            if combo and not was_down:
                self.toggle_pause()
            was_down = combo
            time.sleep(poll_interval_sec)


_OCR_SECRET_KEYWORDS: Tuple[str, ...] = (
    "otp",
    "cvv",
    "password",
    "api_key",
    "upi",
    "netbanking",
    "card number",
    "secret",
)

_OCR_UNAVAILABLE_WARNED = False
_OCR_ENGINE: Any = None
_OCR_ENGINE_KIND: str = ""
_PRIVACY_REACTION_LOCK = threading.Lock()
_LAST_PRIVACY_REACTION_TS: float = 0.0


def _decode_and_downscale_image(image_input: Any, max_width: int = 960) -> Any:
    """Decode JPEG bytes or accept a BGR ndarray and cap width at max_width on CPU."""
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except Exception:
        return None

    img = None
    if isinstance(image_input, (bytes, bytearray)):
        arr = np.frombuffer(image_input, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    else:
        img = image_input

    if img is None or getattr(img, "size", 0) == 0:
        return None

    h, w = img.shape[:2]
    if w > max_width and w > 0:
        scale = max_width / float(w)
        img = cv2.resize(img, (max_width, max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
    return img


def _run_local_ocr_text(img_bgr: Any) -> Optional[str]:
    """Run rapidocr_onnxruntime if installed, else pytesseract; return None if unavailable."""
    global _OCR_UNAVAILABLE_WARNED, _OCR_ENGINE, _OCR_ENGINE_KIND

    if _OCR_ENGINE_KIND == "none":
        return None

    if _OCR_ENGINE is None:
        try:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore

            _OCR_ENGINE = RapidOCR()
            _OCR_ENGINE_KIND = "rapidocr"
        except Exception:
            try:
                import pytesseract  # type: ignore

                _OCR_ENGINE = pytesseract
                _OCR_ENGINE_KIND = "tesseract"
            except Exception:
                _OCR_ENGINE_KIND = "none"
                if not _OCR_UNAVAILABLE_WARNED:
                    logger.warning(
                        "[PRIVACY OCR] Neither rapidocr_onnxruntime nor pytesseract is installed; "
                        "pre-upload OCR image guard disabled (window blocklist + PII scrubber still active)."
                    )
                    _OCR_UNAVAILABLE_WARNED = True
                return None

    try:
        if _OCR_ENGINE_KIND == "rapidocr":
            result, _ = _OCR_ENGINE(img_bgr)
            if not result:
                return ""
            return " ".join(str(item[1]) for item in result if len(item) >= 2)
        if _OCR_ENGINE_KIND == "tesseract":
            import cv2  # type: ignore

            rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
            return str(_OCR_ENGINE.image_to_string(rgb) or "")
    except Exception as exc:
        logger.debug("[PRIVACY OCR] Local OCR pass failed: %s", exc)
        return ""
    return ""


def scan_image_for_secrets(bgr_or_jpeg: Any, *, max_width: int = 960) -> Tuple[bool, str]:
    """
    Lightweight CPU-only pre-upload OCR guard executed ONLY right before sending
    a frame to Gemini (never inside the 650ms SensorCacheWorker loop).

    Returns (blocked: bool, reason: str).
    """
    if bgr_or_jpeg is None:
        return False, "empty"

    img = _decode_and_downscale_image(bgr_or_jpeg, max_width=max_width)
    if img is None:
        return False, "decode_skipped"

    extracted = _run_local_ocr_text(img)
    if extracted is None:
        return False, "ocr_unavailable"
    if not extracted.strip():
        return False, "ok"

    low = extracted.lower()
    for kw in _OCR_SECRET_KEYWORDS:
        if kw in low:
            return True, f"ocr_keyword:{kw}"

    scrubbed = scrub_pii(extracted)
    if scrubbed != extracted:
        return True, "ocr_pii_detected"

    return False, "ok"


def maybe_dispatch_privacy_reaction(reaction_engine: Any, *, cooldown_sec: float = 30.0) -> bool:
    """
    Send a zero-LLM shy/averted reaction ('Not looking.') to MateEngine :8787
    when OCR blocks a frame upload, rate-limited to once per `cooldown_sec`.
    """
    global _LAST_PRIVACY_REACTION_TS
    if reaction_engine is None:
        return False
    now = time.monotonic()
    with _PRIVACY_REACTION_LOCK:
        if (now - _LAST_PRIVACY_REACTION_TS) < cooldown_sec:
            return False
        _LAST_PRIVACY_REACTION_TS = now
    try:
        reaction_engine.process_reply("[[EXPR: blush]] Not looking.", speak=True)
        return True
    except Exception as exc:
        logger.debug("[PRIVACY OCR] Failed to dispatch privacy reaction: %s", exc)
        return False


# Shared process-wide shield instance used across perception, brain, and reaction_engine
_GLOBAL_SHIELD = PrivacyShield()


def get_privacy_shield() -> PrivacyShield:
    """Return the process-wide PrivacyShield singleton."""
    return _GLOBAL_SHIELD
