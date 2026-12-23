import json
import math

import pytest

from hoopstats import calibration
from hoopstats.pipeline import geometry

SQUARE = [
    {"u": 100, "v": 500, "x": 0, "y": 0},
    {"u": 900, "v": 500, "x": 28, "y": 0},
    {"u": 900, "v": 100, "x": 28, "y": 15},
    {"u": 100, "v": 100, "x": 0, "y": 15},
]

SIX_POINTS = SQUARE + [
    {"u": 500, "v": 300, "x": 14, "y": 7.5},
    {"u": 300, "v": 400, "x": 7, "y": 3.75},
]

EXPECTED_GUIDES = {
    "boundary",
    "center_line",
    "center_circle",
    "left_key",
    "right_key",
    "left_free_throw_circle",
    "right_free_throw_circle",
    "left_three_point",
    "right_three_point",
}


def _payload(points, *, court_standard="FIBA", width=1920, height=1080):
    return {
        "court_standard": court_standard,
        "width": width,
        "height": height,
        "points": points,
    }


@pytest.mark.parametrize("court_standard", ["FIBA", "NBA"])
def test_preview_projects_guides_and_hoops(client, court_standard):
    response = client.post("/api/calibration/preview", json=_payload(SQUARE, court_standard=court_standard))
    assert response.status_code == 200
    body = response.json()
    expected_homography = calibration.compute_homography(SQUARE)
    assert body["homography"] == expected_homography

    names = {guide["name"] for guide in body["guides"]}
    assert EXPECTED_GUIDES <= names
    for guide in body["guides"]:
        assert len(guide["points"]) >= 2
        for u, v in guide["points"]:
            assert math.isfinite(u) and math.isfinite(v)
            assert -0.25 * 1920 <= u <= 1.25 * 1920
            assert -0.25 * 1080 <= v <= 1.25 * 1080

    expected_hoops = geometry.project_hoops(expected_homography, court_standard, 1920, 1080)
    assert len(body["hoops"]) == len(expected_hoops) == 2
    assert [hoop["side"] for hoop in body["hoops"]] == ["left", "right"]
    for got, expected in zip(body["hoops"], expected_hoops, strict=True):
        assert got["u"] == pytest.approx(expected.u)
        assert got["v"] == pytest.approx(expected.v)
        assert got["radius_px"] == pytest.approx(expected.radius_px)
        assert all(math.isfinite(got[key]) for key in ("u", "v", "radius_px"))


def test_preview_accepts_more_than_four_points(client):
    response = client.post("/api/calibration/preview", json=_payload(SIX_POINTS))
    assert response.status_code == 200
    body = response.json()
    assert body["homography"] == calibration.compute_homography(SIX_POINTS)
    assert EXPECTED_GUIDES <= {guide["name"] for guide in body["guides"]}


def test_preview_returns_no_hoops_when_off_screen(client):
    off_screen = [
        {"u": 3000, "v": 1500, "x": 0, "y": 0},
        {"u": 3800, "v": 1500, "x": 28, "y": 0},
        {"u": 3800, "v": 1100, "x": 28, "y": 15},
        {"u": 3000, "v": 1100, "x": 0, "y": 15},
    ]
    response = client.post("/api/calibration/preview", json=_payload(off_screen))
    assert response.status_code == 200
    assert response.json()["hoops"] == []


def test_preview_rejects_bad_points(client):
    collinear = [{"u": i * 10, "v": i * 10, "x": i, "y": i} for i in range(4)]
    duplicate = [SQUARE[0]] * 4
    non_finite = [dict(SQUARE[0], u=float("nan"))] + SQUARE[1:]
    infinite = [dict(SQUARE[0], v=float("inf"))] + SQUARE[1:]
    for points in [SQUARE[:3], [], collinear, duplicate]:
        response = client.post("/api/calibration/preview", json=_payload(points))
        assert response.status_code == 422, points
    for points in [non_finite, infinite]:
        response = client.post(
            "/api/calibration/preview",
            content=json.dumps(_payload(points)),
            headers={"content-type": "application/json"},
        )
        assert response.status_code == 422, points


@pytest.mark.parametrize(
    "field,value",
    [("width", 0), ("width", -10), ("width", True), ("height", 0), ("height", -1), ("height", True)],
)
def test_preview_rejects_invalid_dimensions(client, field, value):
    payload = _payload(SQUARE)
    payload[field] = value
    assert client.post("/api/calibration/preview", json=payload).status_code == 422


@pytest.mark.parametrize("missing", ["width", "height", "points", "court_standard"])
def test_preview_rejects_missing_fields(client, missing):
    payload = _payload(SQUARE)
    del payload[missing]
    assert client.post("/api/calibration/preview", json=payload).status_code == 422


def test_preview_rejects_unknown_court_standard(client):
    response = client.post("/api/calibration/preview", json=_payload(SQUARE, court_standard="NCAA"))
    assert response.status_code == 422
