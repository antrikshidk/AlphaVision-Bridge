# AlphaVision // Bridge (MateEngine Community Mod)

Free, open-source community perception, cognition, and voice bridge mod for **MateEngine** (licensed under **GNU AGPL-3.0**).

![AlphaVision-Bridge v2.0 A-Life Nervous System Demo](alphavision_alife_demo.gif)

> **MateEngine Pro License Compliance (Section 4):**
> This repository contains **zero** MateEngine binaries, assets, decompiled code, or modified assemblies. To use the avatar bridge, you must provide your own official local installation of MateEngine. The bundled open-source patcher modifies your local `Assembly-CSharp.dll` on disk at runtime/setup (preserving `Assembly-CSharp.dll.orig` locally) solely to expose the local `:8787` bridge APIs and HUD polish hooks.

---

## Key Capabilities

- **Dual Perception Pipeline (`core/engine/perception.py` & `core/AnimeVision.py`)**:
  - `1600x900` ROI desktop screen vision with delta change triggers.
  - `640x480` CLAHE-enhanced webcam vision.
- **Vision-Language Cognition (`core/vision_provider.py` & `core/engine/brain.py`)**:
  - Supports **Gemini** (`GeminiVisionProvider`) and local **OpenAI-compatible** VLM endpoints (`OpenAICompatibleVisionProvider`), plus spontaneous contextual remarks (`BrainEngine`).
- **Neural Voice & Lip-Sync Pipeline (`core/reaction_engine.py`)**:
  - Real-time TTS via **`kokoro-onnx`** (e.g. `af_bella`) and **`edge-tts`** (e.g. `en-US-AriaNeural`).
  - Optional user-supplied RVC voice conversion weights placed locally in `voices/rvc/` (excluded from git).
  - Direct local `:8787` MateEngine driving (`/api/chat`, `/api/expression`, `/api/lipsync`).
- **One-Click MateEngine Patcher & Control Deck (`ui/launcher.py`, `ui/setup_wizard.py`, `oss_patcher/`)**:
  - **LAUNCH AVATAR** launches `MateEngineX.exe` directly from your configured `MateEngine Dir`.
  - **Verify / Apply Bridge Patch** and the first-run wizard execute `oss_patcher/patch_mateengine_dll.ps1` + `oss_patcher/AlphaChatScrollFade.cs` + `bin/dnlib.dll` on your local `MateEngineX_Data\Managed\Assembly-CSharp.dll` (keeping `Assembly-CSharp.dll.orig` as a local backup).

---

## Hardware & Privacy

- **Low-VRAM CPU-First A-Life Nervous System (`core/alife/`)**:
  - Pure-Python, **`0 GPU VRAM`** (`~0.19 ms` mean / `0.85 ms` p99 CPU tick latency) — coexists cleanly with `kokoro-onnx` and local vision/capture on a GTX 1650 4GB + Ryzen 5 5500U.
  - **Episodic Memory + Ebbinghaus Forgetting Curve (`core/alife/memory.py`)**: Salience- and emotion-weighted memories persist across weeks while low-salience trivia decays and prunes automatically; zero traces are ever stored during `private_browsing` / `privacy_muted`.
  - **Slow Internal Goals (`core/alife/goals.py`)**: Evolving companion intentions (`check_in_on_focus`, `wind_down_reminder`, `share_curiosity`, `give_space`) gently bias tone and speech thresholds across hours and defer cleanly during deep study or quiet hours.
  - Gemini acts strictly as the **vocal cortex** (`reaction_engine.py`), called only when the Attention Lobe fires `SPEAK_PROACTIVE`. Silent facial reactions (`EXPRESS_ONLY`) go straight to MateEngine `:8787` with zero LLM cost.
- **Local-Only `127.0.0.1` Bridge & Zero-Disk-Write Vision**:
  - Avatar chat, expression, and lip-sync traffic stays on `http://127.0.0.1:8787` and `http://127.0.0.1:5001`.
  - Screen/webcam frames are encoded strictly in-memory (`io.BytesIO`) — never written to disk.
- **Whole-Bridge Local OCR/PII Privacy Shield (`core/privacy_shield.py`)**:
  - **Pre-Capture Window & Process Blocklist**: Checked *before* raw `mss`/OpenCV grabs or Gemini calls. Blocks banking/payment sites & apps (`checkout`, `payment`, `razorpay`, `netbanking`, `paytm`, `upi`, `bank`, `sbi`, `hdfc`, `icici`, `axis`), password/auth tools (`bitwarden`, `1password`, `keepass`, `passwords`, `login`, `otp`), private/incognito browsers (`Incognito`, `InPrivate`, `Private Browsing`, `Tor Browser`), and local secret files (`.env`, `id_rsa`, `credentials`). Blocked ticks emit `private_browsing` / `privacy_paused` telemetry so the A-Life brain stays quiet and never treats privacy pauses as "ignored" feedback.
  - **Local PII Scrubber & Pre-Upload CPU OCR Guard**: Scrubs window titles, chat messages, and OCR text locally — Luhn-verified 13–19 digit payment cards, Indian PAN (`[A-Z]{5}[0-9]{4}[A-Z]`), 12-digit Aadhaar numbers, and sensitive labels near values (`cvv`, `otp`, `pin`, `password`, `api_key`). Runs optional local CPU OCR (`rapidocr_onnxruntime` / `pytesseract`) right before uploading frames to Gemini and triggers a rate-limited zero-LLM `"Not looking."` reaction if a secret is detected.
  - **Global Hard-Pause Hotkey (`Ctrl+Shift+P`)**: Immediately freezes screen capture, skips all Gemini API calls, and shifts the A-Life brain into quiet/idle mode until toggled back on.

---

## Prerequisites

- **Python 3.11+** ([python.org/downloads](https://www.python.org/downloads/) — check **"Add python.exe to PATH"** during install)
- **Vision Brain:** A free **Gemini API key** ([aistudio.google.com](https://aistudio.google.com/apikey)) or a local OpenAI-compatible VLM server (**Ollama** / **LM Studio**)
- **MateEngine 3.2 (SillyTavern-modded fork):** **`LazyCodingKing/MateEngine-Sillytavern`** ([`MateEngine3.2win`](https://github.com/LazyCodingKing/MateEngine-Sillytavern/releases/download/MateEngine3.2win/MateEngineWin3.2.7z), ~186 MB `.7z`)
  - The Setup Wizard (`python run.py`) **automatically downloads and extracts `MateEngineWin3.2.7z`** for you!
  - *Compatibility note:* **Vanilla GitHub MateEngine 4.0.0** and **Steam 5.1.5+** are **unsupported** because both lack the `MateEngineBridge` and `ChatRequest` classes required by the bridge patcher.
- **Companion SillyTavern Add-ons (Optional / Required if using SillyTavern):**
  - Extension: [`LazyCodingKing/Extension-MateEngine`](https://github.com/LazyCodingKing/Extension-MateEngine) → install into `SillyTavern/public/scripts/extensions/third-party/Extension-MateEngine/`
  - Server Plugin: [`LazyCodingKing/mateengine-chat-plugin`](https://github.com/LazyCodingKing/mateengine-chat-plugin) → install into `SillyTavern/plugins/`
  - Required SillyTavern `config.yaml` flags:
    ```yaml
    enableServerPlugins: true
    disableCsrfProtection: true
    whitelistMode: false
    ```
  - MateEngine listens on `http://127.0.0.1:8787` (e.g., `POST /api/custom-animation`).
- **.NET Framework 4** (`csc.exe`, preinstalled on Windows 10/11) for compiling local MateEngine helper patches
- **Privacy Hotkey:** Press **`Ctrl+Shift+P`** at any time to hard-pause capture, Gemini uploads, and A-Life ticks
- **Optional NVIDIA GPU acceleration:** Default install uses CPU `onnxruntime` so Intel/AMD systems install quickly. NVIDIA users who want CUDA acceleration can run `pip install "onnxruntime-gpu[cuda,cudnn]>=1.20.0"` inside `.venv`.

---

## Quick Start

1. **Install dependencies & configure environment:**
   ```bat
   install.bat
   ```
   *(Or run `python bootstrap.py` directly; pass `--check` to verify without installing. `bootstrap.py` automatically downloads `bin/dnlib.dll` from NuGet if missing—since `*.dll` binaries are excluded from git—or prints the exact manual URL if offline.)*
2. **Launch AlphaVision // Bridge:**
   ```bat
   python run.py
   ```
   *(Or run `.venv\Scripts\python.exe ui\launcher.py`.)*
3. **In the Launcher / Setup Wizard:**
   - Point `MateEngine Dir` to your local MateEngine installation folder (must contain `MateEngineX.exe`).
   - Run **Verify / Apply Bridge Patch** (backs up `Assembly-CSharp.dll.orig` locally).
   - Click **LAUNCH AVATAR** to start `MateEngineX.exe` and connect over `:8787`.

---

## License

- Licensed under the **GNU Affero General Public License v3.0 (AGPL-3.0)** — see [LICENSE](LICENSE).
- Third-party dependency notices are listed in [THIRD_PARTY_LICENSES.txt](THIRD_PARTY_LICENSES.txt).
- User-local models, configs, and binaries (`*.dll`, `*.exe`, `MateEngineX*`, `Assembly-CSharp.dll*`, `AlphaVisionAvatar*`, `voices/rvc/*.onnx`, `*.pth`, `studio_config.json`) are excluded from version control via `.gitignore`.
