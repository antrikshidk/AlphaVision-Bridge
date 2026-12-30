"""
bootstrap.py — Environment bootstrapper for AlphaVision-Bridge (MateEngine Community Mod).
Creates `.venv` if absent, installs `requirements.txt`, and verifies MateEngine patcher assets.
"""
from __future__ import annotations

import argparse
import io
import os
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DNLIB_NUGET_URL = "https://www.nuget.org/api/v2/package/dnlib/4.4.0"


def _ensure_dnlib(target: Path) -> bool:
    """Auto-download dnlib.dll from official NuGet package if missing locally."""
    if target.exists():
        return True
    print(f"[BOOTSTRAP] bin/dnlib.dll missing — downloading from NuGet ({DNLIB_NUGET_URL})...")
    try:
        req = urllib.request.Request(DNLIB_NUGET_URL, headers={"User-Agent": "AlphaVision-Bridge-Bootstrap/2.0"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            pkg_bytes = resp.read()
        with zipfile.ZipFile(io.BytesIO(pkg_bytes)) as zf:
            candidate = next(
                (n for n in zf.namelist() if n.lower().endswith("lib/net45/dnlib.dll") or n.lower().endswith("/dnlib.dll")),
                None,
            )
            if not candidate:
                raise RuntimeError("dnlib.dll not found inside NuGet package.")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(candidate))
        print(f"[OK] Saved {target}")
        return True
    except Exception as exc:
        print(
            f"[MISSING] {target} (auto-download failed: {exc})\n"
            f"          Download manually from: {DNLIB_NUGET_URL}\n"
            f"          Extract lib/net45/dnlib.dll and place it at: {target}",
            file=sys.stderr,
        )
        return False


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
    ]
    missing = [p for p in required if not p.exists()]
    if missing:
        for p in missing:
            print(f"[MISSING] {p}", file=sys.stderr)
        return False
    dnlib_target = ROOT / "bin" / "dnlib.dll"
    if not dnlib_target.exists() and not _ensure_dnlib(dnlib_target):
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
