from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Optional

SRC_DIR = Path(__file__).resolve().parent
ROOT = SRC_DIR.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

KOKORO_FILES = {
    "kokoro-v1.0.onnx": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx",
    "voices-v1.0.bin": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin",
}


def download_with_retry(url: str, dest: Path, retries: int = 3) -> bool:
    if dest.exists() and dest.stat().st_size > 1024:
        print(f"[VOICES] {dest.name} already exists. Skipping.")
        return True
    dest.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(1, retries + 1):
        try:
            print(f"[VOICES] Downloading {dest.name} (attempt {attempt}/{retries})...")
            tmp = dest.with_suffix(dest.suffix + ".part")

            def _progress(block_num: int, block_size: int, total_size: int):
                if total_size > 0:
                    pct = min(100.0, (block_num * block_size * 100.0) / total_size)
                    print(f"\r  -> {pct:5.1f}%", end="", flush=True)

            urllib.request.urlretrieve(url, str(tmp), reporthook=_progress)
            print()
            tmp.replace(dest)
            return True
        except Exception as exc:
            print(f"\n[VOICES WARN] Download failed: {exc}")
            time.sleep(1.5)
    return False


def scan_mateengine_dir() -> Optional[Path]:
    candidates = [
        Path(r"C:\Program Files (x86)\Steam\steamapps\common"),
        Path(r"C:\Program Files\Steam\steamapps\common"),
        Path("C:/"),
        Path("D:/"),
        Path("E:/"),
        Path.home() / "Desktop",
        ROOT.parent,
    ]
    for base in candidates:
        if not base.exists():
            continue
        for exe_name in ("MateEngineX.exe", "MateEngine.exe"):
            direct = base / exe_name
            if direct.exists():
                return base
            try:
                for sub in base.glob("MateEngine*"):
                    if sub.is_dir() and (sub / exe_name).exists():
                        return sub
            except OSError:
                continue
    return None


def prompt_mateengine_dir() -> Optional[Path]:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        chosen = filedialog.askdirectory(title="Select your MateEngine folder (containing MateEngineX.exe)")
        root.destroy()
        return Path(chosen) if chosen else None
    except Exception:
        return None


def scan_sillytavern_dir() -> Optional[Path]:
    for base in (ROOT.parent, Path("C:/"), Path("D:/"), Path.home() / "Desktop"):
        if not base.exists():
            continue
        for pat in ("SillyTavern", "SillyTavern-Launcher/SillyTavern"):
            cand = base / pat
            if (cand / "server.js").exists():
                return cand
    return None


def install_sillytavern_extension(st_dir: Path):
    src_ext = SRC_DIR / "extensions" / "Extension-MateEngine"
    if not src_ext.exists():
        return
    dst_ext = st_dir / "public" / "scripts" / "extensions" / "third-party" / "Extension-MateEngine"
    dst_ext.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src_ext, dst_ext, dirs_exist_ok=True)
    print(f"[SILLYTAVERN] Installed Extension-MateEngine to {dst_ext}")


def create_desktop_shortcut():
    pythonw = ROOT / ".runtime" / "python" / "pythonw.exe"
    if not pythonw.exists():
        pythonw = Path(sys.executable).with_name("pythonw.exe")
    run_py = SRC_DIR / "run.py"
    ps = (
        f"$w = New-Object -ComObject WScript.Shell; "
        f"$s = $w.CreateShortcut(\"$env:USERPROFILE\\Desktop\\Launch AlphaVision.lnk\"); "
        f"$s.TargetPath = '{pythonw}'; "
        f"$s.Arguments = '\"{run_py}\"'; "
        f"$s.WorkingDirectory = '{ROOT}'; "
        f"$s.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    print("[SHORTCUT] Created 'Launch AlphaVision.lnk' on Desktop.")


def main():
    parser = argparse.ArgumentParser(description="AlphaVision-Bridge 1-Click Bootstrap")
    parser.add_argument("--dry-run", action="store_true", help="Verify paths and logic without downloading or launching")
    args = parser.parse_args()

    print("[BOOTSTRAP] Starting AlphaVision-Bridge setup...")
    if not args.dry_run:
        voices_dir = ROOT / "voices" / "kokoro"
        for fname, url in KOKORO_FILES.items():
            download_with_retry(url, voices_dir / fname)

    me_dir = scan_mateengine_dir()
    if me_dir is None and not args.dry_run:
        me_dir = prompt_mateengine_dir()
    print(f"[BOOTSTRAP] MateEngine Dir: {me_dir or 'Not detected (configure in Setup Wizard)'}")

    st_dir = scan_sillytavern_dir()
    print(f"[BOOTSTRAP] SillyTavern Dir: {st_dir or 'Not detected (optional)'}")

    if args.dry_run:
        print("[BOOTSTRAP] Dry-run complete.")
        return

    if st_dir is not None:
        install_sillytavern_extension(st_dir)

    patcher = SRC_DIR / "unity_bridge_mod" / "patch_mateengine_dll.ps1"
    if me_dir is not None and patcher.exists():
        print("[BOOTSTRAP] Applying MateEngine Unity bridge patch...")
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(patcher), "-MateEngineDir", str(me_dir)],
            check=False,
        )

    create_desktop_shortcut()

    python_exe = ROOT / ".runtime" / "python" / "python.exe"
    if not python_exe.exists():
        python_exe = Path(sys.executable)
    print("[BOOTSTRAP] Launching src/run.py...")
    subprocess.Popen([str(python_exe), str(SRC_DIR / "run.py")], cwd=str(ROOT))


if __name__ == "__main__":
    main()
