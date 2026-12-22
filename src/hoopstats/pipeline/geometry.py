import math
from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np

from hoopstats import calibration
from hoopstats.errors import Invalid
from hoopstats.games import COURT_STANDARDS
from hoopstats.pipeline.tracking import ArtifactTrack

HOOP_DISTANCE_FROM_BASELINE = {"FIBA": 1.575, "NBA": 1.600}
THREE_POINT_DISTANCE = {"FIBA": 6.75, "NBA": 7.24}
THREE_POINT_CORNER_DISTANCE = {"FIBA": 0.90, "NBA": 0.91}
RIM_RADIUS_M = 0.225


@dataclass(frozen=True)
class HoopROI:
    side: str
    court_x: float
    court_y: float
    u: float
    v: float
    radius_px: float


def hoop_court_points(court_standard: str) -> list[tuple[float, float]]:
    if court_standard not in COURT_STANDARDS or court_standard not in HOOP_DISTANCE_FROM_BASELINE:
        raise Invalid(f"unknown court standard {court_standard!r}")
    length, width = COURT_STANDARDS[court_standard]
    offset = HOOP_DISTANCE_FROM_BASELINE[court_standard]
    y = width / 2
    return [(offset, y), (round(length - offset, 6), y)]


def is_three_point(court_standard: str, hoop_x: float, hoop_y: float, x: float, y: float) -> bool:
    if court_standard not in COURT_STANDARDS or court_standard not in THREE_POINT_DISTANCE:
        raise Invalid(f"unknown court standard {court_standard!r}")
    radius = THREE_POINT_DISTANCE[court_standard]
    half_width = COURT_STANDARDS[court_standard][1] / 2
    corner_half_width = half_width - THREE_POINT_CORNER_DISTANCE[court_standard]
    if abs(y - hoop_y) > corner_half_width:
        straight_x = math.sqrt(radius**2 - corner_half_width**2)
        return abs(x - hoop_x) > straight_x
    return math.hypot(x - hoop_x, y - hoop_y) > radius


def project_hoops(homography: list[list[float]], court_standard: str, width: int, height: int) -> list[HoopROI]:
    points = hoop_court_points(court_standard)
    try:
        inverse = np.linalg.inv(np.asarray(homography, dtype=float)).tolist()
    except (np.linalg.LinAlgError, ValueError, TypeError) as exc:
        raise Invalid("homography is not invertible") from exc
    hoops = []
    for side, (court_x, court_y) in zip(("left", "right"), points, strict=True):
        try:
            u, v = calibration.project(inverse, court_x, court_y)
            rim_u, rim_v = calibration.project(inverse, court_x, court_y + RIM_RADIUS_M)
        except Invalid:
            continue
        if not all(np.isfinite(val) for val in (u, v, rim_u, rim_v)):
            continue
        if not (0 <= u <= width and 0 <= v <= height):
            continue
        radius_px = float(np.hypot(rim_u - u, rim_v - v))
        hoops.append(HoopROI(side, court_x, court_y, float(u), float(v), radius_px))
    return hoops


def box_center(box: tuple[float, float, float, float]) -> tuple[float, float]:
    x0, y0, x1, y1 = box
    return ((x0 + x1) / 2, (y0 + y1) / 2)


def expanded_box(
    box: tuple[float, float, float, float], margin_fraction: float = 0.2
) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = box
    mx = (x1 - x0) * margin_fraction
    my = (y1 - y0) * margin_fraction
    return (x0 - mx, y0 - my, x1 + mx, y1 + my)


def point_in_box(
    point: tuple[float, float], box: tuple[float, float, float, float], margin_fraction: float = 0.0
) -> bool:
    x, y = point
    x0, y0, x1, y1 = expanded_box(box, margin_fraction)
    return x0 <= x <= x1 and y0 <= y <= y1


def ball_positions(tracks: Iterable[ArtifactTrack]) -> list[tuple[float, float, float]]:
    samples: list[tuple[float, float, float]] = []
    for track in tracks:
        if track.kind != "ball":
            continue
        for box in track.boxes:
            t = float(box[0])
            cx, cy = box_center((box[1], box[2], box[3], box[4]))
            samples.append((t, cx, cy))
    samples.sort(key=lambda sample: sample[0])
    deduped: list[tuple[float, float, float]] = []
    last_t: float | None = None
    for sample in samples:
        if last_t is not None and sample[0] == last_t:
            continue
        deduped.append(sample)
        last_t = sample[0]
    return deduped
