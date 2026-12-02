"""End-to-end tests. Only ffmpeg and ffprobe are required - no network, no fixtures."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import vidgrid  # noqa: E402


def make_clip(path: Path, seconds: float, size: str = "320x240", rate: int = 10) -> Path:
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}",
            "-t", str(seconds), "-pix_fmt", "yuv420p", str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


@pytest.fixture(scope="session")
def clip(tmp_path_factory) -> Path:
    return make_clip(tmp_path_factory.mktemp("clips") / "clip.mp4", 6)


@pytest.fixture(scope="session")
def long_clip(tmp_path_factory) -> Path:
    return make_clip(tmp_path_factory.mktemp("clips") / "long.mp4", 20, size="160x120", rate=5)


def read_manifest(out: Path) -> dict:
    return json.loads((out / "sheets.json").read_text(encoding="utf-8"))


def all_tiles(manifest: dict) -> list[dict]:
    return [tile for sheet in manifest["sheets"] for tile in sheet["tiles"]]


# ---------------------------------------------------------------- units


@pytest.mark.parametrize(
    "text,expected",
    [("83", 83.0), ("1:23", 83.0), ("0:01:23.5", 83.5), ("1m23s", 83.0), ("0", 0.0), ("500ms", 0.5)],
)
def test_parse_time(text: str, expected: float) -> None:
    assert vidgrid.parse_time(text) == pytest.approx(expected)


@pytest.mark.parametrize("text,expected", [("3x3", (3, 3)), ("4x2", (4, 2)), ("4 x 2", (4, 2))])
def test_parse_grid(text: str, expected: tuple[int, int]) -> None:
    assert vidgrid.parse_grid(text) == expected


@pytest.mark.parametrize("text", ["3", "0x3", "13x2", ""])
def test_parse_grid_rejects_junk(text: str) -> None:
    with pytest.raises(vidgrid.VidgridError):
        vidgrid.parse_grid(text)


def test_fmt_ts() -> None:
    assert vidgrid.fmt_ts(83.5) == "00:01:23.500"
    assert vidgrid.fmt_ts(3661) == "01:01:01.000"


# ---------------------------------------------------------------- end to end


def test_single_sheet(clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "sheets"
    assert vidgrid.main([str(clip), "--out", str(out), "--interval", "1"]) == 0

    manifest = read_manifest(out)
    tiles = manifest["sheets"][0]["tiles"]
    assert len(tiles) == 6
    assert [round(t["time"]) for t in tiles] == [0, 1, 2, 3, 4, 5]
    assert tiles[0]["ts"] == "00:00:00.000"

    sheet = out / "sheet_01.jpg"
    assert sheet.is_file()
    width = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width", "-of", "csv=p=0", str(sheet)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    # The clip is 320px wide and vidgrid never upscales, so tiles stay at 320.
    assert width == str(3 * 320)


def test_multiple_sheets(long_clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "sheets"
    assert vidgrid.main([str(long_clip), "--out", str(out), "--interval", "1", "--grid", "2x2"]) == 0

    manifest = read_manifest(out)
    assert len(manifest["sheets"]) == 5  # 20 frames, 4 per sheet
    assert len(all_tiles(manifest)) == 20
    assert len(manifest["sheets"][-1]["tiles"]) == 4


def test_short_video_becomes_one_tile(clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "sheets"
    assert vidgrid.main([str(clip), "--out", str(out), "--interval", "60", "--quiet"]) == 0
    assert len(all_tiles(read_manifest(out))) == 1


def test_count_drives_interval(clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "sheets"
    assert vidgrid.main([str(clip), "--out", str(out), "--count", "3", "--quiet"]) == 0
    assert len(all_tiles(read_manifest(out))) == 3


def test_without_timestamps(clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "sheets"
    assert vidgrid.main(
        [str(clip), "--out", str(out), "--interval", "2", "--no-timestamps", "--quiet"]
    ) == 0
    assert read_manifest(out)["timestamps"] is False


def test_timestamps_when_the_platform_can_draw(clip: Path, tmp_path: Path) -> None:
    """Homebrew's ffmpeg ships without drawtext, so this only runs where it exists."""
    if vidgrid.find_font(None) is None or not vidgrid.supports_drawtext():
        pytest.skip("no font or no drawtext filter on this platform")
    out = tmp_path / "sheets"
    assert vidgrid.main([str(clip), "--out", str(out), "--interval", "3", "--quiet"]) == 0
    assert read_manifest(out)["timestamps"] is True


def test_grab_single_frame(clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "frames"
    assert vidgrid.main([str(clip), "--out", str(out), "--at", "0:00:03"]) == 0
    assert len(list(out.glob("frame_*.jpg"))) == 1


def test_range_start_and_end(clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "sheets"
    assert vidgrid.main(
        [str(clip), "--out", str(out), "--start", "2", "--end", "4", "--interval", "1", "--quiet"]
    ) == 0
    times = [round(t["time"]) for t in all_tiles(read_manifest(out))]
    assert times == [2, 3]


def test_missing_file_is_a_clean_error(tmp_path: Path) -> None:
    assert vidgrid.main([str(tmp_path / "nope.mp4")]) == 1


# ---------------------------------------------------------------- --changes


@pytest.fixture(scope="session")
def blink_clip(tmp_path_factory) -> Path:
    """A static screen where a box blinks on from 3.0 s to 3.4 s, like a UI flicker."""
    path = tmp_path_factory.mktemp("clips") / "blink.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=0x808080:s=320x240:r=10:d=6",
            "-vf", "drawbox=x=100:y=80:w=80:h=60:color=red:t=fill:enable='between(t,3,3.35)'",
            "-pix_fmt", "yuv420p", str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def test_pick_changes_keeps_everything_under_budget() -> None:
    assert vidgrid.pick_changes([0.0, 1.0, 2.0], 0.2, 5) == [0.0, 1.0, 2.0]


def test_pick_changes_keeps_the_edges_of_each_run() -> None:
    drag = [round(0.2 * i, 1) for i in range(30)]  # 0.0 .. 5.8, one long run
    blink = [7.0, 7.4]  # two isolated changes
    picked = vidgrid.pick_changes(drag + blink, 0.2, 6)
    assert len(picked) == 6
    for edge in (0.0, 5.8, 7.0, 7.4):
        assert edge in picked


def test_changes_find_a_short_blink(blink_clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "sheets"
    assert vidgrid.main([str(blink_clip), "--out", str(out), "--changes", "--quiet"]) == 0
    manifest = read_manifest(out)
    assert manifest["mode"] == "changes"
    changes = manifest["changes"]
    # Start, the box appearing, the box disappearing. Nothing else moves.
    assert len(changes) <= 4
    assert any(abs(t - 3.0) < 0.21 for t in changes)
    assert any(abs(t - 3.4) < 0.21 for t in changes)
    times = [t["time"] for t in all_tiles(manifest)]
    assert times == pytest.approx(changes, abs=0.01)


def test_changes_respect_the_range(blink_clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "sheets"
    assert vidgrid.main(
        [str(blink_clip), "--out", str(out), "--changes", "--start", "2", "--end", "5", "--quiet"]
    ) == 0
    times = [t["time"] for t in all_tiles(read_manifest(out))]
    assert times[0] == pytest.approx(2.0, abs=0.01)
    assert all(2.0 - 0.01 <= t <= 5.0 for t in times)
    assert any(abs(t - 3.0) < 0.21 for t in times)


def test_changes_are_capped_by_count(clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "sheets"
    # testsrc2 changes every frame, so detection finds far more than four.
    assert vidgrid.main([str(clip), "--out", str(out), "--changes", "--count", "4", "--quiet"]) == 0
    manifest = read_manifest(out)
    assert len(manifest["changes"]) > 4
    assert len(all_tiles(manifest)) == 4


def test_changes_across_several_sheets(blink_clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "sheets"
    assert vidgrid.main(
        [str(blink_clip), "--out", str(out), "--changes", "--interval", "0.1", "--grid", "1x1", "--quiet"]
    ) == 0
    manifest = read_manifest(out)
    files = sorted(p.name for p in out.glob("sheet_*.jpg"))
    assert files == [s["file"] for s in manifest["sheets"]]
    assert len(files) == len(manifest["changes"]) >= 3
    assert all(len(s["tiles"]) == 1 for s in manifest["sheets"])


def test_timecode_label_includes_the_start_offset() -> None:
    graph = vidgrid.build_filter(1.0, 320, 3, 3, 16, offset=90.0)
    assert r"pts\:hms\:90.000" in graph


# ---------------------------------------------------------------- 0.3: tokens, crop, regions, clips


def image_dims(path: Path) -> tuple[int, int]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    w, h = out.split(",")[:2]
    return int(w), int(h)


def test_parse_crop_and_span() -> None:
    assert vidgrid.parse_crop("760,440,200,56") == (760, 440, 200, 56)
    assert vidgrid.parse_span("40.5-41.8") == (40.5, 41.8)
    assert vidgrid.parse_span("0:40..0:42") == (40.0, 42.0)
    for bad in ("1,2,3", "a,b,c,d", "0,0,8,8"):
        with pytest.raises(vidgrid.VidgridError):
            vidgrid.parse_crop(bad)
    with pytest.raises(vidgrid.VidgridError):
        vidgrid.parse_span("5-3")


def test_fit_crop_rounds_to_even_and_clamps() -> None:
    assert vidgrid.fit_crop((99, 75, 41, 27), 323, 241) == (98, 74, 40, 26)
    assert vidgrid.fit_crop((300, 200, 100, 100), 320, 240) == (300, 200, 20, 40)
    with pytest.raises(vidgrid.VidgridError):
        vidgrid.fit_crop((400, 0, 50, 50), 320, 240)


def test_claude_tokens_follow_the_documented_formula() -> None:
    # Anthropic's examples: 1000x1000 is 1296 tokens; a 4K frame is shrunk to 1560.
    assert vidgrid.claude_tokens(1000, 1000, "standard") == (1296, False)
    tokens, shrunk = vidgrid.claude_tokens(3840, 2160, "standard")
    assert shrunk and tokens <= 1568
    tokens, shrunk = vidgrid.claude_tokens(3840, 2160, "high")
    assert shrunk and tokens <= 4784


def test_fit_tile_width_stays_inside_the_tier() -> None:
    for tier, (edge, cap) in vidgrid.FIT_TIERS.items():
        tw = vidgrid.fit_tile_width(512, 4, 4, (1280, 720), tier)
        th = round(tw * 720 / 1280 / 2) * 2
        w, h = 4 * tw, 4 * th
        assert max(w, h) <= edge
        assert -(-w // 28) * -(-h // 28) <= cap


def test_manifest_reports_tokens_and_uniform_coverage(clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "sheets"
    assert vidgrid.main([str(clip), "--out", str(out), "--interval", "1", "--quiet"]) == 0
    manifest = read_manifest(out)
    assert manifest["sheet_size"] == list(image_dims(out / "sheet_01.jpg"))
    assert manifest["image_tokens"]["standard"]["per_image"] > 0
    assert manifest["coverage"] == {"mode": "uniform", "sampled_every": 1.0, "tiles": 6}


def test_fit_standard_keeps_sheets_unshrunk(clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "sheets"
    # 4x4 tiles of the 320px clip would be 1280x960: over the standard token cap.
    assert vidgrid.main(
        [str(clip), "--out", str(out), "--grid", "4x4", "--count", "16", "--fit", "standard", "--quiet"]
    ) == 0
    manifest = read_manifest(out)
    assert manifest["tile_width"] < 320
    assert manifest["image_tokens"]["standard"]["shrunk"] is False


def test_changes_report_regions_and_coverage(blink_clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "sheets"
    assert vidgrid.main([str(blink_clip), "--out", str(out), "--changes", "--outline", "--quiet"]) == 0
    manifest = read_manifest(out)
    coverage = manifest["coverage"]
    assert coverage["mode"] == "changes"
    assert coverage["changes_found"] == coverage["changes_shown"] == len(all_tiles(manifest))
    regions = [t["region"] for t in all_tiles(manifest) if "region" in t]
    assert regions, "the blink should get a change region"
    # The red box is at 100,80 and 80x60; the reported region must contain it.
    x, y, w, h = vidgrid.parse_crop(regions[0])
    assert x <= 100 and y <= 80 and x + w >= 180 and y + h >= 140
    assert w < 320 and h < 240


def test_hidden_changes_are_counted(clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "sheets"
    assert vidgrid.main([str(clip), "--out", str(out), "--changes", "--count", "4", "--quiet"]) == 0
    coverage = read_manifest(out)["coverage"]
    assert coverage["changes_hidden"] == coverage["changes_found"] - 4 > 0
    assert coverage["busiest_hidden"]


def test_crop_limits_the_frame_and_the_sheets(blink_clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "frames"
    assert vidgrid.main([str(blink_clip), "--out", str(out), "--at", "3.1", "--crop", "90,70,100,80", "--quiet"]) == 0
    (frame,) = out.glob("frame_*.jpg")
    assert image_dims(frame) == (100, 80)

    out = tmp_path / "sheets"
    assert vidgrid.main(
        [str(blink_clip), "--out", str(out), "--changes", "--crop", "90,70,100,80", "--quiet"]
    ) == 0
    manifest = read_manifest(out)
    assert manifest["crop"] == "90,70,100,80"
    assert manifest["tile_width"] == 100


def test_outline_needs_changes(clip: Path) -> None:
    assert vidgrid.main([str(clip), "--outline", "--quiet"]) == 1


def test_clip_gif(blink_clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "clips"
    assert vidgrid.main([str(blink_clip), "--out", str(out), "--clip", "2.5-4", "--quiet"]) == 0
    (gif,) = out.glob("clip_*.gif")
    assert gif.stat().st_size > 0
    assert image_dims(gif) == (320, 240)


def test_clip_mp4_with_crop(blink_clip: Path, tmp_path: Path) -> None:
    if not vidgrid.supports_encoder("libx264"):
        pytest.skip("no libx264 in this ffmpeg build")
    out = tmp_path / "clips"
    assert vidgrid.main(
        [str(blink_clip), "--out", str(out), "--clip", "2.5..4", "--clip-format", "mp4",
         "--crop", "90,70,100,80", "--quiet"]
    ) == 0
    (mp4,) = out.glob("clip_*.mp4")
    assert image_dims(mp4) == (100, 80)


@pytest.mark.parametrize(
    "args",
    [["--clip", "0-40"], ["--clip", "1-2", "--at", "1"], ["--crop", "400,0,50,50", "--at", "1"]],
)
def test_bad_clip_and_crop_requests_fail_cleanly(blink_clip: Path, tmp_path: Path, args: list[str]) -> None:
    assert vidgrid.main([str(blink_clip), "--out", str(tmp_path / "x"), "--quiet", *args]) == 1


def test_region_under_crop_is_in_source_pixels(blink_clip: Path, tmp_path: Path) -> None:
    out = tmp_path / "sheets"
    assert vidgrid.main(
        [str(blink_clip), "--out", str(out), "--changes", "--crop", "60,40,200,160", "--quiet"]
    ) == 0
    regions = [t["region"] for t in all_tiles(read_manifest(out)) if "region" in t]
    assert regions
    x, y, w, h = vidgrid.parse_crop(regions[0])
    # The box is at 100,80 80x60 in the full frame, not relative to the crop.
    assert x <= 100 and y <= 80 and x + w >= 180 and y + h >= 140


def test_rotated_phone_video_uses_upright_size(tmp_path: Path) -> None:
    flat = tmp_path / "flat.mp4"
    rotated = tmp_path / "rotated.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=10",
         "-t", "2", "-pix_fmt", "yuv420p", str(flat)],
        check=True, capture_output=True,
    )
    made = subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-display_rotation", "90", "-i", str(flat),
         "-c", "copy", str(rotated)],
        capture_output=True,
    )
    if made.returncode != 0:
        pytest.skip("this ffmpeg cannot write rotation metadata")
    info = vidgrid.probe(rotated)
    assert (info["width"], info["height"]) == (240, 320)
    out = tmp_path / "frames"
    assert vidgrid.main([str(rotated), "--out", str(out), "--at", "1", "--quiet"]) == 0
    (frame,) = out.glob("frame_*.jpg")
    assert image_dims(frame) == (240, 320)


def test_crop_near_the_edge_stays_inside_the_frame() -> None:
    # Codex review on PR #3: a crop 10 px from the edge used to grow past it.
    for crop in [(310, 0, 50, 50), (0, 230, 50, 50), (318, 238, 20, 20)]:
        x, y, w, h = vidgrid.fit_crop(crop, 320, 240)
        assert w >= 16 and h >= 16
        assert x + w <= 320 and y + h <= 240


def test_fit_never_upscales_a_narrow_source() -> None:
    # Codex review on PR #3: a source narrower than 64 px was scaled up to 64.
    assert vidgrid.fit_tile_width(512, 3, 3, (40, 30), "standard") == 40
    assert vidgrid.fit_tile_width(512, 3, 3, (41, 30), "standard") <= 41
