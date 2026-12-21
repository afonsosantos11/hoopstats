# Contributing

Thanks for taking a look at HoopStats. Issues and pull requests are welcome.

## Setup

You need Python 3.13, [uv](https://docs.astral.sh/uv/) and `ffmpeg`/`ffprobe` on
`PATH`. On NixOS, run `nix-shell` first to get uv, ffmpeg, tesseract and the
OpenCV library path.

```bash
uv sync
uv run pre-commit install   # once: runs the hooks on every commit
```

To run real detection against footage, install the optional detector extra:
`uv sync --extra cv` (not needed for tests; `tesseract` is optional for jersey
reads). The `cv` extra keeps the headless OpenCV wheel: `pyproject.toml` excludes
`opencv-python` (pulled in by `ultralytics`) so only `opencv-python-headless` is
installed and no GUI/GL libraries are required.

## Checks

```bash
uv run pre-commit run --all-files
uv run mypy src/hoopstats
uv run pytest -q
```

CI runs the same three commands on every pull request.

## Pull requests

- Keep changes focused: one concern per PR.
- Add or update tests for behavior changes.
- If a change alters user-facing behavior or a design decision, update `README.md` to match.
