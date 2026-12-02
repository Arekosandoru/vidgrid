# vidgrid

[![CI](https://github.com/Arekosandoru/vidgrid/actions/workflows/ci.yml/badge.svg)](https://github.com/Arekosandoru/vidgrid/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Agent Skill](https://img.shields.io/badge/Agent_Skill-npx_skills_add-8b5cf6)](#give-it-to-your-agent)

**Let your coding agent watch a screen recording.**

vidgrid turns a video into a few timestamped contact sheets your agent can read,
and can keep only the frames where the screen changed. Local, one file, no
Python dependencies.

```bash
uvx --from git+https://github.com/Arekosandoru/vidgrid vidgrid recording.mp4 --changes
```

![A contact sheet of a synthetic screen recording. The tile stamped 00:00:06.000 shows the Save button missing.](docs/demo-changes.jpg)

<sub>A synthetic 60-second recording from <a href="docs/demo/make_demo.py"><code>docs/demo/</code></a>:
the cursor drifts to Save and waits, the button vanishes for 0.4 s after the click at 41 s,
then a toast appears. <code>vidgrid demo.mp4 --changes --count 9</code> fits the whole story
on one sheet, with the broken frame at <code>00:00:41.000</code>. The default run, 36 evenly
spaced frames on 4 sheets, samples 40.0 s and 41.7 s and never sees it.</sub>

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
  36 change(s) found, 9 shown; all times in sheets.json "changes"
manifest: ./demo.vidgrid/sheets.json
```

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
2. Read them in order; note the timecode on the suspicious tile.
3. `vidgrid rec.mp4 --at 41.0` → that frame, full size.
4. Narrow with `--start`/`--end` and `--grid 4x4` if the moment is blurry.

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
```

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

## When to use something else

vidgrid is built for screen recordings, bug repros and gameplay clips on your
own machine. Other tools fit other jobs better:

| You want | Reach for |
|---|---|
| Watch a YouTube link, get a transcript, cut by scene | [claude-video](https://github.com/bradautomates/claude-video) |
| Classic contact sheets for people, with file metadata | [vcsi](https://github.com/amietn/vcsi) |
| A model to take the whole video at once | [Gemini video input](https://ai.google.dev/gemini-api/docs/video-understanding) |
| Exact timecodes, change frames, nothing uploaded, no dependencies | vidgrid |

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
evenly. The second pass renders exactly those frames.

## Limits worth knowing

- `--changes` notices visible changes, not meaning. A blinking caret or a
  ticking clock counts as change; a cursor drag fills a burst. The edge frames
  of every burst still make the sheet. It needs ffmpeg's `mpdecimate` filter,
  which standard builds include. In a test on a noisy 1080p clip it caught a
  24 px icon that showed for 0.4 s, and ignored the noise.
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
writes JPEGs to a folder. What your agent does with those images is up to the
agent.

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
