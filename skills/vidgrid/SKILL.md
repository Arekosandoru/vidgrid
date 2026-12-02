---
name: vidgrid
description: Watch a video by turning it into timestamped contact sheets - a grid of stills with the timecode burned into every tile - plus a sheets.json manifest mapping each tile to a second. For screen recordings it keeps only the frames where the picture changed and says where on screen the change was. Then pull one full-size or cropped frame at any timestamp, and cut a short GIF of the moment as evidence. Use when the user hands over an .mp4/.mov/.mkv/.webm and asks what happens in it, when debugging a UI bug from a screen recording, or when reviewing gameplay footage.
---

# vidgrid

You cannot play video. You read images. `vidgrid` turns a clip into a few
contact sheets so one read covers many seconds, and every tile is labelled with
its own timecode.

## 1. Make the sheets

```bash
vidgrid <video> --out <dir>
```

Defaults are sensible: 36 frames, 3×3 tiles, 512 px per tile, timestamps on.
Use `--count` to change the number of frames and `--grid` for the layout.
Long clips: raise the count rather than the per-second rate.

**Screen recordings and UI bugs: add `--changes`.** A screen recording is
mostly identical frames, and even sampling can step right over a 0.4 s flicker.
`--changes` checks five frames a second and keeps only frames where the picture
changed, so the sheets show the moments that matter:

```bash
vidgrid <video> --changes --out <dir>
```

Every detected change time is listed under `"changes"` in `sheets.json`, even
when `--count` capped how many made it onto the sheets. Changed tiles also carry
a `"region"`: the box that changed, as `X,Y,W,H` in source pixels, ready for
`--crop`. Add `--outline` if you want those boxes drawn on the tiles.

If vidgrid rejects a flag from this skill (`--changes` needs 0.2; `--crop`,
`--fit`, `--outline` and `--clip` need 0.3), the installed copy is older: run
without that flag, or tell the user to upgrade vidgrid. The same holds when
`sheets.json` has no `coverage`, `region` or `image_tokens`: a 0.2 copy wrote
it, so work from the tiles and `changes` alone.

Pick a smaller range when you already know roughly where to look:

```bash
vidgrid <video> --start 0:45 --end 1:15 --count 18 --out <dir>
```

**Cost.** The run prints the sheet size and an estimate of Claude image tokens,
and `sheets.json` holds them under `image_tokens`. If it says the standard tier
shrinks the sheets, rerun with `--fit standard` (or `--fit high` on Claude 4.7
and later) so you read every pixel you pay for.

## 2. Read them

Read `sheet_01.jpg`, `sheet_02.jpg`, … in order. They are chronological:
top-left to bottom-right, and each sheet's time range is printed in the run
output and recorded in `sheets.json`.

Check `coverage` in `sheets.json` before you conclude that something did not
happen. With `--changes`, `changes_hidden` counts changes that did not fit on
the sheets and `busiest_hidden` says where they are: rerun that stretch with
`--start`/`--end`. Without `--changes`, anything shorter than
`coverage.sampled_every` can fall between two tiles.

Quote timestamps using the label printed on the tile, not an estimate. If a
tile is ambiguous, say so and zoom in rather than guessing.

## 3. Zoom

When you need detail, ask for the exact frame:

```bash
vidgrid <video> --at 1:23.5 --out <dir>
```

That writes a full-resolution `frame_00-01-23.500.jpg`. If the moment spans
several seconds, one denser sheet is often enough:

```bash
vidgrid <video> --start 1:20 --end 1:28 --grid 4x4 --count 16 --out <dir>
```

To look at one part of the screen, crop. Use the tile's `region` from
`sheets.json`, or any `X,Y,W,H` in source pixels. Crop works with `--at`, with
sheets and with `--changes`:

```bash
vidgrid <video> --at 41.0 --crop 714,414,278,104 --out <dir>
vidgrid <video> --changes --start 38 --end 44 --crop 714,414,278,104 --grid 2x2 --out <dir>
```

## 4. Evidence clip

Once you have found the moment, a short clip shows it to a person:

```bash
vidgrid <video> --clip 40.5-42 --out <dir>                    # GIF
vidgrid <video> --clip 40.5-42 --clip-format mp4 --out <dir>  # smaller MP4
```

At most 30 s, 12 fps, 960 px wide, timecode burned in, no audio. Tell the user
where the clip is. Never attach, upload or post it anywhere (a pull request, an
issue, a chat) without the user's OK: it shows whatever was on their screen.

## Rules

- Prefer one 3×3 sheet (9 tiles) over nine separate frames.
- Never ask for 60 frames as 60 images; that is 60 reads.
- Always pass `--out` to a scratch directory, not the user's project root.
- `--json` prints the manifest when you need to parse sheet ranges.
- Do not describe what you did not see. If a tile is too small to read text, say
  the text is unreadable and request `--at` for that second, cropped to it.
