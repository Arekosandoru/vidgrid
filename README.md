# vidgrid

[![CI](https://github.com/Arekosandoru/vidgrid/actions/workflows/ci.yml/badge.svg)](https://github.com/Arekosandoru/vidgrid/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Agent Skill](https://img.shields.io/badge/Agent_Skill-npx_skills_add-8b5cf6)](#give-it-to-your-agent)

**Let your coding agent watch a screen recording.**

vidgrid turns a video into a few timestamped contact sheets your agent can read.
It can keep only the frames where the screen changed, tell the agent where on the
screen the change happened and what the sheets will cost in tokens, then cut
the moment into a zoomed frame or a short clip for the pull request. Local, one
file, no Python dependencies.

```bash
uvx --from git+https://github.com/Arekosandoru/vidgrid vidgrid recording.mp4 --changes
```

![A contact sheet of a synthetic screen recording. Red boxes mark what changed on each tile; the tile stamped 00:00:41.000 shows the Save button missing.](docs/demo-changes.jpg)

<sub>A synthetic 60-second recording from <a href="docs/demo/make_demo.py"><code>docs/demo/</code></a>:
the cursor drifts to Save and waits, the button vanishes for 0.4 s after the click at 41 s,
then a toast appears. <code>vidgrid demo.mp4 --changes --count 9 --outline</code> fits the whole
story on one sheet, with the broken frame at <code>00:00:41.000</code> and a red box around each
change. The default run, 36 evenly spaced frames on 4 sheets, samples 40.0 s and 41.7 s and
never sees it.</sub>

## The problem

Agents cannot play video. They read images, and every image is a separate read,
a separate tool call, a separate chunk of context. Hand an agent a three-minute
recording and you get one of three things:

- "I can't open video files."
- 180 near-identical screenshots, one tool call each.
- You cutting ten screenshots by hand and pasting them in order.

vidgrid collapses the clip into a handful of sheets: nine stills per image, each
with its timecode burned into the corner, plus a `sheets.json` manifest saying
exactly which second every tile belongs to. The agent reads four images instead
of two hundred, then asks for the one full-size frame that matters.

```
demo.mp4: 60.0s, 3x3 tiles of 512px, 9 frames in 1 sheet(s) (00:00:00.000 -> 00:00:41.600)
  sheet_01.jpg  00:00:00.000 .. 00:00:41.600
  36 change(s) found, 9 shown; most hidden between 00:00:02.200 and 00:00:07.800 (27); all times in sheets.json "changes"
  1536x864 per sheet, about 1,560 image tokens on Claude's standard tier, 1,705 on high-res (estimate); standard tier shrinks these sheets, --fit standard avoids that
manifest: ./demo.vidgrid/sheets.json
```

Every tile in `sheets.json` that changed also carries a `region`, the box that
changed since the previous sample, in the exact `X,Y,W,H` form `--crop` takes.
The Save button at 41 s reports `714,414,278,104`, so the agent can zoom straight
in:

```bash
vidgrid demo.mp4 --changes --start 38 --end 44 --crop 714,414,278,104 --grid 2x2
```

![Four tiles cropped to the Save button: normal at 38.000, pressed at 40.800, gone at 41.000, back at 41.400.](docs/demo-zoom.jpg)

## Give it to your agent

`skills/vidgrid/SKILL.md` is an [Agent Skill](https://agentskills.io) that tells
an agent when to reach for vidgrid and how to read the result.

```bash
# any Agent Skills host (Claude Code, Codex, Cursor, Copilot, …)
npx skills add Arekosandoru/vidgrid -g --skill vidgrid
```

Then the agent just needs the video:

> Use the vidgrid skill on recording.mp4 and tell me where the tooltip flickers.

The loop the skill teaches:

1. `vidgrid rec.mp4 --changes` → one to four sheets of the moments that changed.
2. Read them in order; note the timecode on the suspicious tile and its `region`
   in `sheets.json`.
3. `vidgrid rec.mp4 --at 41.0 --crop 714,414,278,104` → that spot, full
   resolution. Drop `--crop` for the whole frame.
4. Narrow with `--start`/`--end` and `--grid 4x4` if the moment is blurry.
5. `vidgrid rec.mp4 --clip 40.5-42` → a small GIF of the bug for the pull request
   or the bug report, once the user agrees to attach it.

## Install

Requirements: **Python 3.10+** and **ffmpeg + ffprobe** on `PATH`
(`winget install --id Gyan.FFmpeg -e`, `brew install ffmpeg`, `sudo apt install ffmpeg`).

```bash
uv tool install git+https://github.com/Arekosandoru/vidgrid
# or
pipx install git+https://github.com/Arekosandoru/vidgrid
# or run without installing anything
uvx --from git+https://github.com/Arekosandoru/vidgrid vidgrid --help
```

There are no Python dependencies. The whole tool is one file.

> [!NOTE]
> `pip install vidgrid` currently installs a different, unrelated project that
> holds that name on PyPI. Install from this repository as shown above.

## Use

```bash
# 36 frames in a 3x3 grid → 4 sheets, timestamps on by default
vidgrid clip.mp4

# screen recording: only the frames where something changed
vidgrid rec.mp4 --changes

# denser: 64 frames in a 4x4 grid
vidgrid clip.mp4 --grid 4x4 --count 64

# one frame every two seconds, only the interesting part
vidgrid clip.mp4 --interval 2 --start 1:30 --end 2:00

# the frame an agent asked about, at full resolution
vidgrid clip.mp4 --at 1:23.5

# only one part of the screen: sheets, change detection and frames all crop to it
vidgrid rec.mp4 --changes --crop 0,0,640,120

# size sheets so Claude reads them without shrinking them
vidgrid rec.mp4 --changes --fit standard

# a small GIF of the moment for a pull request (or --clip-format mp4)
vidgrid rec.mp4 --clip 40.5-42
```

Input is anything your ffmpeg decodes: MP4, MOV, MKV, WebM (Playwright's test
videos), GIF.

| Option | Default | Meaning |
|---|---|---|
| `--out DIR` | `./<video>.vidgrid/` | where sheets and `sheets.json` go |
| `--grid COLSxROWS` | `3x3` | tiles per sheet |
| `--count N` | `36` | total frames to sample; sets the interval. With `--changes`, the most frames to show |
| `--interval SEC` | — | fixed gap between frames (`2`, `1:30`, `500ms`). With `--changes`, how often to check (default `0.2`) |
| `--changes` | off | keep only frames where the picture changed; best for screen recordings |
| `--start` / `--end` | whole clip | limit the range (`0:30`, `1m10s`) |
| `--tile-width PX` | `512` | width of one tile; never upscales past the source |
| `--at TIME` | — | grab one full-size frame instead of sheets |
| `--crop X,Y,W,H` | — | limit sheets, `--changes`, `--at` and `--clip` to a region, in source pixels |
| `--fit TIER` | — | `standard` (1568 px, 1568 tokens) or `high` (2576 px, 4784 tokens, Claude 4.7 and later): shrink tiles, or the `--at` frame, until Claude reads them without resizing |
| `--outline` | off | with `--changes`, draw a red box around what changed on each tile |
| `--clip START-END` | — | cut up to 30 s into a small GIF instead of sheets (`40.5-42` or `0:40..0:42`) |
| `--clip-format` | `gif` | `gif` or `mp4` |
| `--quality N` | `3` | JPEG quality, 1–31, lower is better |
| `--no-timestamps` | off | stop burning timecodes into tiles |
| `--font PATH` | auto | font for the overlay |
| `--json` | off | print the manifest to stdout |

## Why not just extract frames?

Because the bottleneck is not disk, it is the agent's context and attention.

| | 36 separate frames | 4 vidgrid sheets |
|---|---|---|
| Image reads | 36 tool calls | 4 tool calls |
| Ordering | has to be inferred from filenames | top-left to bottom-right |
| Timestamps | whatever the filename says | burned into every tile |
| Cost | grows with frame count | pinned by the grid |

Each sheet stays legible: tiles default to 512 px, so a 3×3 sheet is 1536 px
wide and reads fine in a vision model.

## What it costs

Claude reads images in 28×28 px patches, so an image costs
`ceil(width/28) × ceil(height/28)` tokens, and anything over the model's limit is
shrunk before it is read ([Anthropic docs](https://platform.claude.com/docs/en/build-with-claude/vision)).
vidgrid measures each sheet and writes the estimate for both tiers to
`sheets.json` under `image_tokens`, and prints it:

```
1536x864 per sheet, about 1,560 image tokens on Claude's standard tier, 1,705 on high-res (estimate)
```

A shrunk sheet is wasted detail. `--fit standard` or `--fit high` picks the
largest tile that fits the tier, so every pixel you pay for is read.

`sheets.json` also says what the sheets did not show. With `--changes`,
`coverage` counts the changes found, shown and hidden, and names the busiest
stretch of hidden changes, which is where to rerun with `--start`/`--end`.
Without it, `coverage.sampled_every` is the blind spot: anything shorter can fall
between two tiles.

## When to use something else

vidgrid is built for screen recordings, bug repros and gameplay clips on your
own machine. Other tools fit other jobs better:

| You want | Reach for |
|---|---|
| Watch a YouTube link, get a transcript, cut by scene | [claude-video](https://github.com/bradautomates/claude-video) |
| Talks, meetings and tutorials from a URL: deduplicated frames, transcript, speakers | [claude-real-video](https://github.com/HUANGCHIHHUNGLeo/claude-real-video) |
| On-screen text read out by OCR, over MCP | [mcp-video-analyzer](https://github.com/guimatheus92/mcp-video-analyzer) |
| Classic contact sheets for people, with file metadata | [vcsi](https://github.com/amietn/vcsi) |
| A model to take the whole video at once | [Gemini video input](https://ai.google.dev/gemini-api/docs/video-understanding) |
| A UI bug in a screen recording: the exact frame, where on screen, a zoom and a clip, nothing uploaded, no dependencies | vidgrid |

## How it works

One ffmpeg pass. The filtergraph is `trim` → `fps` → `showinfo` → `scale` →
`drawtext` → `tile`, passed inline to `-vf`.

An inline `drawtext` graph is usually where ffmpeg wrappers break, because the
text contains a colon (`%{pts:hms}`) and so does every Windows font path. vidgrid
sidesteps both: the font is copied into a scratch directory as `font.ttf` and
referenced by bare name, and ffmpeg runs from that directory, so no path and no
escaped colon ever reaches the filter parser.

Tile times are read back from ffmpeg's own `showinfo` timestamps rather than
computed with arithmetic, so the manifest matches what is actually on screen.

`--changes` adds one cheap pass first: sample five frames a second, shrink them,
and let ffmpeg's `mpdecimate` drop every frame that looks like the last one kept.
If more changes survive than `--count` allows, vidgrid keeps the first and last
frame of every burst of change (a drag, a scroll, a blink) and spreads the rest
evenly. A third, tiny pass reads each chosen frame and the sample before it as
192 px greyscale and diffs them in plain Python, block by block, to find the
`region` that changed. The last pass renders exactly those frames.

The filters avoid the options newer ffmpeg releases removed (there is no
`-vsync` anywhere), and CI runs every test on Windows, macOS and Linux.

## Limits worth knowing

- `--changes` notices visible changes, not meaning. A blinking caret or a
  ticking clock counts as change; a cursor drag fills a burst. The edge frames
  of every burst still make the sheet. It needs ffmpeg's `mpdecimate` filter,
  which standard builds include. In a test on a noisy 1080p clip it caught a
  24 px icon that showed for 0.4 s, and ignored the noise; its `region` was a
  104×52 box around the icon.
- A `region` is a hint, measured at 192 px wide, padded, and at least 48 px a
  side. If ffmpeg returns anything unexpected, vidgrid drops regions instead of
  failing.
- Token numbers are estimates from Anthropic's published formula. Other models
  count differently.
- Without `--changes`, sampling is uniform. There is no scene-cut detection;
  most agent-facing footage is a screen or gameplay recording with no cuts.
- A clip with fewer frames than the grid leaves black cells in the last sheet;
  the summary marks it `(partial)`.
- Timestamps rely on a system font and on the `drawtext` filter, which not every
  ffmpeg build ships (Homebrew's does not). If either is missing you still get
  the sheets and the manifest, just without burned-in labels. vidgrid says so
  instead of failing. Pass `--font`, or `--no-timestamps` to skip the warning.
- No audio. It prepares visual evidence; the model does the reading. For
  transcripts, pair it with a dedicated tool.

## FAQ

**Does my video leave my machine?** No. vidgrid runs your local ffmpeg and
writes JPEGs, GIFs or MP4s to a folder. What your agent does with those files is
up to the agent; the skill tells it to ask before attaching a clip anywhere.

**Does it work on Windows?** Yes. CI runs every test on Windows, macOS and
Linux, and the inline filtergraph was designed around Windows paths.

**Can I use it from Python?** The functions in `vidgrid.py` (`make_sheets`,
`detect_changes`, `grab_frame`) are plain Python, but the stable interface for
now is the CLI and its `--json` output.

## Development

```bash
uv run --with pytest pytest -q
python docs/demo/make_demo.py   # rebuild the demo recording
```

Tests synthesize their own clips with `ffmpeg -f lavfi`, so they need no network
and no fixtures. CI runs them on Linux, macOS and Windows. See
[CONTRIBUTING.md](CONTRIBUTING.md) and the [roadmap](ROADMAP.md).

## License

MIT, see [LICENSE](LICENSE).
