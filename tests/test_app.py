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
