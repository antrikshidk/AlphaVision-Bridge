"""
bootstrap.py — Environment bootstrapper for AlphaVision-Bridge (MateEngine Community Mod).
Creates `.venv` if absent, installs `requirements.txt`, and verifies MateEngine patcher assets.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _venv_python() -> Path:
    if sys.platform == "win32":
        return ROOT / ".venv" / "Scripts" / "python.exe"
    return ROOT / ".venv" / "bin" / "python"


def verify_layout() -> bool:
    required = [
        ROOT / "requirements.txt",
        ROOT / "core" / "requirements.txt",
        ROOT / "core" / "AnimeVision.py",
        ROOT / "ui" / "launcher.py",
        ROOT / "oss_patcher" / "patch_mateengine_dll.ps1",
        ROOT / "oss_patcher" / "AlphaChatScrollFade.cs",
        ROOT / "oss_patcher" / "AlphaSpontaneousToggle.cs",
        ROOT / "bin" / "dnlib.dll",
    ]
    missing = [p for p in required if not p.exists()]
    if missing:
        for p in missing:
            print(f"[MISSING] {p}", file=sys.stderr)
        return False
    print("[OK] All AlphaVision-Bridge core, UI, and oss_patcher files present.")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Bootstrap AlphaVision-Bridge virtual environment.")
    parser.add_argument("--check", action="store_true", help="Verify repo layout and Python environment without installing.")
    args = parser.parse_args()

    if sys.version_info < (3, 11):
        print(f"[ERROR] Python 3.11+ is required (found {sys.version.split()[0]}).", file=sys.stderr)
        return 1

    if not verify_layout():
        return 1

    venv_py = _venv_python()
    if args.check:
        status = "ready" if venv_py.exists() else "missing (.venv not yet created)"
        print(f"[CHECK] .venv Python: {venv_py} ({status})")
        return 0

    if not venv_py.exists():
        print(f"[BOOTSTRAP] Creating virtual environment at {ROOT / '.venv'}...")
        subprocess.check_call([sys.executable, "-m", "venv", str(ROOT / ".venv")])

    print("[BOOTSTRAP] Installing/updating dependencies from requirements.txt...")
    subprocess.check_call([str(venv_py), "-m", "pip", "install", "--upgrade", "pip"])
    subprocess.check_call([str(venv_py), "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")])
    print("[DONE] AlphaVision-Bridge environment is ready. Run `python run.py` to launch.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
