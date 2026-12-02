# Changelog

## 0.3.0 — 2026-12-02

Zoom, cost and evidence. Every 0.2 command produces the same sheets as before;
`sheets.json` only gains keys.

- `--crop X,Y,W,H`: limit sheets, change detection, `--at` and `--clip` to one
  region of the screen, in source pixels.
- With `--changes`, every changed tile gets a `region` in `sheets.json`: the box
  that changed since the previous sample, in the same `X,Y,W,H` form `--crop`
  takes. Measured on 192 px greyscale copies in plain Python, no dependencies.
- `--outline`: with `--changes`, draw a red box around each tile's change.
- `--fit standard|high`: pick the largest tile (or shrink the `--at` frame) so
  Claude reads each image without resizing it.
- `sheet_size` and `image_tokens` in `sheets.json` and in the summary: estimated
  Claude image tokens per sheet and in total for both tiers, with a hint when the
  standard tier would shrink the sheets. `--at --json` reports them too.
- `coverage` in `sheets.json`: with `--changes`, changes found, shown and hidden
  and the stretches with the most hidden changes; otherwise the sampling interval.
- `--clip START-END` (`--clip-format gif|mp4`): a short evidence clip with the
  timecode burned in, at most 30 s, 12 fps and 960 px wide, no audio.
- Rotated phone recordings: sizes, crops and regions now follow the upright picture ffmpeg decodes, not the stored landscape size.
- 47 tests.

## 0.2.0 — 2026-12-02

- `--changes`: keep only frames where the picture changed. One extra ffmpeg pass
  (`fps` → `scale` → `mpdecimate`) finds the changes; when there are more than
  `--count`, the first and last frame of every burst of change are kept and the
  rest are spread evenly. Every detected time goes into `sheets.json` under
  `"changes"`, and the manifest gets `"mode": "changes"`. Other output is
  unchanged.
- Fix: with `--start`, burned-in tile labels counted from 00:00:00 while
  `sheets.json` had the right times. Labels now include the start offset.
- Fix: the image2 muxer could pad gaps between sheet timestamps with duplicate
  sheets; sheets are now numbered consecutively after `tile`.
- `--interval` and `--start`/`--end` accept milliseconds (`500ms`), as the README
  already claimed.
- Synthetic 60-second demo recording with a UI flicker in `docs/demo/`, rebuilt
  by `docs/demo/make_demo.py`.
- PyPI distribution name `vidgrid-cli` (the name `vidgrid` belongs to another
  project); the command is still `vidgrid`. Release workflow with trusted
  publishing.
- CONTRIBUTING, ROADMAP and issue templates.
- 30 tests.

## 0.1.0 — 2026-10-24

First release.

- Contact sheets: `trim` → `fps` → `showinfo` → `scale` → `drawtext` → `tile` in
  a single ffmpeg pass, filtergraph passed inline to `-vf`.
- Timecodes burned into every tile; tile times taken from ffmpeg's own PTS.
- `sheets.json` manifest mapping every tile to a second.
- `--at TIME` for one full-size frame at a timestamp.
- Range selection with `--start`/`--end`, exact cutting via `trim`.
- Sampled by `--count` or `--interval`; never upscales past the source.
- Agent Skill in `skills/vidgrid/SKILL.md`.
- Degrades gracefully when ffmpeg lacks the `drawtext` filter (Homebrew): sheets
  still render, timecodes stay in `sheets.json` only.
- 22 tests, CI on Linux, macOS and Windows.
