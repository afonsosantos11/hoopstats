# Contributing

Thanks for taking a look at HoopStats. Issues and pull requests are welcome.

## Setup

You need Python 3.13 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pre-commit install   # once: runs the hooks on every commit
```

## Checks

```bash
uv run pre-commit run --all-files
uv run pytest -q
```

CI runs the same two commands on every pull request.

## Pull requests

- Keep changes focused: one concern per PR.
- Add or update tests for behavior changes.
- If a change alters a design decision, update the matching note in `docs/superpowers/specs/`.
