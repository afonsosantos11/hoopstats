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
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 2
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


def test_connection_pool_exclusive_checkout_and_close(tmp_path):
    from hoopstats.api.deps import ConnectionPool
    from hoopstats.config import Settings

    pool = ConnectionPool(Settings(data_dir=tmp_path))
    first = pool.checkout()
    second = pool.checkout()
    assert first is not second
    pool.release(first)
    assert pool.checkout() is first
    pool.release(second)
    pool.close_all()
    try:
        pool.checkout()
    except RuntimeError:
        pass
    else:
        raise AssertionError("closed pool accepted checkout")
    try:
        first.execute("SELECT 1")
    except Exception:
        pass
    else:
        raise AssertionError("closed connection remained usable")

    late_pool = ConnectionPool(Settings(data_dir=tmp_path / "late"))
    late_conn = late_pool.checkout()
    late_pool.close_all()
    late_pool.release(late_conn)
    try:
        late_pool.checkout()
    except RuntimeError:
        pass
    else:
        raise AssertionError("released connection was re-queued after close")


def test_connection_pool_caps_and_discards_connections(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from hoopstats.api.deps import ConnectionPool
    from hoopstats.config import Settings

    pool = ConnectionPool(Settings(data_dir=tmp_path / "cap"), max_connections=2)
    barrier = threading.Barrier(4)
    lock = threading.Lock()
    peak = [0]

    def use(_index):
        barrier.wait()
        conn = pool.checkout()
        try:
            with lock:
                peak[0] = max(peak[0], len(pool._connections))
            assert conn.execute("SELECT 1").fetchone()[0] == 1
        finally:
            pool.release(conn)

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(use, range(4)))
    assert peak[0] <= 2
    assert len(pool._connections) <= 2

    conn = pool.checkout()
    pool.discard(conn)
    assert conn not in pool._connections
    try:
        conn.execute("SELECT 1")
    except Exception:
        pass
    else:
        raise AssertionError("discarded connection remained usable")
    pool.close_all()


def test_get_conn_discards_connection_when_rollback_fails():
    from types import SimpleNamespace

    from hoopstats.api.deps import get_conn

    class FakeConn:
        in_transaction = True

        def rollback(self):
            raise RuntimeError("rollback failed")

    class FakePool:
        def __init__(self):
            self.conn = FakeConn()
            self.discarded = []
            self.released = []

        def checkout(self):
            return self.conn

        def discard(self, conn):
            self.discarded.append(conn)

        def release(self, conn):
            self.released.append(conn)

    pool = FakePool()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(db_pool=pool)))
    dependency = get_conn(request)
    assert next(dependency) is pool.conn
    try:
        next(dependency)
    except RuntimeError as exc:
        assert str(exc) == "rollback failed"
    else:
        raise AssertionError("rollback failure was not raised")
    assert pool.discarded == [pool.conn]
    assert pool.released == []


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


def test_open_db_adds_eta_column_to_old_processing_table(tmp_path):
    import sqlite3

    from hoopstats.db import open_db

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    old = sqlite3.connect(data_dir / "hoopstats.db")
    old.execute(
        "CREATE TABLE processing ("
        "game_id INTEGER PRIMARY KEY, kind TEXT NOT NULL, stage TEXT, status TEXT NOT NULL, "
        "progress REAL NOT NULL DEFAULT 0, error TEXT, updated_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    old.execute(
        "INSERT INTO processing (game_id, kind, stage, status, progress) VALUES (1, 'full', NULL, 'running', 0.5)"
    )
    old.commit()
    old.close()

    conn = open_db(data_dir)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(processing)")}
    assert "eta_s" in cols
    row = conn.execute("SELECT eta_s FROM processing WHERE game_id = 1").fetchone()
    assert row["eta_s"] is None
    conn.close()

    conn = open_db(data_dir)
    assert "eta_s" in {r["name"] for r in conn.execute("PRAGMA table_info(processing)")}
    conn.close()


def test_open_db_can_skip_initialization(tmp_path):
    from hoopstats.db import init_db

    data_dir = tmp_path / "data"
    conn = open_db(data_dir, initialize=False)
    assert conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == []
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 2
    conn.close()
    init_db(data_dir)
    conn = open_db(data_dir, initialize=False)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "games" in tables and "processing" in tables
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 2
    conn.close()


def test_open_db_keeps_default_synchronous_for_rollback_mode(tmp_path):
    import sqlite3

    from hoopstats.db import init_db

    data_dir = tmp_path / "data"
    init_db(data_dir)
    raw = sqlite3.connect(data_dir / "hoopstats.db")
    assert raw.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete"
    raw.close()
    conn = open_db(data_dir, initialize=False)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 2
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    conn.close()
    conn = open_db(data_dir, initialize=False, wal_normal=True)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 2
    conn.close()


def test_open_db_wal_normal_preserves_data_rollback_and_foreign_keys(tmp_path):
    import sqlite3

    from hoopstats.db import init_db
    from hoopstats.rosters import create_team, update_team

    data_dir = tmp_path / "data"
    init_db(data_dir)
    conn = open_db(data_dir, wal_normal=True)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1
    team = create_team(conn, "Home")
    update_team(conn, team["id"], "Home Two")
    conn.execute("UPDATE teams SET name = 'rolled back' WHERE id = ?", (team["id"],))
    conn.rollback()
    assert conn.execute("SELECT name FROM teams WHERE id = ?", (team["id"],)).fetchone()[0] == "Home Two"
    try:
        conn.execute("INSERT INTO players (team_id, name, number) VALUES (999, 'Ghost', '1')")
    except sqlite3.IntegrityError:
        conn.rollback()
    else:
        raise AssertionError("foreign key violation was not rejected")
    conn.close()
    conn = open_db(data_dir, initialize=False, wal_normal=True)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1
    assert conn.execute("SELECT name FROM teams WHERE id = ?", (team["id"],)).fetchone()[0] == "Home Two"
    conn.close()


def test_open_db_concurrent_wal_normal_writes(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from hoopstats.rosters import create_team, update_team

    data_dir = tmp_path / "data"
    conn = open_db(data_dir)
    teams = [create_team(conn, f"T{i}") for i in range(4)]
    conn.close()

    def write(idx):
        c = open_db(data_dir, initialize=False, wal_normal=True)
        try:
            assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert c.execute("PRAGMA synchronous").fetchone()[0] == 1
            update_team(c, teams[idx]["id"], f"T{idx} updated")
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(write, range(4)))
    conn = open_db(data_dir, initialize=False)
    names = {row["name"] for row in conn.execute("SELECT name FROM teams")}
    assert names == {f"T{i} updated" for i in range(4)}
    conn.close()


def test_unhandled_error_returns_generic_500_and_logs_traceback(settings, caplog):
    from fastapi.testclient import TestClient

    from hoopstats.api.app import create_app

    app = create_app(settings)

    @app.get("/api/boom")
    def boom():
        raise RuntimeError("secret internal detail")

    with caplog.at_level("ERROR", logger="hoopstats.api.app"):
        with TestClient(app, raise_server_exceptions=False) as client:
            r = client.get("/api/boom")
    assert r.status_code == 500
    assert r.json() == {"detail": "Internal server error"}
    assert "secret internal detail" not in r.text
    assert "RuntimeError: secret internal detail" in caplog.text
    assert "Traceback" in caplog.text
    assert "GET /api/boom" in caplog.text


def test_app_passes_wal_normal_opt_in_to_connections(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from hoopstats.api import app as app_module
    from hoopstats.api import deps
    from hoopstats.config import Settings
    from hoopstats.db import open_db as real_open_db

    seen = []

    def spy(*args, **kwargs):
        seen.append(kwargs.get("wal_normal"))
        return real_open_db(*args, **kwargs)

    monkeypatch.setattr(deps, "open_db", spy)
    monkeypatch.setattr(app_module, "open_db", spy)
    settings = Settings(data_dir=tmp_path / "data", sqlite_wal_normal=True)
    with TestClient(app_module.create_app(settings)) as client:
        assert client.get("/api/teams").status_code == 200
    assert seen and all(flag is True for flag in seen)


def test_open_db_creates_hot_indexes(settings):
    conn = open_db(settings.data_dir)
    indexes = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {
        "idx_events_game",
        "idx_events_related",
        "idx_events_pending_game",
        "idx_tracks_game",
        "idx_tracks_game_kind",
        "idx_track_segments_track",
        "idx_jersey_reads_track_at",
        "idx_processing_status",
    } <= indexes
    assert "idx_jersey_reads_track" not in indexes
    conn.close()


def test_open_db_replaces_old_jersey_reads_index(tmp_path):
    from hoopstats.db import open_db

    data_dir = tmp_path / "data"
    conn = open_db(data_dir)
    with conn:
        conn.execute("DROP INDEX idx_jersey_reads_track_at")
        conn.execute("CREATE INDEX idx_jersey_reads_track ON jersey_reads(track_id)")
        home = conn.execute("INSERT INTO teams (name) VALUES ('H')").lastrowid
        away = conn.execute("INSERT INTO teams (name) VALUES ('A')").lastrowid
        game = conn.execute(
            "INSERT INTO games (title, home_team_id, away_team_id) VALUES ('G', ?, ?)",
            (home, away),
        ).lastrowid
        track = conn.execute("INSERT INTO tracks (game_id, kind) VALUES (?, 'player')", (game,)).lastrowid
        conn.execute(
            "INSERT INTO jersey_reads (track_id, number, confidence, at_s) VALUES (?, '23', 0.9, 1.0)",
            (track,),
        )
    conn.close()

    conn = open_db(data_dir)
    indexes = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "idx_jersey_reads_track_at" in indexes
    assert "idx_jersey_reads_track" not in indexes
    columns = [r["name"] for r in conn.execute("PRAGMA index_info(idx_jersey_reads_track_at)")]
    assert columns == ["track_id", "at_s", "id"]
    assert conn.execute("SELECT COUNT(*) FROM jersey_reads").fetchone()[0] == 1
    conn.close()
