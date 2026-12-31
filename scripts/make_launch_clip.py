"""
scripts/make_launch_clip.py — Edit AlphaVision-Bridge recording into launch clip
==============================================================================
Produces:
  - alphavision_alife_demo.mp4  (1920x1080, 30fps, libx264, yuv420p, crf 20, <10 MB)
  - alphavision_alife_demo.gif  (720px wide, 15fps, palettegen/paletteuse)

Usage:
    python scripts/make_launch_clip.py <path-to-source-video.mp4>
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

STUDIO_ROOT = Path(__file__).resolve().parent.parent
OUT_MP4 = STUDIO_ROOT / "alphavision_alife_demo.mp4"
OUT_GIF = STUDIO_ROOT / "alphavision_alife_demo.gif"
FONT_PATH = "C\\:/Windows/Fonts/consola.ttf"

# Trimmed straight to the live A-Life interaction & cortisol spike (18.0s total)
CLIP_START = 61.0
CLIP_DURATION = 18.0


def _has_audio(src: Path) -> bool:
    cmd = [
        "ffprobe", "-v", "error", "-select_streams", "a",
        "-show_entries", "stream=codec_type", "-of", "json", str(src),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    try:
        data = json.loads(res.stdout or "{}")
        return bool(data.get("streams"))
    except json.JSONDecodeError:
        return False


def _esc_drawtext(text: str) -> str:
    return text.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def build_clip(source: Path) -> int:
    if not source.exists():
        print(f"[ERROR] Source video not found: {source}", file=sys.stderr)
        return 1

    has_audio = _has_audio(source)
    t_open = _esc_drawtext("AlphaVision-Bridge v2.0 — CPU-only A-Life Nervous System")
    t_spike = _esc_drawtext("cortisol ↑ 63% · chat_dismissed · 899s cooldown")
    t_end = _esc_drawtext("0 GPU VRAM · 0.19ms CPU tick · github.com/antrikshidk/AlphaVision-Bridge")

    # 1080p Lanczos upscale + clean minimal monospace overlays + gentle 0.5s fade-out
    vf = ",".join([
        "scale=1920:1080:flags=lanczos",
        "fps=30",
        # Opening 1.5s title pill (bottom-left)
        (
            f"drawtext=fontfile='{FONT_PATH}':text='{t_open}'"
            ":x=48:y=h-96:fontsize=28:fontcolor=#e5e9f0"
            ":box=1:boxcolor=#090b10@0.82:boxborderw=14"
            ":enable='between(t,0.0,1.5)'"
        ),
        # Spike highlight callout pill (top-right, synced with the cortisol jump)
        (
            f"drawtext=fontfile='{FONT_PATH}':text='{t_spike}':expansion=none"
            ":x=w-tw-48:y=84:fontsize=26:fontcolor=#fb7185"
            ":box=1:boxcolor=#2b0b1a@0.88:boxborderw=14"
            ":enable='between(t,6.2,11.8)'"
        ),
        # Ending 1.5s card overlay (bottom-center)
        (
            f"drawtext=fontfile='{FONT_PATH}':text='{t_end}'"
            ":x=(w-tw)/2:y=(h-th)/2:fontsize=30:fontcolor=#00e5ff"
            ":box=1:boxcolor=#090b10@0.92:boxborderw=22"
            ":enable='between(t,16.5,18.0)'"
        ),
        "fade=t=in:st=0:d=0.25",
        "fade=t=out:st=17.5:d=0.50",
        "format=yuv420p",
    ])

    mp4_cmd = [
        "ffmpeg", "-y",
        "-ss", f"{CLIP_START:.2f}",
        "-t", f"{CLIP_DURATION:.2f}",
        "-i", str(source),
        "-vf", vf,
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
    ]
    if has_audio:
        mp4_cmd += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "128k"]
    else:
        mp4_cmd += ["-an"]
    mp4_cmd.append(str(OUT_MP4))

    print("[FFMPEG] Encoding 1080p MP4...")
    res = subprocess.run(mp4_cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print(res.stderr, file=sys.stderr)
        return res.returncode

    # If MP4 somehow exceeded 10 MB, re-encode with slightly higher CRF (24)
    if OUT_MP4.stat().st_size > 10 * 1024 * 1024:
        print("[FFMPEG] MP4 > 10 MB; re-encoding with CRF 24...")
        mp4_cmd[mp4_cmd.index("20")] = "24"
        res = subprocess.run(mp4_cmd, capture_output=True, text=True)
        if res.returncode != 0:
            print(res.stderr, file=sys.stderr)
            return res.returncode

    # Lightweight looping GIF for GitHub README (720px wide, 15fps, palettegen/paletteuse)
    with tempfile.TemporaryDirectory(prefix="av_gif_") as tmp_dir:
        palette = Path(tmp_dir) / "palette.png"
        print("[FFMPEG] Generating GIF palette...")
        p_cmd = [
            "ffmpeg", "-y",
            "-i", str(OUT_MP4),
            "-vf", "fps=15,scale=720:-1:flags=lanczos,palettegen=max_colors=128:stats_mode=diff",
            str(palette),
        ]
        res = subprocess.run(p_cmd, capture_output=True, text=True)
        if res.returncode != 0:
            print(res.stderr, file=sys.stderr)
            return res.returncode

        print("[FFMPEG] Encoding 720px GIF...")
        g_cmd = [
            "ffmpeg", "-y",
            "-i", str(OUT_MP4),
            "-i", str(palette),
            "-lavfi", "fps=15,scale=720:-1:flags=lanczos [x]; [x][1:v] paletteuse=dither=bayer:bayer_scale=5",
            "-loop", "0",
            str(OUT_GIF),
        ]
        res = subprocess.run(g_cmd, capture_output=True, text=True)
        if res.returncode != 0:
            print(res.stderr, file=sys.stderr)
            return res.returncode

    mp4_mb = OUT_MP4.stat().st_size / (1024 * 1024)
    gif_mb = OUT_GIF.stat().st_size / (1024 * 1024)
    print(f"\n[DONE] MP4: {OUT_MP4} ({mp4_mb:.2f} MB)")
    print(f"[DONE] GIF: {OUT_GIF} ({gif_mb:.2f} MB)")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python scripts/make_launch_clip.py <path-to-source-video.mp4>", file=sys.stderr)
        raise SystemExit(1)
    raise SystemExit(build_clip(Path(sys.argv[1])))
