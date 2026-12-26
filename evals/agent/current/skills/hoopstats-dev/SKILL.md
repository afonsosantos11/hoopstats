---
name: hoopstats-dev
description: Use when working on HoopStats - running tests/lint/web builds, editing the web UI, or following this repo's NixOS development environment.
---

# HoopStats development

## Environment (NixOS)

Run Python tooling inside the project shell. Outside it `uv` and `.venv` binaries fail with NixOS dynamic-linker errors, and OpenCV/numpy/ffmpeg imports fail in pytest collection.

- Whole test suite: `nix-shell --run 'uv run pytest -q'`
- One file: `nix-shell --run 'uv run pytest -q tests/test_ball_detector.py'`
- Type check: `nix-shell --run 'uv run mypy src/hoopstats'`
- Ruff: `scripts/ruff.sh check <paths>` / `scripts/ruff.sh format <paths>` (never `.venv/bin/ruff`).
- `ffmpeg`, `ffprobe` and `tesseract` are available only inside `nix-shell`.
- If `PATH` contains the eval tooling wrappers, `hoopstats-test` runs pytest under `nix-shell` and `ruff` wraps `scripts/ruff.sh`.
- E2E: `CHROME_BIN=<chrome binary> bash tests/e2e/run.sh` (no npm build needed).

When a command fails with `Could not start dynamically linked executable`, `libstdc++.so.6`, `libz.so.1`, missing `ffmpeg`, or `OpenCV bindings requires numpy`, do not debug the code: rerun the same command inside `nix-shell`.

## Web UI

- Source is TypeScript in `src/hoopstats/web/ts/`; `src/hoopstats/web/lib.js` and `app*.js` are committed build outputs.
- After editing TS run `npm run build` and verify `git diff` includes the regenerated JS.
- JS unit tests: `node --test tests/js/*.test.mjs`.

## Verification before claiming done

Run the narrowest test file for the change, then the related checks (pytest, `scripts/ruff.sh check`, mypy or npm build/node tests), read the output, and report the exact commands. Stop when green.
