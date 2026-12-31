import io
import random
import sqlite3

import pytest

from hoopstats import games, rosters
from hoopstats.db import open_db
from hoopstats.errors import Invalid, NotFound
from tests.helpers import linear_period_at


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


def test_get_video_closes_lookup_connection_before_streaming(monkeypatch, settings):
    from fastapi.responses import FileResponse

    from hoopstats.api import games as games_api

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    path = settings.data_dir / "clip.mp4"
    path.write_bytes(b"video")
    closed = []

    class FakeConn:
        def close(self):
            closed.append(True)

    monkeypatch.setattr(games_api, "open_db", lambda *args, **kwargs: FakeConn())
    monkeypatch.setattr(games_api.games, "get_game", lambda conn, game_id: {"video_path": "clip.mp4"})
    response = games_api.get_video(7, settings=settings)
    assert isinstance(response, FileResponse)
    assert response.path == path
    assert closed == [True]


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
        games.set_periods(
            conn,
            g["id"],
            [
                {"label": "Q1", "start_s": 0, "end_s": 600},
                {"label": "Q2", "start_s": 599, "end_s": 1200},
            ],
        )
    with pytest.raises(Invalid):
        games.set_periods(
            conn,
            g["id"],
            [
                {"label": "Q2", "start_s": 600, "end_s": 1200},
                {"label": "Q1", "start_s": 0, "end_s": 600},
            ],
        )
    with pytest.raises(Invalid):
        games.set_periods(conn, g["id"], [{"label": "", "start_s": 0, "end_s": 600}])
    valid = [{"label": "Q1", "start_s": 0.0, "end_s": 600.0}]
    games.set_periods(conn, g["id"], valid)
    for bad_start, bad_end in (
        (float("nan"), 600),
        (0, float("nan")),
        (float("inf"), 600),
        (0, float("inf")),
        (float("-inf"), 600),
        (0, float("-inf")),
        (-1, 600),
    ):
        with pytest.raises(Invalid):
            games.set_periods(conn, g["id"], [{"label": "Q1", "start_s": bad_start, "end_s": bad_end}])
    assert games.get_game(conn, g["id"])["periods"] == valid
    assert games.set_periods(conn, g["id"], [])["periods"] == []


def test_period_at_edges_and_non_finite_times():
    periods = [
        {"label": "Q1", "start_s": 0.0, "end_s": 10.0},
        {"label": "Q2", "start_s": 12.0, "end_s": 15.0},
        {"label": "OT", "start_s": 15.0, "end_s": 20.0},
    ]
    cases = [
        (float("-inf"), None),
        (-1.0, None),
        (0.0, "Q1"),
        (9.999, "Q1"),
        (10.0, None),
        (11.0, None),
        (12.0, "Q2"),
        (14.999, "Q2"),
        (15.0, "OT"),
        (19.999, "OT"),
        (20.0, None),
        (float("inf"), None),
        (float("nan"), None),
    ]
    for t, expected in cases:
        assert games.period_at(periods, t) == expected
        assert games.period_at(periods, t) == linear_period_at(periods, t)
    assert games.period_at([], 0.0) is None
    assert games.period_at([], float("nan")) is None


def test_period_at_matches_linear_reference_on_valid_lists():
    rng = random.Random(20261226)
    for _ in range(2000):
        periods = []
        cursor = rng.choice([0.0, 0.5, 5.0])
        for index in range(rng.randrange(0, 12)):
            start = cursor + rng.choice([0.0, rng.uniform(0.0, 3.0)])
            end = start + rng.uniform(0.001, 5.0)
            periods.append({"label": f"P{index}", "start_s": start, "end_s": end})
            cursor = end
        probes = [float("-inf"), float("inf"), float("nan")]
        if periods:
            probes.extend([periods[0]["start_s"], periods[-1]["end_s"]])
        probes.extend(rng.uniform(-1.0, cursor + 2.0) for _ in range(8))
        for t in probes:
            assert games.period_at(periods, t) == linear_period_at(periods, t)


def test_game_api_and_video_upload(client, settings):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    gid = g["id"]
    assert client.get(f"/api/games/{gid}").json()["title"] == "G"
    assert client.patch(f"/api/games/{gid}", json={"title": "G2"}).json()["title"] == "G2"

    r = client.post(f"/api/games/{gid}/video", files={"file": ("../../evil.mp4", b"abc", "video/mp4")})
    assert r.status_code == 200
    assert r.json()["video_path"] == f"games/{gid}/source.mp4"
    assert r.json()["status"] == "uploaded"
    assert (settings.data_dir / r.json()["video_path"]).read_bytes() == b"abc"

    r2 = client.post(f"/api/games/{gid}/video", files={"file": ("clip.MOV", b"xyz", "video/quicktime")})
    assert r2.json()["video_path"] == f"games/{gid}/source.mov"
    assert client.post(f"/api/games/{gid}/video", files={"file": ("a.mp4", b"", "video/mp4")}).status_code == 422

    r3 = client.put(f"/api/games/{gid}/periods", json={"periods": [{"label": "Q1", "start_s": 0, "end_s": 600}]})
    assert r3.status_code == 200 and r3.json()["periods"][0]["label"] == "Q1"
    assert (
        client.put(
            f"/api/games/{gid}/periods", json={"periods": [{"label": "Q1", "start_s": 1, "end_s": 0}]}
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"/api/games/{gid}/periods", json={"periods": [{"label": "Q1", "start_s": -1, "end_s": 600}]}
        ).status_code
        == 422
    )
    for token in ("NaN", "Infinity", "-Infinity"):
        body = f'{{"periods": [{{"label": "Q1", "start_s": {token}, "end_s": 600}}]}}'
        bad_period = client.put(f"/api/games/{gid}/periods", content=body, headers={"content-type": "application/json"})
        assert bad_period.status_code == 422
        resp = client.get(f"/api/games/{gid}")
        assert resp.status_code == 200 and resp.json()["periods"][0]["label"] == "Q1"
        assert client.get(f"/api/games/{gid}/events").status_code == 200
    assert client.put(f"/api/games/{gid}/periods", json={"periods": []}).status_code == 200


def test_open_db_migrates_tracking_columns_on_old_games_table(tmp_path):
    data_dir = tmp_path / "old"
    data_dir.mkdir()
    old = sqlite3.connect(data_dir / "hoopstats.db")
    old.executescript(
        """
        CREATE TABLE teams (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE);
        CREATE TABLE camera_presets (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE);
        CREATE TABLE games (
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
        INSERT INTO teams (name) VALUES ('H'), ('A');
        INSERT INTO games (title, home_team_id, away_team_id) VALUES ('Old', 1, 2);
        """
    )
    old.commit()
    old.close()
    conn = open_db(data_dir)
    try:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(games)")}
        assert {
            "tracking_fps",
            "tracking_batch_size",
            "tracking_device",
            "tracking_model",
            "tracking_imgsz",
            "tracking_ball_conf",
        } <= cols
        game = games.get_game(conn, 1)
        assert game["title"] == "Old"
        assert (
            game["tracking_fps"] is None
            and game["tracking_batch_size"] is None
            and game["tracking_device"] is None
            and game["tracking_model"] is None
            and game["tracking_imgsz"] is None
            and game["tracking_ball_conf"] is None
        )
        updated = games.update_game(
            conn,
            1,
            tracking_fps=5,
            tracking_batch_size=4,
            tracking_device="cuda:1",
            tracking_model="yolo11s.pt",
            tracking_imgsz=1280,
            tracking_ball_conf=0.08,
        )
        assert (
            updated["tracking_fps"],
            updated["tracking_batch_size"],
            updated["tracking_device"],
            updated["tracking_model"],
            updated["tracking_imgsz"],
            updated["tracking_ball_conf"],
        ) == (5.0, 4, "cuda:1", "yolo11s.pt", 1280, 0.08)
    finally:
        conn.close()


def test_detector_tuning_validation_and_clearing(conn):
    h, a = _teams(conn)
    g = games.create_game(conn, "G", h["id"], a["id"])
    assert g["tracking_model"] is None and g["tracking_imgsz"] is None and g["tracking_ball_conf"] is None
    updated = games.update_game(
        conn, g["id"], tracking_model="yolo11m.pt", tracking_imgsz=1920, tracking_ball_conf=0.07
    )
    assert (updated["tracking_model"], updated["tracking_imgsz"], updated["tracking_ball_conf"]) == (
        "yolo11m.pt",
        1920,
        0.07,
    )
    assert games.update_game(conn, g["id"], tracking_imgsz=32)["tracking_imgsz"] == 32
    assert games.update_game(conn, g["id"], tracking_imgsz=4096)["tracking_imgsz"] == 4096
    assert games.update_game(conn, g["id"], tracking_ball_conf=1)["tracking_ball_conf"] == 1.0
    assert games.update_game(conn, g["id"], tracking_model="yolo11s.pt")["tracking_model"] == "yolo11s.pt"
    for bad in (
        {"tracking_model": "yolo11s"},
        {"tracking_model": "../yolo11s.pt"},
        {"tracking_model": "yolo 11s.pt"},
        {"tracking_model": 1},
        {"tracking_model": True},
        {"tracking_imgsz": 31},
        {"tracking_imgsz": 4097},
        {"tracking_imgsz": 1280.5},
        {"tracking_imgsz": "1280.5"},
        {"tracking_imgsz": True},
        {"tracking_ball_conf": 0},
        {"tracking_ball_conf": -0.1},
        {"tracking_ball_conf": 1.01},
        {"tracking_ball_conf": float("nan")},
        {"tracking_ball_conf": float("inf")},
        {"tracking_ball_conf": True},
        {"tracking_ball_conf": "low"},
    ):
        with pytest.raises(Invalid):
            games.update_game(conn, g["id"], **bad)
    kept = games.get_game(conn, g["id"])
    assert (kept["tracking_model"], kept["tracking_imgsz"], kept["tracking_ball_conf"]) == (
        "yolo11s.pt",
        4096,
        1.0,
    )
    cleared = games.update_game(conn, g["id"], tracking_model="", tracking_imgsz="auto", tracking_ball_conf="default")
    assert (
        cleared["tracking_model"] is None
        and cleared["tracking_imgsz"] is None
        and cleared["tracking_ball_conf"] is None
    )
    other = games.update_game(conn, g["id"], tracking_imgsz=1280)
    assert other["tracking_imgsz"] == 1280 and other["tracking_model"] is None
    assert games.update_game(conn, g["id"], title="Renamed")["tracking_imgsz"] == 1280


def test_detector_tuning_api_validation_and_round_trip(client):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    url = f"/api/games/{g['id']}"
    assert g["tracking_model"] is None and g["tracking_imgsz"] is None and g["tracking_ball_conf"] is None
    r = client.patch(url, json={"tracking_model": "yolo11s.pt", "tracking_imgsz": 1280, "tracking_ball_conf": 0.08})
    assert r.status_code == 200
    body = r.json()
    assert (body["tracking_model"], body["tracking_imgsz"], body["tracking_ball_conf"]) == ("yolo11s.pt", 1280, 0.08)
    assert client.get(url).json()["tracking_model"] == "yolo11s.pt"
    for bad in (
        {"tracking_model": "yolo11s"},
        {"tracking_model": "../yolo11s.pt"},
        {"tracking_imgsz": 31},
        {"tracking_imgsz": 1.5},
        {"tracking_imgsz": True},
        {"tracking_ball_conf": 0},
        {"tracking_ball_conf": 1.1},
        {"tracking_ball_conf": True},
        {"tracking_model": None},
        {"tracking_imgsz": None},
        {"tracking_ball_conf": None},
    ):
        resp = client.patch(url, json=bad)
        assert resp.status_code == 422, (bad, resp.status_code, resp.text)
    assert client.get(url).json()["tracking_imgsz"] == 1280
    cleared = client.patch(url, json={"tracking_model": "", "tracking_imgsz": "", "tracking_ball_conf": ""})
    assert cleared.status_code == 200
    body = cleared.json()
    assert (body["tracking_model"], body["tracking_imgsz"], body["tracking_ball_conf"]) == (None, None, None)


def test_tracking_override_validation_and_clearing(conn):
    h, a = _teams(conn)
    g = games.create_game(conn, "G", h["id"], a["id"])
    assert g["tracking_fps"] is None and g["tracking_batch_size"] is None and g["tracking_device"] is None
    updated = games.update_game(conn, g["id"], tracking_fps=120, tracking_batch_size=16, tracking_device="auto")
    assert (updated["tracking_fps"], updated["tracking_batch_size"], updated["tracking_device"]) == (120.0, 16, "auto")
    for device in ("cpu", "cuda", "cuda:0", "mps"):
        assert games.update_game(conn, g["id"], tracking_device=device)["tracking_device"] == device
    for bad in (
        {"tracking_fps": 0},
        {"tracking_fps": -1},
        {"tracking_fps": 120.5},
        {"tracking_fps": float("nan")},
        {"tracking_fps": float("inf")},
        {"tracking_fps": True},
        {"tracking_batch_size": 0},
        {"tracking_batch_size": -2},
        {"tracking_batch_size": 2.5},
        {"tracking_batch_size": True},
        {"tracking_device": "tpu"},
        {"tracking_device": "cuda:"},
        {"tracking_device": "cuda:x"},
        {"tracking_device": "cuda:٠"},
        {"tracking_device": 1},
    ):
        with pytest.raises(Invalid):
            games.update_game(conn, g["id"], **bad)
    kept = games.get_game(conn, g["id"])
    assert (kept["tracking_fps"], kept["tracking_batch_size"], kept["tracking_device"]) == (120.0, 16, "mps")
    cleared = games.update_game(conn, g["id"], tracking_fps="", tracking_batch_size="auto", tracking_device="")
    assert (
        cleared["tracking_fps"] is None
        and cleared["tracking_batch_size"] is None
        and cleared["tracking_device"] is None
    )
    other = games.update_game(conn, g["id"], tracking_device="cuda:1")
    assert other["tracking_device"] == "cuda:1" and other["tracking_fps"] is None
    # unrelated edits do not touch tracking overrides
    assert games.update_game(conn, g["id"], title="Renamed")["tracking_device"] == "cuda:1"


def test_tracking_override_api_validation_and_round_trip(client):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    url = f"/api/games/{g['id']}"
    assert g["tracking_fps"] is None and g["tracking_batch_size"] is None and g["tracking_device"] is None
    r = client.patch(url, json={"tracking_fps": 5.5, "tracking_batch_size": 4, "tracking_device": "cuda:0"})
    assert r.status_code == 200
    body = r.json()
    assert (body["tracking_fps"], body["tracking_batch_size"], body["tracking_device"]) == (5.5, 4, "cuda:0")
    assert client.get(url).json()["tracking_device"] == "cuda:0"
    for bad in (
        {"tracking_fps": 0},
        {"tracking_fps": 121},
        {"tracking_fps": "fast"},
        {"tracking_batch_size": 0},
        {"tracking_batch_size": 1.5},
        {"tracking_batch_size": True},
        {"tracking_device": "tpu"},
        {"tracking_device": None},
        {"tracking_fps": None},
        {"tracking_batch_size": None},
        {"title": None},
    ):
        resp = client.patch(url, json=bad)
        assert resp.status_code == 422, (bad, resp.status_code, resp.text)
    assert client.get(url).json()["tracking_fps"] == 5.5
    cleared = client.patch(url, json={"tracking_fps": "", "tracking_batch_size": "default", "tracking_device": ""})
    assert cleared.status_code == 200
    body = cleared.json()
    assert (body["tracking_fps"], body["tracking_batch_size"], body["tracking_device"]) == (None, None, None)
    auto = client.patch(url, json={"tracking_device": "auto"})
    assert auto.status_code == 200 and auto.json()["tracking_device"] == "auto"


def test_save_video_cleans_up_on_failure_and_replaces_old_file(conn, settings):
    h, a = _teams(conn)
    g = games.create_game(conn, "G", h["id"], a["id"])
    first = games.save_video(conn, settings, g["id"], "first.mp4", io.BytesIO(b"old"))
    assert first["video_path"] == f"games/{g['id']}/source.mp4"
    folder = settings.data_dir / "games" / str(g["id"])

    class FlakyStream:
        def __init__(self):
            self.calls = 0

        def read(self, size=-1):
            self.calls += 1
            if self.calls == 1:
                return b"partial"
            raise OSError("boom")

    with pytest.raises(OSError):
        games.save_video(conn, settings, g["id"], "second.mov", FlakyStream())
    assert games.get_game(conn, g["id"])["video_path"] == f"games/{g['id']}/source.mp4"
    assert (folder / "source.mp4").read_bytes() == b"old"
    assert not any(path.name.endswith(".upload") for path in folder.iterdir())

    second = games.save_video(conn, settings, g["id"], "second.mov", io.BytesIO(b"new"))
    assert second["video_path"] == f"games/{g['id']}/source.mov"
    assert (folder / "source.mov").read_bytes() == b"new"
    assert not (folder / "source.mp4").exists()


def test_video_upload_enforces_max_upload_bytes(tmp_path):
    from fastapi.testclient import TestClient

    from hoopstats.api.app import create_app
    from hoopstats.config import Settings

    settings = Settings(data_dir=tmp_path / "data", max_upload_bytes=6)
    with TestClient(create_app(settings)) as client:
        h = client.post("/api/teams", json={"name": "H"}).json()
        a = client.post("/api/teams", json={"name": "A"}).json()
        g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
        gid = g["id"]
        exact = client.post(f"/api/games/{gid}/video", files={"file": ("clip.mp4", b"123456", "video/mp4")})
        assert exact.status_code == 200
        folder = settings.data_dir / "games" / str(gid)
        too_big = client.post(f"/api/games/{gid}/video", files={"file": ("clip.mp4", b"1234567", "video/mp4")})
        assert too_big.status_code == 413
        assert too_big.json() == {"detail": "video file exceeds maximum upload size of 6 bytes"}
        assert not any(path.name.endswith(".upload") for path in folder.iterdir())
        assert (folder / "source.mp4").read_bytes() == b"123456"
        game = client.get(f"/api/games/{gid}").json()
        assert game["video_path"] == f"games/{gid}/source.mp4"
        assert game["status"] == "uploaded"


def test_video_upload_rejects_multichunk_overflow_and_preserves_state(tmp_path):
    from fastapi.testclient import TestClient

    from hoopstats.api.app import create_app
    from hoopstats.config import Settings

    limit = 1_500_000
    settings = Settings(data_dir=tmp_path / "data", max_upload_bytes=limit)
    with TestClient(create_app(settings)) as client:
        h = client.post("/api/teams", json={"name": "H"}).json()
        a = client.post("/api/teams", json={"name": "A"}).json()
        g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
        gid = g["id"]
        first = client.post(f"/api/games/{gid}/video", files={"file": ("clip.mp4", b"old", "video/mp4")})
        assert first.status_code == 200
        folder = settings.data_dir / "games" / str(gid)
        conn = open_db(settings.data_dir)
        with conn:
            conn.execute(
                "INSERT INTO events (game_id, type, status, source, start_s, payload_json) "
                "VALUES (?, 'shot', 'pending', 'auto', 1.0, '{}')",
                (gid,),
            )
            conn.execute("INSERT INTO tracks (game_id, kind) VALUES (?, 'player')", (gid,))
        conn.close()

        payload = b"a" * 1_000_000 + b"b" * 600_000
        too_big = client.post(f"/api/games/{gid}/video", files={"file": ("clip.mp4", payload, "video/mp4")})
        assert too_big.status_code == 413
        assert too_big.json() == {"detail": f"video file exceeds maximum upload size of {limit} bytes"}
        assert not any(path.name.endswith(".upload") for path in folder.iterdir())
        assert (folder / "source.mp4").read_bytes() == b"old"
        game = client.get(f"/api/games/{gid}").json()
        assert game["video_path"] == f"games/{gid}/source.mp4"
        assert game["status"] == "uploaded"
        conn = open_db(settings.data_dir)
        assert conn.execute("SELECT COUNT(*) FROM events WHERE game_id = ?", (gid,)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM tracks WHERE game_id = ?", (gid,)).fetchone()[0] == 1
        conn.close()


def test_save_video_accepts_supported_types(conn, settings):
    h, a = _teams(conn)
    g = games.create_game(conn, "G", h["id"], a["id"])
    accepted = [
        ("clip.mp4", "video/mp4", ".mp4"),
        ("clip.MOV", "video/quicktime", ".mov"),
        ("clip.m4v", "video/x-m4v", ".m4v"),
        ("clip.MKV", "video/x-matroska", ".mkv"),
        ("clip.webm", "video/webm; codecs=vp9", ".webm"),
        ("clip.AVI", "video/x-msvideo", ".avi"),
        ("clip.avi", "video/msvideo", ".avi"),
        ("clip.mp4", "application/octet-stream", ".mp4"),
        ("clip.mp4", None, ".mp4"),
    ]
    for filename, content_type, expected in accepted:
        saved = games.save_video(conn, settings, g["id"], filename, io.BytesIO(b"x"), content_type=content_type)
        assert saved["video_path"] == f"games/{g['id']}/source{expected}"


def test_save_video_rejects_unsupported_types_without_touching_state(conn, settings):
    h, a = _teams(conn)
    g = games.create_game(conn, "G", h["id"], a["id"])
    first = games.save_video(conn, settings, g["id"], "clip.mp4", io.BytesIO(b"old"), content_type="video/mp4")
    folder = settings.data_dir / "games" / str(g["id"])
    rejected = [
        ("clip.html", "text/html"),
        ("clip.html", "video/mp4"),
        ("clip.exe", "application/octet-stream"),
        ("clip", "video/mp4"),
        ("clip.mp4.exe", "video/mp4"),
        ("clip.mp4", "text/html"),
        ("clip.mp4", "video/quicktime"),
        ("clip.mp4", "video/x-matroska"),
        ("clip.mov", "video/mp4"),
        ("clip.MOV", "video/mp4"),
    ]
    for filename, content_type in rejected:
        with pytest.raises(Invalid):
            games.save_video(conn, settings, g["id"], filename, io.BytesIO(b"bad"), content_type=content_type)
    assert games.get_game(conn, g["id"])["video_path"] == first["video_path"]
    assert (folder / "source.mp4").read_bytes() == b"old"
    assert not any(path.name.endswith(".upload") for path in folder.iterdir())


def test_video_upload_validates_type_and_preserves_state(client, settings):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    gid = g["id"]
    ok = client.post(f"/api/games/{gid}/video", files={"file": ("clip.MP4", b"old", "VIDEO/MP4")})
    assert ok.status_code == 200
    assert ok.json()["video_path"] == f"games/{gid}/source.mp4"
    folder = settings.data_dir / "games" / str(gid)
    rejected = [
        ("clip.html", b"<script>", "text/html"),
        ("clip.mp4", b"bad", "text/html"),
        ("clip.mp4", b"bad", "video/quicktime"),
        ("clip.mov", b"bad", "video/mp4"),
        ("clip.exe", b"bad", "video/mp4"),
        ("clip", b"bad", "video/mp4"),
    ]
    for filename, payload, content_type in rejected:
        r = client.post(f"/api/games/{gid}/video", files={"file": (filename, payload, content_type)})
        assert r.status_code == 422, (filename, content_type, r.status_code, r.text)
        assert r.json()["detail"]
    assert client.get(f"/api/games/{gid}").json()["video_path"] == f"games/{gid}/source.mp4"
    assert (folder / "source.mp4").read_bytes() == b"old"
    assert not any(path.name.endswith(".upload") for path in folder.iterdir())


def test_save_video_clears_stale_metadata_and_tracking_artifacts(conn, settings):
    h, a = _teams(conn)
    g = games.create_game(conn, "G", h["id"], a["id"])
    with conn:
        conn.execute(
            """
            UPDATE games
            SET status = 'ready', duration_s = 42.0, fps = 25.0,
                calibration_json = '{"source": "manual"}', capabilities_json = '{"stale": true}'
            WHERE id = ?
            """,
            (g["id"],),
        )
    folder = settings.data_dir / "games" / str(g["id"])
    folder.mkdir(parents=True, exist_ok=True)
    artifact = folder / "tracking.json"
    sidecar = folder / "tracking.boxes.abc123.npy"
    temp_manifest = folder / ".tracking.json.tmp"
    temp_sidecar = folder / ".tracking.boxes.abc123.npy.tmp"
    checkpoint = folder / "tracking.partial.pkl"
    open_log = folder / "tracking.partial.open.0123456789abcdef.log"
    open_log_temp = folder / ".tracking.partial.open.0123456789abcdef.log.tmp"
    artifact.write_text("{}")
    sidecar.write_bytes(b"boxes")
    temp_manifest.write_text("{")
    temp_sidecar.write_bytes(b"boxes")
    checkpoint.write_bytes(b"partial")
    open_log.write_bytes(b"open")
    open_log_temp.write_bytes(b"temp")
    updated = games.save_video(conn, settings, g["id"], "new.mp4", io.BytesIO(b"new"))
    assert updated["status"] == "uploaded"
    assert updated["duration_s"] is None and updated["fps"] is None
    assert updated["calibration"] is None and updated["camera_preset_id"] is None
    assert updated["capabilities"] == {}
    assert not artifact.exists() and not sidecar.exists() and not checkpoint.exists()
    assert not open_log.exists() and not open_log_temp.exists()
    assert not temp_manifest.exists() and not temp_sidecar.exists()


def test_swap_team_labels_toggles_tracks_events_and_flag(client, settings):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    assert g["swap_teams"] is False
    conn = open_db(settings.data_dir)
    with conn:
        conn.execute("INSERT INTO tracks (id, game_id, kind, team_id) VALUES (50, ?, 'player', ?)", (g["id"], h["id"]))
        conn.execute("INSERT INTO tracks (id, game_id, kind, team_id) VALUES (51, ?, 'player', ?)", (g["id"], a["id"]))
        conn.execute(
            "INSERT INTO events (game_id, type, status, source, confidence, team_id, start_s, payload_json) "
            "VALUES (?, 'shot', 'pending', 'auto', 0.9, ?, 1.0, '{\"made\": true}')",
            (g["id"], h["id"]),
        )
    r = client.post(f"/api/games/{g['id']}/swap-teams")
    assert r.status_code == 200 and r.json()["swap_teams"] is True
    assert conn.execute("SELECT team_id FROM tracks WHERE id = 50").fetchone()[0] == a["id"]
    assert conn.execute("SELECT team_id FROM tracks WHERE id = 51").fetchone()[0] == h["id"]
    assert conn.execute("SELECT team_id FROM events WHERE game_id = ?", (g["id"],)).fetchone()[0] == a["id"]
    r2 = client.post(f"/api/games/{g['id']}/swap-teams")
    assert r2.status_code == 200 and r2.json()["swap_teams"] is False
    assert conn.execute("SELECT team_id FROM tracks WHERE id = 50").fetchone()[0] == h["id"]
    assert conn.execute("SELECT team_id FROM tracks WHERE id = 51").fetchone()[0] == a["id"]
    assert conn.execute("SELECT team_id FROM events WHERE game_id = ?", (g["id"],)).fetchone()[0] == h["id"]
