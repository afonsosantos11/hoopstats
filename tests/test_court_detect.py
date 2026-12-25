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
    for (du, dv), (eu, ev) in zip(detected, expected, strict=True):
        assert du == pytest.approx(eu, abs=8) and dv == pytest.approx(ev, abs=8)


def test_detect_court_blank_returns_none():
    assert court.detect_court(np.zeros((240, 320, 3), np.uint8)) is None


def test_detect_court_rejects_tiny_quad():
    import cv2

    img = np.zeros((480, 640, 3), np.uint8)
    cv2.rectangle(img, (100, 100), (300, 200), (200, 200, 200), -1)
    assert court.detect_court(img) is None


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
        {"u": 100, "v": 500, "x": 0, "y": 0},
        {"u": 900, "v": 500, "x": 28, "y": 0},
        {"u": 900, "v": 100, "x": 28, "y": 15},
        {"u": 100, "v": 100, "x": 0, "y": 15},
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
