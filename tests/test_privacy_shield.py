"""
tests/test_privacy_shield.py — Unit Tests for Whole-Bridge Local Privacy Shield
===============================================================================
Covers:
  1. Pre-capture window-title & process blocklist (banking, auth, private, secrets)
  2. Luhn-verified payment card scrubber (valid redacted, invalid untouched)
  3. Indian PAN & 12-digit Aadhaar scrubber
  4. Sensitive labels near digits/values (cvv, otp, pin, password, api_key)
  5. Hard-pause toggle (Ctrl+Shift+P state controller)
  6. ReactionEngine + ALifeOrchestrator privacy gate (blocks LLM & screenshots)

Usage:
    python tests/test_privacy_shield.py
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

STUDIO_ROOT = Path(__file__).resolve().parent.parent
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from core.alife import ALifeOrchestrator, TelemetryEvent
import core.privacy_shield as ps_mod
from core.privacy_shield import (
    PrivacyShield,
    check_window_privacy,
    maybe_dispatch_privacy_reaction,
    passes_luhn,
    scan_image_for_secrets,
    scrub_pii,
)
from core.reaction_engine import ReactionEngine, SilentTTSProvider


class TestPrivacyShield(unittest.TestCase):
    def test_blocklist_banking_and_payment(self) -> None:
        for title in (
            "Razorpay Checkout - Chrome",
            "HDFC NetBanking Portal",
            "Paytm UPI Payment",
            "SBI Online Bank",
            "ICICI Bank Login",
            "Axis Bank Dashboard",
        ):
            res = check_window_privacy(window_title=title)
            self.assertTrue(res.blocked, f"Expected block for {title!r}")
            self.assertEqual(res.app_category, "private_browsing")
            self.assertEqual(res.telemetry_event, "private_browsing")

    def test_blocklist_auth_private_and_secrets(self) -> None:
        cases = [
            ("Vault", "Bitwarden.exe"),
            ("1Password - Unlocked", ""),
            ("KeePassXC", "keepassxc.exe"),
            ("Saved Passwords", "chrome.exe"),
            ("Enter OTP verification", ""),
            ("Google Chrome - Incognito", "chrome.exe"),
            ("Microsoft Edge - InPrivate", "msedge.exe"),
            ("Private Browsing", "firefox.exe"),
            (".env - Visual Studio Code", "Code.exe"),
            ("id_rsa - Notepad", "notepad.exe"),
            ("credentials.json - VSCode", "Code.exe"),
        ]
        for title, proc in cases:
            res = check_window_privacy(window_title=title, process_name=proc)
            self.assertTrue(res.blocked, f"Expected block for ({title!r}, {proc!r})")

    def test_normal_windows_allowed(self) -> None:
        for title, proc in [
            ("orchestrator.py - AlphaVision-Studio - Visual Studio Code", "Code.exe"),
            ("Physics Mechanics Lecture - YouTube", "chrome.exe"),
            ("calculus.pdf - SumatraPDF", "SumatraPDF.exe"),
        ]:
            res = check_window_privacy(window_title=title, process_name=proc)
            self.assertFalse(res.blocked, f"Unexpected block for ({title!r}, {proc!r})")

    def test_luhn_and_card_scrubber(self) -> None:
        # Standard Luhn-valid test card numbers
        self.assertTrue(passes_luhn("4111111111111111"))
        self.assertTrue(passes_luhn("4242424242424242"))
        self.assertFalse(passes_luhn("4111111111111112"))
        self.assertFalse(passes_luhn("1234567890"))

        scrubbed = scrub_pii("Card 4242 4242 4242 4242 and bad 4111-1111-1111-1112")
        self.assertIn("[REDACTED_CARD]", scrubbed)
        self.assertNotIn("4242 4242 4242 4242", scrubbed)
        self.assertIn("4111-1111-1111-1112", scrubbed)

    def test_pan_and_aadhaar_scrubber(self) -> None:
        sample = "PAN ABCDE1234F and Aadhaar 2345 6789 0123 and compact 987654321098"
        out = scrub_pii(sample)
        self.assertIn("[REDACTED_PAN]", out)
        self.assertNotIn("ABCDE1234F", out)
        self.assertEqual(out.count("[REDACTED_AADHAAR]"), 2)
        self.assertNotIn("2345 6789 0123", out)
        self.assertNotIn("987654321098", out)

    def test_sensitive_label_scrubber(self) -> None:
        sample = "cvv: 482, otp=918273, pin 4321, password=mySecretValue99, api_key: sk-1234567890abcdef"
        out = scrub_pii(sample)
        for secret in ("482", "918273", "4321", "mySecretValue99", "sk-1234567890abcdef"):
            self.assertNotIn(secret, out, f"Secret leaked in scrubbed output: {out!r}")
        self.assertGreaterEqual(out.count("[REDACTED]"), 5)

    def test_hard_pause_toggle(self) -> None:
        events = []
        shield = PrivacyShield(on_pause_change=lambda state: events.append(state))
        self.assertFalse(shield.is_paused)
        self.assertFalse(shield.check("orchestrator.py - VSCode").blocked)

        shield.toggle_pause()
        self.assertTrue(shield.is_paused)
        res = shield.check("orchestrator.py - VSCode")
        self.assertTrue(res.blocked)
        self.assertEqual(res.telemetry_event, "privacy_paused")

        shield.toggle_pause()
        self.assertFalse(shield.is_paused)
        self.assertEqual(events, [True, False])

    def test_reaction_engine_alife_privacy_gate(self) -> None:
        engine = ReactionEngine(tts_provider=SilentTTSProvider(), lipsync_enabled=False)
        org = ALifeOrchestrator(persistence_path=None)
        engine.attach_alife(org)
        try:
            packet = engine.evaluate_alife_tick(
                TelemetryEvent(activity_tag="coding", app_category="coding", idle_seconds=2.0),
                now=1797789000.0,
                window_title="Razorpay Checkout - Chrome",
                process_name="chrome.exe",
            )
            self.assertIsNotNone(packet)
            assert packet is not None
            self.assertTrue(packet["privacy_muted"])
            self.assertFalse(packet["allow_screenshots"])
            self.assertFalse(packet["should_call_llm"])
            self.assertEqual(packet["action"], "SILENT_OBSERVE")
        finally:
            engine.stop()

    def test_scan_image_for_secrets_mocked_ocr(self) -> None:
        # 1. Secret keyword detected in OCR text -> blocked
        with patch.object(ps_mod, "_decode_and_downscale_image", return_value=object()), patch.object(
            ps_mod, "_run_local_ocr_text", return_value="Your one-time OTP is 492817"
        ):
            blocked, reason = scan_image_for_secrets(b"fakejpeg")
            self.assertTrue(blocked)
            self.assertEqual(reason, "ocr_keyword:otp")

        # 2. Luhn card number detected in OCR text -> blocked
        with patch.object(ps_mod, "_decode_and_downscale_image", return_value=object()), patch.object(
            ps_mod, "_run_local_ocr_text", return_value="Total Rs 999  4242 4242 4242 4242"
        ):
            blocked, reason = scan_image_for_secrets(b"fakejpeg")
            self.assertTrue(blocked)
            self.assertEqual(reason, "ocr_pii_detected")

        # 3. Clean coding window OCR text -> allowed (spontaneous thoughts stay unblocked)
        with patch.object(ps_mod, "_decode_and_downscale_image", return_value=object()), patch.object(
            ps_mod, "_run_local_ocr_text", return_value="def compute_homeostasis(dt_sec: float): return dt_sec"
        ):
            blocked, reason = scan_image_for_secrets(b"fakejpeg")
            self.assertFalse(blocked)
            self.assertEqual(reason, "ok")

    def test_privacy_reaction_rate_limited(self) -> None:
        calls = []

        class _FakeEngine:
            def process_reply(self, raw_text: str, speak: bool = True):
                calls.append((raw_text, speak))

        ps_mod._LAST_PRIVACY_REACTION_TS = 0.0
        fake = _FakeEngine()
        self.assertTrue(maybe_dispatch_privacy_reaction(fake, cooldown_sec=30.0))
        self.assertFalse(maybe_dispatch_privacy_reaction(fake, cooldown_sec=30.0))
        self.assertEqual(len(calls), 1)
        self.assertIn("Not looking.", calls[0][0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
