# HoopStats

HoopStats is a local FastAPI + SQLite service that stores basketball games, rosters, calibration presets, track identities, and events, enforces pending/confirmed event rules, and derives player and team stats from confirmed events.

```bash
uv sync
uv run pytest
uv run uvicorn hoopstats.api.app:app
```

Set `HOOPSTATS_DATA_DIR` to choose the data directory (default `data`).
