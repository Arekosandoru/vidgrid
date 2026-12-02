# Contributing

Thanks for looking. vidgrid stays small on purpose: one Python file, no Python
dependencies, ffmpeg does the work. Changes that keep it that way are the
easiest to merge.

## Run it locally

You need Python 3.10+ and ffmpeg with ffprobe on `PATH`.

```bash
git clone https://github.com/Arekosandoru/vidgrid
cd vidgrid
uv run --with pytest pytest -q        # or: python -m pip install pytest && python -m pytest -q
python vidgrid.py docs/demo/demo.mp4 --changes
```

Tests build their own clips with `ffmpeg -f lavfi`, so there are no fixtures to
download. CI runs them on Linux, macOS and Windows with Python 3.10 and 3.13.

## Good first contributions

- A recording where `--changes` picked the wrong frames. Attach a short clip,
  or better, an `ffmpeg -f lavfi` command that reproduces it.
- An ffmpeg build or platform where sheets come out wrong.
- Wording in the README or `skills/vidgrid/SKILL.md` that confused you or your
  agent.

## Before you open a pull request

- Add a test next to the existing ones in `tests/test_vidgrid.py`. Generate the
  video in the test; do not commit binary fixtures.
- Keep the CLI backward compatible. Existing flags keep their meaning; new
  behaviour goes behind a new flag.
- No new runtime dependencies. If an idea needs one, open an issue first.
- Never commit real screen recordings. They leak whatever was on the screen.
  Use synthetic clips like `docs/demo/make_demo.py` does.
- Add a line to `CHANGELOG.md` under "Unreleased".

## Releasing (maintainers)

1. Bump `__version__` in `vidgrid.py` and `version` in `pyproject.toml`.
2. Move the "Unreleased" notes in `CHANGELOG.md` under the new version.
3. Tag and push: `git tag v0.2.0 && git push origin v0.2.0`. The release
   workflow builds and creates the GitHub release with that version's
   changelog. It publishes to PyPI only when the repository variable
   `PUBLISH_PYPI` is `true`; the one-time setup is at the top of
   `.github/workflows/release.yml`.
