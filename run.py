"""
run.py — Unified launcher entrypoint for AlphaVision-Bridge (MateEngine Community Mod).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _resolve_python() -> Path:
    venv_py = ROOT / ".venv" / "Scripts" / "python.exe" if sys.platform == "win32" else ROOT / ".venv" / "bin" / "python"
    return venv_py if venv_py.exists() else Path(sys.executable)


def main() -> int:
    parser = argparse.ArgumentParser(description="Launch AlphaVision-Bridge (MateEngine Community Mod).")
    parser.add_argument("--bridge-only", action="store_true", help="Run the headless Flask :5001 bridge (core/AnimeVision.py) without the GUI.")
    parser.add_argument("--check", action="store_true", help="Verify entrypoints and exit without launching UI/server.")
    args = parser.parse_args()

    py_exe = _resolve_python()
    target = (ROOT / "core" / "AnimeVision.py") if args.bridge_only else (ROOT / "ui" / "launcher.py")
    if not target.exists():
        print(f"[ERROR] Missing entrypoint target: {target}", file=sys.stderr)
        return 1

    if args.check:
        print(f"[CHECK] Python={py_exe} | Target={target}")
        return 0

    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT), str(ROOT / "core")])
    cwd = str(ROOT / "core") if args.bridge_only else str(ROOT)
    return subprocess.call([str(py_exe), str(target)], cwd=cwd, env=env)


if __name__ == "__main__":
    raise SystemExit(main())
