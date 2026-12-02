#!/usr/bin/env python3
"""vidgrid - turn a video into timestamped contact sheets for AI agents.

A sheet is a grid of stills with a timecode burned into every tile, so an agent
can read a minute of video as one image, then ask for the exact frame it needs.

Requires: Python 3.10+, ffmpeg and ffprobe on PATH.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path

__version__ = "0.3.0"

FONT_CANDIDATES = [
    # Windows
    r"C:\Windows\Fonts\arial.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
    r"C:\Windows\Fonts\tahoma.ttf",
    # macOS
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/Library/Fonts/Arial.ttf",
    # Linux
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
]

DEFAULT_GRID = "3x3"
DEFAULT_TILE_WIDTH = 512
DEFAULT_COUNT = 36
DEFAULT_QUALITY = 3
# --changes looks at five frames a second unless --interval says otherwise.
DEFAULT_CHANGE_STEP = 0.2

# Claude reads an image in 28x28 px patches: ceil(w/28) * ceil(h/28) tokens, and
# shrinks anything over the tier's long-edge or token limit before reading it.
# https://platform.claude.com/docs/en/build-with-claude/vision
PATCH = 28
FIT_TIERS = {"standard": (1568, 1568), "high": (2576, 4784)}

# Change regions are measured on a small grey copy of each frame.
REGION_WIDTH = 192
REGION_THRESHOLD = 24  # grey levels a pixel must move to count as changed
REGION_MIN = 48  # smallest region reported, in source pixels

# Evidence clips stay small enough to drop into a pull request.
CLIP_MAX_SECONDS = 30.0
CLIP_MAX_WIDTH = 960
CLIP_FPS = 12

PTS_RE = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")


class VidgridError(Exception):
    """Anything the user can fix: missing ffmpeg, bad timestamp, unreadable video."""


# ---------------------------------------------------------------- parsing


def parse_time(text: str) -> float:
    """Accept 83, 1:23, 0:01:23.500, 1m23s or 500ms."""
    text = text.strip()
    if not text:
        raise VidgridError("empty timestamp")
    if text.lower().endswith("ms") and text[:-2].replace(".", "", 1).isdigit():
        return float(text[:-2]) / 1000.0
    if text[-1] in "hms":
        total, num = 0.0, ""
        for ch in text.lower():
            if ch in "hms":
                if not num:
                    raise VidgridError(f"bad timestamp: {text!r}")
                total += float(num) * {"h": 3600, "m": 60, "s": 1}[ch]
                num = ""
            else:
                num += ch
        if num:
            raise VidgridError(f"bad timestamp: {text!r}")
        return total
    parts = text.split(":")
    if len(parts) > 3:
        raise VidgridError(f"bad timestamp: {text!r}")
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + float(part)
    return seconds


def parse_grid(text: str) -> tuple[int, int]:
    """COLSxROWS, for example 3x3 or 4x2."""
    match = re.fullmatch(r"\s*(\d+)\s*[xX*,]\s*(\d+)\s*", text)
    if not match:
        raise VidgridError(f"bad grid {text!r}, expected COLSxROWS such as 3x3")
    cols, rows = int(match.group(1)), int(match.group(2))
    if not (1 <= cols <= 12 and 1 <= rows <= 12):
        raise VidgridError("grid must be between 1x1 and 12x12")
    return cols, rows


Crop = tuple[int, int, int, int]  # x, y, w, h in source pixels


def parse_crop(text: str) -> Crop:
    """X,Y,W,H in source pixels, for example 760,440,200,56."""
    parts = [p.strip() for p in text.split(",")]
    if len(parts) != 4 or not all(p.isdigit() for p in parts):
        raise VidgridError(f"bad crop {text!r}, expected X,Y,W,H in pixels such as 760,440,200,56")
    x, y, w, h = (int(p) for p in parts)
    if w < 16 or h < 16:
        raise VidgridError("crop must be at least 16x16 pixels")
    return x, y, w, h


def fit_crop(crop: Crop, width: int, height: int) -> Crop:
    """Clamp a crop to the frame and round it to even numbers, as yuv420 needs."""
    x, y, w, h = crop
    if width and height and (x >= width or y >= height):
        raise VidgridError(f"crop {fmt_crop(crop)} starts outside the {width}x{height} frame")
    # Near the right or bottom edge, keep the 16 px minimum by moving the origin
    # back instead of growing past the frame (ffmpeg would silently shift it).
    if width:
        w = min(w, width - x)
        if w < 16:
            w = min(16, width)
            x = width - w
    if height:
        h = min(h, height - y)
        if h < 16:
            h = min(16, height)
            y = height - h
    x, y = x - x % 2, y - y % 2
    w, h = max(2, w - w % 2), max(2, h - h % 2)
    return x, y, w, h


def fmt_crop(crop: Crop) -> str:
    return ",".join(str(v) for v in crop)


def parse_span(text: str) -> tuple[float, float]:
    """START-END or START..END, for example 40.5-41.8 or 0:40..0:42."""
    sep = ".." if ".." in text else "-"
    if text.count(sep) != 1:
        raise VidgridError(f"bad clip range {text!r}, expected START-END such as 40.5-41.8")
    a, b = (parse_time(part) for part in text.split(sep))
    if b <= a:
        raise VidgridError("clip end must be after its start")
    return a, b


def claude_tokens(width: int, height: int, tier: str) -> tuple[int, bool]:
    """Estimated image tokens on a Claude tier, and whether the image is shrunk first."""
    edge, cap = FIT_TIERS[tier]
    scale = min(1.0, edge / max(width, height))

    def cost(s: float) -> int:
        return math.ceil(width * s / PATCH) * math.ceil(height * s / PATCH)

    while cost(scale) > cap:
        scale *= 0.99
    return cost(scale), scale < 1.0


def fmt_ts(seconds: float) -> str:
    hours, rest = divmod(max(seconds, 0.0), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{int(hours):02d}:{int(minutes):02d}:{secs:06.3f}"


# ---------------------------------------------------------------- ffmpeg plumbing


def _run(cmd: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError as exc:
        raise VidgridError(
            f"{cmd[0]} not found on PATH. Install ffmpeg:\n"
            "  Windows:  winget install --id Gyan.FFmpeg -e\n"
            "  macOS:    brew install ffmpeg\n"
            "  Linux:    sudo apt install ffmpeg"
        ) from exc


def require_tools() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            _run([tool, "-version"])  # raises the friendly error


def probe(video: Path) -> dict:
    result = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(video),
        ]
    )
    if result.returncode != 0:
        raise VidgridError(f"ffprobe cannot read {video.name}: {result.stderr.strip()[:400]}")
    data = json.loads(result.stdout or "{}")
    stream = next(
        (s for s in data.get("streams", []) if s.get("codec_type") == "video"), None
    )
    if stream is None:
        raise VidgridError(f"{video.name} has no video stream")
    duration = 0.0
    for candidate in (data.get("format", {}).get("duration"), stream.get("duration")):
        try:
            duration = float(candidate)
            break
        except (TypeError, ValueError):
            continue
    width, height = int(stream.get("width") or 0), int(stream.get("height") or 0)
    # Phone recordings store landscape pixels plus a rotation; ffmpeg decodes them
    # upright, so crops, regions and tile sizes must use the rotated size.
    rotation = 0
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            rotation = side["rotation"]
    if not rotation:
        rotation = (stream.get("tags") or {}).get("rotate", 0)
    try:
        if abs(int(float(rotation))) % 180 == 90:
            width, height = height, width
    except (TypeError, ValueError):
        pass
    return {"duration": duration, "width": width, "height": height}


def find_font(explicit: str | None) -> Path | None:
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise VidgridError(f"font not found: {explicit}")
        return path
    for candidate in FONT_CANDIDATES:
        path = Path(candidate)
        if path.is_file():
            return path
    return None


_FILTERS: str | None = None


def supports_filter(name: str) -> bool:
    """ffmpeg builds differ: Homebrew's has no drawtext, minimal builds drop more."""
    global _FILTERS
    if _FILTERS is None:
        result = _run(["ffmpeg", "-hide_banner", "-filters"])
        _FILTERS = result.stdout if result.returncode == 0 else ""
    return re.search(rf"^\s*\S*\s+{re.escape(name)}\s", _FILTERS, re.M) is not None


def supports_drawtext() -> bool:
    """ffmpeg can be built without libfreetype, so drawtext is not guaranteed."""
    return supports_filter("drawtext")


_ENCODERS: str | None = None


def supports_encoder(name: str) -> bool:
    global _ENCODERS
    if _ENCODERS is None:
        result = _run(["ffmpeg", "-hide_banner", "-encoders"])
        _ENCODERS = result.stdout if result.returncode == 0 else ""
    return re.search(rf"^\s*\S+\s+{re.escape(name)}\s", _ENCODERS, re.M) is not None


def sample_chain(limit: float | None, interval: float, crop: Crop | None = None) -> list[str]:
    """The filters every pass starts with, so frame n means the same frame in each."""
    chain = []
    if limit is not None:
        # -t truncates the muxer, not the filtergraph, so tile still buffers frames
        # past the range; trim inside the graph is exact.
        chain.append(f"trim=duration={limit:.6f},setpts=PTS-STARTPTS")
    # A fraction, not a rounded float: fps=1/6.000000000 becomes the exact rational
    # 1/6, so the last sample lands on the final frame instead of an epsilon past it.
    chain.append(f"fps=1/{interval:.9f}")
    if crop is not None:
        x, y, w, h = crop
        chain.append(f"crop={w}:{h}:{x}:{y}")
    return chain


def select_filter(indices: list[int]) -> str:
    # Indices count the frames fps emits, the same sequence detect_changes saw.
    return "select='" + "+".join(f"eq(n,{i})" for i in indices) + "'"


def timecode_filter(font_size: int, offset: float) -> str:
    # font.ttf is copied into the working directory, so no path escaping and no
    # colon/space bugs on any platform. -ss restarts pts at zero, so the label adds
    # the start back: a tile at 1:30 reads 00:01:30, the same as sheets.json.
    return (
        "drawtext=fontfile=font.ttf"
        f":text='%{{pts\\:hms\\:{offset:.3f}}}'"
        f":x=6:y=6:fontsize={font_size}"
        ":fontcolor=white:box=1:boxcolor=black@0.65:boxborderw=4"
    )


def build_filter(
    interval: float,
    tile_width: int,
    cols: int,
    rows: int,
    font_size: int | None,
    limit: float | None = None,
    select: list[int] | None = None,
    offset: float = 0.0,
    crop: Crop | None = None,
    outlines: list[tuple[float, Crop]] | None = None,
) -> str:
    chain = sample_chain(limit, interval, crop)
    if select is not None:
        chain.append(select_filter(select))
    chain += ["showinfo", f"scale={tile_width}:-2"]
    for t, (x, y, w, h) in outlines or []:
        # Boxes are in tile pixels; t is the frame's pts inside this pass.
        chain.append(
            f"drawbox=x={x}:y={y}:w={w}:h={h}:color=red@0.9:t=3"
            f":enable='between(t,{t - interval / 3:.4f},{t + interval / 3:.4f})'"
        )
    if font_size:
        chain.append(timecode_filter(font_size, offset))
    chain.append(f"tile={cols}x{rows}")
    # Number the sheets 0, 1, 2 ... Without this, a gap in sheet timestamps (select
    # skipping a quiet stretch) makes the image2 muxer pad it with duplicate sheets.
    # Tile times were already read by showinfo, so nothing downstream needs the pts.
    chain.append("setpts=N/FRAME_RATE/TB")
    return ",".join(chain)


# ---------------------------------------------------------------- change detection


def detect_changes(
    video: Path, start: float, limit: float | None, step: float, crop: Crop | None = None
) -> list[float]:
    """Times (relative to start) of sampled frames that differ from the last kept one.

    Samples every `step` seconds and lets ffmpeg's mpdecimate drop frames that look
    like the previous kept frame. A static screen recording collapses to a handful
    of frames; a button that blinks for 0.4 s survives.
    """
    chain = sample_chain(limit, step, crop) + [
        # Detection runs on a small copy: fast, and immune to encoder noise.
        "scale='min(640,iw)':-2",
        "mpdecimate",
        "showinfo",
    ]
    result = _run(
        [
            "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "info",
            "-ss", f"{start:.3f}", "-i", str(video),
            "-vf", ",".join(chain), "-an", "-sn", "-f", "null", "-",
        ]
    )
    if result.returncode != 0:
        raise VidgridError(f"ffmpeg failed while looking for changes:\n{result.stderr.strip()[-1200:]}")
    return [float(m) for m in PTS_RE.findall(result.stderr)]


def change_regions(
    video: Path,
    start: float,
    limit: float | None,
    step: float,
    indices: list[int],
    frame_size: tuple[int, int],
    crop: Crop | None = None,
) -> dict[int, Crop]:
    """For each sampled frame index, the box that changed since the sample before it.

    Boxes are in frame pixels (inside the crop, if any). Frames with no earlier
    sample or no visible change get no entry. Any surprise from ffmpeg means no
    regions at all rather than a failed run: regions are a hint, not the product.
    """
    fw, fh = frame_size
    if not fw or not fh:
        return {}
    need = sorted({i for i in indices} | {i - 1 for i in indices if i > 0})
    gw = REGION_WIDTH
    gh = max(2, round(gw * fh / fw / 2) * 2)
    chain = sample_chain(limit, step, crop) + [
        select_filter(need),
        f"scale={gw}:{gh}:flags=area",
        "format=gray",
        # Consecutive pts, so the muxer never pads the gaps with duplicate frames.
        "setpts=N/FRAME_RATE/TB",
    ]
    cmd = [
        "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error",
        "-ss", f"{start:.3f}", "-i", str(video),
        "-vf", ",".join(chain), "-an", "-sn",
        "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, check=False)
    except OSError:
        return {}
    size = gw * gh
    data = result.stdout
    if result.returncode != 0 or len(data) != size * len(need):
        return {}
    frames = {n: data[k * size : (k + 1) * size] for k, n in enumerate(need)}

    block = 4
    cols_b, rows_b = math.ceil(gw / block), math.ceil(gh / block)
    regions: dict[int, Crop] = {}
    for i in indices:
        if i - 1 not in frames:
            continue
        a, b = frames[i - 1], frames[i]
        counts = [0] * (cols_b * rows_b)
        for p in range(size):
            if abs(a[p] - b[p]) > REGION_THRESHOLD:
                y, x = divmod(p, gw)
                counts[(y // block) * cols_b + x // block] += 1
        # A block counts when a few of its pixels moved; single pixels are noise.
        hot = [k for k, c in enumerate(counts) if c >= 2]
        if not hot:
            continue
        bx = [k % cols_b for k in hot]
        by = [k // cols_b for k in hot]
        x0, x1 = min(bx) * block, min(gw, (max(bx) + 1) * block)
        y0, y1 = min(by) * block, min(gh, (max(by) + 1) * block)
        # Back to frame pixels, padded so the change has some context around it.
        sx, sy = fw / gw, fh / gh
        x0, x1, y0, y1 = x0 * sx, x1 * sx, y0 * sy, y1 * sy
        pad_x = max((x1 - x0) * 0.15, (REGION_MIN - (x1 - x0)) / 2, 0)
        pad_y = max((y1 - y0) * 0.15, (REGION_MIN - (y1 - y0)) / 2, 0)
        x0, x1 = max(0.0, x0 - pad_x), min(float(fw), x1 + pad_x)
        y0, y1 = max(0.0, y0 - pad_y), min(float(fh), y1 + pad_y)
        x, y = int(x0) - int(x0) % 2, int(y0) - int(y0) % 2
        w = min(fw - x, math.ceil(x1) - x)
        h = min(fh - y, math.ceil(y1) - y)
        regions[i] = (x, y, w - w % 2, h - h % 2)
    return regions


def _spread(items: list, k: int) -> list:
    """k items spread evenly across the list, first and last included."""
    if k >= len(items):
        return list(items)
    if k <= 0:
        return []
    if k == 1:
        return [items[0]]
    return [items[round(i * (len(items) - 1) / (k - 1))] for i in range(k)]


def pick_changes(times: list[float], step: float, count: int) -> list[float]:
    """Choose at most `count` change times, keeping the edges of every change.

    Consecutive changed samples form a run (a cursor drag, a scroll). The first and
    last frame of each run carry most of the story, so they go in first; the rest
    of the budget is spread evenly over what is left.
    """
    if len(times) <= count:
        return list(times)
    runs: list[list[float]] = []
    for t in times:
        if runs and t - runs[-1][-1] <= step * 1.5:
            runs[-1].append(t)
        else:
            runs.append([t])
    starts = [r[0] for r in runs]
    if len(starts) >= count:
        return _spread(starts, count)
    ends = [r[-1] for r in runs if len(r) > 1]
    chosen = set(starts) | set(_spread(ends, count - len(starts)))
    rest = [t for t in times if t not in chosen]
    chosen |= set(_spread(rest, count - len(chosen)))
    return sorted(chosen)


# ---------------------------------------------------------------- core


def fit_tile_width(requested: int, cols: int, rows: int, frame: tuple[int, int], tier: str) -> int:
    """Widest tile, no wider than asked, whose sheet Claude reads without shrinking it."""
    edge, cap = FIT_TIERS[tier]
    fw, fh = frame
    # Never wider than asked or than the source: --fit only ever shrinks.
    tw = min(requested, fw or requested)
    while tw > 16:
        # Upper bound of what scale=tw:-2 produces, so rounding never tips it over.
        th = max(2, math.ceil(tw * fh / fw / 2) * 2 + 2) if fw and fh else tw
        w, h = cols * tw, rows * th
        if max(w, h) <= edge and math.ceil(w / PATCH) * math.ceil(h / PATCH) <= cap:
            return tw
        tw -= 2
    # Nothing fits (a very tall frame on a big grid): use the smallest tile and
    # let image_tokens report the sheet as shrunk.
    return max(2, tw)


def image_size(path: Path) -> tuple[int, int]:
    result = _run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0", str(path)]
    )
    try:
        w, h = result.stdout.strip().split(",")[:2]
        return int(w), int(h)
    except ValueError:
        return 0, 0


def token_report(width: int, height: int, images: int) -> dict:
    report = {"note": "estimate, Anthropic's ceil(w/28)*ceil(h/28) after the tier's own resize"}
    for tier in FIT_TIERS:
        per, shrunk = claude_tokens(width, height, tier)
        report[tier] = {"per_image": per, "total": per * images, "shrunk": shrunk}
    return report


def make_sheets(
    video: Path,
    out_dir: Path,
    *,
    cols: int,
    rows: int,
    interval: float,
    tile_width: int,
    quality: int,
    start: float,
    end: float | None,
    font: Path | None,
    timestamps: bool,
    quiet: bool,
    select: list[int] | None = None,
    changes: list[float] | None = None,
    crop: Crop | None = None,
    fit: str | None = None,
    regions: dict[int, Crop] | None = None,
    outline: bool = False,
) -> dict:
    info = probe(video)
    duration = end - start if end is not None else info["duration"] - start
    if duration <= 0:
        raise VidgridError("nothing to sample: the requested range is empty")
    # An interval longer than the clip makes fps emit zero frames; one frame is
    # the sensible floor.
    interval = min(interval, duration)

    frame = (crop[2], crop[3]) if crop else (info["width"], info["height"])
    width = min(tile_width, frame[0] or tile_width)
    if fit:
        width = fit_tile_width(width, cols, rows, frame, fit)
    font_size = None
    if timestamps:
        if font is None:
            if not quiet:
                print(
                    "vidgrid: no system font found, tiles get no timecodes"
                    " (pass --font, or --no-timestamps to silence this)",
                    file=sys.stderr,
                )
        elif not supports_drawtext():
            if not quiet:
                print(
                    "vidgrid: this ffmpeg build has no drawtext filter,"
                    " tiles get no timecodes (times stay in sheets.json)",
                    file=sys.stderr,
                )
        else:
            font_size = max(11, width // 26)

    outlines = []
    if outline and regions and select is not None:
        k = width / frame[0] if frame[0] else 1.0
        for i in select:
            if i in regions:
                x, y, w, h = regions[i]
                outlines.append(
                    (i * interval, (round(x * k), round(y * k), max(4, round(w * k)), max(4, round(h * k))))
                )

    out_dir.mkdir(parents=True, exist_ok=True)

    # Work dir lives next to the output, not in TMPDIR: same drive as the result,
    # and no surprises from restrictive temp directories.
    work = out_dir / ".vidgrid-work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    try:
        if font is not None and font_size:
            shutil.copyfile(font, work / "font.ttf")
        graph = build_filter(
            interval,
            width,
            cols,
            rows,
            font_size,
            limit=duration if end is not None else None,
            select=select,
            offset=start,
            crop=crop,
            outlines=outlines,
        )
        pattern = out_dir / "sheet_%02d.jpg"
        cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "info",
            "-ss",
            f"{start:.3f}",
            "-i",
            str(video),
            "-vf",
            graph,
            "-q:v",
            str(quality),
            "-an",
            "-sn",
            str(pattern),
        ]
        # cwd=work: the graph names the font by bare filename, so no path and no
        # escaped colon ever reaches the filter parser.
        result = _run(cmd, cwd=work)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    if result.returncode != 0:
        raise VidgridError(f"ffmpeg failed:\n{result.stderr.strip()[-1200:]}")

    times = [float(m) + start for m in PTS_RE.findall(result.stderr)]
    sheets = sorted(out_dir.glob("sheet_*.jpg"))
    if not sheets:
        raise VidgridError("no frames extracted - is the video decodable?")

    per_sheet = cols * rows
    if not times:
        indices = select if select is not None else range(len(sheets) * per_sheet)
        times = [start + i * interval for i in indices]
    # ffmpeg can emit a final partial sheet; never claim more tiles than exist.
    times = times[: len(sheets) * per_sheet]

    sheet_w, sheet_h = image_size(sheets[0])
    manifest = {
        "tool": f"vidgrid {__version__}",
        "video": str(video),
        "duration": round(info["duration"], 3),
        "range": [round(start, 3), None if end is None else round(end, 3)],
        "grid": [cols, rows],
        "tile_width": width,
        "interval": round(interval, 4),
        "timestamps": bool(font_size),
        "sheets": [],
    }
    if crop is not None:
        manifest["crop"] = fmt_crop(crop)
    if changes is not None:
        manifest["mode"] = "changes"
        manifest["changes"] = [round(start + t, 3) for t in changes]

    # Tile k is select[k] in changes mode; map it back to its change region.
    tile_regions: list[str | None] = []
    for k in range(len(times)):
        region = None
        if regions and select is not None and k < len(select) and select[k] in regions:
            x, y, w, h = regions[select[k]]
            if crop is not None:
                x, y = x + crop[0], y + crop[1]
            region = fmt_crop((x, y, w, h))
        tile_regions.append(region)

    for index, sheet in enumerate(sheets):
        lo, hi = index * per_sheet, (index + 1) * per_sheet
        tiles = []
        for t, region in zip(times[lo:hi], tile_regions[lo:hi]):
            tile = {"time": round(t, 3), "ts": fmt_ts(t)}
            if region:
                tile["region"] = region
            tiles.append(tile)
        manifest["sheets"].append({"file": sheet.name, "tiles": tiles})

    total = sum(len(s["tiles"]) for s in manifest["sheets"])
    if sheet_w and sheet_h:
        manifest["sheet_size"] = [sheet_w, sheet_h]
        manifest["image_tokens"] = token_report(sheet_w, sheet_h, len(sheets))
    if changes is not None:
        shown = sorted(t["time"] for s in manifest["sheets"] for t in s["tiles"])
        found = manifest["changes"]
        gaps = []
        for a, b in zip(shown, shown[1:]):
            hidden = sum(1 for t in found if a + 1e-3 < t < b - 1e-3)
            if hidden:
                gaps.append({"from": a, "to": b, "hidden_changes": hidden})
        gaps.sort(key=lambda g: -g["hidden_changes"])
        manifest["coverage"] = {
            "mode": "changes",
            "checked_every": round(interval, 4),
            "changes_found": len(found),
            "changes_shown": total,
            "changes_hidden": max(0, len(found) - total),
            "busiest_hidden": gaps[:3],
        }
    else:
        manifest["coverage"] = {
            "mode": "uniform",
            "sampled_every": round(interval, 4),
            "tiles": total,
        }

    (out_dir / "sheets.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    if not quiet:
        first = manifest["sheets"][0]["tiles"][0]["ts"] if manifest["sheets"][0]["tiles"] else "-"
        last_tiles = manifest["sheets"][-1]["tiles"]
        last = last_tiles[-1]["ts"] if last_tiles else "-"
        print(
            f"{video.name}: {info['duration']:.1f}s, {cols}x{rows} tiles of {width}px, "
            f"{total} frames in {len(sheets)} sheet(s) ({first} -> {last})"
        )
        for sheet in manifest["sheets"]:
            if sheet["tiles"]:
                tag = "" if len(sheet["tiles"]) == per_sheet else "  (partial)"
                print(f"  {sheet['file']}  {sheet['tiles'][0]['ts']} .. {sheet['tiles'][-1]['ts']}{tag}")
        cov = manifest["coverage"]
        if changes is not None:
            line = f"  {cov['changes_found']} change(s) found, {total} shown"
            if cov["busiest_hidden"]:
                g = cov["busiest_hidden"][0]
                line += f"; most hidden between {fmt_ts(g['from'])} and {fmt_ts(g['to'])} ({g['hidden_changes']})"
            print(line + "; all times in sheets.json \"changes\"")
        else:
            print(f"  one frame every {interval:.2f}s: anything shorter can fall between tiles")
        tokens = manifest.get("image_tokens")
        if tokens:
            std, high = tokens["standard"], tokens["high"]
            line = (
                f"  {sheet_w}x{sheet_h} per sheet, about {std['total']:,} image tokens on Claude's"
                f" standard tier, {high['total']:,} on high-res (estimate)"
            )
            if std["shrunk"] and fit != "standard":
                line += "; standard tier shrinks these sheets, --fit standard avoids that"
            print(line)
        print(f"manifest: {out_dir / 'sheets.json'}")
    return manifest


def grab_frame(
    video: Path,
    at: float,
    out_path: Path,
    quality: int,
    crop: Crop | None = None,
    fit: str | None = None,
    frame: tuple[int, int] = (0, 0),
) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    chain = []
    if crop is not None:
        x, y, w, h = crop
        chain.append(f"crop={w}:{h}:{x}:{y}")
        frame = (w, h)
    if fit and frame[0] and frame[1]:
        edge, cap = FIT_TIERS[fit]
        fw, fh = frame
        scale = min(1.0, edge / max(fw, fh))
        while math.ceil(fw * scale / PATCH) * math.ceil(fh * scale / PATCH) > cap:
            scale *= 0.99
        if scale < 1.0:
            chain.append(f"scale={max(2, int(fw * scale) // 2 * 2)}:-2")
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-nostdin", "-loglevel", "error",
        "-ss", f"{at:.3f}", "-i", str(video), "-frames:v", "1",
    ]
    if chain:
        cmd += ["-vf", ",".join(chain)]
    cmd += ["-q:v", str(quality), str(out_path)]
    result = _run(cmd)
    if result.returncode != 0 or not out_path.is_file():
        raise VidgridError(f"cannot grab a frame at {fmt_ts(at)}: {result.stderr.strip()[:400]}")
    return out_path


def make_clip(
    video: Path,
    span: tuple[float, float],
    out_dir: Path,
    *,
    fmt: str,
    crop: Crop | None,
    font: Path | None,
    timestamps: bool,
    frame: tuple[int, int],
) -> Path:
    """A short gif or mp4 of the moment, small enough to attach to a pull request."""
    a, b = span
    if b - a > CLIP_MAX_SECONDS:
        raise VidgridError(f"clips are capped at {CLIP_MAX_SECONDS:.0f}s; narrow the range")
    if fmt == "mp4" and not supports_encoder("libx264"):
        raise VidgridError("this ffmpeg build has no libx264 encoder; use --clip-format gif")
    fw = crop[2] if crop else frame[0]
    width = min(CLIP_MAX_WIDTH, fw or CLIP_MAX_WIDTH)
    width -= width % 2
    font_size = None
    if timestamps and font is not None and supports_drawtext():
        font_size = max(11, width // 40)

    chain = []
    if crop is not None:
        x, y, w, h = crop
        chain.append(f"crop={w}:{h}:{x}:{y}")
    chain += [f"fps={CLIP_FPS}", f"scale={width}:-2:flags=lanczos"]
    if font_size:
        chain.append(timecode_filter(font_size, a))
    name = f"clip_{fmt_ts(a).replace(':', '-')}_{fmt_ts(b).replace(':', '-')}.{fmt}"
    target = out_dir / name
    out_dir.mkdir(parents=True, exist_ok=True)
    if fmt == "gif":
        graph = ",".join(chain) + ",split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer"
        codec = ["-loop", "0"]
    else:
        graph = ",".join(chain) + ",format=yuv420p"
        codec = ["-c:v", "libx264", "-crf", "28", "-preset", "veryfast", "-movflags", "+faststart"]

    work = out_dir / ".vidgrid-work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    try:
        if font_size:
            shutil.copyfile(font, work / "font.ttf")
        result = _run(
            [
                "ffmpeg", "-y", "-hide_banner", "-nostdin", "-loglevel", "error",
                "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", str(video),
                "-filter_complex", graph, "-an", "-sn", *codec, str(target),
            ],
            cwd=work,
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if result.returncode != 0 or not target.is_file():
        raise VidgridError(f"cannot cut a clip: {result.stderr.strip()[-600:]}")
    return target


# ---------------------------------------------------------------- cli


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vidgrid",
        description="Turn a video into timestamped contact sheets an AI agent can read.",
        epilog="Example: vidgrid clip.mp4 --grid 3x3 --count 36",
    )
    parser.add_argument("video", help="input video file")
    parser.add_argument("--out", default=None, help="output directory (default: ./<video>.vidgrid)")
    parser.add_argument("--grid", default=DEFAULT_GRID, help=f"COLSxROWS tiles per sheet (default {DEFAULT_GRID})")
    parser.add_argument(
        "--tile-width",
        type=int,
        default=DEFAULT_TILE_WIDTH,
        help=f"pixel width of one tile (default {DEFAULT_TILE_WIDTH})",
    )
    parser.add_argument("--count", type=int, default=None, help=f"total frames to sample (default {DEFAULT_COUNT})")
    parser.add_argument("--interval", default=None, help="seconds between frames, e.g. 3 or 0:00:02")
    parser.add_argument("--start", default="0", help="start of the range (default 0)")
    parser.add_argument("--end", default=None, help="end of the range")
    parser.add_argument("--quality", type=int, default=DEFAULT_QUALITY, help="JPEG quality 1-31, lower is better")
    parser.add_argument(
        "--changes",
        action="store_true",
        help="only frames where the picture changes; best for screen recordings"
        f" (checks every {DEFAULT_CHANGE_STEP}s, or every --interval)",
    )
    parser.add_argument("--at", default=None, help="grab one full-size frame at this time instead of sheets")
    parser.add_argument(
        "--crop",
        default=None,
        help="X,Y,W,H in source pixels: limit sheets, --changes, --at and --clip to that region",
    )
    parser.add_argument(
        "--fit",
        choices=sorted(FIT_TIERS),
        default=None,
        help="shrink tiles (or the --at frame) until Claude reads each image without resizing it:"
        " standard (1568 px, 1568 tokens) or high (2576 px, 4784 tokens, Claude 4.7 and later)",
    )
    parser.add_argument(
        "--outline",
        action="store_true",
        help="with --changes, draw a red box around what changed on each tile",
    )
    parser.add_argument(
        "--clip",
        default=None,
        help=f"cut START-END (at most {CLIP_MAX_SECONDS:.0f}s) to a small gif or mp4 instead of sheets",
    )
    parser.add_argument("--clip-format", choices=["gif", "mp4"], default="gif", help="format for --clip (default gif)")
    parser.add_argument("--font", default=None, help="font file for the timecode overlay")
    parser.add_argument("--no-timestamps", action="store_true", help="do not burn timecodes into the tiles")
    parser.add_argument("--json", action="store_true", help="print the manifest to stdout")
    parser.add_argument("--quiet", action="store_true", help="no human-readable summary")
    parser.add_argument("--version", action="version", version=f"vidgrid {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        require_tools()
        video = Path(args.video).expanduser()
        if not video.is_file():
            raise VidgridError(f"no such file: {video}")
        video = video.resolve()
        out_dir = (
            Path(args.out).expanduser().resolve()
            if args.out
            else Path(f"{video.stem}.vidgrid").resolve()
        )

        if args.at is not None and args.clip is not None:
            raise VidgridError("--at and --clip each make their own output; use one at a time")

        crop = None
        frame = (0, 0)
        if args.crop or args.fit or args.clip:
            info = probe(video)
            frame = (info["width"], info["height"])
            if args.crop:
                crop = fit_crop(parse_crop(args.crop), *frame)

        if args.clip is not None:
            span = parse_span(args.clip)
            target = make_clip(
                video,
                span,
                out_dir,
                fmt=args.clip_format,
                crop=crop,
                font=find_font(args.font),
                timestamps=not args.no_timestamps,
                frame=frame,
            )
            size = target.stat().st_size
            if args.json:
                print(json.dumps(
                    {"clip": str(target), "from": span[0], "to": span[1], "bytes": size}, indent=2
                ))
            elif not args.quiet:
                print(f"clip {fmt_ts(span[0])} .. {fmt_ts(span[1])} -> {target} ({size / 1024:.0f} KB)")
            if size > 10 * 1024 * 1024 and not args.quiet:
                print(
                    "vidgrid: the clip is over 10 MB; GitHub and most chats cap uploads."
                    " Try --clip-format mp4, a shorter range or --crop.",
                    file=sys.stderr,
                )
            return 0

        if args.at is not None:
            at = parse_time(args.at)
            suffix = f"_crop{fmt_crop(crop).replace(',', '-')}" if crop else ""
            target = out_dir / f"frame_{fmt_ts(at).replace(':', '-')}{suffix}.jpg"
            grab_frame(video, at, target, args.quality, crop=crop, fit=args.fit, frame=frame)
            w, h = image_size(target)
            if args.json:
                report = {"frame": str(target), "time": at, "size": [w, h]}
                if crop:
                    report["crop"] = fmt_crop(crop)
                if w and h:
                    report["image_tokens"] = token_report(w, h, 1)
                print(json.dumps(report, indent=2))
            elif not args.quiet:
                print(f"frame at {fmt_ts(at)} -> {target} ({w}x{h})")
            return 0

        cols, rows = parse_grid(args.grid)
        if args.tile_width < 64:
            raise VidgridError("--tile-width must be at least 64")

        info = probe(video)
        start = parse_time(args.start)
        end = parse_time(args.end) if args.end else None

        select = changes = regions = None
        if args.interval:
            interval = parse_time(args.interval)
            if interval <= 0:
                raise VidgridError("--interval must be positive")
        elif args.changes:
            interval = DEFAULT_CHANGE_STEP
        else:
            span = (end - start) if end is not None else (info["duration"] - start)
            count = args.count or DEFAULT_COUNT
            if count < 1:
                raise VidgridError("--count must be at least 1")
            interval = max(span / count, 1.0 / 60.0)

        if args.changes:
            count = args.count or DEFAULT_COUNT
            if count < 1:
                raise VidgridError("--count must be at least 1")
            if not supports_filter("mpdecimate"):
                raise VidgridError(
                    "--changes needs ffmpeg's mpdecimate filter, which this build lacks;"
                    " run without --changes or install a full ffmpeg build"
                )
            limit = (end - start) if end is not None else None
            changes = detect_changes(video, start, limit, interval, crop)
            if not changes:
                raise VidgridError("no frames extracted - is the video decodable?")
            chosen = pick_changes(changes, interval, count)
            select = [round(t / interval) for t in chosen]
            frame_size = (crop[2], crop[3]) if crop else (info["width"], info["height"])
            regions = change_regions(video, start, limit, interval, select, frame_size, crop)
        elif args.outline:
            raise VidgridError("--outline marks changes, so it needs --changes")

        manifest = make_sheets(
            video,
            out_dir,
            cols=cols,
            rows=rows,
            interval=interval,
            tile_width=args.tile_width,
            quality=args.quality,
            start=start,
            end=end,
            font=find_font(args.font),
            timestamps=not args.no_timestamps,
            quiet=args.quiet or args.json,
            select=select,
            changes=changes,
            crop=crop,
            fit=args.fit,
            regions=regions,
            outline=args.outline,
        )
        if args.json:
            print(json.dumps(manifest, indent=2, ensure_ascii=False))
        return 0
    except VidgridError as exc:
        print(f"vidgrid: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"vidgrid: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
