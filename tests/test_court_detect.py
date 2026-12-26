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
    detected = sorted((p["u"], p["v"]) for p in det.points)
    expected = sorted((float(x), float(y)) for x, y in QUAD)
    for (du, dv), (eu, ev) in zip(detected, expected, strict=True):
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
    assert court.estimate_camera_motion([]) == 0.0


def test_blank_frames_have_no_motion():
    blank = [np.zeros((240, 320, 3), np.uint8) for _ in range(3)]
    assert court.estimate_camera_motion(blank) == pytest.approx(0.0, abs=1e-3)


def _motion_pattern(kind: str, width: int, height: int) -> np.ndarray:
    import cv2

    rng = np.random.default_rng(1234)
    sx, sy = width / 1920, height / 1080
    if kind == "court":
        img = np.full((height, width, 3), (60, 130, 80), np.uint8)
        cv2.rectangle(
            img,
            (int(120 * sx), int(100 * sy)),
            (int(1800 * sx), int(980 * sy)),
            (180, 190, 210),
            max(1, int(4 * sx)),
        )
        cv2.line(
            img,
            (int(960 * sx), int(100 * sy)),
            (int(960 * sx), int(980 * sy)),
            (240, 240, 240),
            max(1, int(5 * sx)),
        )
        cv2.circle(
            img,
            (int(960 * sx), int(540 * sy)),
            max(1, int(160 * min(sx, sy))),
            (220, 140, 50),
            max(1, int(6 * sx)),
        )
        cv2.rectangle(
            img,
            (int(200 * sx), int(350 * sy)),
            (int(420 * sx), int(730 * sy)),
            (170, 80, 40),
            -1,
        )
        cv2.ellipse(
            img,
            (int(1500 * sx), int(540 * sy)),
            (int(200 * sx), int(120 * sy)),
            25,
            0,
            360,
            (200, 200, 80),
            max(1, int(5 * sx)),
        )
        return img
    if kind == "noise":
        return rng.integers(0, 256, (height, width, 3), dtype=np.uint8)
    if kind == "thin_line":
        img = np.full((height, width, 3), 20, np.uint8)
        cv2.line(
            img,
            (int(100 * sx), int(120 * sy)),
            (int(700 * sx), int(300 * sy)),
            (240, 240, 240),
            1,
        )
        cv2.line(
            img,
            (int(300 * sx), int(900 * sy)),
            (int(1500 * sx), int(700 * sy)),
            (230, 230, 220),
            1,
        )
        cv2.line(
            img,
            (int(1200 * sx), int(150 * sy)),
            (int(1700 * sx), int(850 * sy)),
            (200, 240, 255),
            1,
        )
        cv2.circle(
            img,
            (int(1450 * sx), int(400 * sy)),
            max(1, int(90 * min(sx, sy))),
            (230, 180, 120),
            1,
        )
        cv2.rectangle(
            img,
            (int(500 * sx), int(500 * sy)),
            (int(680 * sx), int(760 * sy)),
            (180, 230, 200),
            1,
        )
        return img
    if kind == "low_texture":
        noise = rng.normal(0, 4, (height // 4, width // 4, 1)).astype(np.float32)
        noise = cv2.resize(noise, (width, height), interpolation=cv2.INTER_CUBIC)[:, :, None]
        img = np.clip(np.full((height, width, 3), 90, np.float32) + noise, 0, 255).astype(np.uint8)
        cv2.rectangle(
            img,
            (int(250 * sx), int(200 * sy)),
            (int(1100 * sx), int(850 * sy)),
            (103, 107, 111),
            -1,
        )
        cv2.circle(
            img,
            (int(1450 * sx), int(560 * sy)),
            max(1, int(170 * min(sx, sy))),
            (98, 104, 109),
            -1,
        )
        cv2.line(
            img,
            (int(100 * sx), int(900 * sy)),
            (int(1800 * sx), int(350 * sy)),
            (112, 108, 105),
            max(1, int(2 * sx)),
        )
        return img
    raise ValueError(kind)


def _shift_horizontal(frame: np.ndarray, dx: int) -> np.ndarray:
    import cv2

    if dx == 0:
        return frame.copy()
    matrix = np.float32([[1, 0, dx], [0, 1, 0]])
    return cv2.warpAffine(
        frame,
        matrix,
        (frame.shape[1], frame.shape[0]),
        flags=cv2.INTER_NEAREST,
        borderMode=cv2.BORDER_REPLICATE,
    )


def _full_res_camera_motion(frames):
    import math

    import cv2

    max_frac = 0.0
    prev = None
    for frame in frames:
        gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gray = gray.astype(np.float32)
        if prev is not None:
            shift, response = cv2.phaseCorrelate(prev, gray)
            if response >= 0.2:
                max_frac = max(max_frac, math.hypot(shift[0], shift[1]) / gray.shape[1])
        prev = gray
    return float(max_frac)


def test_camera_motion_small_frames_match_existing_path():
    cases = [(320, 240, "court", 16), (640, 360, "noise", 20), (640, 360, "thin_line", 4)]
    for width, height, kind, shift in cases:
        base = _motion_pattern(kind, width, height)
        frames = [base, _shift_horizontal(base, shift)]
        assert court.estimate_camera_motion(frames) == _full_res_camera_motion(frames)


def test_camera_motion_tiny_and_odd_frames():
    import cv2

    tiny = np.array([[37]], np.uint8)
    frames = [tiny, tiny.copy()]
    assert court.estimate_camera_motion(frames) == _full_res_camera_motion(frames)

    wide_gray = cv2.cvtColor(_motion_pattern("court", 1280, 720), cv2.COLOR_BGR2GRAY)
    moving = [wide_gray, _shift_horizontal(wide_gray, 16)]
    assert court.estimate_camera_motion(moving) == pytest.approx(_full_res_camera_motion(moving), abs=0.00035)

    with pytest.raises(cv2.error):
        court.estimate_camera_motion([np.zeros((10,), np.uint8), np.zeros((10,), np.uint8)])
    with pytest.raises(cv2.error):
        court.estimate_camera_motion([np.zeros((4, 700, 1), np.uint8), np.zeros((4, 700, 1), np.uint8)])


@pytest.mark.parametrize(
    ("width", "height", "kind", "shift", "tolerance"),
    [
        (800, 600, "court", 24, 0.00035),
        (1280, 720, "court", 16, 0.00035),
        (1280, 720, "noise", 60, 0.00035),
        (1920, 1080, "court", 80, 0.00035),
        (1920, 1080, "thin_line", 120, 0.00035),
        (1920, 1080, "low_texture", 46, 0.0015),
        (3840, 2160, "court", 160, 0.00035),
        (3840, 2160, "noise", 120, 0.00035),
    ],
)
def test_camera_motion_downsampled_parity(width, height, kind, shift, tolerance):
    base = _motion_pattern(kind, width, height)
    frames = [base, _shift_horizontal(base, shift)]
    expected = _full_res_camera_motion(frames)
    actual = court.estimate_camera_motion(frames)
    assert actual == pytest.approx(expected, abs=tolerance)
    assert court.detect_camera_motion(frames) is (expected > court.CAMERA_MOTION_MAX_SHIFT)


@pytest.mark.parametrize(
    ("width", "height", "kind", "shifts"),
    [
        (1280, 720, "court", [24, 25, 26, 27]),
        (1280, 720, "noise", [24, 26]),
        (1280, 720, "thin_line", [25, 26]),
        (1280, 720, "low_texture", [25, 26]),
        (1920, 1080, "court", [38, 39, 40]),
        (1920, 1080, "noise", [38, 39]),
        (1920, 1080, "thin_line", [38, 39]),
        (1920, 1080, "low_texture", [38, 39]),
        (3840, 2160, "court", [76, 77, 78]),
        (3840, 2160, "noise", [77, 78]),
    ],
)
def test_camera_motion_near_threshold_matches_full_resolution(width, height, kind, shifts):
    base = _motion_pattern(kind, width, height)
    for shift in shifts:
        frames = [base, _shift_horizontal(base, shift)]
        expected = _full_res_camera_motion(frames)
        actual = court.estimate_camera_motion(frames)
        assert actual == pytest.approx(expected, abs=1e-9)
        assert court.detect_camera_motion(frames) is (expected > court.CAMERA_MOTION_MAX_SHIFT)


@pytest.mark.parametrize(("contrast", "sigma", "shift"), [(0.25, 16, 28), (0.5, 24, 36), (0.8, 40, 52)])
def test_camera_motion_noisy_response_gate_matches_full_resolution(contrast, sigma, shift):
    base = _motion_pattern("court", 1280, 720)
    low = np.clip(base.astype(np.float32) * contrast, 0, 255).astype(np.uint8)
    rng = np.random.default_rng(7)
    frames = []
    for _ in range(2):
        noisy = np.clip(low.astype(np.float32) + rng.normal(0, sigma, low.shape), 0, 255).astype(np.uint8)
        frames.append(noisy)
    frames[1] = _shift_horizontal(frames[1], shift)
    expected = _full_res_camera_motion(frames)
    assert court.estimate_camera_motion(frames) == pytest.approx(expected, abs=1e-9)
    assert court.detect_camera_motion(frames) is (expected > court.CAMERA_MOTION_MAX_SHIFT)


def test_camera_motion_mixed_shape_frames_match_full_resolution():
    import cv2

    base = _motion_pattern("court", 1280, 720)
    gray = cv2.cvtColor(base, cv2.COLOR_BGR2GRAY)
    rgba = cv2.cvtColor(base, cv2.COLOR_BGR2BGRA)
    frames = [gray, _shift_horizontal(rgba, 20)]
    expected = _full_res_camera_motion(frames)
    assert court.estimate_camera_motion(frames) == pytest.approx(expected, abs=1e-9)
    assert court.detect_camera_motion(frames) is (expected > court.CAMERA_MOTION_MAX_SHIFT)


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
