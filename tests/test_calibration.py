import numpy as np
import pytest

from hoopstats import calibration, games, rosters
from hoopstats.errors import Conflict, Invalid, NotFound

SQUARE = [
    {"u": 100, "v": 500, "x": 0, "y": 0},
    {"u": 900, "v": 500, "x": 28, "y": 0},
    {"u": 900, "v": 100, "x": 28, "y": 15},
    {"u": 100, "v": 100, "x": 0, "y": 15},
]


def _reference_homography(points):
    rows = []
    for p in points:
        u, v, x, y = p["u"], p["v"], p["x"], p["y"]
        rows.append([u, v, 1.0, 0.0, 0.0, 0.0, -x * u, -x * v, -x])
        rows.append([0.0, 0.0, 0.0, u, v, 1.0, -y * u, -y * v, -y])
    A = np.array(rows, dtype=float)
    if np.linalg.matrix_rank(A) < 8:
        raise Invalid("degenerate calibration points")
    h = np.linalg.svd(A)[2][-1]
    H = h.reshape(3, 3)
    if abs(H[2, 2]) > 1e-12:
        H = H / H[2, 2]
    return H.tolist()


def _grid_points(n):
    H = np.array([[0.03, 0.001, 0.5], [0.0005, 0.02, 0.25], [2e-5, 3e-5, 1.0]])
    points = []
    for i in range(n):
        u = 100.0 + (i % 5) * 160.0 + (i // 5) * 0.37
        v = 100.0 + (i % 3) * 140.0 + (i // 3) * 0.53
        d = H[2, 0] * u + H[2, 1] * v + H[2, 2]
        x = (H[0, 0] * u + H[0, 1] * v + H[0, 2]) / d
        y = (H[1, 0] * u + H[1, 1] * v + H[1, 2]) / d
        points.append({"u": float(u), "v": float(v), "x": float(x), "y": float(y)})
    return points


def test_homography_roundtrip():
    H = calibration.compute_homography(SQUARE)
    for p in SQUARE:
        x, y = calibration.project(H, p["u"], p["v"])
        assert x == pytest.approx(p["x"], abs=1e-6) and y == pytest.approx(p["y"], abs=1e-6)
    assert calibration.project(H, 500, 300) == pytest.approx((14.0, 7.5), abs=1e-6)


@pytest.mark.parametrize(
    "points", [SQUARE, _grid_points(5), _grid_points(8), _grid_points(1000)], ids=["4", "5", "8", "1000"]
)
def test_homography_matches_full_svd_reference(points):
    assert calibration.compute_homography(points) == _reference_homography(points)


def test_homography_large_point_count_projects_accurately():
    points = _grid_points(1000)
    homography = calibration.compute_homography(points)
    for point in points:
        x, y = calibration.project(homography, point["u"], point["v"])
        assert x == pytest.approx(point["x"], abs=1e-6)
        assert y == pytest.approx(point["y"], abs=1e-6)


def test_homography_rejects_bad_points():
    with pytest.raises(Invalid):
        calibration.compute_homography(SQUARE[:3])
    collinear = [{"u": i * 10, "v": i * 10, "x": i, "y": i} for i in range(4)]
    with pytest.raises(Invalid):
        calibration.compute_homography(collinear)


@pytest.mark.parametrize(
    "points",
    [
        [SQUARE[0]] * 4,
        [{**SQUARE[0], "u": True}, *SQUARE[1:]],
        [{**SQUARE[0], "u": float("nan")}, *SQUARE[1:]],
        [{k: v for k, v in SQUARE[0].items() if k != "x"}, *SQUARE[1:]],
    ],
)
def test_homography_rejects_invalid_or_degenerate_points(points):
    with pytest.raises(Invalid):
        calibration.compute_homography(points)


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


def test_rename_and_delete_presets(conn):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    g = games.create_game(conn, "G", h["id"], a["id"])
    preset = calibration.create_preset(conn, "Gym A", "FIBA", SQUARE)
    other = calibration.create_preset(conn, "Gym B", "FIBA", SQUARE)
    renamed = calibration.update_preset(conn, preset["id"], "  Gym A - tripod  ")
    assert renamed["id"] == preset["id"] and renamed["name"] == "Gym A - tripod"
    assert renamed["points"] == SQUARE and renamed["homography"] == preset["homography"]
    with pytest.raises(Conflict):
        calibration.update_preset(conn, preset["id"], "Gym B")
    with pytest.raises(Invalid):
        calibration.update_preset(conn, preset["id"], "   ")
    with pytest.raises(NotFound):
        calibration.update_preset(conn, 999, "X")

    applied = calibration.set_game_calibration(conn, g["id"], preset_id=preset["id"])
    calibration.delete_preset(conn, preset["id"])
    assert [p["id"] for p in calibration.list_presets(conn)] == [other["id"]]
    with pytest.raises(NotFound):
        calibration.delete_preset(conn, preset["id"])
    kept = games.get_game(conn, g["id"])
    assert kept["camera_preset_id"] is None
    assert kept["calibration"] == applied["calibration"]


def test_presets_rename_delete_api(client):
    p = client.post("/api/presets", json={"name": "Cam", "court_standard": "FIBA", "points": SQUARE}).json()
    other = client.post("/api/presets", json={"name": "Cam 2", "court_standard": "FIBA", "points": SQUARE}).json()
    r = client.patch(f"/api/presets/{p['id']}", json={"name": "Main cam"})
    assert r.status_code == 200
    assert r.json()["name"] == "Main cam" and r.json()["homography"] == p["homography"]
    assert client.patch(f"/api/presets/{p['id']}", json={"name": "Cam 2"}).status_code == 409
    assert client.patch(f"/api/presets/{p['id']}", json={"name": "  "}).status_code == 422
    assert client.patch(f"/api/presets/{p['id']}", json={}).status_code == 422
    assert client.patch("/api/presets/999", json={"name": "X"}).status_code == 404

    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    assert client.put(f"/api/games/{g['id']}/calibration", json={"preset_id": p["id"]}).status_code == 200
    assert client.delete(f"/api/presets/{p['id']}").status_code == 204
    assert client.delete(f"/api/presets/{p['id']}").status_code == 404
    assert [x["id"] for x in client.get("/api/presets").json()] == [other["id"]]
    game = client.get(f"/api/games/{g['id']}").json()
    assert game["camera_preset_id"] is None
    assert game["calibration"]["source"] == "preset" and game["calibration"]["points"] == SQUARE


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
