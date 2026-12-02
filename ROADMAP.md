# Roadmap

vidgrid is for screen recordings, bug repros and gameplay clips that a coding
agent needs to read. This page says what comes next and, as plainly, what will
not be built unless users ask for it.

## Next

- **Publish to PyPI** so `uvx` works without a git URL.
- **Several videos at once**, for example every `video.webm` Playwright keeps
  for failed tests, with one manifest per video.
- **Sharper `--changes` for small edits:** compare against the last few kept
  frames, not only the previous sample, so a caret blink or a one-word change
  is told apart from a real UI change.
- **Measured numbers in the README.** Tokens and tool calls for one real clip:
  raw frames against sheets.

Done in 0.3: crop to a region, change regions in `sheets.json`, token estimates
and `--fit`, coverage report, evidence clips.

## Later, if people ask

Open an issue or add a thumbs-up to an existing one. These come back on the
table when the trigger is met.

| Idea | Revisit when |
|---|---|
| MCP server (standard library only) | 3+ issues ask for it, or 100 stars. The Agent Skill already covers Claude Code, Codex and Cursor |
| OCR of on-screen text | 5+ issues; until then the agent reads text from a `--at --crop` frame |
| Audio transcript | 5+ issues about sound in bug repros |
| Documented Python API | 2+ projects import vidgrid as a library |

## Not planned

- Downloading from YouTube or other sites. Use a downloader, then vidgrid.
- Sending sheets to a model from inside vidgrid. Your agent is already there.
- Scene-cut detection for films. [claude-video](https://github.com/bradautomates/claude-video)
  does general video well.
- A GUI.
