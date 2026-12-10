<div align="center">

<img alt="AlphaVision Bridge" src="assets/social_preview.png" width="100%">

<br>

[![CI](https://github.com/antrikshidk/AlphaVision-Bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/antrikshidk/AlphaVision-Bridge/actions/workflows/ci.yml)
[![Tests](https://github.com/antrikshidk/AlphaVision-Bridge/actions/workflows/tests.yml/badge.svg)](https://github.com/antrikshidk/AlphaVision-Bridge/actions/workflows/tests.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-00f0ff?style=flat-square&logo=python&logoColor=white&labelColor=0d1117)](https://www.python.org/)
[![Gemini & Local VLM](https://img.shields.io/badge/Vision-Gemini%20%7C%20Ollama%20%7C%20llama.cpp-bc8cff?style=flat-square&labelColor=0d1117)](https://ai.google.dev/)
[![MateEngine](https://img.shields.io/badge/MateEngine-VRM%20Avatar-3fffa8?style=flat-square&labelColor=0d1117)](unity_bridge_mod/)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-facc15?style=flat-square&labelColor=0d1117)](LICENSE)

**1-Click Multimodal Desktop Companion: Live Screen & Webcam Vision + Neural TTS + MateEngine VRM Avatar.**

</div>

---

## Highlights

- **Live Screen & Webcam Perception:** Streams sharp screen (`1600×900`), cursor ROI crops (`768×512`), and low-light webcam frames (`640×480`) in memory with zero disk writes.
- **Cloud or 100% Local Vision Brain:** Switch seamlessly between **Google Gemini** and local OpenAI-compatible VLMs (**Ollama**, **LM Studio**, **llama-server**).
- **Neural Voice + Avatar Expressions:** Built-in **Edge Neural TTS** & **Kokoro ONNX** (with optional **RVC Voice Skin**), expression triggers (`[[EXPR: smug]]`), and a **PySide6 Control Deck + Setup Wizard**.

---

## 2-Step Quickstart (No Python or Git Required)

1. **Download ZIP** from Releases (or clone this repo) and extract it anywhere.
2. **Double-click `install.bat`** — it automatically:
   - Downloads an isolated embedded Python `3.11.9` runtime into `.runtime\python\` and installs all dependencies.
   - Downloads **Kokoro ONNX** voice files into `voices\kokoro\`.
   - Auto-detects `MateEngineX.exe` (and optional SillyTavern), patches the Unity bridge DLL, creates a **Launch AlphaVision** Desktop shortcut, and opens the **3-Step Setup Wizard**.

> After first-time setup, double-click **Launch AlphaVision** on your Desktop (or run `run.py`).

---

## Vision Backend Comparison

| Feature | Google Gemini (Cloud) | Ollama / llama-server (100% Local) |
| :--- | :--- | :--- |
| **Privacy** | Frames sent to Gemini API | **100% offline** on your GPU |
| **Setup** | Paste API key & click **Test Key** | Auto-detected on `:11434` / `:8080` |
| **Recommended Model** | `gemini-3.5-flash-lite` | `qwen2.5vl:7b` / `gemma-3` / `llava` |
| **Cost** | Free tier / pay-per-token | Free |

---

## Hardware Requirements

- **OS:** Windows 10 / 11 (64-bit)
- **GPU (Local VLM):** 4 GB+ VRAM tested (e.g. GTX 1650 / RTX 3050+ with quantized VLMs); **Cloud Gemini mode runs on any CPU/iGPU**.
- **RAM:** 8 GB+ recommended.

---

## License

Released under the **GNU Affero General Public License v3.0 ([AGPL-3.0](LICENSE))**.
