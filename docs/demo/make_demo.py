#!/usr/bin/env python3
"""Render docs/demo/demo.mp4: a synthetic 60-second screen recording with a UI bug.

Nothing here is a real recording. ffmpeg draws a fake settings page from boxes
and text: a cursor drifts to the Save button, sits there for half a minute, the user
"clicks" at 41.0 s, and the button vanishes for 0.4 s before a "Saved" toast
appears. That flicker is the bug an agent should find with:

    vidgrid docs/demo/demo.mp4 --changes

Requires ffmpeg with the drawtext filter. Run from anywhere:

    python docs/demo/make_demo.py
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import vidgrid  # noqa: E402

OUT = Path(__file__).resolve().parent / "demo.mp4"

W, H, SECONDS, FPS = 1280, 720, 60, 30


def text(label: str, x: int, y: int, size: int, color: str, enable: str | None = None) -> str:
    part = f"drawtext=fontfile=font.ttf:text='{label}':x={x}:y={y}:fontsize={size}:fontcolor={color}"
    if enable:
        part += f":enable='{enable}'"
    return part


def box(x: int | str, y: int | str, w: int, h: int, color: str, enable: str | None = None) -> str:
    part = f"drawbox=x={x}:y={y}:w={w}:h={h}:color={color}:t=fill"
    if enable:
        part += f":enable='{enable}'"
    return part


def main() -> int:
    font = vidgrid.find_font(None)
    if font is None:
        print("no system font found", file=sys.stderr)
        return 1

    # Still for 2 s, then the cursor drifts from (300,560) to the Save button by 8 s
    # and rests there until the click.
    cx = "if(lt(t,2),300,if(lt(t,8),300+(t-2)*(780-300)/6,780))"
    cy = "if(lt(t,2),560,if(lt(t,8),560-(t-2)*(560-470)/6,470))"
    button_visible = "not(between(t,41.0,41.4))"
    chain = [
        # top bar
        box(0, 0, W, 64, "0x1f2937"),
        text("Acme Console", 32, 20, 26, "white"),
        text("Settings", 1120, 22, 22, "0x9ca3af"),
        # card
        box(240, 120, 800, 480, "white"),
        text("Profile", 280, 150, 30, "0x111827"),
        text("Display name", 280, 220, 20, "0x6b7280"),
        box(280, 250, 720, 48, "0xe5e7eb"),
        text("Jordan Example", 296, 262, 22, "0x111827"),
        text("Email", 280, 320, 20, "0x6b7280"),
        box(280, 350, 720, 48, "0xe5e7eb"),
        text("jordan@example.com", 296, 362, 22, "0x111827"),
        # the Save button, which flickers out right after the click
        box(760, 440, 200, 56, "0x2563eb", button_visible),
        # pressed state just before the click lands
        box(760, 440, 200, 56, "0x1e40af", "between(t,40.8,40.95)"),
        text("Save changes", 790, 456, 22, "white", button_visible),
        # toast after the save
        box(880, 630, 360, 60, "0x065f46", "gte(t,41.6)"),
        text("Saved", 910, 648, 24, "white", "gte(t,41.6)"),
    ]
    # drawbox has no time variable, so the cursor is a second input moved by overlay.
    graph = (
        f"[0:v]{','.join(chain)}[ui];"
        f"[1:v]drawbox=x=3:y=3:w=12:h=12:color=0x111827:t=fill[cur];"
        f"[ui][cur]overlay=x='{cx}':y='{cy}':shortest=1"
    )

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        shutil.copyfile(font, work / "font.ttf")
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"color=c=0xf3f4f6:s={W}x{H}:r={FPS}:d={SECONDS}",
            "-f", "lavfi", "-i", f"color=c=white:s=18x18:r={FPS}:d={SECONDS}",
            "-filter_complex", graph,
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "23",
            str(OUT),
        ]
        result = subprocess.run(cmd, cwd=work, capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        return result.returncode
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
