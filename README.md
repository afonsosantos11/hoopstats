# HoopStats

[![CI](https://github.com/afonsosantos11/hoopstats/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/afonsosantos11/hoopstats/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Upload a basketball game recorded on a phone or a camera at any gym, and get
per-player and team stats without tagging every play by hand.

HoopStats is a personal, local-first app. Footage varies by venue, camera and
angle, so the pipeline is **assisted-auto**: it does everything it can
automatically, never guesses silently, and stops at each uncertain call in a
small review queue. Stats are derived from confirmed events only.

> **Status:** the core service (Plan 1 of 3) is implemented: data model, HTTP
> API, review workflow and derived stats. The computer-vision pipeline
> (Plan 2) and web UI (Plan 3) are next.

## How it works

- **Events are the source of truth.** Player box score, team totals, shot chart and minutes are computed from confirmed events on read; nothing is stored twice.
- **Auto candidates are gated.** Shot, assist and rebound detectors propose events with a confidence; `confidence >= threshold` (0.85 for shots, 0.80 for assists and rebounds) auto-confirms only when a team or player resolves, otherwise the event waits in the review queue.
- **Identity follows track segments.** A tracked player can be split into segments and reassigned when a track switches players; its confirmed events move with it. Manual overrides win.
- **Confirmed facts are frozen.** Correcting calibration, court standard or rosters never rewrites a confirmed event's facts (made/missed, points, spot, time); only the player follows the segment it belongs to.
- **Calibration is per game.** Court corners map the frame to court coordinates (FIBA or NBA). Saved camera presets make repeat games at the same venue a one-click setup.

See [the design doc](docs/superpowers/specs/2026-12-19-hoopstats-design.md) for the full picture.

## Quickstart

Requires Python 3.13 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run uvicorn hoopstats.api.app:app --reload
```

Open <http://127.0.0.1:8000/docs> for the interactive API docs. Data (SQLite database and uploaded videos) goes to `data/` by default; set `HOOPSTATS_DATA_DIR` to change it.

The API covers teams and rosters, games and video upload, period markers, calibration presets, tracks and segments, manual and automatic events, the review queue, and derived stats (`GET /api/games/{id}/stats`).

## Development

```bash
uv sync
uv run pre-commit install        # format/lint/sanity checks on every commit
uv run pre-commit run --all-files
uv run pytest -q
```

Ruff (lint + format, configured in `pyproject.toml`) and the pre-commit hooks are what CI runs, together with the test suite.

## Project layout

```text
src/hoopstats/
├── config.py, db.py, errors.py     # settings, SQLite schema, domain errors
├── rosters.py, games.py            # teams/players; games, video upload, periods
├── calibration.py                  # image-to-court homography, camera presets
├── tracks.py                       # tracks, segments, identity, splits
├── events.py                       # manual/auto events, thresholds, review queue
├── stats.py                        # box score, team totals, shot chart, minutes
└── api/                            # FastAPI app, shared deps, one router per domain
tests/                              # pytest integration tests against SQLite + TestClient
docs/superpowers/                   # design spec and implementation plans
```

## Roadmap

1. **Core service** — data, review workflow, derived stats, HTTP API (done).
2. **Processing pipeline** — video probe, automatic court calibration, player/ball tracking, jersey-number identity suggestions, shot/assist/rebound detectors, background worker (plan not written yet).
3. **Web UI** — game list and upload, setup screen, timeline review, stats and shot chart.

## License

[MIT](LICENSE)
