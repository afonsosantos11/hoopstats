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
    nba_preset = calibration.create_preset(conn, "NBA Cam", "NBA", SQUARE)
    with pytest.raises(Invalid):
        calibration.set_game_calibration(conn, g["id"], preset_id=nba_preset["id"])
    assert games.get_game(conn, g["id"])["camera_preset_id"] == preset["id"]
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
    nba = client.post("/api/presets", json={"name": "NBA Cam", "court_standard": "NBA", "points": SQUARE})
    assert nba.status_code == 201
    mismatch = client.put(f"/api/games/{g['id']}/calibration", json={"preset_id": nba.json()["id"]})
    assert mismatch.status_code == 422
    assert client.get(f"/api/games/{g['id']}").json()["camera_preset_id"] == pid
    manual = client.put(f"/api/games/{g['id']}/calibration", json={"points": SQUARE})
    assert manual.status_code == 200 and manual.json()["calibration"]["source"] == "manual"
    assert client.put(f"/api/games/{g['id']}/calibration", json={"points": SQUARE[:2]}).status_code == 422
    assert client.put(f"/api/games/{g['id']}/calibration", json={}).status_code == 422
