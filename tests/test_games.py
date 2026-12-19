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
