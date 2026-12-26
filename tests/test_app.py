import subprocess
import sys
import threading

from hoopstats.db import open_db


def test_open_db_creates_schema(settings):
    conn = open_db(settings.data_dir)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"teams", "players", "camera_presets", "games", "tracks", "track_segments", "events"} <= tables
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    conn.close()


def test_open_db_usable_from_other_thread(settings):
    conn = open_db(settings.data_dir)
    errors = []

    def query():
        try:
            conn.execute("SELECT 1").fetchone()
        except Exception as e:
            errors.append(e)

    t = threading.Thread(target=query)
    t.start()
    t.join()
    conn.close()
    assert not errors, errors


def test_rosters_router_imports_without_app():
    result = subprocess.run(
        [sys.executable, "-c", "import hoopstats.api.rosters"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_open_db_adds_relation_column_to_old_db(tmp_path):
    import sqlite3

    from hoopstats.db import open_db

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    old = sqlite3.connect(data_dir / "hoopstats.db")
    old.execute(
        "CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, game_id INTEGER NOT NULL, type TEXT NOT NULL, status TEXT NOT NULL, source TEXT NOT NULL, start_s REAL NOT NULL, payload_json TEXT NOT NULL)"
    )
    old.commit()
    old.close()
    conn = open_db(data_dir)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(events)")}
    assert "related_event_id" in cols
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"processing", "jersey_reads"} <= tables
    conn.close()


def test_open_db_can_skip_initialization(tmp_path):
    from hoopstats.db import init_db

    data_dir = tmp_path / "data"
    conn = open_db(data_dir, initialize=False)
    assert conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == []
    conn.close()
    init_db(data_dir)
    conn = open_db(data_dir, initialize=False)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "games" in tables and "processing" in tables


def test_open_db_creates_hot_indexes(settings):
    conn = open_db(settings.data_dir)
    indexes = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {
        "idx_events_game",
        "idx_events_related",
        "idx_events_pending_game",
        "idx_tracks_game",
        "idx_track_segments_track",
        "idx_jersey_reads_track",
        "idx_processing_status",
    } <= indexes
    conn.close()


def test_open_db_adds_pending_events_index_to_existing_db(tmp_path):
    import sqlite3

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    old = sqlite3.connect(data_dir / "hoopstats.db")
    old.execute(
        "CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, game_id INTEGER NOT NULL, status TEXT NOT NULL)"
    )
    old.execute("INSERT INTO events (game_id, status) VALUES (1, 'pending')")
    old.commit()
    old.close()
    conn = open_db(data_dir)
    indexes = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"idx_events_game", "idx_events_pending_game"} <= indexes
    conn.close()


def test_open_db_adds_processing_index_to_existing_db(tmp_path):
    import sqlite3

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    old = sqlite3.connect(data_dir / "hoopstats.db")
    old.execute(
        """
        CREATE TABLE processing (
          game_id INTEGER PRIMARY KEY,
          kind TEXT NOT NULL,
          stage TEXT,
          status TEXT NOT NULL,
          progress REAL NOT NULL DEFAULT 0,
          error TEXT,
          updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    old.commit()
    old.close()
    conn = open_db(data_dir)
    indexes = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "idx_processing_status" in indexes
    conn.close()
