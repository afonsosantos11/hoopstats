# HoopStats Processing Pipeline (Plan 2 of 3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn an uploaded game video into tracking artifacts, identities, capability flags and automatic shot/assist/rebound candidates through a background worker, with calibration edits re-deriving pending candidates and an explicit restart.

**Architecture:** Plan 2 of 3 (Plan 1 = core service, done; Plan 3 = web UI). A `hoopstats.pipeline` package: `state` (DB-backed job queue), `video` (ffmpeg probe/frames), `court` (auto court detection + camera-motion detection), `detect` + `tracking` (pluggable detector, IoU tracker, team colour clusters, artifact file), `identity` (jersey reads → auto assignment), `geometry` + `detectors` (rules over tracking data), `runner` + `worker` (orchestration, in-process background thread), plus `api/pipeline.py` routes. Core service gains `processing`/`jersey_reads` tables, `events.related_event_id`, track-team correction, and calibration-edit hooks.

**Tech Stack:** Python 3.13, uv, OpenCV 5 (`opencv-python-headless`), numpy, ffmpeg/ffprobe binaries, optional `ultralytics` extra (`cv`) for YOLO detection, optional `tesseract` binary for jersey numbers, pytest.

**Spec:** `docs/superpowers/specs/2026-12-19-hoopstats-design.md`

## Global Constraints

- Single user, local-only, no authentication. Dependencies limited to the Tech Stack; `opencv-python-headless` becomes a required dependency, `ultralytics` is optional under `[project.optional-dependencies] cv` and must be imported lazily inside `YoloDetector.__init__`.
- Domain errors (`NotFound` → 404, `Invalid` → 422, `Conflict` → 409) only; routers import only `hoopstats.api.deps` and domain/pipeline modules, never `hoopstats.api.app`.
- Auto-confirm thresholds `{"shot": 0.85, "assist": 0.8, "rebound": 0.8}`, fallback `0.85`; `confidence >= threshold` confirms. An auto event's player follows its track segment unless the event has an explicit `player_id` override; manual events carry player/team explicitly.
- Half-open intervals `start_s <= t < end_s`. Midpoint/first-visit times are plain floats; all persisted numbers must be finite.
- Court coordinates are meters, origin at a court corner, x along the length, y along the width (FIBA 28×15, NBA 28.65×15.24). Hoop court points: FIBA `(1.575, 7.5)` and `(26.425, 7.5)`; NBA `(1.600, 7.62)` and `(27.050, 7.62)` (baseline offset 1.6 m, length 28.65 → 27.05). Three-point distance: FIBA 6.75 m, NBA 7.24 m.
- Confirmed/rejected/manual events are never changed by pipeline reruns; only `pending` auto events are replaced. `restart_analysis` is the only explicit destructive reset and keeps video, rosters, manual events and saved calibration presets (and manual/preset calibration).
- Writing more than one row runs inside `with conn:`. All functions live under `src/hoopstats/`, tests under `tests/`.
- Tests needing `ffmpeg`/`ffprobe` use real binaries on PATH (CI installs ffmpeg; on this NixOS host run tests through `nix shell nixpkgs#ffmpeg nixpkgs#uv -c ...` with the LD_LIBRARY_PATH below). No test requires `ultralytics` or a real `tesseract` binary.
- On this NixOS host: `LD_LIBRARY_PATH=/nix/store/d6i021xi2xx5fimndsh1crvm1p4wvr34-gcc-15.3.0-lib/lib64:/nix/store/a355iqyh4f55dya7p99dvh8bxhp9haph-zlib-1.4/lib`, tests run with `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest -q`. `uv run ruff` fails on this host; use `nix shell nixpkgs#ruff -c ruff ...` or `nix shell nixpkgs#uv -c uv run pre-commit run --all-files`.

## Review Focus

Inputs/failure modes the spec implies that the tasks below pin with tests:

1. A job fails mid-run (missing detector extra, unreadable video) → processing becomes `failed` with an error and `games.status = failed`, the worker thread survives and handles the next job (Task 9).
2. Invalid non-finite/out-of-range candidate relations (`related_index` out of range, self-reference, assist/rebound pointing at a non-shot) → `Invalid`, transactional rollback keeps existing pending events (Task 1).
3. Camera motion or missing/hidden hoops → detectors disabled in capabilities and no auto candidates emitted, never guessed (Tasks 4, 9).
4. A track switches players / reference team colour is wrong → `PUT /api/tracks/{id}` correction, jersey auto-assign rejects ambiguous numbers (duplicate number on both teams without a team, low share, low confidence), leaving the segment unassigned (Tasks 6, 9).
5. Calibration change or court-standard change after analysis → confirmed/rejected/manual events and tracks untouched, pending auto events regenerated from stored artifacts without video re-analysis; `restart` clears auto events, identities, auto calibration and capabilities while keeping manual events and presets (Tasks 2, 9).

## File Structure

- `src/hoopstats/db.py` — new `processing`, `jersey_reads` tables; `events.related_event_id` column + additive migration.
- `src/hoopstats/events.py` — `CandidateEvent.related_index`, relation resolution + confirm gating, `related_event_id` in output.
- `src/hoopstats/games.py` — `set_video_meta`, clearing calibration when `court_standard` changes.
- `src/hoopstats/calibration.py` — `store_auto_calibration`.
- `src/hoopstats/tracks.py` — `set_track_team`.
- `src/hoopstats/pipeline/__init__.py`
- `src/hoopstats/pipeline/state.py` — processing rows, queue ops, reset.
- `src/hoopstats/pipeline/video.py` — `probe_video`, `extract_frame`, `iter_frames`.
- `src/hoopstats/pipeline/court.py` — `detect_court`, `estimate_camera_motion`, `detect_camera_motion`.
- `src/hoopstats/pipeline/detect.py` — `Detection`, `Detector`, `YoloDetector`, `default_detector_factory`.
- `src/hoopstats/pipeline/tracking.py` — `track_video`, `classify_teams`, `store_tracks`, artifact file I/O, dataclasses.
- `src/hoopstats/pipeline/identity.py` — jersey readers, read storage, auto assignment, `list_jersey_reads`.
- `src/hoopstats/pipeline/geometry.py` — hoop projection, box helpers.
- `src/hoopstats/pipeline/detectors/{__init__,base,shot,assist,rebound}.py` — `DetectedEvent`, `DetectorContext`, registry, detectors.
- `src/hoopstats/pipeline/runner.py` — `run_analysis`, `run_redetect`, `build_capabilities`.
- `src/hoopstats/pipeline/worker.py` — `PipelineWorker` (DB queue loop, background thread, error capture).
- `src/hoopstats/api/{app,deps,games,calibration,identity,pipeline}.py` — worker dependency, lifespan stop, new routes, edit hooks.
- `pyproject.toml`, `.github/workflows/ci.yml`, `shell.nix`, `README.md`, `CONTRIBUTING.md` — deps, cv extra, CI ffmpeg, docs.
- `tests/test_*.py` — one file per task listed below.

---

### Task 1: Deps, CI, schema additions and event relations

**Files:**
- Modify: `pyproject.toml`, `.github/workflows/ci.yml`, `src/hoopstats/db.py`, `src/hoopstats/events.py`, `tests/test_app.py`
- Create: `shell.nix`, `tests/test_event_relations.py`

**Interfaces:**
- Consumes: existing `events.CandidateEvent`, `events.replace_pending_auto_events`, `events.effective_event`, `db.open_db`, `db.SCHEMA`.
- Produces:
  - `CandidateEvent.related_index: int | None = None` (extra field, default None).
  - Event dicts include `"related_event_id": int | None`; DB column `events.related_event_id`.
  - Tables `processing(game_id PK, kind, stage, status, progress, error, updated_at)` and `jersey_reads(id, track_id, number, confidence, at_s)` in `db.SCHEMA`.
  - `open_db` adds missing `events.related_event_id` via `ALTER TABLE` for pre-existing DBs.
  - pyproject dependency `opencv-python-headless`; `[project.optional-dependencies] cv = ["ultralytics>=8.3"]`; CI installs ffmpeg.

- [ ] **Step 1: Write failing tests**

`tests/test_event_relations.py`
```python
import pytest
from hoopstats import events, games, rosters, tracks
from hoopstats.errors import Invalid
from tests.helpers import setup_game, make_candidate


def _ready(conn):
    g, p1, p2 = setup_game(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], p1["id"])
    return g, p1, p2, track["id"]


def _shot(tid, **kw):
    defaults = dict(type="shot", start_s=10.0, payload={"made": True, "points": 2}, track_id=tid, confidence=0.9)
    return make_candidate(**{**defaults, **kw})


def _assist(tid, related_index):
    return events.CandidateEvent(
        type="assist", start_s=10.0, confidence=0.9, detector="d", detector_version="1",
        payload={}, track_id=tid, related_index=related_index,
    )


def test_assist_links_to_confirmed_shot(conn):
    g, p1, p2, tid = _ready(conn)
    counts = events.replace_pending_auto_events(conn, g["id"], [_shot(tid), _assist(tid, 0)], {"shot": 0.85, "assist": 0.8})
    assert counts == {"confirmed": 2, "pending": 0}
    got = events.list_events(conn, g["id"])
    shot, assist = [e for e in got if e["type"] == "shot"][0], [e for e in got if e["type"] == "assist"][0]
    assert assist["related_event_id"] == shot["id"] and shot["related_event_id"] is None


def test_assist_stays_pending_when_shot_pending(conn):
    g, p1, p2, tid = _ready(conn)
    counts = events.replace_pending_auto_events(
        conn, g["id"],
        [_shot(tid, confidence=0.5), _assist(tid, 0)],
        {"shot": 0.85, "assist": 0.8},
    )
    assert counts == {"confirmed": 0, "pending": 2}
    by_type = {e["type"]: e for e in events.list_events(conn, g["id"])}
    assert by_type["shot"]["status"] == "pending"
    assert by_type["assist"]["status"] == "pending"
    assert by_type["assist"]["related_event_id"] == by_type["shot"]["id"]


def test_relation_validation(conn):
    g, p1, p2, tid = _ready(conn)
    a = _assist(tid, 0)  # self-reference
    for bad in (
        [a],
        [_shot(tid), _assist(tid, 5)],
        [_shot(tid), events.CandidateEvent(type="assist", start_s=10, confidence=0.9, detector="d", detector_version="1", payload={}, track_id=tid, related_index=True)],
        [_shot(tid), events.CandidateEvent(type="rebound", start_s=10, confidence=0.9, detector="d", detector_version="1", payload={}, track_id=tid, related_index=0)],
        [_shot(tid), _assist(tid, 0), events.CandidateEvent(type="shot", start_s=11, confidence=0.9, detector="d", detector_version="1", payload={"made": True, "points": 2}, track_id=tid, related_index=0)],
    ):
        with pytest.raises(Invalid):
            events.replace_pending_auto_events(conn, g["id"], bad, {"shot": 0.85, "assist": 0.8})
    # rollback kept existing confirmed rows and pending list unchanged
    assert events.list_events(conn, g["id"]) == []


def test_rollback_preserves_existing_pending(conn):
    g, p1, p2, tid = _ready(conn)
    events.replace_pending_auto_events(conn, g["id"], [_shot(tid, confidence=0.1, start_s=5)], {"shot": 0.85})
    pending_before = events.list_events(conn, g["id"], status="pending")
    with pytest.raises(Invalid):
        events.replace_pending_auto_events(conn, g["id"], [_assist(tid, 3)], {"shot": 0.85})
    assert [e["id"] for e in events.list_events(conn, g["id"], status="pending")] == [e["id"] for e in pending_before]


def test_relational_candidate_requires_target_shot(conn):
    g, p1, p2, tid = _ready(conn)
    shot = _shot(tid)
    rebound = events.CandidateEvent(type="rebound", start_s=12, confidence=0.3, detector="d", detector_version="1", payload={}, track_id=tid, related_index=0)
    assist = _assist(tid, 1)  # points at the rebound, not a shot
    with pytest.raises(Invalid):
        events.replace_pending_auto_events(conn, g["id"], [shot, rebound, assist], {"shot": 0.85})
```

`tests/helpers.py` is unchanged (`make_candidate` already accepts `type`, `payload`, `track_id`, `confidence`, `start_s`). Add to `tests/test_app.py`:
```python
def test_open_db_adds_relation_column_to_old_db(tmp_path):
    import sqlite3
    from hoopstats.db import open_db

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    old = sqlite3.connect(data_dir / "hoopstats.db")
    old.execute("CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, game_id INTEGER NOT NULL, type TEXT NOT NULL, status TEXT NOT NULL, source TEXT NOT NULL, start_s REAL NOT NULL, payload_json TEXT NOT NULL)")
    old.commit()
    old.close()
    conn = open_db(data_dir)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(events)")}
    assert "related_event_id" in cols
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"processing", "jersey_reads"} <= tables
    conn.close()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_event_relations.py tests/test_app.py -v` (with the LD_LIBRARY_PATH above)
Expected: fails — `CandidateEvent` unexpected keyword `related_index`.

- [ ] **Step 3: Implement**

`pyproject.toml`: `dependencies = ["fastapi>=0.115", "uvicorn>=0.30", "numpy>=2.0", "python-multipart>=0.0.9", "opencv-python-headless>=4.10"]` and
```toml
[project.optional-dependencies]
cv = ["ultralytics>=8.3"]
```
Run `LD_LIBRARY_PATH=... nix shell nixpkgs#uv -c uv lock` (or `uv add opencv-python-headless`) to update `uv.lock`; commit the lockfile.

`.github/workflows/ci.yml`: add a step before the pytest step:
```yaml
      - run: sudo apt-get update && sudo apt-get install -y ffmpeg
```

`shell.nix` (NixOS dev shell):
```nix
{ pkgs ? import <nixpkgs> {} }:
pkgs.mkShell {
  packages = [ pkgs.uv pkgs.ffmpeg pkgs.tesseract ];
  env.LD_LIBRARY_PATH = pkgs.lib.makeLibraryPath [ pkgs.zlib pkgs.stdenv.cc.cc.lib ];
}
```

`db.py`: add `related_event_id INTEGER REFERENCES events(id) ON DELETE SET NULL` to the `events` CREATE TABLE (before `created_at`), add `processing` and `jersey_reads` tables exactly as in Interfaces, and after `conn.executescript(SCHEMA)` in `open_db`:
```python
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(events)")}
    if "related_event_id" not in cols:
        conn.execute("ALTER TABLE events ADD COLUMN related_event_id INTEGER REFERENCES events(id) ON DELETE SET NULL")
        conn.commit()
```

`events.py`:
- `CandidateEvent` gains `related_index: int | None = None`.
- `effective_event` output adds `"related_event_id": row["related_event_id"]`.
- `replace_pending_auto_events`: validate before deleting. For each candidate with `related_index is not None`: if `isinstance(idx, bool) or not isinstance(idx, int)` or not `0 <= idx < len(candidates)` or `idx == position` → `Invalid("invalid related_index")`; if `candidate.type not in ("assist", "rebound")` → `Invalid("only assist and rebound candidates can reference another event")`; if `candidates[idx].type != "shot"` → `Invalid("assist/rebound candidates must reference a shot")`.
- Insert every candidate as `pending` with `related_event_id` NULL and remember the inserted row id per position. Inside the same `with conn:` block: for each position with `related_index`, `UPDATE events SET related_event_id = ? WHERE id = ?` to `ids[idx]`. Then compute final statuses in two passes (positions without `related_index` first, then positions with one): `threshold = thresholds.get(type, DEFAULT_THRESHOLD)`; `effective = effective_event(...)`; resolvable = player or team; `confirmed = candidate.confidence >= threshold and resolvable`; for relational candidates also require the target row's final status == `"confirmed"`; update confirmed rows with `status='confirmed', decided_at=datetime('now')`; increment counts. (Any exception rolls back the delete+inserts.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_event_relations.py tests/test_events.py tests/test_app.py -v`
Expected: all pass (existing event tests still green).

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml uv.lock .github/workflows/ci.yml shell.nix src/hoopstats/db.py src/hoopstats/events.py tests/test_app.py tests/test_event_relations.py
git commit -m "add pipeline schema, event relations and video tooling deps"
```

---

### Task 2: Processing state and job queue

**Files:**
- Create: `src/hoopstats/pipeline/__init__.py`, `src/hoopstats/pipeline/state.py`, `tests/test_processing_state.py`

**Interfaces:**
- Consumes: `db`, `errors`, `games.get_game`/`game_dir`, `tracks` tables, `events` tables.
- Produces:
  - `PIPELINE_STAGES = ("probe", "calibrating", "tracking", "identity", "detecting")`, `JOB_KINDS = ("full", "redetect")`.
  - `TRACKING_ARTIFACT_FILENAME = "tracking.json"`, `tracking_artifact_path(settings: Settings, game_id: int) -> Path` (`game_dir(settings, game_id) / TRACKING_ARTIFACT_FILENAME`).
  - `get_processing(conn, game_id: int) -> dict` — keys `game_id, kind, stage, status, progress, error, updated_at`; no row → `kind=None, stage=None, status="idle", progress=0.0, error=None, updated_at=None`.
  - `start_analysis(conn, game_id: int) -> dict`
  - `restart_analysis(conn, game_id: int) -> dict`
  - `reset_analysis(conn, game_id: int) -> dict`
  - `schedule_redetect(conn, settings: Settings, game_id: int) -> bool`
  - `claim_next_job(conn) -> tuple[int, str] | None`
  - `mark_stage(conn, game_id: int, stage: str, progress: float) -> dict`
  - `finish_job(conn, game_id: int) -> dict`
  - `fail_job(conn, game_id: int, error: str) -> dict`

- [ ] **Step 1: Write failing tests**

`tests/test_processing_state.py`
```python
import pytest
from hoopstats import calibration, events, games, rosters, tracks
from hoopstats.config import Settings
from hoopstats.errors import Conflict, Invalid, NotFound
from hoopstats.pipeline import state


def _game_with_video(conn, settings):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    p = rosters.add_player(conn, h["id"], "Ana", "23")
    g = games.create_game(conn, "G", h["id"], a["id"])
    with conn:
        conn.execute("UPDATE games SET video_path = ?, status = 'uploaded' WHERE id = ?", (f"games/{g['id']}/source.mp4", g["id"]))
    return g, h, a, p


def test_start_get_finish_and_failure(conn, settings):
    g, h, a, p = _game_with_video(conn, settings)
    assert state.get_processing(conn, g["id"])["status"] == "idle"
    started = state.start_analysis(conn, g["id"])
    assert started["kind"] == "full" and started["status"] == "queued" and started["progress"] == 0.0
    assert games.get_game(conn, g["id"])["status"] == "processing"
    with pytest.raises(Conflict):
        state.start_analysis(conn, g["id"])
    job = state.claim_next_job(conn)
    assert job == (g["id"], "full")
    assert state.claim_next_job(conn) is None
    cur = state.get_processing(conn, g["id"])
    assert (cur["status"], cur["stage"]) == ("running", "probe")
    state.mark_stage(conn, g["id"], "tracking", 0.35)
    assert state.get_processing(conn, g["id"])["stage"] == "tracking"
    with pytest.raises(Invalid):
        state.mark_stage(conn, g["id"], "bogus", 0.4)
    with pytest.raises(Invalid):
        state.mark_stage(conn, g["id"], "tracking", 1.5)
    done = state.finish_job(conn, g["id"])
    assert (done["status"], done["stage"], done["progress"]) == ("done", "done", 1.0)
    assert games.get_game(conn, g["id"])["status"] == "ready"

    g2, *_ = _game_with_video(conn, settings)
    state.start_analysis(conn, g2["id"])
    state.claim_next_job(conn)
    failed = state.fail_job(conn, g2["id"], "video tools not available")
    assert failed["status"] == "failed" and failed["error"] == "video tools not available"
    assert games.get_game(conn, g2["id"])["status"] == "failed"


def test_unknown_game(conn, settings):
    with pytest.raises(NotFound):
        state.start_analysis(conn, 999)
    with pytest.raises(NotFound):
        state.get_processing(conn, 999)
    with pytest.raises(NotFound):
        state.reset_analysis(conn, 999)


def test_start_requires_video(conn, settings):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    g = games.create_game(conn, "G", h["id"], a["id"])
    with pytest.raises(Invalid):
        state.start_analysis(conn, g["id"])


def test_restart_resets_auto_results_and_keeps_manual(conn, settings):
    import json

    g, h, a, p = _game_with_video(conn, settings)
    manual = events.create_manual_event(conn, g["id"], "rebound", 5, {}, player_id=p["id"])
    track = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=h["id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], p["id"])
    events.replace_pending_auto_events(
        conn, g["id"],
        [events.CandidateEvent(type="shot", start_s=10, confidence=0.9, detector="d", detector_version="1", payload={"made": True, "points": 2}, track_id=track["id"])],
        {"shot": 0.85},
    )
    auto_cal = {"source": "auto", "points": [], "homography": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "preset_id": None, "quality": 0.9}
    with conn:
        conn.execute("INSERT INTO jersey_reads (track_id, number, confidence, at_s) VALUES (?, '23', 0.95, 1.0)", (track["id"],))
        conn.execute("UPDATE games SET calibration_json = ? WHERE id = ?", (json.dumps(auto_cal), g["id"]))
    games.set_capabilities(conn, g["id"], {"calibration": {"available": True}})

    queued = state.restart_analysis(conn, g["id"])
    assert queued["status"] == "queued" and queued["kind"] == "full"
    remaining = events.list_events(conn, g["id"])
    assert [e["id"] for e in remaining] == [manual["id"]]
    assert tracks.list_tracks(conn, g["id"]) == []
    assert conn.execute("SELECT COUNT(*) AS n FROM jersey_reads").fetchone()["n"] == 0
    game = games.get_game(conn, g["id"])
    assert game["capabilities"] == {} and game["status"] == "processing"
    assert game["calibration"] is None and game["duration_s"] is None and game["fps"] is None
    assert game["video_path"] == f"games/{g['id']}/source.mp4"
```

Add in the same file:
```python
def test_reset_keeps_manual_calibration_and_preset(conn, settings):
    g, h, a, p = _game_with_video(conn, settings)
    square = [
        {"u": 100, "v": 500, "x": 0, "y": 0}, {"u": 900, "v": 500, "x": 28, "y": 0},
        {"u": 900, "v": 100, "x": 28, "y": 15}, {"u": 100, "v": 100, "x": 0, "y": 15},
    ]
    calibration.set_game_calibration(conn, g["id"], points=square)
    state.reset_analysis(conn, g["id"])
    game = games.get_game(conn, g["id"])
    assert game["calibration"] is not None and game["calibration"]["source"] == "manual"
    preset = calibration.create_preset(conn, "Cam", "FIBA", square)
    calibration.set_game_calibration(conn, g["id"], preset_id=preset["id"])
    state.reset_analysis(conn, g["id"])
    assert games.get_game(conn, g["id"])["calibration"]["source"] == "preset"


def test_schedule_redetect(conn, settings):
    g, h, a, p = _game_with_video(conn, settings)
    assert state.schedule_redetect(conn, settings, g["id"]) is False  # no artifact
    state.tracking_artifact_path(settings, g["id"]).parent.mkdir(parents=True, exist_ok=True)
    state.tracking_artifact_path(settings, g["id"]).write_text("{}")
    assert state.schedule_redetect(conn, settings, g["id"]) is True
    cur = state.get_processing(conn, g["id"])
    assert (cur["kind"], cur["status"], cur["stage"]) == ("redetect", "queued", "detecting")
    assert games.get_game(conn, g["id"])["status"] == "processing"
    assert state.schedule_redetect(conn, settings, g["id"]) is False  # queued already
    state.claim_next_job(conn)
    assert state.schedule_redetect(conn, settings, g["id"]) is False  # running already
    state.finish_job(conn, g["id"])
    assert state.schedule_redetect(conn, settings, g["id"]) is True
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_processing_state.py -v`
Expected: `ImportError: cannot import name 'state'`.

- [ ] **Step 3: Implement**

Create `pipeline/__init__.py` (empty) and `pipeline/state.py`.

- `_row_dict(row)` maps columns; `updated_at` from DB.
- `start_analysis`: `game = get_game`; `game["video_path"] is None` → `Invalid("no video uploaded")`; if processing row exists and `status in ("queued", "running")` → `Conflict("analysis already in progress")`; upsert row (`INSERT INTO processing (game_id, kind, stage, status, progress, error, updated_at) VALUES (?, 'full', NULL, 'queued', 0, NULL, datetime('now')) ON CONFLICT(game_id) DO UPDATE SET kind='full', stage=NULL, status='queued', progress=0, error=NULL, updated_at=datetime('now')`); `UPDATE games SET status='processing' WHERE id=?`; return `get_processing`.
- `reset_analysis`: `get_game`; in one `with conn:`: `DELETE FROM events WHERE game_id=? AND source='auto'`; `DELETE FROM jersey_reads WHERE track_id IN (SELECT id FROM tracks WHERE game_id=?)`; `DELETE FROM tracks WHERE game_id=?`; `DELETE FROM processing WHERE game_id=?`; read game calibration before; if calibration source == "auto": clear `calibration_json=NULL, camera_preset_id=NULL`; reset `capabilities_json='{}'`, `duration_s=NULL`, `fps=NULL`, status to `'uploaded'` if video_path else `'created'`. Return `get_game`.
- `restart_analysis`: `get_game`; require video; if processing row status in queued/running → `Conflict`; `reset_analysis`; then `start_analysis`.
- `schedule_redetect`: `get_game`; if `game["video_path"] is None` or not `tracking_artifact_path(settings, game_id).is_file()` → return `False`; current = `get_processing`; if current status in ("queued", "running") → `False`; upsert row kind='redetect', status='queued', stage='detecting', progress 0, error NULL; `UPDATE games SET status='processing'`; return `True`.
- `claim_next_job`: in one `with conn:` select `game_id, kind` from processing `WHERE status='queued' ORDER BY updated_at, game_id LIMIT 1`; if none return None; update row status='running', stage = 'probe' if kind == 'full' else 'detecting', progress=0, error=NULL, updated_at=datetime('now'); update games status='processing'; return `(game_id, kind)`.
- `mark_stage`: processing row must exist else `NotFound`; stage in PIPELINE_STAGES else `Invalid`; progress finite number in `[0, 1]` (reject bool/NaN) else `Invalid`; update stage/progress/updated_at; return `get_processing`.
- `finish_job`: row exists else NotFound; set status='done', stage='done', progress=1.0, error=NULL, updated_at; games.status='ready'; return.
- `fail_job`: row exists; error non-empty string (trim to 1000 chars); status='failed', error=..., updated_at; games.status='failed'; return.
- `get_processing`: game exists else NotFound; row → dict; else idle defaults.

- [ ] **Step 4: Run tests to verify they pass**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_processing_state.py -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/hoopstats/pipeline/__init__.py src/hoopstats/pipeline/state.py tests/test_processing_state.py
git commit -m "add processing state, job queue and reset semantics"
```

---

### Task 3: Video probe and frame extraction

**Files:**
- Create: `src/hoopstats/pipeline/video.py`, `tests/test_video.py`

**Interfaces:**
- Consumes: `errors.Invalid`, system `ffprobe`/`ffmpeg` binaries, numpy.
- Produces:
  - `@dataclass(frozen=True) class VideoInfo: duration_s: float; fps: float; width: int; height: int`
  - `probe_video(path: Path) -> VideoInfo`
  - `extract_frame(path: Path, at_s: float, width: int, height: int) -> np.ndarray` (BGR `(height, width, 3)` uint8)
  - `iter_frames(path: Path, fps: float, width: int, height: int, *, max_frames: int | None = None) -> Iterator[tuple[int, float, np.ndarray]]` yielding `(index, t, frame)` with `t = index / fps`.

- [ ] **Step 1: Write failing tests**

`tests/test_video.py`
```python
import shutil
import numpy as np
import pytest

from hoopstats.errors import Invalid
from hoopstats.pipeline import video

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg required")


def _make_video(path, *, frames=30, fps=10, width=160, height=120):
    import cv2

    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (width, height))
    assert writer.isOpened()
    for i in range(frames):
        frame = np.zeros((height, width, 3), np.uint8)
        frame[:, :] = (i * 8 % 256, 80, 160)
        writer.write(frame)
    writer.release()
    return path


@pytest.fixture
def clip(tmp_path):
    return _make_video(tmp_path / "clip.avi")


def test_probe_video(clip):
    info = video.probe_video(clip)
    assert info.width == 160 and info.height == 120
    assert info.fps == pytest.approx(10.0, abs=1e-3)
    assert info.duration_s == pytest.approx(3.0, abs=0.15)


def test_probe_rejects_bad_inputs(clip, tmp_path):
    with pytest.raises(Invalid):
        video.probe_video(tmp_path / "missing.avi")
    junk = tmp_path / "junk.avi"
    junk.write_bytes(b"not a video")
    with pytest.raises(Invalid):
        video.probe_video(junk)


def test_extract_frame(clip):
    frame = video.extract_frame(clip, 0.0, 160, 120)
    assert frame.shape == (120, 160, 3) and frame.dtype == np.uint8
    assert int(frame[60, 80, 2]) > int(frame[60, 80, 0])
    early = video.extract_frame(clip, 0.0, 160, 120)
    later = video.extract_frame(clip, 1.5, 160, 120)
    assert abs(int(later[:, :, 0].mean()) - int(early[:, :, 0].mean())) > 15
    with pytest.raises(Invalid):
        video.extract_frame(clip, 50.0, 160, 120)


def test_iter_frames_sampling_and_limit(clip):
    got = list(video.iter_frames(clip, 5.0, 160, 120))
    assert [i for i, _, _ in got] == list(range(15))
    assert got[1][1] == pytest.approx(0.2) and got[-1][1] == pytest.approx(2.8)
    again = video.iter_frames(clip, 5.0, 160, 120)
    assert len(list(again)) == 15
    assert len(list(video.iter_frames(clip, 5.0, 160, 120, max_frames=3))) == 3
    first = [f for _, _, f in video.iter_frames(clip, 5.0, 160, 120, max_frames=1)][0]
    assert first.shape == (120, 160, 3)


def test_missing_binary(monkeypatch, clip):
    monkeypatch.setenv("PATH", "")
    with pytest.raises(Invalid):
        video.probe_video(clip)
    with pytest.raises(Invalid):
        video.extract_frame(clip, 0.0, 160, 120)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_video.py -v`
Expected: `ImportError: cannot import name 'video'`.

- [ ] **Step 3: Implement**

`video.py`:
- helper `_run(cmd, *, text=False)`: `subprocess.run(cmd, capture_output=True, text=text)`; `FileNotFoundError` → `Invalid("ffmpeg/ffprobe not found on PATH")`; `returncode != 0` → `Invalid(f"video command failed: {stderr.strip()[:300]}")`; return stdout.
- `probe_video(path)`: if not `Path(path).is_file()` → `Invalid("video file not found")`; run `["ffprobe","-v","error","-select_streams","v:0","-show_entries","stream=width,height,avg_frame_rate:format=duration","-of","json",str(path)]` with `text=True`; parse JSON; take first stream; fps from `avg_frame_rate` (`num/den`, den != 0); `duration_s` from `format.duration` or stream `duration`; validate all positive finite ints/floats else `Invalid("could not read video metadata")`. Return `VideoInfo(duration_s, fps, width, height)`.
- `extract_frame(path, at_s, width, height)`: validate `at_s` finite ≥ 0 (`Invalid`); run `["ffmpeg","-v","error","-ss",str(float(at_s)),"-i",str(path),"-frames:v","1","-f","rawvideo","-pix_fmt","bgr24","-"]` (bytes); require `len(stdout) == width*height*3` else `Invalid("could not extract frame")`; return `np.frombuffer(stdout, np.uint8).reshape(height, width, 3).copy()`.
- `iter_frames`: `Popen(["ffmpeg","-v","error","-i",str(path),"-vf",f"fps={fps}","-f","rawvideo","-pix_fmt","bgr24","-"], stdout=PIPE, stderr=PIPE)`; loop reading `frame_size` bytes with helper that loops `read` until full or EOF (`bytearray`); on partial/EOF stop; yield `(idx, idx / fps, np.frombuffer(buf, np.uint8).reshape(height, width, 3).copy())`; `max_frames` stop; finally terminate/kill if still running and wait; if returncode not in (0, None) and not stopped by max_frames → read stderr and raise `Invalid(...)`. Wrap `Popen` `FileNotFoundError` → `Invalid("ffmpeg/ffprobe not found on PATH")`. Validate fps finite > 0.

- [ ] **Step 4: Run tests to verify they pass**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_video.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add src/hoopstats/pipeline/video.py tests/test_video.py
git commit -m "add video probe and frame extraction"
```

---

### Task 4: Auto court detection, camera-motion detection, auto calibration storage

**Files:**
- Create: `src/hoopstats/pipeline/court.py`, `tests/test_court_detect.py`
- Modify: `src/hoopstats/calibration.py`

**Interfaces:**
- Consumes: `calibration.compute_homography`, `games.COURT_STANDARDS`, `games.get_game`.
- Produces:
  - `AUTO_CALIBRATION_MIN_QUALITY = 0.7`, `CAMERA_MOTION_MAX_SHIFT = 0.02`.
  - `@dataclass(frozen=True) class CourtDetection: points: list[dict]; homography: list[list[float]]; quality: float`
  - `detect_court(frame_bgr: np.ndarray, court_standard: str = "FIBA") -> CourtDetection | None`
  - `estimate_camera_motion(frames: Sequence[np.ndarray]) -> float` (max per-pair median/phase shift as a fraction of frame width; 0.0 if undetectable/<2 frames)
  - `detect_camera_motion(frames: Sequence[np.ndarray]) -> bool` (`estimate_camera_motion(frames) > CAMERA_MOTION_MAX_SHIFT`)
  - `calibration.store_auto_calibration(conn, game_id: int, points: list[dict], homography: list[list[float]], *, quality: float) -> dict` (returns game dict; sets `calibration_json = {"source": "auto", "points": clean, "homography": homography, "preset_id": None, "quality": quality}`, `camera_preset_id = NULL`; validates quality finite in [0,1]).

- [ ] **Step 1: Write failing tests**

`tests/test_court_detect.py`
```python
import numpy as np
import pytest

from hoopstats import calibration, games, rosters
from hoopstats.errors import Invalid, NotFound
from hoopstats.pipeline import court

QUAD = np.array([[100, 90], [560, 120], [610, 430], [30, 400]], np.int32)


def _court_frame():
    import cv2

    img = np.full((480, 640, 3), (40, 30, 20), np.uint8)
    cv2.fillConvexPoly(img, QUAD, (90, 150, 200))
    cv2.polylines(img, [QUAD], True, (240, 240, 240), 3)
    return img


def test_detect_court_finds_quad():
    det = court.detect_court(_court_frame(), "FIBA")
    assert det is not None
    assert len(det.points) == 4
    assert det.quality >= court.AUTO_CALIBRATION_MIN_QUALITY
    assert {(p["x"], p["y"]) for p in det.points} == {(0.0, 0.0), (28.0, 0.0), (28.0, 15.0), (0.0, 15.0)}
    # each detected point is consistent with its own homography:
    for p in det.points:
        assert calibration.project(det.homography, p["u"], p["v"]) == pytest.approx((p["x"], p["y"]), abs=1e-6)
    detected = sorted((p["u"], p["v"]) for p in det.points)
    expected = sorted((float(x), float(y)) for x, y in QUAD)
    for (du, dv), (eu, ev) in zip(detected, expected):
        assert du == pytest.approx(eu, abs=8) and dv == pytest.approx(ev, abs=8)


def test_detect_court_blank_returns_none():
    assert court.detect_court(np.zeros((240, 320, 3), np.uint8)) is None


def test_detect_court_nba_dims():
    det = court.detect_court(_court_frame(), "NBA")
    assert {(p["x"], p["y"]) for p in det.points} == {(0.0, 0.0), (28.65, 0.0), (28.65, 15.24), (0.0, 15.24)}


def _pattern():
    import cv2

    img = np.zeros((240, 320), np.uint8)
    cv2.rectangle(img, (20, 30), (80, 200), 255, -1)
    cv2.circle(img, (200, 120), 40, 200, -1)
    cv2.line(img, (0, 0), (319, 239), 180, 3)
    return img


def test_camera_motion_static_and_shifted():
    still = [np.dstack([_pattern()] * 3) for _ in range(3)]
    assert court.estimate_camera_motion(still) == pytest.approx(0.0, abs=1e-3)
    assert court.detect_camera_motion(still) is False

    base = _pattern()
    shifted = np.roll(base, 16, axis=1)
    moving = [np.dstack([base] * 3), np.dstack([shifted] * 3)]
    shift = court.estimate_camera_motion(moving)
    assert shift == pytest.approx(16 / 320, abs=0.01)
    assert court.detect_camera_motion(moving) is True
    assert court.estimate_camera_motion([np.dstack([base] * 3), np.dstack([base] * 3)]) == pytest.approx(0.0, abs=1e-3)
    assert court.estimate_camera_motion([]) == 0.0


def test_blank_frames_have_no_motion():
    blank = [np.zeros((240, 320, 3), np.uint8) for _ in range(3)]
    assert court.estimate_camera_motion(blank) == pytest.approx(0.0, abs=1e-3)


def test_store_auto_calibration(conn):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    g = games.create_game(conn, "G", h["id"], a["id"])
    square = [
        {"u": 100, "v": 500, "x": 0, "y": 0}, {"u": 900, "v": 500, "x": 28, "y": 0},
        {"u": 900, "v": 100, "x": 28, "y": 15}, {"u": 100, "v": 100, "x": 0, "y": 15},
    ]
    H = calibration.compute_homography(square)
    game = calibration.store_auto_calibration(conn, g["id"], square, H, quality=0.87)
    assert game["calibration"]["source"] == "auto" and game["calibration"]["quality"] == 0.87
    assert game["camera_preset_id"] is None
    with pytest.raises(Invalid):
        calibration.store_auto_calibration(conn, g["id"], square, H, quality=float("nan"))
    with pytest.raises(Invalid):
        calibration.store_auto_calibration(conn, g["id"], square, H, quality=1.5)
    with pytest.raises(Invalid):
        calibration.store_auto_calibration(conn, g["id"], square[:2], H, quality=0.5)
    with pytest.raises(NotFound):
        calibration.store_auto_calibration(conn, 999, square, H, quality=0.5)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_court_detect.py -v`
Expected: `ImportError: cannot import name 'court'`.

- [ ] **Step 3: Implement**

`court.py`:
- `detect_court(frame_bgr, court_standard="FIBA")`: unknown standard → `Invalid`; `gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)`; `edges = cv2.Canny(gray, 50, 150)`; `edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=2)`; `contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)`; image area `h*w`; iterate contours sorted by `cv2.contourArea` descending; skip area `< 0.05*h*w` or `> 0.98*h*w`; `approx = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)`; need `len(approx) == 4` and `cv2.isContourConvex(approx)`; quality = `min(1.0, max(0.0, cv2.contourArea(c) / max(cv2.contourArea(approx), 1.0)))`; take first valid quad (largest area) and stop. Order its 4 points: centroid, sort clockwise via `atan2` (image coordinates), rotate so index 0 has minimal `u + v`; compute opposite-edge pair lengths `e0 = |p0p1|+|p2p3|`, `e1 = |p1p2|+|p3p0|`; if `e1 > e0` rotate points left by one; map ordered `p0..p3` to court `(0,0),(L,0),(L,W),(0,W)` (mirrored/rotated mappings are geometrically equivalent for hoop/3pt distances because the court is symmetric). Build points `[{"u": float, "v": float, "x": x, "y": y}, ...]`, `homography = compute_homography(points)`, return `CourtDetection(points, homography, float(quality))`. No candidate → `None`.
- `estimate_camera_motion(frames)`: for each consecutive pair: convert to float32 grayscale; `shift, response = cv2.phaseCorrelate(g1, g2)`; if `response < 0.2` skip; `frac = math.hypot(shift[0], shift[1]) / g1.shape[1]`; track max; return `float(max_frac)` (0.0 if none). `detect_camera_motion` = estimate > `CAMERA_MOTION_MAX_SHIFT`.
- `calibration.store_auto_calibration`: `game = get_game(conn, game_id)`; quality finite number (not bool) in [0, 1] else `Invalid`; `clean = _clean_points(points)`; homography validated by `project`-ability? call `_clean_points` and require it be 3×3 numeric finite matrix (`Invalid` otherwise); calibration dict as above; update in `with conn:`; return `get_game`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_court_detect.py tests/test_calibration.py -v`
Expected: court tests pass and calibration tests still green.

- [ ] **Step 5: Commit**

```bash
git add src/hoopstats/pipeline/court.py src/hoopstats/calibration.py tests/test_court_detect.py
git commit -m "add auto court detection, camera motion detection and auto calibration storage"
```

---

### Task 5: Detector adapter, tracking, team classification, artifact

**Files:**
- Create: `src/hoopstats/pipeline/detect.py`, `src/hoopstats/pipeline/tracking.py`, `tests/test_tracking.py`

**Interfaces:**
- Consumes: `errors.Invalid`, `state.TRACKING_ARTIFACT_FILENAME`/`tracking_artifact_path`, `tracks.create_track`, `games.game_dir`.
- Produces (`detect.py`):
  - `@dataclass(frozen=True) class Detection: label: str; bbox: tuple[float, float, float, float]; confidence: float` (`label` in `"player"|"ball"`, bbox `x0,y0,x1,y1` px).
  - `class Detector(Protocol): def detect(self, frame_bgr: np.ndarray) -> list[Detection]: ...`
  - `class YoloDetector`: `__init__(self, model_name: str = "yolo11n.pt")` lazily imports `ultralytics.YOLO` (`ImportError` → `Invalid("ultralytics is not installed; run `uv sync --extra cv`")`); `detect`: calls `self._model.predict(frame_bgr, verbose=False, conf=0.25)[0]`, maps class name `"person" → "player"`, `"sports ball" → "ball"`, ignores other classes; boxes from `box.xyxy[0]` floats, `confidence=float(box.conf[0])`.
  - `default_detector_factory() -> Detector` returns `YoloDetector()`.
- Produces (`tracking.py`):
  - Constants: `TRACK_FPS = 10.0`, `MIN_PLAYER_HITS = 5`, `MIN_BALL_HITS = 3`, `MAX_PLAYER_MISSES = 10`, `MAX_BALL_MISSES = 3`, `PLAYER_MIN_IOU = 0.3`, `BALL_MAX_CENTER_DIST = 60.0`, `COLOR_SAMPLE_INTERVAL_S = 0.5`, `JERSEY_SAMPLE_INTERVAL_S = 2.0`, `JERSEY_MAX_CROPS = 5`, `FAR_PLAYER_MIN_MEDIAN_PX = 40.0`, `REFEREE_MIN_DISTANCE = 35.0`.
  - `@dataclass class TrackedTrack: kind: str; boxes: list[tuple[float, float, float, float, float]]; color_samples: list[np.ndarray]; crops: list[tuple[float, np.ndarray]]; team_id: int | None = None; db_track_id: int | None = None`
  - `@dataclass class TrackingResult: fps: float; width: int; height: int; frames: int; tracks: list[TrackedTrack]`
  - `track_video(frames: Iterable[tuple[int, float, np.ndarray]], detector: Detector, *, fps: float, width: int, height: int) -> TrackingResult`
  - `classify_teams(result: TrackingResult, *, home_team_id: int, away_team_id: int) -> None`
  - `store_tracks(conn, game_id: int, result: TrackingResult) -> None` (sets `track.db_track_id`)
  - `@dataclass(frozen=True) class ArtifactTrack: db_track_id: int; kind: str; team_id: int | None; boxes: list[tuple[float, float, float, float, float]]`
  - `@dataclass(frozen=True) class TrackingArtifact: fps: float; width: int; height: int; frames: int; tracks: list[ArtifactTrack]`
  - `write_artifact(settings: Settings, game_id: int, result: TrackingResult) -> Path`
  - `load_artifact(settings: Settings, game_id: int) -> TrackingArtifact | None` (None if missing; corrupt JSON → `Invalid`)
  - `artifact_path(settings: Settings, game_id: int) -> Path` (delegates to `state.tracking_artifact_path`)

- [ ] **Step 1: Write failing tests**

`tests/test_tracking.py`
```python
import sys
import types
import numpy as np
import pytest

from hoopstats import games, rosters, tracks
from hoopstats.errors import Invalid
from hoopstats.pipeline import detect, tracking


class FakeDetector:
    def __init__(self, script):
        self.script = script
        self.i = 0

    def detect(self, frame):
        out = self.script[self.i] if self.i < len(self.script) else []
        self.i += 1
        return out


def _frames(n=20, fps=10.0, width=320, height=240, color=(120, 120, 120)):
    out = []
    for i in range(n):
        frame = np.zeros((height, width, 3), np.uint8)
        frame[:, :] = color
        out.append((i, i / fps, frame))
    return out


def test_yolo_adapter_with_fake_module(monkeypatch):
    calls = {}

    class FakeBox:
        def __init__(self, xyxy, conf, cls):
            self.xyxy = [np.array(xyxy, dtype=float)]
            self.conf = [conf]
            self.cls = [cls]

    class FakeResult:
        names = {0: "person", 32: "sports ball", 2: "car"}
        boxes = [FakeBox([1, 2, 30, 60], 0.9, 0), FakeBox([5, 6, 10, 12], 0.8, 32), FakeBox([0, 0, 5, 5], 0.7, 2)]

    class FakeYOLO:
        def __init__(self, name):
            calls["model"] = name

        def predict(self, frame, verbose=False, conf=0.25):
            calls["predict"] = (verbose, conf)
            return [FakeResult()]

    mod = types.ModuleType("ultralytics")
    mod.YOLO = FakeYOLO
    monkeypatch.setitem(sys.modules, "ultralytics", mod)
    det = detect.YoloDetector("yolo11n.pt")
    got = det.detect(np.zeros((10, 10, 3), np.uint8))
    assert calls["model"] == "yolo11n.pt"
    assert [(d.label, d.bbox, d.confidence) for d in got] == [
        ("player", (1.0, 2.0, 30.0, 60.0), 0.9),
        ("ball", (5.0, 6.0, 10.0, 12.0), 0.8),
    ]


def test_yolo_adapter_missing_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "ultralytics", None)
    with pytest.raises(Invalid) as exc:
        detect.YoloDetector()
    assert "uv sync --extra cv" in str(exc.value)


def _player_box(cx, cy=200, h=60, w=30):
    return (cx - w / 2, cy - h, cx + w / 2, cy)


def test_tracking_keeps_identity_across_gaps_and_filters_short_tracks():
    D = detect.Detection
    script = []
    for i in range(12):
        dets = []
        if i not in (2, 3, 4):  # player A missing for 3 frames, must survive (MAX_PLAYER_MISSES=10)
            dets.append(D("player", _player_box(100 + 2 * i), 0.9))
        if i in (6, 7, 8):
            dets.append(D("ball", (200, 100, 210, 110), 0.8))
        if i == 1:
            dets.append(D("player", _player_box(300, cy=100), 0.9))  # one-frame ghost, filtered
        script.append(dets)
    result = tracking.track_video(_frames(12), FakeDetector(script), fps=10.0, width=320, height=240)
    assert result.frames == 12 and result.width == 320 and result.fps == 10.0
    players = [t for t in result.tracks if t.kind == "player"]
    assert len(players) == 1
    assert len(players[0].boxes) == 9
    assert [b[0] for b in players[0].boxes] == [0.0, 0.1, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1]
    balls = [t for t in result.tracks if t.kind == "ball"]
    assert len(balls) == 1 and len(balls[0].boxes) == 3


def test_tracking_splits_when_gap_exceeds_max_misses():
    D = detect.Detection
    script = []
    for i in range(30):
        if 5 <= i < 20:
            script.append([])  # 15 frames missing > MAX_PLAYER_MISSES (10)
        else:
            script.append([D("player", _player_box(100 + (i % 2)), 0.9)])
    result = tracking.track_video(_frames(30), FakeDetector(script), fps=10.0, width=320, height=240)
    players = [t for t in result.tracks if t.kind == "player"]
    assert len(players) == 2
    assert players[0].boxes[-1][0] < players[1].boxes[0][0]


def test_color_samples_and_crops_collected():
    D = detect.Detection
    script = [[D("player", _player_box(100), 0.9)] for _ in range(60)]
    frames = []
    for i in range(60):
        frame = np.zeros((240, 320, 3), np.uint8)
        frame[150:200, 90:110] = (30, 30, 220)  # red torso (BGR)
        frames.append((i, i / 10.0, frame))
    result = tracking.track_video(frames, FakeDetector(script), fps=10.0, width=320, height=240)
    tr = result.tracks[0]
    assert len(tr.color_samples) >= 8
    assert len(tr.crops) == 3  # sampled at t=0, 2.0, 4.0 with a 2 s interval over 6 s
    assert tr.crops[0][1].shape[2] == 3
    sample = tr.color_samples[0]
    assert sample[1] > sample[2]  # Lab 'a' high for red


def test_classify_teams_and_referee():
    def tr(kind, samples):
        return tracking.TrackedTrack(kind=kind, boxes=[(0.0, 0, 0, 1, 1)], color_samples=samples, crops=[])

    red = np.array([120.0, 200.0, 160.0])
    blue = np.array([120.0, 140.0, 220.0])
    result = tracking.TrackingResult(fps=10.0, width=320, height=240, frames=1, tracks=[
        tr("player", [red + 2, red - 1]), tr("player", [red + 1]), tr("player", [red]),
        tr("player", [blue + 1]), tr("player", [blue - 2]),
        tr("player", [np.array([120.0, 128.0, 128.0])]),  # grey referee far from both
    ])
    tracking.classify_teams(result, home_team_id=7, away_team_id=8)
    reds, blues, ref = result.tracks[:3], result.tracks[3:5], result.tracks[5]
    red_teams = {t.team_id for t in reds}
    blue_teams = {t.team_id for t in blues}
    assert len(red_teams) == 1 and len(blue_teams) == 1
    assert red_teams <= {7, 8} and blue_teams <= {7, 8} and red_teams != blue_teams
    assert ref.kind == "referee" and ref.team_id is None


def test_classify_teams_fewer_than_two_tracks_leaves_unassigned():
    result = tracking.TrackingResult(fps=10.0, width=320, height=240, frames=1, tracks=[
        tracking.TrackedTrack(kind="player", boxes=[(0.0, 0, 0, 1, 1)], color_samples=[np.array([120.0, 200.0, 160.0])], crops=[]),
    ])
    tracking.classify_teams(result, home_team_id=7, away_team_id=8)
    assert result.tracks[0].team_id is None and result.tracks[0].kind == "player"


def test_store_tracks_and_artifact_roundtrip(conn, settings):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    g = games.create_game(conn, "G", h["id"], a["id"])
    p = rosters.add_player(conn, h["id"], "Ana", "23")
    result = tracking.TrackingResult(fps=10.0, width=320, height=240, frames=3, tracks=[
        tracking.TrackedTrack(kind="player", boxes=[(0.0, 10, 20, 30, 60), (0.2, 11, 20, 31, 60)], color_samples=[], crops=[], team_id=h["id"]),
        tracking.TrackedTrack(kind="ball", boxes=[(0.1, 40, 40, 44, 44)], color_samples=[], crops=[], team_id=None),
        tracking.TrackedTrack(kind="referee", boxes=[(0.0, 50, 50, 60, 70), (0.2, 51, 50, 61, 70)], color_samples=[], crops=[], team_id=None),
    ])
    tracking.store_tracks(conn, g["id"], result)
    listed = tracks.list_tracks(conn, g["id"])
    assert [(t["kind"], t["team_id"]) for t in listed] == [("player", h["id"]), ("ball", None), ("referee", None)]
    assert all(t["segments"][0]["end_s"] > t["segments"][0]["start_s"] for t in listed)
    assert result.tracks[0].db_track_id == listed[0]["id"]

    path = tracking.write_artifact(settings, g["id"], result)
    assert path.name == "tracking.json"
    loaded = tracking.load_artifact(settings, g["id"])
    assert loaded is not None
    assert (loaded.width, loaded.height, loaded.frames) == (320, 240, 3)
    assert [(t.db_track_id, t.kind, t.team_id) for t in loaded.tracks] == [
        (listed[0]["id"], "player", h["id"]), (listed[1]["id"], "ball", None), (listed[2]["id"], "referee", None)
    ]
    assert loaded.tracks[0].boxes == [(0.0, 10.0, 20.0, 30.0, 60.0), (0.2, 11.0, 20.0, 31.0, 60.0)]
    assert tracking.load_artifact(settings, 999) is None
    bad = tracking.artifact_path(settings, g["id"])
    bad.write_text("{not json")
    with pytest.raises(Invalid):
        tracking.load_artifact(settings, g["id"])
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_tracking.py -v`
Expected: `ImportError: cannot import name 'tracking'`.

- [ ] **Step 3: Implement**

`detect.py` as in Interfaces.

`tracking.py`:
- `artifact_path(settings, game_id) -> Path` delegating to `state.tracking_artifact_path`.
- `track_video`: state list `states` of dicts `{kind, boxes, misses, last_frame, last_color_t, last_crop_t, color_samples, crops}`. Validate detector boxes: finite floats, `x1 > x0`, `y1 > y0`, label in ("player", "ball") → else skip detection (or Invalid? skip invalid detection). For each frame `(idx, t, frame)`: `detections = detector.detect(frame)`; split by label. For each kind: match greedily: score pairs: player: IoU ≥ `PLAYER_MIN_IOU` score=IoU; ball: center distance ≤ `BALL_MAX_CENTER_DIST` score = 1/(1+dist); sort desc, assign one-to-one to active states of that kind (active = misses ≤ max for kind; expired states are closed immediately when misses exceeds max: on each frame before matching, increment misses of unmatched states and close if `misses > MAX_{KIND}_MISSES` while `len(boxes) >= MIN_{KIND}_HITS`). Matching only against `misses == 0`? Standard: any not-yet-closed state can match (allows reappearance after gap). Use cool: keep states active if misses ≤ max regardless; match against all open states. On match: append `(float(t), x0,y0,x1,y1)`, misses=0, update color/crop sampling for players. For a newly created state this frame: hits=1; accumulate.
  - Torso crop: box w=x1-x0, h=y1-y0; `x0+0.25w .. x0+0.75w`, `y0+0.15h .. y0+0.5h`, integer floor/ceil clipped to frame; if width ≥ 4 and height ≥ 4: colour sample if `last_color_t is None or t - last_color_t >= COLOR_SAMPLE_INTERVAL_S`: `lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB).reshape(-1,3).mean(axis=0)` append; last_color_t = t. Crop for jersey if `last_crop_t is None or t - last_crop_t >= JERSEY_SAMPLE_INTERVAL_S` and `len(crops) < JERSEY_MAX_CROPS`: append `(t, crop.copy())`; last_crop_t = t.
  - After loop close all states that satisfy `len(boxes) >= MIN_{KIND}_HITS`. Tracks of both kinds. frames count = number of frames iterated. Build `TrackedTrack(kind, boxes, color_samples, crops)`.
- `classify_teams`: player tracks with color samples → feature = `np.median(np.stack(samples), axis=0)`. Player tracks lacking samples stay `team_id=None` kind "player" (can't classify). If fewer than 2 player tracks with samples → leave all unassigned, return. k-means k=2: init centers = the pair of features with max squared distance (deterministic tie-break by index); 20 iterations: assign each feature to nearest center (ties → 0); if a cluster empty → break keeping previous centers; update centers = mean. Sort centers lexicographically ascending (L, then a, then b using tuple compare) so cluster 0 = home, cluster 1 = away. For each track with feature: dist = min over centers; if dist > `REFEREE_MIN_DISTANCE`: `track.kind = "referee"; track.team_id = None`; else `track.team_id = home_team_id if nearest == 0 else away_team_id`.
- `store_tracks`: for each track: `start_s = boxes[0][0]`, `end_s = boxes[-1][0] + 1.0 / result.fps`; `created = create_track(conn, game_id, track.kind, start_s, float(end_s), team_id=track.team_id)`; `track.db_track_id = created["id"]`. (kind may be "player"|"referee"|"ball" — all in `TRACK_KINDS`.)
- `write_artifact`: tracks with `db_track_id is not None`; JSON dict `{"version": 1, "fps", "width", "height", "frames", "tracks": [{"db_track_id", "kind", "team_id", "boxes": [[t,x0,y0,x1,y1], ...]}]}`; parent mkdir; write to tmp then `replace`.
- `load_artifact`: missing → None; parse JSON (`Invalid` on error/wrong shape); construct dataclasses with tuples.

- [ ] **Step 4: Run tests to verify they pass**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_tracking.py -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/hoopstats/pipeline/detect.py src/hoopstats/pipeline/tracking.py tests/test_tracking.py
git commit -m "add detector adapter, tracker, team classification and tracking artifact"
```

---

### Task 6: Jersey reading, identity auto-assignment, team correction and evidence API

**Files:**
- Create: `src/hoopstats/pipeline/identity.py`, `tests/test_identity_pipeline.py`
- Modify: `src/hoopstats/tracks.py`, `src/hoopstats/api/identity.py`

**Interfaces:**
- Consumes: `tracks.list_tracks`, `tracks.assign_segment_player`, `tracks.get_segment`, `games.get_game`/`game_team_ids`, `TrackingResult`.
- Produces (`identity.py`):
  - `JERSEY_MIN_CONFIDENCE = 0.8`, `JERSEY_MIN_SHARE = 0.6`.
  - `@dataclass(frozen=True) class JerseyReading: number: str; confidence: float`
  - `class JerseyReader(Protocol): def read(self, crop_bgr: np.ndarray) -> JerseyReading | None: ...` (readers expose attribute `available: bool`).
  - `class NullJerseyReader: available = False; def read(self, crop_bgr) -> None`
  - `class TesseractJerseyReader`: `available = True`; `__init__(self, binary: str = "tesseract")`; `read` preprocesses crop (3× cubic resize, grayscale, Otsu threshold, invert if mean < 127), writes a temp PNG (`tempfile.NamedTemporaryFile(suffix=".png", delete=False)`), runs `subprocess.run([self._binary, path, "stdout", "--psm", "7", "-c", "tessedit_char_whitelist=0123456789", "tsv"], capture_output=True, text=True)`, unlinks the temp file; parses TSV (skip header line; rows with 12 columns; `level == "5"`; numeric `conf >= 0`; digit-only `text`); of the digit tokens with `1 <= len(text) <= 2` pick the highest-confidence one → `JerseyReading(text, min(1.0, conf/100.0))`, else `None`. Nonzero return code / OSError → `None`.
  - `default_jersey_reader() -> JerseyReader` — `TesseractJerseyReader()` if `shutil.which("tesseract")` else `NullJerseyReader()`.
  - `store_jersey_reads(conn, game_id: int, reads: list[dict]) -> int` — each read `{"track_id", "number", "confidence", "at_s"}`; validate track exists & belongs to game, number `^\d{1,2}$`, confidence finite in [0,1], `at_s` finite ≥ 0; insert in one `with conn:`; return count.
  - `record_reads_from_tracks(conn, game_id: int, result: TrackingResult, reader: JerseyReader) -> int` — for each track with `db_track_id` not None and kind `"player"`: for each `(t, crop)` call `reader.read(crop)`; valid readings become read dicts; `store_jersey_reads`; return count.
  - `auto_assign_identities(conn, game_id: int) -> dict` → `{"assigned": int, "unresolved": int}`. Rules per `kind == "player"` track: aggregate its reads by number (`count`, `mean_conf`); top number = max by `(count, mean_conf)`; reject if `count / total < JERSEY_MIN_SHARE` or `mean_conf < JERSEY_MIN_CONFIDENCE`. Roster matches = players of the game's two teams with that number. Exactly one match → assign that player to every segment of the track with `player_id IS NULL`, **and set the track's `team_id` to the player's team** (a unique jersey number overrides the colour-cluster team guess). Multiple matches → keep only those whose team equals the track's `team_id`; exactly one → assign it; otherwise unresolved. A track already assigned on all segments counts as unresolved (nothing to do).
  - `list_jersey_reads(conn, game_id: int) -> list[dict]` → `[{"id","track_id","number","confidence","at_s"}]` ordered by `track_id, at_s, id`; unknown game → `NotFound`.
- Produces (`tracks.py`): `set_track_team(conn, track_id: int, team_id: int | None) -> dict` (track dict shape of `list_tracks` items; unknown track → `NotFound`; non-null team not in game teams → `Invalid`; `with conn:` update `tracks.team_id`).
- Produces (`api/identity.py`): `PUT /api/tracks/{track_id}` body `TrackPut{team_id: int | None}` → `set_track_team`; `GET /api/games/{game_id}/jersey-reads` → `list_jersey_reads`.

- [ ] **Step 1: Write failing tests**

`tests/test_identity_pipeline.py`
```python
import os
import stat
import numpy as np
import pytest

from hoopstats import games, rosters, tracks
from hoopstats.errors import Invalid, NotFound
from hoopstats.pipeline import identity, tracking

TSV = """level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext
5\t1\t1\t1\t1\t1\t10\t10\t20\t30\t91\t23
"""


def _fake_tesseract(tmp_path, output: str, exit_code: int = 0):
    script = tmp_path / "fake-tesseract"
    script.write_text(f"#!/usr/bin/env bash\ncat <<'EOF'\n{output}EOF\nexit {exit_code}\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


def _setup(conn):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    g = games.create_game(conn, "G", h["id"], a["id"])
    p1 = rosters.add_player(conn, h["id"], "Ana", "23")
    p2 = rosters.add_player(conn, a["id"], "Bea", "11")
    return g, h, a, p1, p2


def _track_with_reads(conn, game_id, team_id, reads):
    tr = tracks.create_track(conn, game_id, "player", 0, 100, team_id=team_id)
    identity.store_jersey_reads(conn, game_id, [{"track_id": tr["id"], "number": n, "confidence": c, "at_s": t} for n, c, t in reads])
    return tr


def test_tesseract_reader_parses_tsv(tmp_path):
    reader = identity.TesseractJerseyReader(_fake_tesseract(tmp_path, TSV))
    assert reader.available is True
    got = reader.read(np.zeros((40, 30, 3), np.uint8))
    assert got.number == "23" and got.confidence == pytest.approx(0.91)


def test_tesseract_reader_noise_and_failure(tmp_path):
    bad = _fake_tesseract(tmp_path, "level\tpage_num\n5\t1\n")
    assert identity.TesseractJerseyReader(bad).read(np.zeros((30, 30, 3), np.uint8)) is None
    noisy = _fake_tesseract(tmp_path, TSV.replace("\t23\n", "\tAB\n"))
    assert identity.TesseractJerseyReader(noisy).read(np.zeros((30, 30, 3), np.uint8)) is None
    failing = _fake_tesseract(tmp_path, TSV, exit_code=1)
    assert identity.TesseractJerseyReader(failing).read(np.zeros((30, 30, 3), np.uint8)) is None
    assert identity.TesseractJerseyReader("/nonexistent/tesseract").read(np.zeros((30, 30, 3), np.uint8)) is None


def test_default_reader_choice(monkeypatch):
    monkeypatch.setattr(identity.shutil, "which", lambda name: None)
    assert isinstance(identity.default_jersey_reader(), identity.NullJerseyReader)
    monkeypatch.setattr(identity.shutil, "which", lambda name: "/usr/bin/tesseract")
    assert isinstance(identity.default_jersey_reader(), identity.TesseractJerseyReader)
    assert identity.NullJerseyReader().read(np.zeros((5, 5, 3), np.uint8)) is None


def test_store_jersey_reads_validation(conn):
    g, h, a, p1, p2 = _setup(conn)
    tr = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=h["id"])
    ok = identity.store_jersey_reads(conn, g["id"], [{"track_id": tr["id"], "number": "23", "confidence": 0.9, "at_s": 1.0}])
    assert ok == 1
    with pytest.raises(Invalid):
        identity.store_jersey_reads(conn, g["id"], [{"track_id": tr["id"], "number": "123", "confidence": 0.9, "at_s": 1.0}])
    with pytest.raises(Invalid):
        identity.store_jersey_reads(conn, g["id"], [{"track_id": tr["id"], "number": "23", "confidence": 1.5, "at_s": 1.0}])
    with pytest.raises(Invalid):
        identity.store_jersey_reads(conn, g["id"], [{"track_id": tr["id"], "number": "23", "confidence": 0.9, "at_s": -1}])
    other = games.create_game(conn, "G2", h["id"], a["id"])
    with pytest.raises(Invalid):
        identity.store_jersey_reads(conn, other["id"], [{"track_id": tr["id"], "number": "23", "confidence": 0.9, "at_s": 1.0}])
    with pytest.raises(Invalid):
        identity.store_jersey_reads(conn, g["id"], [
            {"track_id": tr["id"], "number": "24", "confidence": 0.9, "at_s": 2.0},
            {"track_id": tr["id"], "number": "bad", "confidence": 0.9, "at_s": 3.0},
        ])
    assert len(identity.list_jersey_reads(conn, g["id"])) == 1


def test_auto_assign_unique_and_ambiguous(conn):
    g, h, a, p1, p2 = _setup(conn)
    t_home = _track_with_reads(conn, g["id"], h["id"], [("23", 0.95, 1.0), ("23", 0.9, 3.0)])
    t_away = _track_with_reads(conn, g["id"], a["id"], [("11", 0.92, 1.0)])
    # unique jersey number overrides a wrong team guess from colour clustering
    t_swapped = _track_with_reads(conn, g["id"], a["id"], [("23", 0.93, 1.0)])
    # number 7 on both teams: ambiguous unless the track team resolves it
    rosters.add_player(conn, h["id"], "Dee", "7")
    rosters.add_player(conn, a["id"], "Eve", "7")
    t_ambiguous = _track_with_reads(conn, g["id"], None, [("7", 0.95, 1.0), ("7", 0.9, 2.0)])
    t_team_resolved = _track_with_reads(conn, g["id"], a["id"], [("7", 0.95, 1.0)])
    t_low_conf = _track_with_reads(conn, g["id"], h["id"], [("23", 0.5, 1.0)])
    t_low_share = _track_with_reads(
        conn, g["id"], h["id"], [("23", 0.95, 1.0), ("23", 0.9, 2.0), ("24", 0.9, 3.0), ("25", 0.9, 4.0)]
    )
    counts = identity.auto_assign_identities(conn, g["id"])
    assert counts == {"assigned": 4, "unresolved": 3}
    tracks_by_id = {t["id"]: t for t in tracks.list_tracks(conn, g["id"])}
    eve = [p for p in rosters.get_team(conn, a["id"])["players"] if p["number"] == "7"][0]
    assert tracks_by_id[t_home["id"]]["segments"][0]["player_id"] == p1["id"]
    assert tracks_by_id[t_away["id"]]["segments"][0]["player_id"] == p2["id"]
    assert tracks_by_id[t_swapped["id"]]["segments"][0]["player_id"] == p1["id"]
    assert tracks_by_id[t_swapped["id"]]["team_id"] == h["id"]  # corrected to the player's team
    assert tracks_by_id[t_ambiguous["id"]]["segments"][0]["player_id"] is None
    assert tracks_by_id[t_team_resolved["id"]]["segments"][0]["player_id"] == eve["id"]
    assert tracks_by_id[t_low_conf["id"]]["segments"][0]["player_id"] is None
    assert tracks_by_id[t_low_share["id"]]["segments"][0]["player_id"] is None


def test_record_reads_from_tracks(conn):
    g, h, a, p1, p2 = _setup(conn)

    class Reader:
        available = True

        def read(self, crop):
            return identity.JerseyReading("23", 0.9) if crop.mean() > 100 else None

    t_player = tracks.create_track(conn, g["id"], "player", 0, 10, team_id=h["id"])
    t_ball = tracks.create_track(conn, g["id"], "ball", 0, 10)
    result = tracking.TrackingResult(fps=10.0, width=320, height=240, frames=1, tracks=[
        tracking.TrackedTrack(kind="player", boxes=[(0.0, 0, 0, 10, 10)], color_samples=[], crops=[(0.0, np.full((8, 8, 3), 200, np.uint8))], team_id=h["id"], db_track_id=t_player["id"]),
        tracking.TrackedTrack(kind="ball", boxes=[(0.0, 0, 0, 10, 10)], color_samples=[], crops=[(0.0, np.full((8, 8, 3), 200, np.uint8))], team_id=None, db_track_id=t_ball["id"]),
    ])
    assert identity.record_reads_from_tracks(conn, g["id"], result, Reader()) == 1
    reads = identity.list_jersey_reads(conn, g["id"])
    assert len(reads) == 1 and reads[0]["track_id"] == t_player["id"] and reads[0]["number"] == "23"
    assert identity.auto_assign_identities(conn, g["id"]) == {"assigned": 1, "unresolved": 0}


def test_set_track_team_and_api(client, conn):
    g, h, a, p1, p2 = _setup(conn)
    tr = tracks.create_track(conn, g["id"], "player", 0, 10, team_id=h["id"])
    updated = tracks.set_track_team(conn, tr["id"], a["id"])
    assert updated["team_id"] == a["id"]
    cleared = tracks.set_track_team(conn, tr["id"], None)
    assert cleared["team_id"] is None
    other = rosters.create_team(conn, "Other")
    with pytest.raises(Invalid):
        tracks.set_track_team(conn, tr["id"], other["id"])
    with pytest.raises(NotFound):
        tracks.set_track_team(conn, 999, h["id"])

    h2 = client.post("/api/teams", json={"name": "CH"}).json()
    a2 = client.post("/api/teams", json={"name": "CA"}).json()
    game = client.post("/api/games", json={"title": "CG", "home_team_id": h2["id"], "away_team_id": a2["id"]}).json()
    from hoopstats.db import open_db

    c2 = open_db(settings.data_dir)
    t2 = tracks.create_track(c2, game["id"], "player", 0, 10, team_id=h2["id"])
    identity.store_jersey_reads(c2, game["id"], [{"track_id": t2["id"], "number": "9", "confidence": 0.9, "at_s": 1.0}])
    c2.close()
    r = client.put(f"/api/tracks/{t2['id']}", json={"team_id": a2["id"]})
    assert r.status_code == 200 and r.json()["team_id"] == a2["id"]
    assert client.put(f"/api/tracks/{t2['id']}", json={"team_id": 99999}).status_code == 422
    reads = client.get(f"/api/games/{game['id']}/jersey-reads")
    assert reads.status_code == 200 and reads.json()[0]["number"] == "9"
    assert client.get("/api/games/999/jersey-reads").status_code == 404
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_identity_pipeline.py -v`
Expected: `ImportError: cannot import name 'identity'`.

- [ ] **Step 3: Implement**

Implement `identity.py`, `tracks.set_track_team`, and the two routes in `api/identity.py` as specified. `auto_assign_identities`: for each player track (kind='player', game_id): reads from `jersey_reads`; if none → unresolved; group by number: `count`, `mean_conf`; top = max by `(count, mean_conf)`; share = count/total; if share < `JERSEY_MIN_SHARE` or mean_conf < `JERSEY_MIN_CONFIDENCE` → unresolved; roster matches = game-team players with `number == top_number`; if exactly one → assign; if several → keep those with `team_id == track.team_id`, assign if exactly one; else unresolved. When assigning: update track's `team_id` to the player's team, and assign every track segment whose `player_id IS NULL` via `tracks.assign_segment_player`; assigned += 1 else unresolved += 1. Return counts.

- [ ] **Step 4: Run tests to verify they pass**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_identity_pipeline.py tests/test_tracks.py -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/hoopstats/pipeline/identity.py src/hoopstats/tracks.py src/hoopstats/api/identity.py tests/test_identity_pipeline.py
git commit -m "add jersey reading, identity auto-assignment and track team correction"
```

---

### Task 7: Geometry helpers and shot detector

**Files:**
- Create: `src/hoopstats/pipeline/geometry.py`, `src/hoopstats/pipeline/detectors/__init__.py`, `src/hoopstats/pipeline/detectors/base.py`, `src/hoopstats/pipeline/detectors/shot.py`, `tests/test_shot_detector.py`

**Interfaces:**
- Consumes: `calibration.project`, `tracking.ArtifactTrack`, `tracking.TrackingArtifact`, `events.CandidateEvent`.
- Produces (`geometry.py`):
  - `HOOP_DISTANCE_FROM_BASELINE = {"FIBA": 1.575, "NBA": 1.600}`, `THREE_POINT_DISTANCE = {"FIBA": 6.75, "NBA": 7.24}`, `RIM_RADIUS_M = 0.225`.
  - `@dataclass(frozen=True) class HoopROI: side: str; court_x: float; court_y: float; u: float; v: float; radius_px: float`
  - `hoop_court_points(court_standard: str) -> list[tuple[float, float]]` (left, right in court meters; uses `games.COURT_STANDARDS` width/2; unknown standard → `Invalid`).
  - `project_hoops(homography: list[list[float]], court_standard: str, width: int, height: int) -> list[HoopROI]` — project center and `(court_x, court_y + RIM_RADIUS_M)`, radius = pixel distance; keep hoops whose projected center is inside `0 <= u <= width` and `0 <= v <= height` (`Invalid` from projection → skip that hoop); sides `"left"`, `"right"`.
  - `box_center(box: tuple[float, float, float, float]) -> tuple[float, float]`
  - `expanded_box(box, margin_fraction: float = 0.2) -> tuple[float, float, float, float]`
  - `point_in_box(point, box, margin_fraction: float = 0.0) -> bool`
- Produces (`detectors/base.py`):
  - `@dataclass(frozen=True) class DetectedEvent: type: str; start_s: float; payload: dict; confidence: float; detector: str; detector_version: str; end_s: float | None = None; track_id: int | None = None; team_id: int | None = None; related: "DetectedEvent | None" = None`
  - `@dataclass(frozen=True) class DetectorContext: game_id: int; duration_s: float; court_standard: str; calibration: dict | None; width: int; height: int; tracks: list[ArtifactTrack]`
- Produces (`detectors/shot.py`):
  - `DETECTOR_NAME = "trajectory-shot"`, `DETECTOR_VERSION = "1"`.
  - `detect(ctx: DetectorContext) -> list[DetectedEvent]`.
  - Algorithm: requires `ctx.calibration` and visible hoops from `project_hoops`; ball track = first track with `kind == "ball"` and ≥ 2 boxes; player tracks = `kind == "player"`. Ball center series sorted by t. For each hoop: scan ball indices; a **visit** is a maximal run of consecutive samples with distance to hoop center ≤ `3 * radius_px`; require the sample immediately before the run (if any) to have `cy < hoop.v` (arriving from above) and be within `1.0 s`; made iff any consecutive pair `(k, k+1)` with `k` from `first - 1` through `last` (bounded by the ball series; `first`/`last` are the visit's first/last sample indices) has a downward crossing `cy_k <= hoop.v < cy_{k+1}` and `abs(cx_k - hoop.u) <= radius_px`; after a visit skip samples until `visit_end_t + 1.0 s` (cooldown). For each visit emit an attempt:
    - shooter = player track with the latest ball-in-expanded-box (`margin_fraction=0.2`) sample in `[visit_start_t - 3.0, visit_start_t]` (per player box at nearest sample time within `0.05 s`), requiring at least one sample; no shooter → skip.
    - shooter feet = `(box_center_x, y1)` of that shooter's box at the nearest sample time; project via homography → `(x, y)`; require `0 <= x <= L` and `0 <= y <= W` (court dims) else skip.
    - `points = 3` if Euclidean distance from `(x, y)` to `(hoop.court_x, hoop.court_y)` > `THREE_POINT_DISTANCE[ctx.court_standard]` else `2`.
    - `shooter_clear` is True when the shooter's unexpanded box contains the ball at some sample in `[visit_start_t - 3.0, visit_start_t]`, and `release_t` is the latest such sample time; otherwise `shooter_clear = False` and `release_t = visit_start_t`. `clean` = made with `abs(cross_cx - hoop.u) <= 0.6 * radius_px` at the crossing sample, or missed with any visit sample distance ≤ `1.5 * radius_px`.
    - `confidence = round(min(0.98, 0.6 + (0.2 if shooter_clear else 0.0) + (0.2 if clean else 0.0)), 2)`.
    - payload `{"made": made, "points": points, "x": float(x), "y": float(y)}`; `start_s = release_t`, `end_s = visit_last_t` if `visit_last_t > release_t` else `None`; `track_id = shooter.db_track_id`, `team_id = shooter.team_id`, `detector=DETECTOR_NAME`, `detector_version=DETECTOR_VERSION`.
- Produces (`detectors/__init__.py`): re-exports `DetectedEvent`, `DetectorContext` (for later tasks; registry added in Task 8).

- [ ] **Step 1: Write failing tests**

`tests/test_shot_detector.py`
```python
import pytest

from hoopstats import calibration
from hoopstats.pipeline import geometry
from hoopstats.pipeline.detectors import base, shot
from hoopstats.pipeline.tracking import ArtifactTrack

W, H = 640, 420
SCALE = 20.0
OX, OY = 40.0, 40.0


def _homography():
    pts = [
        {"u": OX, "v": OY, "x": 0, "y": 0},
        {"u": OX + 28 * SCALE, "v": OY, "x": 28, "y": 0},
        {"u": OX + 28 * SCALE, "v": OY + 15 * SCALE, "x": 28, "y": 15},
        {"u": OX, "v": OY + 15 * SCALE, "x": 0, "y": 15},
    ]
    return calibration.compute_homography(pts)


def _ctx(tracks, cal=True, standard="FIBA"):
    return base.DetectorContext(
        game_id=1, duration_s=10.0, court_standard=standard,
        calibration={"source": "manual", "homography": _homography()} if cal else None,
        width=W, height=H, tracks=tracks,
    )


def _player(x_court, y_court=7.5, tid=1, team_id=10, times=(0.0, 0.1, 0.2, 0.3, 0.4, 0.5)):
    cx = OX + x_court * SCALE
    y1 = OY + y_court * SCALE
    x0, x1, y0 = cx - 15, cx + 15, y1 - 60
    return ArtifactTrack(db_track_id=tid, kind="player", team_id=team_id, boxes=[(t, x0, y0, x1, y1) for t in times])


def _ball(points, tid=99, kind="ball"):
    return ArtifactTrack(db_track_id=tid, kind=kind, team_id=None, boxes=[(t, cx - 3, cy - 3, cx + 3, cy + 3) for t, cx, cy in points])


LEFT_HOOP = (OX + 1.575 * SCALE, OY + 7.5 * SCALE)   # (71.5, 190)
RIGHT_HOOP = (OX + 26.425 * SCALE, OY + 7.5 * SCALE)  # (568.5, 190)


def _three_pt_made():
    shooter = _player(18.0, 7.5)
    sx, sy = OX + 18.0 * SCALE, OY + 7.5 * SCALE  # (400, 190); box x 385..415, y 130..190
    pts = [
        (0.0, sx, 160), (0.2, sx, 160), (0.4, sx, 160), (0.5, sx, 160),
        (0.6, 430, 130), (0.7, 470, 115), (0.8, 510, 130), (0.9, 550, 170),
        (1.0, RIGHT_HOOP[0], RIGHT_HOOP[1]), (1.1, RIGHT_HOOP[0], RIGHT_HOOP[1] + 20),
    ]
    return shooter, _ball(pts)


def test_made_three_pointer_with_clear_shooter():
    shooter, ball = _three_pt_made()
    got = shot.detect(_ctx([shooter, ball]))
    assert len(got) == 1
    ev = got[0]
    assert ev.type == "shot" and ev.payload["made"] is True and ev.payload["points"] == 3
    assert ev.payload["x"] == pytest.approx(18.0, abs=0.5) and ev.payload["y"] == pytest.approx(7.5, abs=0.5)
    assert ev.track_id == 1 and ev.team_id == 10
    assert ev.confidence == pytest.approx(0.98)
    assert ev.start_s == pytest.approx(0.5) and ev.end_s == pytest.approx(1.0)
    assert (ev.detector, ev.detector_version) == (shot.DETECTOR_NAME, shot.DETECTOR_VERSION)


def test_pending_low_confidence_when_shooter_not_clearly_possessing():
    shooter = _player(18.0, 7.5)
    # Ball only inside expanded box (x=419 is between the box edge 415 and the expanded edge 421), not inside the box itself
    pts = [
        (0.0, 419, 160), (0.2, 419, 160), (0.4, 419, 160), (0.5, 419, 160),
        (0.6, 470, 120), (0.7, 500, 110), (0.8, 530, 130), (0.9, 555, 170),
        (1.0, RIGHT_HOOP[0], RIGHT_HOOP[1]), (1.1, RIGHT_HOOP[0], RIGHT_HOOP[1] + 20),
    ]
    got = shot.detect(_ctx([shooter, _ball(pts)]))
    assert len(got) == 1
    assert got[0].confidence == pytest.approx(0.8)
    assert got[0].confidence < 0.85


def test_missed_shot_two_pointer():
    shooter = _player(5.0, 7.5, tid=2)
    sho, sy = OX + 5.0 * SCALE, LEFT_HOOP[1] - 20  # x=140, y=170
    pts = [
        (0.0, sho, sy), (0.2, sho, sy), (0.4, sho, sy),
        (0.6, 110, 120), (0.8, 80, 150), (0.9, LEFT_HOOP[0] - 8, LEFT_HOOP[1] + 6),
        (1.0, LEFT_HOOP[0] - 20, LEFT_HOOP[1] + 24),
    ]
    got = shot.detect(_ctx([shooter, _ball(pts)]))
    assert len(got) == 1
    ev = got[0]
    assert ev.payload["made"] is False and ev.payload["points"] == 2
    assert ev.track_id == 2


def test_no_shooter_or_no_calibration_or_out_of_court():
    _, ball = _three_pt_made()
    assert shot.detect(_ctx([ball])) == []
    shooter, ball = _three_pt_made()
    assert shot.detect(_ctx([shooter, ball], cal=False)) == []
    # shooter's feet map outside the court (y = 20 m > 15 m), so no location can be assigned
    outside = ArtifactTrack(
        db_track_id=3, kind="player", team_id=10,
        boxes=[(t, 400 - 15, 380, 400 + 15, 440) for t in (0.0, 0.2, 0.4, 0.5)],
    )
    pts = [
        (0.0, 400, 410), (0.2, 400, 410), (0.4, 400, 410), (0.5, 400, 410),
        (0.6, 430, 330), (0.7, 470, 260), (0.8, 510, 220), (0.9, 550, 200),
        (1.0, RIGHT_HOOP[0], RIGHT_HOOP[1]), (1.1, RIGHT_HOOP[0], RIGHT_HOOP[1] + 20),
    ]
    assert shot.detect(_ctx([outside, _ball(pts)])) == []


def test_hoop_projection_and_boundaries():
    hoops = geometry.project_hoops(_homography(), "FIBA", W, H)
    assert [(h.side, round(h.u, 1), round(h.v, 1)) for h in hoops] == [("left", 71.5, 190.0), ("right", 568.5, 190.0)]
    assert all(4.0 <= h.radius_px <= 5.0 for h in hoops)
    zoom = calibration.compute_homography([
        {"u": 0, "v": 0, "x": 0, "y": 5}, {"u": 640, "v": 0, "x": 8, "y": 5},
        {"u": 640, "v": 480, "x": 8, "y": 11}, {"u": 0, "v": 480, "x": 0, "y": 11},
    ])
    visible = geometry.project_hoops(zoom, "FIBA", W, H)
    assert [h.side for h in visible] == ["left"]
    assert geometry.hoop_court_points("FIBA") == [(1.575, 7.5), (26.425, 7.5)]
    assert geometry.hoop_court_points("NBA") == [(1.6, 7.62), (27.05, 7.62)]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_shot_detector.py -v`
Expected: `ImportError: cannot import name 'base'`.

- [ ] **Step 3: Implement**

Implement `geometry.py`, `detectors/base.py`, `detectors/__init__.py`, `detectors/shot.py` per Interfaces. In `shot.detect`, guard all numeric outputs finite; if `project_hoops` returns `[]` → `[]`; box lookup helper returns the box nearest `t` within `0.05 s`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_shot_detector.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add src/hoopstats/pipeline/geometry.py src/hoopstats/pipeline/detectors/__init__.py src/hoopstats/pipeline/detectors/base.py src/hoopstats/pipeline/detectors/shot.py tests/test_shot_detector.py
git commit -m "add court geometry helpers and trajectory shot detector"
```

---

### Task 8: Assist and rebound detectors plus detector registry

**Files:**
- Create: `src/hoopstats/pipeline/detectors/assist.py`, `src/hoopstats/pipeline/detectors/rebound.py`, `tests/test_assist_rebound_detectors.py`
- Modify: `src/hoopstats/pipeline/detectors/__init__.py`

**Interfaces:**
- Consumes: `DetectorContext`, `DetectedEvent`, `geometry.box_center`/`expanded_box`/`point_in_box`, `events.CandidateEvent`.
- Produces:
  - `assist.py`: `DETECTOR_NAME = "possession-assist"`, `DETECTOR_VERSION = "1"`; `detect(ctx: DetectorContext, shots: list[DetectedEvent]) -> list[DetectedEvent]`; constants `LOOKBACK_S = 5.0`, `SHOT_POSSESSION_WINDOW_S = 2.0`.
  - `rebound.py`: `DETECTOR_NAME = "possession-rebound"`, `DETECTOR_VERSION = "1"`; `detect(ctx: DetectorContext, shots: list[DetectedEvent]) -> list[DetectedEvent]`; constants `WINDOW_S = 4.0`, `MIN_SAMPLES = 2`.
  - `detectors/__init__.py`: `DETECTOR_REGISTRY = {"shot": shot, "assist": assist, "rebound": rebound}` (module objects exposing `detect`) and
    `run_all(ctx: DetectorContext) -> list[CandidateEvent]` — calls `shot.detect(ctx)` → `shots`; `assist.detect(ctx, shots)`; `rebound.detect(ctx, shots)`; concatenates in that order; converts to `CandidateEvent` with `related_index` = index of `e.related` in the combined list (object identity), else `None`.

- [ ] **Step 1: Write failing tests**

`tests/test_assist_rebound_detectors.py`
```python
import pytest

from hoopstats.events import CandidateEvent
from hoopstats.pipeline import geometry
from hoopstats.pipeline.detectors import DetectorContext, DetectedEvent, assist, rebound, run_all
from hoopstats.pipeline.tracking import ArtifactTrack

W, H = 640, 420


def _track(tid, kind, boxes, team=None):
    return ArtifactTrack(db_track_id=tid, kind=kind, team_id=team, boxes=boxes)


def _ctx(tracks):
    return DetectorContext(game_id=1, duration_s=20.0, court_standard="FIBA", calibration=None, width=W, height=H, tracks=tracks)


def _shot_ev(made=True, track_id=1, team_id=10, start_s=5.0):
    return DetectedEvent(type="shot", start_s=start_s, payload={"made": made, "points": 2, "x": 5.0, "y": 7.0},
                         confidence=0.95, detector="trajectory-shot", detector_version="1", track_id=track_id, team_id=team_id)


def _box(cx, cy=200):
    return (cx - 20, cy - 60, cx + 20, cy)


def test_assist_found_from_pass_chain():
    teammate = _track(2, "player", [(t, *_box(300)) for t in (2.0, 2.2, 2.6, 3.0, 3.2)], team=10)
    shooter = _track(1, "player", [(t, *_box(400)) for t in (3.4, 3.6, 3.8, 4.0, 4.2, 4.4, 4.6, 4.8, 5.0)], team=10)
    ball = _track(3, "ball", [
        (2.0, 298, 198, 302, 202), (2.2, 298, 198, 302, 202), (2.6, 300, 198, 304, 202),  # in teammate hands
        (3.0, 400, 198, 404, 202), (3.2, 400, 198, 404, 202),  # arrives at shooter
        (3.6, 400, 150, 404, 154), (4.0, 420, 120, 424, 124),
    ])
    got = assist.detect(_ctx([teammate, shooter, ball]), [_shot_ev()])
    assert len(got) == 1
    ev = got[0]
    assert ev.type == "assist" and ev.track_id == 2 and ev.team_id == 10 and ev.start_s == 5.0
    assert ev.related is not None and ev.related.type == "shot"
    assert ev.payload == {} and ev.confidence < 0.8
    assert (ev.detector, ev.detector_version) == (assist.DETECTOR_NAME, assist.DETECTOR_VERSION)


def test_assist_requires_same_team_and_pass_to_shooter():
    teammate = _track(2, "player", [(t, *_box(300)) for t in (2.0, 2.4, 2.8, 3.0)], team=20)  # opponent
    shooter = _track(1, "player", [(t, *_box(400)) for t in (3.4, 3.6, 4.0, 4.4, 4.8, 5.0)], team=10)
    ball = _track(3, "ball", [
        (2.0, 298, 198, 302, 202), (2.4, 298, 198, 302, 202),
        (3.4, 400, 198, 404, 202), (3.6, 400, 198, 404, 202), (4.0, 420, 120, 424, 124),
    ])
    assert assist.detect(_ctx([teammate, shooter, ball]), [_shot_ev()]) == []
    assert assist.detect(_ctx([teammate, shooter, ball]), [_shot_ev(made=False)]) == []
    # teammate had the ball, but it went to nobody on the shooting team before the shot
    teammate_same = _track(2, "player", [(t, *_box(300)) for t in (2.0, 2.4, 2.8, 3.0)], team=10)
    shooter_far = _track(1, "player", [(t, *_box(500)) for t in (3.4, 3.6, 4.0, 4.4, 4.8, 5.0)], team=10)
    ball2 = _track(3, "ball", [(2.0, 298, 198, 302, 202), (2.4, 298, 198, 302, 202), (3.0, 420, 120, 424, 124)])
    assert assist.detect(_ctx([teammate_same, shooter_far, ball2]), [_shot_ev()]) == []


def test_rebound_after_miss():
    player = _track(4, "player", [(t, *_box(200)) for t in (5.4, 5.6, 5.8, 6.0, 6.2)], team=20)
    ball = _track(3, "ball", [
        (5.0, 500, 100, 504, 104), (5.2, 400, 150, 404, 154),
        (5.6, 196, 198, 204, 202), (5.8, 198, 198, 202, 202), (6.0, 199, 198, 201, 202),
    ])
    got = rebound.detect(_ctx([player, ball]), [_shot_ev(made=False)])
    assert len(got) == 1
    ev = got[0]
    assert ev.type == "rebound" and ev.track_id == 4 and ev.team_id == 20
    assert ev.start_s == pytest.approx(5.6) and ev.payload == {} and ev.confidence < 0.8
    assert ev.related is not None and ev.related.type == "shot"


def test_rebound_needs_two_samples_and_miss():
    player = _track(4, "player", [(t, *_box(200)) for t in (5.4, 5.6, 5.8, 6.0)], team=20)
    one_sample = _track(3, "ball", [(5.0, 500, 100, 504, 104), (5.6, 198, 198, 202, 202), (6.2, 500, 100, 504, 104)])
    assert rebound.detect(_ctx([player, one_sample]), [_shot_ev(made=False)]) == []
    two_samples = _track(3, "ball", [(5.0, 500, 100, 504, 104), (5.6, 198, 198, 202, 202), (5.8, 198, 198, 202, 202)])
    assert rebound.detect(_ctx([player, two_samples]), [_shot_ev(made=True)]) == []
    assert rebound.detect(_ctx([player, two_samples]), []) == []


def test_run_all_registers_detectors_and_relations(monkeypatch):
    assert set(__import__("hoopstats.pipeline.detectors", fromlist=["DETECTOR_REGISTRY"]).DETECTOR_REGISTRY) == {"shot", "assist", "rebound"}
    ctx = _ctx([])
    shot_ev = _shot_ev()
    assist_ev = DetectedEvent(type="assist", start_s=5.0, payload={}, confidence=0.7, detector="d", detector_version="1", track_id=2, team_id=10, related=shot_ev)
    rebound_ev = DetectedEvent(type="rebound", start_s=5.6, payload={}, confidence=0.6, detector="d", detector_version="1", track_id=4, team_id=20, related=shot_ev)
    import hoopstats.pipeline.detectors as pkg
    monkeypatch.setattr(pkg.shot, "detect", lambda c: [shot_ev])
    monkeypatch.setattr(pkg.assist, "detect", lambda c, shots: [assist_ev])
    monkeypatch.setattr(pkg.rebound, "detect", lambda c, shots: [rebound_ev])
    out = pkg.run_all(ctx)
    assert [c.type for c in out] == ["shot", "assist", "rebound"]
    assert all(isinstance(c, CandidateEvent) for c in out)
    assert out[0].related_index is None
    assert out[1].related_index == 0 and out[2].related_index == 0
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_assist_rebound_detectors.py -v`
Expected: `ImportError: cannot import name 'assist'`.

- [ ] **Step 3: Implement**

`assist.detect(ctx, shots)`: for each made shot with `track_id` not None: shooter = player track with that `db_track_id`; ball track (`kind == "ball"`, ≥2 boxes). For each player track `t` with `kind == "player"`, `t.team_id is not None`, `t.team_id == shot.team_id`, `t.db_track_id != shot.track_id`: let `t_m` be the latest ball sample time in `[shot.start_s - LOOKBACK_S, shot.start_s]` whose center is inside `t`'s expanded box (20%). Require some ball sample time `t_s` with `t_m < t_s <= shot.start_s`, `t_s >= shot.start_s - SHOT_POSSESSION_WINDOW_S`, and ball center inside the shooter's expanded box at `t_s`. Among qualifying teammates, pick the one with the largest `t_m`. Emit `DetectedEvent(type="assist", start_s=shot.start_s, payload={}, confidence=0.75, detector=DETECTOR_NAME, detector_version=DETECTOR_VERSION, track_id=t.db_track_id, team_id=t.team_id, related=shot)` (0.75 is below the 0.80 assist threshold, so assists stay suggestions for review).

`rebound.detect(ctx, shots)`: for each missed shot (`payload["made"] is False`): take the ball track; window `(shot.start_s, shot.start_s + WINDOW_S]`; for each player track (`kind == "player"`), walk the time-ordered ball samples in the window and find the first run of at least `MIN_SAMPLES` consecutive samples whose ball center lies inside that player's expanded box (20%); the player/run with the earliest first-sample time wins; emit `DetectedEvent(type="rebound", start_s=float(t_gain), payload={}, confidence=0.6, detector=DETECTOR_NAME, detector_version=DETECTOR_VERSION, track_id=player.db_track_id, team_id=player.team_id, related=shot)` where `t_gain` is that first sample time.

`detectors/__init__.py`: import submodules, export `DetectorContext`, `DetectedEvent`, `DETECTOR_REGISTRY`, `run_all`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_assist_rebound_detectors.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add src/hoopstats/pipeline/detectors/assist.py src/hoopstats/pipeline/detectors/rebound.py src/hoopstats/pipeline/detectors/__init__.py tests/test_assist_rebound_detectors.py
git commit -m "add assist and rebound detectors and detector registry"
```

---

### Task 9: Runner, worker, capabilities, API endpoints and recalibration hooks

**Files:**
- Create: `src/hoopstats/pipeline/runner.py`, `src/hoopstats/pipeline/worker.py`, `src/hoopstats/api/pipeline.py`, `tests/test_pipeline_worker.py`, `tests/test_pipeline_api.py`
- Modify: `src/hoopstats/games.py`, `src/hoopstats/pipeline/tracking.py`, `src/hoopstats/api/deps.py`, `src/hoopstats/api/app.py`, `src/hoopstats/api/games.py`, `src/hoopstats/api/calibration.py`

**Interfaces:**
- Consumes: everything from Tasks 1–8; FastAPI request/lifespan; `Settings`.
- Produces:
  - `games.set_video_meta(conn, game_id: int, *, duration_s: float, fps: float) -> dict` (validate finite positive; update `duration_s`, `fps`; return game).
  - `games.update_game`: when `court_standard` is provided and differs from the game's current standard, also clear `calibration_json` and `camera_preset_id` in the same UPDATE.
  - `runner.MANUAL_ONLY_EVENTS = ["free_throw", "steal", "block", "turnover", "foul"]`
  - `runner.build_capabilities(*, calibration: dict | None, camera_moved: bool, width: int, height: int, court_standard: str, tracks: list[ArtifactTrack], jersey_ocr: bool) -> dict`:
    ```python
    {
      "calibration": {"available": bool, "source": str | None, "quality": float | None},
      "camera_moved": bool,
      "hoop_visible": bool,
      "tracking": {"player_tracks": int, "ball_detected": bool, "far_players_small": bool},
      "jersey_ocr": bool,
      "detectors": {"shot": bool, "assist": bool, "rebound": bool},
      "manual_only": list(MANUAL_ONLY_EVENTS),
    }
    ```
    Rules: `hoop_visible` = `project_hoops(calibration["homography"], court_standard, width, height)` non-empty (False when calibration None); `player_tracks` counts tracks with `kind == "player"`; `ball_detected` any `kind == "ball"`; `far_players_small` = any player track with median box height `< tracking.FAR_PLAYER_MIN_MEDIAN_PX` (False if no player tracks); `tracking_ok = player_tracks > 0 and ball_detected`; `enabled = calibration is not None and not camera_moved and hoop_visible and tracking_ok`; all three `detectors` equal `enabled`.
  - `runner.run_analysis(conn, settings: Settings, game_id: int, *, detector_factory=detect.default_detector_factory, jersey_reader_factory=identity.default_jersey_reader) -> None`
  - `runner.run_redetect(conn, settings: Settings, game_id: int) -> None`
  - `runner.exclude_decided(conn, game_id: int, candidates: list[CandidateEvent]) -> list[CandidateEvent]` — drops candidates that duplicate an existing **confirmed or rejected auto** event (same `type`, same `track_id` including both `None`, `abs(candidate.start_s - event.start_s) <= 0.5`). Pending auto events are not matched (they are regenerated), manual events are ignored.
  - `tracking.update_artifact_teams(settings: Settings, conn, game_id: int, artifact: TrackingArtifact) -> TrackingArtifact` — replaces each artifact track's `team_id` with the current `tracks.team_id` from the DB (after identity corrections), rewrites the artifact file, returns the updated artifact. No-op for unknown ids.
  - `worker.PipelineWorker(settings, *, detector_factory=..., jersey_reader_factory=...)` with `run_once() -> bool`, `notify() -> None`, `start() -> None`, `stop() -> None`.
  - `api/deps.py`: `get_worker(request)` returns `request.app.state.worker`.
  - `api/app.py`: `create_app(settings: Settings | None = None, *, worker: PipelineWorker | None = None) -> FastAPI`; sets `app.state.worker = worker or PipelineWorker(app.state.settings)`; lifespan calls `worker.stop()` on shutdown (use `getattr(worker, "stop", lambda: None)`); include `pipeline.router`.
  - Routes: `POST /api/games/{game_id}/analysis` (202; `state.start_analysis` then `get_worker(request).notify()`), `POST /api/games/{game_id}/analysis/restart` (202; `state.restart_analysis` then notify), `GET /api/games/{game_id}/analysis` (`state.get_processing`). `PUT /api/games/{id}/calibration` and `PATCH /api/games/{id}` (court_standard changed) call `state.schedule_redetect(conn, settings, game_id)` and `get_worker(request).notify()` when it returns True.

- [ ] **Step 1: Write failing tests**

`tests/test_pipeline_worker.py`
```python
import math
import time

import cv2
import numpy as np
import pytest

from hoopstats import calibration, events, games, rosters, stats, tracks
from hoopstats.errors import Invalid
from hoopstats.pipeline import detect, identity, state, tracking
from hoopstats.pipeline.worker import PipelineWorker

W, H = 640, 420
SCALE, OX, OY = 20.0, 40.0, 40.0
FPS = 10


def _make_video(path, frames, width=W, height=H, fps=FPS):
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (width, height))
    assert writer.isOpened()
    for frame in frames:
        writer.write(frame)
    writer.release()


def _fixture_game(conn, settings):
    h = rosters.create_team(conn, "Home")
    a = rosters.create_team(conn, "Away")
    ana = rosters.add_player(conn, h["id"], "Ana", "23")
    bea = rosters.add_player(conn, a["id"], "Bea", "11")
    g = games.create_game(conn, "Game", h["id"], a["id"])
    path = games.game_dir(settings, g["id"]) / "source.avi"
    frames = []
    for i in range(30):
        frame = np.zeros((H, W, 3), np.uint8)
        # home player (red torso) at image x=220, away player (blue torso) at x=420, ball near home player until t=0.5
        frame[100:160, 205:235] = (30, 30, 220)   # red (BGR)
        frame[100:160, 405:435] = (220, 30, 30)   # blue (BGR)
        if i <= 5:
            frame[138:142, 218:222] = (240, 240, 240)
        frames.append(frame)
    path.parent.mkdir(parents=True, exist_ok=True)
    _make_video(path, frames)
    with conn:
        conn.execute("UPDATE games SET video_path = ? WHERE id = ?", (f"games/{g['id']}/source.avi", g["id"]))
    return g, h, a, ana, bea


def _manual_calibration(conn, game_id):
    pts = [
        {"u": OX, "v": OY, "x": 0, "y": 0},
        {"u": OX + 28 * SCALE, "v": OY, "x": 28, "y": 0},
        {"u": OX + 28 * SCALE, "v": OY + 15 * SCALE, "x": 28, "y": 15},
        {"u": OX, "v": OY + 15 * SCALE, "x": 0, "y": 15},
    ]
    calibration.set_game_calibration(conn, game_id, points=pts)


def _box(cx, cy1, h=60, w=30):
    return (cx - w / 2, cy1 - h, cx + w / 2, cy1)


class E2EDetector:
    """Home player (red, #23) at image x=220 and away player (blue, #11) at x=420.

    Ball stays in the home player's hands until t=0.5, arcs to the right hoop (568.5, 190)
    arriving at t=2.0, then drops to (568.5, 240). Foot of the home player maps to court (9, 6),
    so the shot is a 3 (distance to the right hoop 26.425, 7.5 is 17.49 m > 6.75 m).
    """

    def __init__(self):
        self.i = 0

    def detect(self, frame):
        t = self.i / FPS
        self.i += 1
        home = detect.Detection("player", _box(220, 160), 0.95)
        away = detect.Detection("player", _box(420, 160), 0.95)
        if t <= 0.5:
            cx, cy = 220.0, 140.0
        elif t <= 2.0:
            u = (t - 0.5) / 1.5
            cx = 220.0 + 348.5 * u
            cy = 140.0 - 80.0 * math.sin(math.pi * u) + 50.0 * u
        else:
            cx, cy = 568.5, 240.0
        return [home, away, detect.Detection("ball", (cx - 4, cy - 4, cx + 4, cy + 4), 0.9)]


class ColorReader:
    available = True

    def read(self, crop):
        mean = crop.reshape(-1, 3).mean(axis=0)
        b, g, r = float(mean[0]), float(mean[1]), float(mean[2])
        if r > b + 40:
            return identity.JerseyReading("23", 0.95)
        if b > r + 40:
            return identity.JerseyReading("11", 0.95)
        return None


def test_run_analysis_end_to_end(conn, settings):
    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])
    worker = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    assert worker.run_once() is True
    assert worker.run_once() is False
    proc = state.get_processing(conn, g["id"])
    assert (proc["status"], proc["stage"], proc["progress"]) == ("done", "done", 1.0)
    game = games.get_game(conn, g["id"])
    assert game["status"] == "ready" and game["duration_s"] == pytest.approx(3.0, abs=0.2)
    caps = game["capabilities"]
    assert caps["calibration"]["available"] is True and caps["calibration"]["source"] == "manual"
    assert caps["hoop_visible"] is True and caps["camera_moved"] is False
    assert caps["tracking"]["player_tracks"] == 2 and caps["tracking"]["ball_detected"] is True
    assert caps["jersey_ocr"] is True
    assert caps["detectors"] == {"shot": True, "assist": True, "rebound": True}
    assert "free_throw" in caps["manual_only"]
    listed = tracks.list_tracks(conn, g["id"])
    kinds = sorted(t["kind"] for t in listed)
    assert kinds == ["ball", "player", "player"]
    by_player = {t["segments"][0]["player_id"]: t for t in listed if t["kind"] == "player"}
    assert set(by_player) == {ana["id"], bea["id"]}
    assert len({t["team_id"] for t in listed if t["kind"] == "player"}) == 2
    shots = events.list_events(conn, g["id"], type="shot")
    assert len(shots) == 1
    shot = shots[0]
    assert shot["source"] == "auto" and shot["payload"]["made"] is True and shot["payload"]["points"] == 3
    assert shot["player_id"] == ana["id"] and shot["team_id"] == h["id"]
    assert shot["status"] == "confirmed"
    assert (shot["payload"]["x"], shot["payload"]["y"]) == (pytest.approx(9.0), pytest.approx(6.0))
    box = stats.game_stats(conn, g["id"])
    ana_row = [r for r in box["players"] if r["player_id"] == ana["id"]][0]
    assert ana_row["pts"] == 3 and box["teams"]["home"]["pts"] == 3 and box["teams"]["away"]["pts"] == 0

    # nothing is queued twice
    assert worker.run_once() is False


def test_exclude_decided_suppresses_only_decided_auto_events(conn):
    from hoopstats.pipeline import runner
    from tests.helpers import make_candidate, setup_game

    g, p1, p2 = setup_game(conn)
    tr = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=p1["team_id"])
    kw = dict(type="shot", payload={"made": True, "points": 2}, team_id=p1["team_id"], track_id=tr["id"])
    events.replace_pending_auto_events(conn, g["id"], [
        make_candidate(**kw, start_s=10.0, confidence=0.9),
        make_candidate(**kw, start_s=20.0, confidence=0.1),
        make_candidate(**kw, start_s=30.0, confidence=0.9),
    ], {"shot": 0.85})
    confirmed = [e for e in events.list_events(conn, g["id"]) if e["status"] == "confirmed"]
    events.update_event(conn, confirmed[0]["id"], {"status": "rejected"})
    cands = [
        make_candidate(**kw, start_s=10.2, confidence=0.9),  # matches rejected at 10.0
        make_candidate(**kw, start_s=20.0, confidence=0.9),  # pending is regenerated -> kept
        make_candidate(**kw, start_s=30.0, confidence=0.9),  # matches confirmed at 30.0
        make_candidate(**{**kw, "track_id": None}, start_s=30.0, confidence=0.9),  # different track_id -> kept
    ]
    kept = runner.exclude_decided(conn, g["id"], cands)
    assert [(c.start_s, c.track_id) for c in kept] == [(20.0, tr["id"]), (30.0, None)]


def test_run_analysis_failure_is_recorded_and_worker_survives(conn, settings):
    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])

    def broken_detector():
        raise Invalid("ultralytics is not installed; run `uv sync --extra cv`")

    worker = PipelineWorker(settings, detector_factory=broken_detector, jersey_reader_factory=identity.NullJerseyReader)
    assert worker.run_once() is True
    proc = state.get_processing(conn, g["id"])
    assert proc["status"] == "failed" and "ultralytics" in proc["error"]
    assert games.get_game(conn, g["id"])["status"] == "failed"

    # queue another good job for a second game and confirm worker keeps working
    g2, *_ = _fixture_game(conn, settings)
    _manual_calibration(conn, g2["id"])
    state.start_analysis(conn, g2["id"])
    worker2 = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    assert worker2.run_once() is True
    assert state.get_processing(conn, g2["id"])["status"] == "done"


def test_redetect_after_calibration_change_preserves_tracks_and_confirmed(conn, settings):
    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])
    PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader).run_once()
    before_tracks = tracks.list_tracks(conn, g["id"])
    before_events = events.list_events(conn, g["id"])

    # shift calibration to the NBA standard (clears calibration) then restore via manual calibration and redetect
    games.update_game(conn, g["id"], court_standard="NBA")
    assert games.get_game(conn, g["id"])["calibration"] is None
    _manual_calibration(conn, g["id"])
    assert state.schedule_redetect(conn, settings, g["id"]) is True
    worker = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    assert worker.run_once() is True
    assert state.get_processing(conn, g["id"])["status"] == "done"
    assert [t["id"] for t in tracks.list_tracks(conn, g["id"])] == [t["id"] for t in before_tracks]
    assert [e["id"] for e in events.list_events(conn, g["id"])] == [e["id"] for e in before_events]
    assert games.get_game(conn, g["id"])["status"] == "ready"


def test_restart_clears_auto_results_and_keeps_manual_event(conn, settings):
    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    manual = events.create_manual_event(conn, g["id"], "rebound", 1.0, {}, player_id=ana["id"])
    state.start_analysis(conn, g["id"])
    PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader).run_once()
    assert len(events.list_events(conn, g["id"], type="shot")) == 1

    state.restart_analysis(conn, g["id"])
    assert events.list_events(conn, g["id"], type="shot") == []
    assert [e["id"] for e in events.list_events(conn, g["id"])] == [manual["id"]]
    assert tracks.list_tracks(conn, g["id"]) == []
    # preset/manual calibration survives restart; auto-calibration would be cleared (covered in state tests)
    assert games.get_game(conn, g["id"])["calibration"] is not None
    assert PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader).run_once() is True
    assert state.get_processing(conn, g["id"])["status"] == "done"
    assert len(events.list_events(conn, g["id"], type="shot")) == 1


def test_worker_thread_processes_notified_job(conn, settings):
    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])
    worker = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    worker.notify()
    try:
        deadline = time.time() + 10
        while time.time() < deadline:
            if state.get_processing(conn, g["id"])["status"] == "done":
                break
            time.sleep(0.05)
        assert state.get_processing(conn, g["id"])["status"] == "done"
    finally:
        worker.stop()
    worker.stop()  # idempotent


def test_build_capabilities_gates(settings):
    from hoopstats.pipeline import runner
    from hoopstats.pipeline.tracking import ArtifactTrack

    no_tracks = runner.build_capabilities(calibration=None, camera_moved=False, width=W, height=H, court_standard="FIBA", tracks=[], jersey_ocr=False)
    assert no_tracks["detectors"] == {"shot": False, "assist": False, "rebound": False}
    assert no_tracks["hoop_visible"] is False

    pts = [
        {"u": OX, "v": OY, "x": 0, "y": 0},
        {"u": OX + 28 * SCALE, "v": OY, "x": 28, "y": 0},
        {"u": OX + 28 * SCALE, "v": OY + 15 * SCALE, "x": 28, "y": 15},
        {"u": OX, "v": OY + 15 * SCALE, "x": 0, "y": 15},
    ]
    cal = {"source": "manual", "points": pts, "homography": calibration.compute_homography(pts), "preset_id": None}
    tracks_ = [
        ArtifactTrack(db_track_id=1, kind="player", team_id=1, boxes=[(0.0, 0, 0, 20, 30)]),
        ArtifactTrack(db_track_id=2, kind="ball", team_id=None, boxes=[(0.0, 0, 0, 5, 5)]),
    ]
    ok = runner.build_capabilities(calibration=cal, camera_moved=False, width=W, height=H, court_standard="FIBA", tracks=tracks_, jersey_ocr=True)
    assert ok["detectors"]["shot"] is True and ok["hoop_visible"] is True
    assert ok["tracking"]["far_players_small"] is True  # 30px median height < 40
    moved = runner.build_capabilities(calibration=cal, camera_moved=True, width=W, height=H, court_standard="FIBA", tracks=tracks_, jersey_ocr=True)
    assert moved["detectors"]["shot"] is False
    hidden = runner.build_capabilities(calibration=cal, camera_moved=False, width=100, height=100, court_standard="FIBA", tracks=tracks_, jersey_ocr=True)
    assert hidden["hoop_visible"] is False and hidden["detectors"]["shot"] is False
```

`tests/test_pipeline_api.py`
```python
import io

from hoopstats import games


class FakeWorker:
    def __init__(self):
        self.notified = 0
        self.stopped = 0

    def notify(self):
        self.notified += 1

    def stop(self):
        self.stopped += 1


def _game(client):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    return client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json(), h, a


def _app_with_worker(settings):
    from fastapi.testclient import TestClient
    from hoopstats.api.app import create_app

    worker = FakeWorker()
    return TestClient(create_app(settings, worker=worker)), worker


def test_analysis_routes_and_validation(settings):
    with _app_with_worker(settings) as client:
        g, h, a = _game(client)
        assert client.post(f"/api/games/{g['id']}/analysis").status_code == 422  # no video yet
        from hoopstats.db import open_db

        conn = open_db(settings.data_dir)
        games.save_video(conn, settings, g["id"], "clip.mp4", io.BytesIO(b"fake"))
        conn.close()
        r = client.post(f"/api/games/{g['id']}/analysis")
        assert r.status_code == 202
        assert r.json()["status"] == "queued" and r.json()["kind"] == "full"
        assert client.post(f"/api/games/{g['id']}/analysis").status_code == 409
        assert client.get(f"/api/games/{g['id']}/analysis").json()["status"] == "queued"
        assert client.get("/api/games/999/analysis").status_code == 404
        assert client.app.state.worker.notified == 1
        assert client.post(f"/api/games/{g['id']}/analysis/restart").status_code == 202
        assert client.app.state.worker.notified == 2


def test_calibration_and_court_standard_edits_schedule_redetect(settings):
    with _app_with_worker(settings) as client:
        g, h, a = _game(client)
        from hoopstats.db import open_db
        from hoopstats.pipeline import state

        conn = open_db(settings.data_dir)
        games.save_video(conn, settings, g["id"], "clip.mp4", io.BytesIO(b"fake"))
        art = settings.data_dir / "games" / str(g["id"]) / "tracking.json"
        art.parent.mkdir(parents=True, exist_ok=True)
        art.write_text("{}")
        conn.close()
        pts = [
            {"u": 100, "v": 500, "x": 0, "y": 0}, {"u": 900, "v": 500, "x": 28, "y": 0},
            {"u": 900, "v": 100, "x": 28, "y": 15}, {"u": 100, "v": 100, "x": 0, "y": 15},
        ]
        r = client.put(f"/api/games/{g['id']}/calibration", json={"points": pts})
        assert r.status_code == 200
        assert client.app.state.worker.notified == 1
        assert client.get(f"/api/games/{g['id']}/analysis").json()["kind"] == "redetect"
        conn = open_db(settings.data_dir)
        state.claim_next_job(conn)
        state.finish_job(conn, g["id"])
        conn.close()
        r = client.patch(f"/api/games/{g['id']}", json={"court_standard": "NBA"})
        assert r.status_code == 200 and r.json()["calibration"] is None
        assert client.app.state.worker.notified == 2
        assert client.get(f"/api/games/{g['id']}/analysis").json()["status"] == "queued"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_pipeline_worker.py tests/test_pipeline_api.py -v`
Expected: `ImportError: cannot import name 'runner'`.

- [ ] **Step 3: Implement**

- `games.set_video_meta`; `games.update_game` clearing calibration on standard change (single UPDATE statement).
- `runner.py`:
  - `run_analysis`: described flow: mark_stage("probe", 0.05) → run_analysis starts with `probe` then `set_video_meta`; calibrating 0.15: auto calibration when none (frame at `duration_s / 2`; `detect_court`; quality ≥ `court.AUTO_CALIBRATION_MIN_QUALITY` → `calibration.store_auto_calibration`); camera motion: 6 evenly spaced frames `[(i + 0.5) * duration_s / 6 for i in range(6)]` extracted with `video.extract_frame` (dedupe times), `moved = court.detect_camera_motion(frames)`; tracking 0.3: detector factory → `tracking.track_video(video.iter_frames(path, tracking.TRACK_FPS, w, h), detector, fps=tracking.TRACK_FPS, width=w, height=h)` → `classify_teams(result, home_team_id=game["home_team_id"], away_team_id=game["away_team_id"])` → `store_tracks` → `write_artifact`; identity 0.8: `reader = jersey_reader_factory()`; `identity.record_reads_from_tracks(conn, game_id, result, reader)`; `identity.auto_assign_identities(conn, game_id)`; refresh the artifact's team ids from the DB: `artifact = tracking.update_artifact_teams(settings, conn, game_id, tracking.load_artifact(settings, game_id))`; detecting 0.9: `game = games.get_game(conn, game_id)`; `caps = build_capabilities(calibration=game["calibration"], camera_moved=moved, width=artifact.width, height=artifact.height, court_standard=game["court_standard"], tracks=artifact.tracks, jersey_ocr=bool(getattr(reader, "available", False)))`; `ctx = DetectorContext(game_id=game_id, duration_s=game["duration_s"], court_standard=game["court_standard"], calibration=game["calibration"], width=artifact.width, height=artifact.height, tracks=artifact.tracks)`; `candidates = detectors.run_all(ctx) if caps["detectors"]["shot"] else []`; `candidates = exclude_decided(conn, game_id, candidates)`; `events.replace_pending_auto_events(conn, game_id, candidates, settings.thresholds)`; `games.set_capabilities(conn, game_id, caps)`; `state.finish_job(conn, game_id)`.
  - `run_redetect`: `game = get_game`; `artifact = tracking.load_artifact(settings, game_id)`; None → `Invalid("no tracking data; run analysis first")`; `old = game["capabilities"]`; `caps = build_capabilities(calibration=game["calibration"], camera_moved=bool(old.get("camera_moved", False)), width=artifact.width, height=artifact.height, court_standard=game["court_standard"], tracks=artifact.tracks, jersey_ocr=bool(old.get("jersey_ocr", False)))`; ctx; `candidates = detectors.run_all(ctx) if caps["detectors"]["shot"] else []`; `candidates = exclude_decided(conn, game_id, candidates)`; `events.replace_pending_auto_events(conn, game_id, candidates, settings.thresholds)`; `games.set_capabilities(conn, game_id, caps)`; `state.finish_job(conn, game_id)`.
  - `build_capabilities` per Interfaces (median box height per player track via `statistics.median([b[4] - b[2] for b in t.boxes])`; `far_players_small = any(... < FAR_PLAYER_MIN_MEDIAN_PX)`).
- `worker.py`: `PipelineWorker` as described; `run_once` opens its own connection, claims a job, dispatches `run_analysis`/`run_redetect`, catches `Exception` → `state.fail_job(conn, game_id, str(exc) or exc.__class__.__name__)`, closes conn, returns whether a job ran. `start()` creates daemon thread running loop `while not stop_event.is_set(): if not run_once(): wake.wait(0.2); wake.clear()`; `notify()` calls `start()` then `wake.set()`; `stop()` sets stop event, wakes, joins (timeout 5s); idempotent with a `threading.Lock`.
- `api/pipeline.py` routes; `api/deps.get_worker`; `api/app.create_app` keyword `worker`, lifespan stop, include router; `api/calibration.py` PUT hook; `api/games.py` PATCH hook.

- [ ] **Step 4: Run tests to verify they pass**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest tests/test_pipeline_worker.py tests/test_pipeline_api.py -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/hoopstats/games.py src/hoopstats/pipeline/runner.py src/hoopstats/pipeline/worker.py src/hoopstats/api/pipeline.py src/hoopstats/api/deps.py src/hoopstats/api/app.py src/hoopstats/api/games.py src/hoopstats/api/calibration.py tests/test_pipeline_worker.py tests/test_pipeline_api.py
git commit -m "add pipeline runner, worker, capabilities, analysis api and redetect hooks"
```

---

### Task 10: Docs, README and full-suite polish

**Files:**
- Modify: `README.md`, `CONTRIBUTING.md`

**Interfaces:**
- Consumes: everything above.
- Produces: docs only (no runtime interface).

- [ ] **Step 1: Update README.md**

- Status section: Plan 2 (processing pipeline) implemented; Plan 3 (web UI) next.
- Quickstart prerequisites: Python 3.13, uv, `ffmpeg`/`ffprobe` on PATH; optional `tesseract` for jersey-number reads; `uv sync --extra cv` to install the YOLO detector (required for tracking real footage — without it analysis fails with a clear error). NixOS: `nix-shell` then `uv sync --extra cv` and `uv run pytest -q`.
- Add "Analysis" section: `POST /api/games/{id}/analysis` starts background analysis, `GET /api/games/{id}/analysis` reports stage/progress, `POST /api/games/{id}/analysis/restart` resets auto results and re-runs; editing calibration (or court standard) re-derives pending auto candidates from the stored tracking artifact; `GET /api/games/{id}/jersey-reads` exposes jersey evidence and `PUT /api/tracks/{id}` corrects a track's team.
- Add capability flags summary (what auto detectors can do for this video: calibration/camera/hoops/tracking/jersey OCR/detectors/manual_only).
- Project layout: add `pipeline/` tree lines.
- Roadmap: mark item 2 done, item 3 next.

- [ ] **Step 2: Update CONTRIBUTING.md**

Setup: note `ffmpeg` requirement and `nix-shell` on NixOS; `uv sync`; tests `uv run pytest -q`; optional `--extra cv` for real detection (`pip`/`uv sync --extra cv`).

- [ ] **Step 3: Run all checks and commit**

Run: `nix shell nixpkgs#ffmpeg nixpkgs#uv -c uv run pytest -q` → all pass.
Run: `nix shell nixpkgs#ruff -c ruff check . && nix shell nixpkgs#ruff -c ruff format --check .` → clean.
Run: `nix shell nixpkgs#uv -c uv run pre-commit run --all-files` → all hooks pass.

```bash
git add README.md CONTRIBUTING.md
git commit -m "document the processing pipeline and analysis workflow"
```

## Self-review notes

- Spec coverage for Plan 2: probe/normalize (Task 3), calibration auto/manual/preset + camera motion (Task 4), detection/tracking/team colour/artifact (Task 5), jersey reads + identity auto-assign + review evidence + team correction (Task 6), shot/assist/rebound detectors behind a registry (Tasks 7–8), capabilities + worker + progress (Tasks 9), calibration/court-standard edit → pending re-derivation, restart semantics (Tasks 2, 9), start-over/reset rules (Task 2). Still later: web UI (Plan 3), trained/higher-accuracy models (spec phase 2), stage-level resume after crash (out of scope for v1; full jobs restart from probe, redetect reuses artifacts).
- Decisions to carry: camera motion disables detectors via capabilities (never guesses); auto-confirm of assist/rebound candidates requires the referenced shot to be confirmed; tracking runs at 10 fps and stores boxes as JSON in `tracking.json`.
