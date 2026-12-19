# HoopStats Core Service Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A local FastAPI + SQLite service that stores games, rosters, calibration presets, track identities and events; enforces the pending/confirmed rules; and derives player/team stats from confirmed events.

**Architecture:** Plan 1 of 3 (core service; the processing pipeline and web UI are later plans). One Python package `hoopstats` with plain-function domain modules over `sqlite3`, a thin FastAPI layer that maps domain errors to HTTP, and no background worker. Event "facts" are stored; player identity of auto events is resolved at read time from track segments; stats are always computed on read.

**Tech Stack:** Python 3.13, `uv`, FastAPI, pydantic v2, `python-multipart`, numpy, SQLite (stdlib `sqlite3`, WAL), pytest + `httpx` TestClient.

**Spec:** `docs/superpowers/specs/2026-12-19-hoopstats-design.md`

## Global Constraints

- Single user, local-only, no authentication.
- Python 3.13; dependencies limited to the Tech Stack; no ORM, no migration framework (schema is `CREATE TABLE IF NOT EXISTS`).
- Domain errors (`NotFound` → 404, `Invalid` → 422, `Conflict` → 409) are raised by domain modules, never `HTTPException`.
- Auto-confirm thresholds: `{"shot": 0.85, "assist": 0.8, "rebound": 0.8}`, fallback `0.85` for any other type. `confidence >= threshold` confirms.
- Court coordinates are meters with origin at a court corner, x along the length (FIBA 28×15, NBA 28.65×15.24), y along the width.
- Time intervals are half-open: a time `t` belongs to the segment/period with `start_s <= t < end_s`.
- Confirmed event facts never change on upstream edits; an auto event's player follows its track segment unless the event has an explicit `player_id` override; manual events carry their player/team explicitly.
- Any function that writes more than one row runs inside `with conn:`; all functions are in `src/hoopstats/`, tests in `tests/`.
- Run tests with `uv run pytest`.

## Review Focus

Inputs/failure modes the spec implies that the tasks below pin with tests:

1. Upload with an extension-less or path-like filename → stored as `games/<id>/source.<ext>` inside the data dir, never elsewhere (Task 3).
2. Empty upload, or re-upload in a new format → empty is `Invalid`; a valid re-upload replaces `video_path` (Task 3).
3. Calibration with fewer than 4 or collinear points, overlapping/unsorted periods → `Invalid` (Tasks 3, 4).
4. Manual event with a player/team from a third team not in the game, or mismatched player+team → `Invalid` (Task 6).
5. Auto event exactly on a segment split boundary, after split + reassign, or confirmed on a team-labelled unassigned track → half-open ownership; events move with their segment; stats move from team row to player row once identity is assigned (Tasks 5, 7, 8).

## File Structure

- `pyproject.toml`, `README.md` — project metadata, deps, run/test commands.
- `src/hoopstats/config.py` — `Settings`, default thresholds.
- `src/hoopstats/errors.py` — `NotFound`, `Invalid`, `Conflict`.
- `src/hoopstats/db.py` — `SCHEMA`, `open_db`.
- `src/hoopstats/rosters.py` — teams and players.
- `src/hoopstats/games.py` — games, periods, video storage, status/capabilities.
- `src/hoopstats/calibration.py` — homography math, camera presets, game calibration.
- `src/hoopstats/tracks.py` — tracks, track segments, identity assignment, splits.
- `src/hoopstats/events.py` — event validation, manual/auto events, updates, review queue, effective-player resolution.
- `src/hoopstats/stats.py` — box score, team totals, shot chart, minutes.
- `src/hoopstats/api/app.py` — app factory, DB dependency, error handlers, router registration.
- `src/hoopstats/api/{rosters,games,calibration,identity,events,stats}.py` — HTTP routes, one file per domain module.
- `tests/conftest.py` + `tests/test_*.py` — pytest fixtures and one test file per domain module/API.

---

### Task 1: Skeleton, settings, schema, app factory

**Files:**
- Create: `pyproject.toml`, `README.md`, `src/hoopstats/__init__.py`, `src/hoopstats/config.py`, `src/hoopstats/errors.py`, `src/hoopstats/db.py`, `src/hoopstats/api/__init__.py`, `src/hoopstats/api/app.py`, `tests/conftest.py`, `tests/test_app.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `Settings(data_dir: Path, thresholds: dict[str,float])`, `Settings.from_env()`, `DEFAULT_THRESHOLDS`, `DEFAULT_THRESHOLD`, `NotFound`/`Invalid`/`Conflict`, `open_db(data_dir: Path) -> sqlite3.Connection`, `create_app(settings: Settings | None = None) -> FastAPI`, module-level `app`, `get_conn` dependency in `api/app.py`.

- [ ] **Step 1: Write failing tests**

`tests/conftest.py`
```python
import pytest
from fastapi.testclient import TestClient
from hoopstats.api.app import create_app
from hoopstats.config import Settings
from hoopstats.db import open_db


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path / "data")


@pytest.fixture
def conn(settings):
    c = open_db(settings.data_dir)
    yield c
    c.close()


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c
```

`tests/test_app.py`
```python
from hoopstats.db import open_db


def test_open_db_creates_schema(settings):
    conn = open_db(settings.data_dir)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"teams", "players", "camera_presets", "games", "tracks", "track_segments", "events"} <= tables
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    conn.close()


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_app.py -v`
Expected: collection error, `ModuleNotFoundError: No module named 'hoopstats'`.

- [ ] **Step 3: Implement**

`pyproject.toml`
```toml
[project]
name = "hoopstats"
version = "0.1.0"
requires-python = ">=3.13"
dependencies = ["fastapi>=0.115", "uvicorn>=0.30", "numpy>=2.0", "python-multipart>=0.0.9"]

[dependency-groups]
dev = ["pytest>=8", "httpx>=0.27"]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/hoopstats"]

[tool.pytest.ini_options]
pythonpath = ["."]
testpaths = ["tests"]
```

`README.md`: one paragraph on what HoopStats is, then `uv sync`, `uv run pytest`, `uv run uvicorn hoopstats.api.app:app` (env `HOOPSTATS_DATA_DIR`, default `data`).

`config.py` — frozen dataclass with `DEFAULT_THRESHOLDS = {"shot": 0.85, "assist": 0.8, "rebound": 0.8}`, `DEFAULT_THRESHOLD = 0.85`, `Settings.from_env()` reading `HOOPSTATS_DATA_DIR`.

`errors.py` — three `Exception` subclasses taking a message.

`db.py` — `SCHEMA` string containing exactly these tables/indexes, then `open_db` (mkdir parents, `sqlite3.connect(data_dir / "hoopstats.db")`, `row_factory = sqlite3.Row`, `PRAGMA foreign_keys=ON`, `PRAGMA journal_mode=WAL`, `executescript(SCHEMA)`):
```sql
CREATE TABLE IF NOT EXISTS teams (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS players (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  number TEXT NOT NULL,
  UNIQUE (team_id, number)
);
CREATE TABLE IF NOT EXISTS camera_presets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  court_standard TEXT NOT NULL,
  points_json TEXT NOT NULL,
  homography_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS games (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  home_team_id INTEGER NOT NULL REFERENCES teams(id),
  away_team_id INTEGER NOT NULL REFERENCES teams(id),
  court_standard TEXT NOT NULL DEFAULT 'FIBA',
  video_path TEXT,
  duration_s REAL,
  fps REAL,
  status TEXT NOT NULL DEFAULT 'created',
  capabilities_json TEXT NOT NULL DEFAULT '{}',
  periods_json TEXT NOT NULL DEFAULT '[]',
  calibration_json TEXT,
  camera_preset_id INTEGER REFERENCES camera_presets(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS tracks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  team_id INTEGER REFERENCES teams(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS track_segments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
  start_s REAL NOT NULL,
  end_s REAL NOT NULL,
  player_id INTEGER REFERENCES players(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
  type TEXT NOT NULL,
  status TEXT NOT NULL,
  source TEXT NOT NULL,
  confidence REAL,
  detector TEXT,
  detector_version TEXT,
  track_id INTEGER REFERENCES tracks(id) ON DELETE SET NULL,
  player_id INTEGER REFERENCES players(id) ON DELETE SET NULL,
  team_id INTEGER REFERENCES teams(id) ON DELETE SET NULL,
  start_s REAL NOT NULL,
  end_s REAL,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  decided_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_game ON events(game_id, status);
```

`api/app.py` — `get_settings(request)` and `get_conn(request)` (opens `open_db`, yields, closes); `create_app` stores `settings or Settings.from_env()` on `app.state.settings` and registers `GET /api/health`.
```python
def get_conn(request: Request):
    conn = open_db(request.app.state.settings.data_dir)
    try:
        yield conn
    finally:
        conn.close()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_app.py -v`
Expected: 2 passed.

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml README.md src tests
git commit -m "add hoopstats skeleton: settings, schema, app factory"
```

---

### Task 2: Rosters (teams, players) + error mapping

**Files:**
- Create: `src/hoopstats/rosters.py`, `src/hoopstats/api/rosters.py`, `tests/test_rosters.py`
- Modify: `src/hoopstats/api/app.py`

**Interfaces:**
- Consumes: `open_db`, domain errors, `get_conn` from Task 1.
- Produces:
  - `create_team(conn, name: str) -> dict` → `{"id","name","players":[]}`
  - `get_team(conn, team_id: int) -> dict` → `{"id","name","players":[player...]}`
  - `list_teams(conn) -> list[dict]` (same shape, ordered by id)
  - `add_player(conn, team_id: int, name: str, number: str) -> dict` → `{"id","team_id","name","number"}`
  - `update_player(conn, player_id: int, *, name: str | None = None, number: str | None = None) -> dict`
  - Error handlers in `create_app`: `NotFound`→404, `Invalid`→422, `Conflict`→409, body `{"detail": str(exc)}`.
  - Routes: `POST /api/teams`, `GET /api/teams`, `POST /api/teams/{team_id}/players`, `PATCH /api/players/{player_id}`.

- [ ] **Step 1: Write failing tests**

`tests/test_rosters.py`
```python
import pytest
from hoopstats import rosters
from hoopstats.errors import Conflict, Invalid, NotFound


def test_team_and_players_roundtrip(conn):
    team = rosters.create_team(conn, "Lakers")
    assert team == {"id": team["id"], "name": "Lakers", "players": []}
    p = rosters.add_player(conn, team["id"], "Ana", "23")
    assert p == {"id": p["id"], "team_id": team["id"], "name": "Ana", "number": "23"}
    assert rosters.list_teams(conn) == [{"id": team["id"], "name": "Lakers", "players": [p]}]
    assert rosters.get_team(conn, team["id"])["players"] == [p]


def test_duplicates_conflict(conn):
    t = rosters.create_team(conn, "A")
    rosters.add_player(conn, t["id"], "P1", "7")
    with pytest.raises(Conflict):
        rosters.create_team(conn, "A")
    with pytest.raises(Conflict):
        rosters.add_player(conn, t["id"], "P2", "7")
    t2 = rosters.create_team(conn, "B")
    assert rosters.add_player(conn, t2["id"], "P3", "7")["team_id"] == t2["id"]


def test_invalid_and_missing(conn):
    t = rosters.create_team(conn, "A")
    for bad in ("", "123", "a1", " 1"):
        with pytest.raises(Invalid):
            rosters.add_player(conn, t["id"], "P", bad)
    with pytest.raises(Invalid):
        rosters.create_team(conn, "   ")
    with pytest.raises(NotFound):
        rosters.add_player(conn, 999, "P", "1")
    with pytest.raises(NotFound):
        rosters.get_team(conn, 999)
    assert rosters.add_player(conn, t["id"], "P", "0")["number"] == "0"


def test_update_player(conn):
    t = rosters.create_team(conn, "A")
    p = rosters.add_player(conn, t["id"], "P", "1")
    rosters.add_player(conn, t["id"], "Q", "2")
    assert rosters.update_player(conn, p["id"], name="P2") == {**p, "name": "P2"}
    assert rosters.update_player(conn, p["id"], number="3")["number"] == "3"
    with pytest.raises(Conflict):
        rosters.update_player(conn, p["id"], number="2")
    with pytest.raises(Invalid):
        rosters.update_player(conn, p["id"], name="")
    with pytest.raises(NotFound):
        rosters.update_player(conn, 999, name="X")


def test_roster_api(client):
    t = client.post("/api/teams", json={"name": "A"}).json()
    r = client.post(f"/api/teams/{t['id']}/players", json={"name": "P", "number": "9"})
    assert r.status_code == 201
    assert client.post("/api/teams", json={"name": "A"}).status_code == 409
    assert client.get("/api/teams").json()[0]["players"][0]["number"] == "9"
    assert client.patch(f"/api/players/{r.json()['id']}", json={"number": "10"}).json()["number"] == "10"
    assert client.post("/api/teams/999/players", json={"name": "P", "number": "1"}).status_code == 404
    assert client.post("/api/teams", json={"name": ""}).status_code == 422
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_rosters.py -v`
Expected: `ImportError: cannot import name 'rosters'`.

- [ ] **Step 3: Implement**

`rosters.py`: names stripped and non-empty else `Invalid`; number must `re.fullmatch(r"\d{1,2}", number)`; missing team/player → `NotFound`; catch `sqlite3.IntegrityError` for duplicate name/number → `Conflict`; each write inside `with conn:`. `update_player` validates only provided fields and returns the updated player.

`api/rosters.py`: pydantic bodies (`TeamIn{name}`, `PlayerIn{name, number}`, `PlayerPatch{name: str|None=None, number: str|None=None}`), `status_code=201` on creates. For `PlayerPatch`, pass only fields in `body.model_fields_set` to `update_player` (validate that neither name nor number is explicitly null).

`api/app.py`: register the three exception handlers returning `JSONResponse(status_code=..., content={"detail": str(exc)})`, and `app.include_router(rosters.router)`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_rosters.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add src/hoopstats/rosters.py src/hoopstats/api/rosters.py src/hoopstats/api/app.py tests/test_rosters.py
git commit -m "add teams and players with roster api"
```

---

### Task 3: Games, video upload, period markers

**Files:**
- Create: `src/hoopstats/games.py`, `src/hoopstats/api/games.py`, `tests/test_games.py`
- Modify: `src/hoopstats/api/app.py`

**Interfaces:**
- Consumes: `Settings`, `open_db`, domain errors, `get_conn`, `get_settings`.
- Produces:
  - `COURT_STANDARDS = {"FIBA": (28.0, 15.0), "NBA": (28.65, 15.24)}` (imported by `calibration.py`)
  - `create_game(conn, title: str, home_team_id: int, away_team_id: int, court_standard: str = "FIBA") -> dict`
  - `get_game(conn, game_id: int) -> dict`, `list_games(conn) -> list[dict]`
  - `update_game(conn, game_id: int, *, title: str | None = None, court_standard: str | None = None) -> dict`
  - `set_periods(conn, game_id: int, periods: list[dict]) -> dict`
  - `period_at(periods: list[dict], t: float) -> str | None`
  - `game_dir(settings: Settings, game_id: int) -> Path`
  - `save_video(conn, settings: Settings, game_id: int, filename: str, stream: BinaryIO) -> dict`
  - `set_status(conn, game_id: int, status: str) -> dict`, `set_capabilities(conn, game_id: int, capabilities: dict) -> dict`
  - Game dict keys: `id, title, home_team_id, away_team_id, court_standard, video_path, duration_s, fps, status, capabilities, periods, calibration, camera_preset_id, created_at`.
  - Routes: `POST /api/games` (201), `GET /api/games`, `GET /api/games/{game_id}`, `PATCH /api/games/{game_id}`, `POST /api/games/{game_id}/video` (multipart field `file`), `PUT /api/games/{game_id}/periods`.

- [ ] **Step 1: Write failing tests**

`tests/test_games.py`
```python
import pytest
from hoopstats import games, rosters
from hoopstats.errors import Invalid, NotFound


def _teams(conn):
    return rosters.create_team(conn, "Home"), rosters.create_team(conn, "Away")


def test_create_game_validation(conn):
    h, a = _teams(conn)
    g = games.create_game(conn, "Final", h["id"], a["id"])
    assert g["status"] == "created" and g["court_standard"] == "FIBA"
    assert g["periods"] == [] and g["capabilities"] == {} and g["calibration"] is None
    with pytest.raises(Invalid):
        games.create_game(conn, "X", h["id"], h["id"])
    with pytest.raises(Invalid):
        games.create_game(conn, "X", h["id"], 999)
    with pytest.raises(Invalid):
        games.create_game(conn, "X", h["id"], a["id"], court_standard="NCAA")
    with pytest.raises(Invalid):
        games.create_game(conn, "  ", h["id"], a["id"])
    assert games.get_game(conn, g["id"])["title"] == "Final"
    assert games.list_games(conn)[0]["id"] == g["id"]
    assert games.update_game(conn, g["id"], court_standard="NBA")["court_standard"] == "NBA"
    with pytest.raises(Invalid):
        games.update_game(conn, g["id"], title=" ")
    assert games.set_capabilities(conn, g["id"], {"hoop_visible": True})["capabilities"] == {"hoop_visible": True}
    assert games.set_status(conn, g["id"], "ready")["status"] == "ready"
    with pytest.raises(Invalid):
        games.set_status(conn, g["id"], "done")
    with pytest.raises(NotFound):
        games.get_game(conn, 999)


def test_periods_validation_and_lookup(conn):
    h, a = _teams(conn)
    g = games.create_game(conn, "G", h["id"], a["id"])
    periods = [{"label": "Q1", "start_s": 0.0, "end_s": 600.0}, {"label": "Q2", "start_s": 600.0, "end_s": 1200.0}]
    assert games.set_periods(conn, g["id"], periods)["periods"] == periods
    assert games.period_at(periods, 0) == "Q1"
    assert games.period_at(periods, 599.9) == "Q1"
    assert games.period_at(periods, 600) == "Q2"
    assert games.period_at(periods, 1200) is None
    with pytest.raises(Invalid):
        games.set_periods(conn, g["id"], [{"label": "Q1", "start_s": 100, "end_s": 50}])
    with pytest.raises(Invalid):
        games.set_periods(conn, g["id"], [
            {"label": "Q1", "start_s": 0, "end_s": 600},
            {"label": "Q2", "start_s": 599, "end_s": 1200},
        ])
    with pytest.raises(Invalid):
        games.set_periods(conn, g["id"], [{"label": "", "start_s": 0, "end_s": 600}])
    assert games.set_periods(conn, g["id"], [])["periods"] == []


def test_game_api_and_video_upload(client, settings):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    gid = g["id"]
    assert client.get(f"/api/games/{gid}").json()["title"] == "G"
    assert client.patch(f"/api/games/{gid}", json={"title": "G2"}).json()["title"] == "G2"

    r = client.post(f"/api/games/{gid}/video", files={"file": ("../../evil", b"abc", "video/mp4")})
    assert r.status_code == 200
    assert r.json()["video_path"] == f"games/{gid}/source.mp4"
    assert r.json()["status"] == "uploaded"
    assert (settings.data_dir / r.json()["video_path"]).read_bytes() == b"abc"

    r2 = client.post(f"/api/games/{gid}/video", files={"file": ("clip.MOV", b"xyz", "video/quicktime")})
    assert r2.json()["video_path"] == f"games/{gid}/source.mov"
    assert client.post(f"/api/games/{gid}/video", files={"file": ("a.mp4", b"", "video/mp4")}).status_code == 422

    r3 = client.put(f"/api/games/{gid}/periods", json={"periods": [{"label": "Q1", "start_s": 0, "end_s": 600}]})
    assert r3.status_code == 200 and r3.json()["periods"][0]["label"] == "Q1"
    assert client.put(f"/api/games/{gid}/periods", json={"periods": [{"label": "Q1", "start_s": 1, "end_s": 0}]}).status_code == 422
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_games.py -v`
Expected: `ImportError: cannot import name 'games'`.

- [ ] **Step 3: Implement**

`games.py`: constants `COURT_STANDARDS`, `GAME_STATUSES = ("created", "uploaded", "processing", "ready", "failed")`. `create_game`: title non-empty after strip; both teams exist and differ else `Invalid`; standard in `COURT_STANDARDS`. `_game_dict(row)` parses `capabilities_json`, `periods_json`, `calibration_json` (as `capabilities`, `periods`, `calibration`). `set_periods`: labels non-empty, each `end_s > start_s`, sorted by `start_s` without overlap (`next.start_s >= prev.end_s`) else `Invalid`; stored as `[{"label","start_s","end_s"}]` with floats. `period_at` half-open. `game_dir` = `settings.data_dir / "games" / str(game_id)`. `save_video`: suffix = `Path(filename).suffix.lower()` if it matches `^\.[a-z0-9]{1,5}$` else `.mp4`; stream copy in 1 MiB chunks to `game_dir / f"source{suffix}"`; if 0 bytes copied delete file and raise `Invalid`; store `video_path` as posix path relative to `settings.data_dir`; set `status = "uploaded"` (only when currently `created` or `uploaded`; otherwise keep status). `get_settings(request)` dependency returns `request.app.state.settings`.

`api/games.py`: pydantic bodies `GameIn`, `GamePatch`, `PeriodIn`, `PeriodsIn`; video route `def upload_video(game_id: int, file: UploadFile = File(...), conn=Depends(get_conn), settings=Depends(get_settings))` passing `file.file` and `file.filename or "video.mp4"`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_games.py -v`
Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add src/hoopstats/games.py src/hoopstats/api/games.py src/hoopstats/api/app.py tests/test_games.py
git commit -m "add games, video upload and period markers"
```

---

### Task 4: Calibration math, presets, game calibration

**Files:**
- Create: `src/hoopstats/calibration.py`, `src/hoopstats/api/calibration.py`, `tests/test_calibration.py`
- Modify: `src/hoopstats/api/app.py`

**Interfaces:**
- Consumes: `COURT_STANDARDS` from `games.py`; domain errors.
- Produces:
  - `compute_homography(points: list[dict]) -> list[list[float]]` — points `[{"u","v","x","y"}]`, image px → court meters, 3×3 row-major.
  - `project(homography: list[list[float]], u: float, v: float) -> tuple[float, float]`
  - `create_preset(conn, name: str, court_standard: str, points: list[dict]) -> dict` → `{"id","name","court_standard","points","homography"}`
  - `list_presets(conn) -> list[dict]`
  - `set_game_calibration(conn, game_id: int, *, points: list[dict] | None = None, preset_id: int | None = None) -> dict` — returns game dict; `calibration` = `{"source": "manual"|"preset", "points", "homography", "preset_id": int|None}`. Preset sets `games.camera_preset_id`; manual sets it to `NULL`.
  - Routes: `POST /api/presets` (201), `GET /api/presets`, `PUT /api/games/{game_id}/calibration`.

- [ ] **Step 1: Write failing tests**

`tests/test_calibration.py`
```python
import pytest
from hoopstats import calibration, games, rosters
from hoopstats.errors import Conflict, Invalid, NotFound

SQUARE = [
    {"u": 100, "v": 500, "x": 0, "y": 0},
    {"u": 900, "v": 500, "x": 28, "y": 0},
    {"u": 900, "v": 100, "x": 28, "y": 15},
    {"u": 100, "v": 100, "x": 0, "y": 15},
]


def test_homography_roundtrip():
    H = calibration.compute_homography(SQUARE)
    for p in SQUARE:
        x, y = calibration.project(H, p["u"], p["v"])
        assert x == pytest.approx(p["x"], abs=1e-6) and y == pytest.approx(p["y"], abs=1e-6)
    assert calibration.project(H, 500, 300) == pytest.approx((14.0, 7.5), abs=1e-6)


def test_homography_rejects_bad_points():
    with pytest.raises(Invalid):
        calibration.compute_homography(SQUARE[:3])
    collinear = [{"u": i * 10, "v": i * 10, "x": i, "y": i} for i in range(4)]
    with pytest.raises(Invalid):
        calibration.compute_homography(collinear)


def test_presets_and_game_calibration(conn):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    g = games.create_game(conn, "G", h["id"], a["id"])
    preset = calibration.create_preset(conn, "Gym A - tripod", "FIBA", SQUARE)
    assert calibration.project(preset["homography"], 500, 300) == pytest.approx((14.0, 7.5), abs=1e-6)
    assert len(calibration.list_presets(conn)) == 1
    with pytest.raises(Conflict):
        calibration.create_preset(conn, "Gym A - tripod", "FIBA", SQUARE)
    with pytest.raises(Invalid):
        calibration.create_preset(conn, "X", "NCAA", SQUARE)

    g2 = calibration.set_game_calibration(conn, g["id"], preset_id=preset["id"])
    assert g2["calibration"]["source"] == "preset" and g2["camera_preset_id"] == preset["id"]
    assert g2["calibration"]["points"] == SQUARE
    g3 = calibration.set_game_calibration(conn, g["id"], points=SQUARE)
    assert g3["calibration"]["source"] == "manual" and g3["camera_preset_id"] is None
    with pytest.raises(Invalid):
        calibration.set_game_calibration(conn, g["id"])
    with pytest.raises(Invalid):
        calibration.set_game_calibration(conn, g["id"], points=SQUARE, preset_id=preset["id"])
    with pytest.raises(NotFound):
        calibration.set_game_calibration(conn, g["id"], preset_id=999)


def test_calibration_api(client):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    p = client.post("/api/presets", json={"name": "Cam", "court_standard": "FIBA", "points": SQUARE})
    assert p.status_code == 201
    pid = p.json()["id"]
    r = client.put(f"/api/games/{g['id']}/calibration", json={"preset_id": pid})
    assert r.status_code == 200 and r.json()["calibration"]["source"] == "preset"
    assert client.put(f"/api/games/{g['id']}/calibration", json={"points": SQUARE[:2]}).status_code == 422
    assert client.put(f"/api/games/{g['id']}/calibration", json={}).status_code == 422
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_calibration.py -v`
Expected: `ImportError: cannot import name 'calibration'`.

- [ ] **Step 3: Implement**

`calibration.py`: DLT with numpy — validate each point has numeric `u,v,x,y` and `len(points) >= 4`; build the 2n×9 matrix (rows `[u,v,1,0,0,0,-x*u,-x*v,-x]` and `[0,0,0,u,v,1,-y*u,-y*v,-y]`); `np.linalg.matrix_rank(A) < 8` → `Invalid("degenerate calibration points")`; `h = np.linalg.svd(A)[2][-1]`; `H = h.reshape(3,3)`; divide by `H[2,2]` when `abs(H[2,2]) > 1e-12`; return `H.tolist()`. `project` raises `Invalid` on zero denominator. Persist `points_json`/`homography_json`; preset name non-empty and unique (`Conflict`); store calibration JSON on the game and set/clear `camera_preset_id` in one `with conn:` block.

`api/calibration.py`: `PresetIn`, `CalibPointIn` (`u,v,x,y: float`), `CalibrationIn{points: list[CalibPointIn]|None=None, preset_id: int|None=None}`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_calibration.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add src/hoopstats/calibration.py src/hoopstats/api/calibration.py src/hoopstats/api/app.py tests/test_calibration.py
git commit -m "add court calibration math, presets and game calibration"
```

---

### Task 5: Tracks and track segments

**Files:**
- Create: `src/hoopstats/tracks.py`, `src/hoopstats/api/identity.py`, `tests/test_tracks.py`
- Modify: `src/hoopstats/api/app.py`

**Interfaces:**
- Consumes: `open_db`; domain errors.
- Produces:
  - `TRACK_KINDS = ("player", "ball", "referee", "other")`
  - `create_track(conn, game_id: int, kind: str, start_s: float, end_s: float, team_id: int | None = None) -> dict` → `{"id","game_id","kind","team_id","segments":[segment]}`; creates one unassigned segment `[start_s, end_s)`.
  - Segment dict: `{"id","track_id","start_s","end_s","player_id"}`
  - `list_tracks(conn, game_id: int) -> list[dict]` (tracks ordered by id, segments by `start_s, id`)
  - `get_segment(conn, segment_id: int) -> dict`
  - `assign_segment_player(conn, segment_id: int, player_id: int) -> dict` — non-null; only on `kind == "player"` tracks; player must exist.
  - `split_segment(conn, segment_id: int, at_s: float) -> list[dict]` — returns `[left, right]`; requires `start_s < at_s < end_s`; **both halves keep the original player**.
  - `resolve_segment_player(conn, track_id: int, t: float) -> int | None` — segment with `start_s <= t < end_s`, its `player_id` (or `None`).
  - Routes: `GET /api/games/{game_id}/tracks`, `PUT /api/segments/{segment_id}` (body `{"player_id": int}`), `POST /api/segments/{segment_id}/split` (body `{"at_s": float}` → `{"segments": [left, right]}`).

- [ ] **Step 1: Write failing tests**

`tests/test_tracks.py`
```python
import pytest
from hoopstats import games, rosters, tracks
from hoopstats.db import open_db
from hoopstats.errors import Invalid, NotFound


def _game(conn):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    return h, a, games.create_game(conn, "G", h["id"], a["id"])


def test_split_copies_player_and_rejects_bad_cut(conn):
    h, a, g = _game(conn)
    p = rosters.add_player(conn, h["id"], "Ana", "23")
    t = tracks.create_track(conn, g["id"], "player", 0, 600)
    seg = t["segments"][0]
    assert seg["player_id"] is None and seg["start_s"] == 0 and seg["end_s"] == 600
    tracks.assign_segment_player(conn, seg["id"], p["id"])
    left, right = tracks.split_segment(conn, seg["id"], 300)
    assert (left["start_s"], left["end_s"], left["player_id"]) == (0, 300, p["id"])
    assert (right["start_s"], right["end_s"], right["player_id"]) == (300, 600, p["id"])
    assert len(tracks.list_tracks(conn, g["id"])[0]["segments"]) == 2
    for bad in (0, 600, -5, 700):
        with pytest.raises(Invalid):
            tracks.split_segment(conn, right["id"], bad)


def test_assign_rules_and_boundary_resolution(conn):
    h, a, g = _game(conn)
    p = rosters.add_player(conn, h["id"], "Ana", "23")
    ball = tracks.create_track(conn, g["id"], "ball", 0, 100)
    with pytest.raises(Invalid):
        tracks.assign_segment_player(conn, ball["segments"][0]["id"], p["id"])
    track = tracks.create_track(conn, g["id"], "player", 0, 600)
    left, right = tracks.split_segment(conn, track["segments"][0]["id"], 300)
    tracks.assign_segment_player(conn, left["id"], p["id"])
    assert tracks.resolve_segment_player(conn, track["id"], 0) == p["id"]
    assert tracks.resolve_segment_player(conn, track["id"], 299.9) == p["id"]
    assert tracks.resolve_segment_player(conn, track["id"], 300) is None
    assert tracks.resolve_segment_player(conn, track["id"], 999) is None
    with pytest.raises(Invalid):
        tracks.create_track(conn, g["id"], "player", 10, 10)
    with pytest.raises(Invalid):
        tracks.create_track(conn, g["id"], "coach", 0, 10)
    with pytest.raises(Invalid):
        tracks.create_track(conn, g["id"], "player", 0, 10, team_id=999)
    with pytest.raises(NotFound):
        tracks.assign_segment_player(conn, left["id"], 999)
    with pytest.raises(NotFound):
        tracks.get_segment(conn, 999)


def test_identity_api(client, settings):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    p = client.post(f"/api/teams/{h['id']}/players", json={"name": "Ana", "number": "23"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    conn = open_db(settings.data_dir)
    t = tracks.create_track(conn, g["id"], "player", 0, 600)
    conn.close()
    seg_id = client.get(f"/api/games/{g['id']}/tracks").json()[0]["segments"][0]["id"]
    r = client.put(f"/api/segments/{seg_id}", json={"player_id": p["id"]})
    assert r.status_code == 200 and r.json()["player_id"] == p["id"]
    split = client.post(f"/api/segments/{seg_id}/split", json={"at_s": 300}).json()
    assert [(s["start_s"], s["end_s"], s["player_id"]) for s in split["segments"]] == [(0, 300, p["id"]), (300, 600, p["id"])]
    assert client.put("/api/segments/999", json={"player_id": p["id"]}).status_code == 404
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_tracks.py -v`
Expected: `ImportError: cannot import name 'tracks'`.

- [ ] **Step 3: Implement**

`tracks.py`: `create_track` validates game exists (`NotFound`), kind in `TRACK_KINDS`, `start_s >= 0`, `end_s > start_s`, team exists if given (all `Invalid` except unknown game), inserts track + segment in one `with conn:`. `split_segment` updates the existing row to `[start, at_s]` and inserts `[at_s, end]` copying `player_id`, in one `with conn:`. `assign_segment_player` verifies track kind is `"player"` (`Invalid`) and player exists (`NotFound`).

`api/identity.py`: route models `SegmentPut{player_id: int}`, `SplitIn{at_s: float}`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_tracks.py -v`
Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add src/hoopstats/tracks.py src/hoopstats/api/identity.py src/hoopstats/api/app.py tests/test_tracks.py
git commit -m "add track segments, identity assignment and splits"
```

---

### Task 6: Events core — validation, manual events, auto candidates, resolution

**Files:**
- Create: `src/hoopstats/events.py`, `tests/__init__.py`, `tests/helpers.py`, `tests/test_events.py`

**Interfaces:**
- Consumes: `DEFAULT_THRESHOLD` from `config.py`; `period_at` via `games.py`; `resolve_segment_player`, `get_segment` from `tracks.py`.
- Produces:
  - `EVENT_TYPES = ("shot", "free_throw", "rebound", "assist", "steal", "block", "turnover", "foul")`
  - `CandidateEvent` dataclass: `type: str, start_s: float, confidence: float, detector: str, detector_version: str, payload: dict, end_s: float | None = None, track_id: int | None = None, team_id: int | None = None`
  - `validate_payload(type: str, payload: dict) -> dict` — shot: `ShotPayload(made: bool, points: Literal[2,3], x: float|None=None, y: float|None=None)`; free_throw: `FreeThrowPayload(made: bool)`; all other types: payload must be `{}`; pydantic `extra="forbid"`; validation errors → `Invalid`.
  - `create_manual_event(conn, game_id: int, type: str, start_s: float, payload: dict, *, player_id: int | None = None, team_id: int | None = None, end_s: float | None = None) -> dict`
  - `replace_pending_auto_events(conn, game_id: int, candidates: list[CandidateEvent], thresholds: dict[str, float]) -> dict` → `{"confirmed": int, "pending": int}` (counts of inserted candidates only)
  - `get_event(conn, event_id: int) -> dict`, `list_events(conn, game_id: int, *, status: str | None = None, type: str | None = None) -> list[dict]` (ordered by `start_s, id`)
  - `effective_event(conn, row: sqlite3.Row) -> dict` — event dict keys: `id, game_id, type, status, source, confidence, detector, detector_version, track_id, player_id, team_id, start_s, end_s, payload, period`.

- [ ] **Step 1: Write failing tests**

`tests/__init__.py`: empty file.

`tests/helpers.py`
```python
from hoopstats import games, rosters
from hoopstats.events import CandidateEvent


def setup_game(conn):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    g = games.create_game(conn, "G", h["id"], a["id"])
    p1 = rosters.add_player(conn, h["id"], "Ana", "23")
    p2 = rosters.add_player(conn, a["id"], "Bea", "11")
    return g, p1, p2


def make_candidate(*, confidence=0.9, start_s=10.0, type="shot", payload=None, track_id=None, team_id=None):
    return CandidateEvent(
        type=type, start_s=start_s, confidence=confidence, detector="test", detector_version="1",
        payload={"made": True, "points": 2} if payload is None else payload,
        track_id=track_id, team_id=team_id,
    )
```

`tests/test_events.py`
```python
import pytest
from hoopstats import events, rosters, tracks
from hoopstats.errors import Invalid, NotFound
from tests.helpers import make_candidate, setup_game as _setup


def test_manual_event_rules(conn):
    g, p1, p2 = _setup(conn)
    e = events.create_manual_event(
        conn, g["id"], "shot", 10.0, {"made": True, "points": 3, "x": 5.0, "y": 6.0}, player_id=p1["id"]
    )
    assert (e["status"], e["source"], e["team_id"], e["payload"]["points"]) == ("confirmed", "manual", p1["team_id"], 3)
    assert e["confidence"] is None and e["detector"] is None
    team_ev = events.create_manual_event(conn, g["id"], "turnover", 20, {}, team_id=p2["team_id"])
    assert team_ev["player_id"] is None and team_ev["team_id"] == p2["team_id"]
    assert events.create_manual_event(conn, g["id"], "free_throw", 30, {"made": False}, player_id=p2["id"])["id"]

    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "shot", 10, {"made": True, "points": 2})
    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "shot", 10, {"made": True, "points": 2}, player_id=p1["id"], team_id=p2["team_id"])
    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "shot", 10, {"made": True, "points": 4}, player_id=p1["id"])
    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "shot", 10, {"made": True, "points": 2, "z": 1}, player_id=p1["id"])
    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "rebound", 10, {"off": True}, player_id=p1["id"])
    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "dunk", 10, {}, player_id=p1["id"])
    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "rebound", -1, {}, player_id=p1["id"])
    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "rebound", 10, {}, player_id=p1["id"], end_s=10)
    t3 = rosters.create_team(conn, "Other")
    p3 = rosters.add_player(conn, t3["id"], "Cy", "1")
    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "rebound", 10, {}, player_id=p3["id"])
    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "rebound", 10, {}, team_id=t3["id"])
    with pytest.raises(NotFound):
        events.create_manual_event(conn, 999, "rebound", 10, {}, team_id=p2["team_id"])


def test_auto_thresholds_replacement_and_preservation(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    tid = track["id"]
    th = {"shot": 0.85, "assist": 0.8}
    manual = events.create_manual_event(conn, g["id"], "rebound", 99, {}, player_id=p2["id"])

    counts = events.replace_pending_auto_events(conn, g["id"], [make_candidate(track_id=tid, confidence=0.9, start_s=10), make_candidate(track_id=tid, confidence=0.84, start_s=20)], th)
    assert counts == {"confirmed": 1, "pending": 1}
    first = [e for e in events.list_events(conn, g["id"]) if e["start_s"] == 10][0]
    assert (first["status"], first["source"], first["player_id"], first["team_id"]) == ("confirmed", "auto", None, p1["team_id"])
    assert first["confidence"] == 0.9 and first["detector"] == "test" and first["detector_version"] == "1"

    counts = events.replace_pending_auto_events(conn, g["id"], [
        make_candidate(track_id=tid, confidence=0.85, start_s=30),
        make_candidate(type="rebound", payload={}, track_id=tid, confidence=0.85, start_s=40),
        make_candidate(type="assist", payload={}, track_id=tid, confidence=0.1, start_s=50),
    ], th)
    assert counts == {"confirmed": 2, "pending": 1}
    got = sorted((e["start_s"], e["status"], e["source"]) for e in events.list_events(conn, g["id"]))
    assert got == [(10.0, "confirmed", "auto"), (30.0, "confirmed", "auto"), (40.0, "confirmed", "auto"), (50.0, "pending", "auto"), (99.0, "confirmed", "manual")]
    assert events.get_event(conn, manual["id"])["status"] == "confirmed"

    with pytest.raises(Invalid):
        events.replace_pending_auto_events(conn, g["id"], [make_candidate(track_id=tid, confidence=0.1, start_s=60), make_candidate(track_id=tid, payload={"made": True, "points": 7}, start_s=61)], th)
    assert events.list_events(conn, g["id"], status="pending")[0]["start_s"] == 50.0


def test_auto_needs_resolvable_player_or_team(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600)
    counts = events.replace_pending_auto_events(conn, g["id"], [make_candidate(track_id=track["id"], confidence=0.99)], {"shot": 0.85})
    assert counts == {"confirmed": 0, "pending": 1}


def test_auto_player_follows_segment(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    events.replace_pending_auto_events(conn, g["id"], [make_candidate(track_id=track["id"], confidence=0.9, start_s=10)], {"shot": 0.85})
    e = events.list_events(conn, g["id"])[0]
    assert (e["player_id"], e["team_id"]) == (None, p1["team_id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], p1["id"])
    assert events.get_event(conn, e["id"])["player_id"] == p1["id"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_events.py -v`
Expected: `ImportError: cannot import name 'events'`.

- [ ] **Step 3: Implement**

`events.py`:
- `validate_payload` using pydantic models (module-private) with `ConfigDict(extra="forbid")`; convert `ValidationError` to `Invalid`.
- `create_manual_event`: unknown game → `NotFound`; type/payload/start/end validated; at least one of player/team else `Invalid`; player and team must belong to the game's home or away team (`Invalid`); if both given they must agree; store `player_id`, `team_id = player's team` (or given team), `status="confirmed"`, `source="manual"`.
- `replace_pending_auto_events`: single `with conn:` block — validate all candidates first (type, payload, `start_s >= 0`, `end_s` None or `> start_s`, track belongs to game, team is one of the game's teams, `0 <= confidence <= 1`), delete `events WHERE game_id=? AND source='auto' AND status='pending'`, then insert each candidate with `player_id = NULL`, `team_id = candidate.team_id`; after insert resolve effective player/team; status = `"confirmed"` iff `confidence >= thresholds.get(type, DEFAULT_THRESHOLD)` **and** an effective player or team resolves, else `"pending"`; set `decided_at = datetime('now')` for confirmed. Invalid candidate anywhere rolls back the whole call (re-insert nothing, old pending kept).
- `effective_event`: effective player = `row["player_id"]` if not NULL, else (for `source == "auto"` with `track_id`) `resolve_segment_player(conn, track_id, start_s)`; effective team = player's team when a player resolves, else `row["team_id"]` if set, else the track's `team_id` for auto events; `period = period_at(game["periods"], start_s)`.
- `list_events` / `get_event` return `effective_event` output; `get_event` unknown id → `NotFound`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_events.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add src/hoopstats/events.py tests/__init__.py tests/helpers.py tests/test_events.py
git commit -m "add event validation, manual events, auto candidates and resolution"
```

---

### Task 7: Event updates, review queue, events HTTP API

**Files:**
- Modify: `src/hoopstats/events.py`, `src/hoopstats/api/app.py`
- Create: `src/hoopstats/api/events.py`, `tests/test_event_updates.py`, `tests/test_events_api.py`

**Interfaces:**
- Consumes: everything from Task 6.
- Produces:
  - `update_event(conn, event_id: int, changes: dict) -> dict` — allowed keys `status, payload, start_s, end_s, player_id, team_id`; unknown key → `Invalid`.
  - `review_queue(conn, game_id: int) -> list[dict]` — pending events ordered by `(-importance, start_s, id)`; `importance = payload["points"]` for `shot`, `1` for `free_throw`, `0` otherwise.
  - Routes: `POST /api/games/{game_id}/events` (201, body `{type, start_s, end_s?, player_id?, team_id?, payload}` default `{}`), `GET /api/games/{game_id}/events?status=&type=`, `GET /api/games/{game_id}/review`, `PATCH /api/events/{event_id}` (body fields all optional; only fields present in the request are applied).

- [ ] **Step 1: Write failing tests**

`tests/test_event_updates.py`
```python
import pytest
from hoopstats import events, games, rosters, tracks
from hoopstats.errors import Invalid, NotFound
from tests.helpers import make_candidate, setup_game as _setup


def test_confirm_requires_player_or_team(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600)
    events.replace_pending_auto_events(conn, g["id"], [make_candidate(track_id=track["id"], confidence=0.2, start_s=10)], {"shot": 0.85})
    e = events.list_events(conn, g["id"])[0]
    with pytest.raises(Invalid):
        events.update_event(conn, e["id"], {"status": "confirmed"})
    assert events.update_event(conn, e["id"], {"status": "rejected"})["status"] == "rejected"
    u = events.update_event(conn, e["id"], {"status": "confirmed", "player_id": p2["id"]})
    assert (u["status"], u["player_id"], u["team_id"]) == ("confirmed", p2["id"], p2["team_id"])
    with pytest.raises(Invalid):
        events.update_event(conn, e["id"], {"status": "pending"})
    with pytest.raises(Invalid):
        events.update_event(conn, e["id"], {"status": "bogus"})
    with pytest.raises(NotFound):
        events.update_event(conn, 999, {"status": "rejected"})


def test_player_override_vs_segment(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    seg = track["segments"][0]["id"]
    tracks.assign_segment_player(conn, seg, p1["id"])
    events.replace_pending_auto_events(conn, g["id"], [make_candidate(track_id=track["id"], confidence=0.2, start_s=10)], {"shot": 0.85})
    e = events.list_events(conn, g["id"])[0]
    u = events.update_event(conn, e["id"], {"player_id": p2["id"], "status": "confirmed"})
    assert (u["player_id"], u["team_id"]) == (p2["id"], p2["team_id"])
    left, right = tracks.split_segment(conn, seg, 300)
    tracks.assign_segment_player(conn, right["id"], p2["id"])
    assert events.get_event(conn, e["id"])["player_id"] == p2["id"]
    u2 = events.update_event(conn, e["id"], {"player_id": None})
    assert (u2["player_id"], u2["team_id"]) == (p1["id"], p1["team_id"])


def test_split_and_reassign_moves_events_by_segment(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    seg = track["segments"][0]["id"]
    tracks.assign_segment_player(conn, seg, p1["id"])
    events.replace_pending_auto_events(conn, g["id"], [
        make_candidate(track_id=track["id"], confidence=0.2, start_s=10),
        make_candidate(track_id=track["id"], confidence=0.2, start_s=300),
    ], {"shot": 0.85})
    for e in events.review_queue(conn, g["id"]):
        events.update_event(conn, e["id"], {"status": "confirmed"})
    left, right = tracks.split_segment(conn, seg, 300)
    tracks.assign_segment_player(conn, right["id"], p2["id"])
    got = {e["start_s"]: (e["player_id"], e["team_id"]) for e in events.list_events(conn, g["id"], type="shot")}
    assert got == {10.0: (p1["id"], p1["team_id"]), 300.0: (p2["id"], p2["team_id"])}


def test_edits_and_validation(conn):
    g, p1, p2 = _setup(conn)
    e = events.create_manual_event(conn, g["id"], "shot", 10, {"made": False, "points": 2}, player_id=p1["id"])
    u = events.update_event(conn, e["id"], {"payload": {"made": True, "points": 2}, "start_s": 12.5})
    assert (u["payload"]["made"], u["start_s"], u["status"]) == (True, 12.5, "confirmed")
    with pytest.raises(Invalid):
        events.update_event(conn, e["id"], {"start_s": 20, "end_s": 20})
    with pytest.raises(Invalid):
        events.update_event(conn, e["id"], {"payload": {"made": True, "points": 5}})
    with pytest.raises(Invalid):
        events.update_event(conn, e["id"], {"player_id": 999})
    with pytest.raises(Invalid):
        events.update_event(conn, e["id"], {"team_id": p2["team_id"]})
    with pytest.raises(Invalid):
        events.update_event(conn, e["id"], {"bogus": 1})
    r = events.update_event(conn, e["id"], {"player_id": None})
    assert (r["player_id"], r["team_id"]) == (None, p1["team_id"])
    ev = events.create_manual_event(conn, g["id"], "rebound", 5, {}, team_id=p1["team_id"])
    assert events.update_event(conn, ev["id"], {"status": "rejected"})["status"] == "rejected"


def test_review_queue_order(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], p1["id"])
    tid = track["id"]
    events.replace_pending_auto_events(conn, g["id"], [
        make_candidate(type="assist", payload={}, track_id=tid, confidence=0.1, start_s=5),
        make_candidate(payload={"made": False, "points": 2}, track_id=tid, confidence=0.1, start_s=50),
        make_candidate(payload={"made": True, "points": 3}, track_id=tid, confidence=0.1, start_s=60),
        make_candidate(type="free_throw", payload={"made": True}, track_id=tid, confidence=0.1, start_s=70),
        make_candidate(payload={"made": True, "points": 2}, track_id=tid, confidence=0.1, start_s=80),
        make_candidate(type="rebound", payload={}, track_id=tid, confidence=0.1, start_s=40),
    ], {"shot": 0.85})
    q = events.review_queue(conn, g["id"])
    assert [(e["type"], e["start_s"]) for e in q] == [
        ("shot", 60.0), ("shot", 50.0), ("shot", 80.0), ("free_throw", 70.0), ("assist", 5.0), ("rebound", 40.0)
    ]
```

`tests/test_events_api.py`
```python
from hoopstats import events, tracks
from hoopstats.db import open_db
from hoopstats.events import CandidateEvent
```
(No `games`/`rosters` imports needed in this file.)


def test_events_api_roundtrip(client, settings):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    p = client.post(f"/api/teams/{h['id']}/players", json={"name": "Ana", "number": "23"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    gid = g["id"]
    r = client.post(f"/api/games/{gid}/events", json={"type": "shot", "start_s": 10, "player_id": p["id"], "payload": {"made": True, "points": 3}})
    assert r.status_code == 201 and r.json()["player_id"] == p["id"]
    ev = r.json()
    assert client.get(f"/api/games/{gid}/events", params={"type": "shot"}).json()[0]["id"] == ev["id"]
    assert client.get(f"/api/games/{gid}/events", params={"status": "pending"}).json() == []
    assert client.post("/api/games/999/events", json={"type": "rebound", "start_s": 1, "team_id": h["id"], "payload": {}}).status_code == 404
    assert client.post(f"/api/games/{gid}/events", json={"type": "shot", "start_s": 1, "payload": {"made": True, "points": 2}}).status_code == 422

    conn = open_db(settings.data_dir)
    track = tracks.create_track(conn, gid, "player", 0, 600)
    events.replace_pending_auto_events(conn, gid, [CandidateEvent(type="rebound", start_s=20, confidence=0.1, detector="t", detector_version="1", payload={}, track_id=track["id"])], {"shot": 0.85})
    conn.close()
    q = client.get(f"/api/games/{gid}/review").json()
    assert [(e["type"], e["status"]) for e in q] == [("rebound", "pending")]
    assert client.patch(f"/api/events/{q[0]['id']}", json={"status": "confirmed"}).status_code == 422
    done = client.patch(f"/api/events/{q[0]['id']}", json={"status": "confirmed", "player_id": p["id"]})
    assert done.status_code == 200 and done.json()["status"] == "confirmed" and done.json()["player_id"] == p["id"]
    assert client.get(f"/api/games/{gid}/review").json() == []
    assert client.patch(f"/api/events/{q[0]['id']}", json={"status": "rejected"}).json()["status"] == "rejected"
    assert client.patch("/api/events/9999", json={"status": "rejected"}).status_code == 404
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_event_updates.py tests/test_events_api.py -v`
Expected: fail with `AttributeError: module 'hoopstats.events' has no attribute 'update_event'` (and 404 for the API file).

- [ ] **Step 3: Implement**

`update_event` rules:
- Compute new `payload` (validated), `start_s >= 0`, `end_s` (None allowed; if both non-null `end_s > start_s`), `player_id` override, `team_id` stored, `status`.
- If `player_id` in changes with non-null value: player must exist (`Invalid` if not) and belong to one of the game's teams; set override and set stored `team_id` to the player's team. With `None`: clear the override only.
- If `team_id` in changes: must be one of the game's teams if non-null (`Invalid`), and if an effective player resolves (with the new override and new `start_s`) and `team_id` is non-null it must equal that player's team (`Invalid`); store it.
- If `status` in changes: only `"confirmed"` or `"rejected"`; `"confirmed"` requires an effective player or team to resolve after all changes, else `Invalid("assign a player or team before confirming")`; set `decided_at = datetime('now')`.
- One `with conn:` update. Return `get_event`.

`review_queue`: filter `list_events(..., status="pending")`, sort by `(-importance, start_s, id)`.

`api/events.py`: `ManualEventIn{type: str, start_s: float, end_s: float|None=None, player_id: int|None=None, team_id: int|None=None, payload: dict = {}}` (use `Field(default_factory=dict)`); `EventPatch` with all-optional fields; build `changes = {k: getattr(body, k) for k in body.model_fields_set}`. `GET /api/games/{game_id}/events` takes query params `status: str|None=None, type: str|None=None`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_event_updates.py tests/test_events_api.py -v`
Expected: 5 + 1 passed.

- [ ] **Step 5: Commit**

```bash
git add src/hoopstats/events.py src/hoopstats/api/events.py src/hoopstats/api/app.py tests/test_event_updates.py tests/test_events_api.py
git commit -m "add event updates, review queue and events api"
```

---

### Task 8: Stats derivation + stats API

**Files:**
- Create: `src/hoopstats/stats.py`, `src/hoopstats/api/stats.py`, `tests/test_stats.py`
- Modify: `src/hoopstats/api/app.py`

**Interfaces:**
- Consumes: `effective_event`, `list_events` from `events.py`; `get_game` from `games.py`; `get_team` from `rosters.py`.
- Produces:
  - `STAT_FIELDS = ("pts","fgm","fga","tpm","tpa","ftm","fta","reb","ast","stl","blk","tov","pf")`
  - `game_stats(conn, game_id: int) -> dict`:
    - `players`: one row per roster player of both teams — home team players first (ordered by player id), then away team players; keys `player_id, name, number, team_id, minutes` + all `STAT_FIELDS`.
    - `teams`: `{"home": {team_id, name} + STAT_FIELDS, "away": {...}}`.
    - `shots`: confirmed `shot` events with non-null `x` and `y`, ordered by `start_s, id`; keys `event_id, player_id, team_id, made, points, x, y, start_s`.
    - `pending_count`: number of `pending` events in the game.
  - Route: `GET /api/games/{game_id}/stats`.

- [ ] **Step 1: Write failing tests**

`tests/test_stats.py`
```python
import pytest
from hoopstats import events, games, rosters, tracks
from hoopstats.errors import NotFound
from hoopstats.events import CandidateEvent
from hoopstats.stats import STAT_FIELDS, game_stats


def _setup(conn):
    h = rosters.create_team(conn, "Home")
    a = rosters.create_team(conn, "Away")
    g = games.create_game(conn, "G", h["id"], a["id"])
    p1 = rosters.add_player(conn, h["id"], "Ana", "23")
    p2 = rosters.add_player(conn, a["id"], "Bea", "11")
    return g, p1, p2


def test_box_score_team_totals_and_shots(conn):
    g, p1, p2 = _setup(conn)
    rosters.add_player(conn, p1["team_id"], "Cid", "5")
    mk = lambda *a, **k: events.create_manual_event(conn, g["id"], *a, **k)
    mk("shot", 10, {"made": True, "points": 3, "x": 5, "y": 6}, player_id=p1["id"])
    mk("shot", 20, {"made": False, "points": 2}, player_id=p1["id"])
    mk("shot", 30, {"made": True, "points": 2, "x": 7, "y": 6}, player_id=p2["id"])
    mk("free_throw", 40, {"made": True}, player_id=p1["id"])
    mk("free_throw", 45, {"made": False}, player_id=p1["id"])
    mk("rebound", 50, {}, player_id=p1["id"])
    mk("assist", 55, {}, player_id=p1["id"])
    mk("steal", 56, {}, player_id=p2["id"])
    mk("block", 57, {}, player_id=p1["id"])
    mk("turnover", 58, {}, team_id=p1["team_id"])
    mk("foul", 59, {}, player_id=p2["id"])

    t = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    tracks.assign_segment_player(conn, t["segments"][0]["id"], p1["id"])
    events.replace_pending_auto_events(conn, g["id"], [CandidateEvent(type="shot", start_s=61, confidence=0.1, detector="d", detector_version="1", payload={"made": True, "points": 3}, track_id=t["id"])], {"shot": 0.85})
    pending = events.list_events(conn, g["id"], status="pending")[0]
    events.update_event(conn, pending["id"], {"status": "rejected"})
    events.replace_pending_auto_events(conn, g["id"], [CandidateEvent(type="rebound", start_s=70, confidence=0.1, detector="d", detector_version="1", payload={}, track_id=t["id"])], {"shot": 0.85})

    stats = game_stats(conn, g["id"])
    rows = {r["number"]: r for r in stats["players"]}
    assert [r["number"] for r in stats["players"]] == ["23", "5", "11"]
    zero = {k: 0 for k in STAT_FIELDS}
    assert {k: rows["23"][k] for k in STAT_FIELDS} == {**zero, "pts": 4, "fgm": 1, "fga": 2, "tpm": 1, "tpa": 1, "ftm": 1, "fta": 2, "reb": 1, "ast": 1, "blk": 1}
    assert {k: rows["5"][k] for k in STAT_FIELDS} == zero
    assert {k: rows["11"][k] for k in STAT_FIELDS} == {**zero, "pts": 2, "fgm": 1, "fga": 1, "stl": 1, "pf": 1}
    home, away = stats["teams"]["home"], stats["teams"]["away"]
    assert {k: home[k] for k in STAT_FIELDS} == {**zero, "pts": 4, "fgm": 1, "fga": 2, "tpm": 1, "tpa": 1, "ftm": 1, "fta": 2, "reb": 1, "ast": 1, "blk": 1, "tov": 1}
    assert {k: away[k] for k in STAT_FIELDS} == {**zero, "pts": 2, "fgm": 1, "fga": 1, "stl": 1, "pf": 1}
    assert [(s["points"], s["made"], s["x"]) for s in stats["shots"]] == [(3, True, 5.0), (2, True, 7.0)]
    assert stats["pending_count"] == 1


def test_minutes_union(conn):
    g, p1, p2 = _setup(conn)
    t1 = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=p1["team_id"])
    t2 = tracks.create_track(conn, g["id"], "player", 50, 150, team_id=p1["team_id"])
    tracks.assign_segment_player(conn, t1["segments"][0]["id"], p1["id"])
    tracks.assign_segment_player(conn, t2["segments"][0]["id"], p1["id"])
    stats = game_stats(conn, g["id"])
    by_id = {r["player_id"]: r for r in stats["players"]}
    assert by_id[p1["id"]]["minutes"] == pytest.approx(150 / 60)
    assert by_id[p2["id"]]["minutes"] == 0


def test_auto_event_moves_from_team_to_player(conn):
    g, p1, p2 = _setup(conn)
    t = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    events.replace_pending_auto_events(conn, g["id"], [CandidateEvent(type="shot", start_s=10, confidence=0.9, detector="d", detector_version="1", payload={"made": True, "points": 3}, track_id=t["id"])], {"shot": 0.85})
    s1 = game_stats(conn, g["id"])
    ana = [r for r in s1["players"] if r["player_id"] == p1["id"]][0]
    assert ana["pts"] == 0 and s1["teams"]["home"]["pts"] == 3
    tracks.assign_segment_player(conn, t["segments"][0]["id"], p1["id"])
    s2 = game_stats(conn, g["id"])
    ana = [r for r in s2["players"] if r["player_id"] == p1["id"]][0]
    assert ana["pts"] == 3 and s2["teams"]["home"]["pts"] == 3 and s2["shots"] == []


def test_pending_excluded_and_counted(conn):
    g, p1, p2 = _setup(conn)
    t = tracks.create_track(conn, g["id"], "player", 0, 600)
    events.replace_pending_auto_events(conn, g["id"], [CandidateEvent(type="shot", start_s=10, confidence=0.2, detector="d", detector_version="1", payload={"made": True, "points": 2, "x": 1, "y": 2}, track_id=t["id"])], {"shot": 0.85})
    s = game_stats(conn, g["id"])
    assert s["pending_count"] == 1 and s["shots"] == [] and all(r["pts"] == 0 for r in s["players"])
    assert s["teams"]["home"]["pts"] == 0 and s["teams"]["away"]["pts"] == 0


def test_stats_api(client):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    p = client.post(f"/api/teams/{h['id']}/players", json={"name": "Ana", "number": "23"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    client.post(f"/api/games/{g['id']}/events", json={"type": "shot", "start_s": 10, "player_id": p["id"], "payload": {"made": True, "points": 3}})
    r = client.get(f"/api/games/{g['id']}/stats")
    assert r.status_code == 200 and r.json()["teams"]["home"]["pts"] == 3
    assert client.get("/api/games/999/stats").status_code == 404
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_stats.py -v`
Expected: `ImportError: cannot import name 'stats'`.

- [ ] **Step 3: Implement**

`stats.py`:
- Player rows initialized to zeros for every player of home then away team (via `list_teams`-style query scoped to game teams ordered by `team_id` in `(home, away)` then `player.id`).
- Iterate `list_events(conn, game_id, status="confirmed")`; pick bucket = player row for `e["player_id"]`, else team bucket for `e["team_id"]` when it is home/away; skip if neither. Apply counting by type: `shot` → `fga += 1`; if `points == 3`: `tpa += 1`; if `made`: `fgm += 1`, `pts += points`, and if `points == 3`: `tpm += 1`. `free_throw` → `fta += 1`; if made: `ftm += 1`, `pts += 1`. `rebound/assist/steal/block/turnover/foul` → `reb/ast/stl/blk/tov/pf += 1`. Add player rows into their team bucket first, then team-only events land in team buckets directly.
- `minutes`: for each player, collect `(start_s, end_s)` of segments whose track has `kind == "player"` and `player_id == player`, merge overlapping intervals, sum lengths, `/ 60.0`.
- `shots`: from confirmed shots with `payload.get("x") is not None and payload.get("y") is not None`.
- `pending_count`: single `COUNT(*)` query with `status='pending'`.

`api/stats.py`: `GET /api/games/{game_id}/stats` → `game_stats(conn, game_id)`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest -v`
Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/hoopstats/stats.py src/hoopstats/api/stats.py src/hoopstats/api/app.py tests/test_stats.py
git commit -m "add derived box score, team totals, shot chart and stats api"
```

## Self-review notes

- Spec coverage for plan 1: teams/players reuse, game creation + video upload, court standards, calibration + presets, capability/status fields, tracks/segments + identity rules, manual/auto events + confidence gating, frozen facts + segment-following player, repeat-safe pending replacement, review ordering, derived stats (players, team totals, shot chart, minutes, pending count), periods. Left to later plans: pipeline stages, detectors, start-over/reprocess flows, web UI, and `capabilities`/`status` producers.
- Signatures used across tasks match (`effective_event` shape shared by events API and stats; `resolve_segment_player`, `period_at`, `COURT_STANDARDS` imported where named).
