import bisect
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
BOX_TIME_TOLERANCE_S = 0.05
RIM_HEIGHT_M = 3.05
STATIC_BALL_MIN_BOXES = 8
STATIC_BALL_MAX_RANGE_PX = 25.0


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


def _camera_projection(homography: list[list[float]], width: int, height: int):
    """Recover a pinhole camera from a floor homography, assuming centered square pixels."""
    H = np.asarray(homography, dtype=float)
    H = H / np.linalg.norm(H)
    cx, cy = width / 2.0, height / 2.0
    h1, h2, h3 = H[:, 0], H[:, 1], H[:, 2]
    ax, ay, az = h1[0] - cx * h1[2], h1[1] - cy * h1[2], h1[2]
    bx, by, bz = h2[0] - cx * h2[2], h2[1] - cy * h2[2], h2[2]
    # The two rotation columns must be orthogonal and have equal length.
    constraints = (
        (az * bz, ax * bx + ay * by),
        (az * az - bz * bz, ax * ax + ay * ay - bx * bx - by * by),
    )
    denom = sum(c * c for c, _d in constraints)
    if denom < 1e-24:
        return None
    focal_sq = -sum(c * d for c, d in constraints) / denom
    if not math.isfinite(focal_sq) or focal_sq <= 0:
        return None
    focal = math.sqrt(focal_sq)
    a = np.array([ax / focal, ay / focal, az])
    b = np.array([bx / focal, by / focal, bz])
    norm_a = float(np.linalg.norm(a))
    norm_b = float(np.linalg.norm(b))
    if norm_a < 1e-12 or norm_b < 1e-12:
        return None
    r1 = a / norm_a
    r2 = b / norm_b
    r3 = np.cross(r1, r2)
    norm_r3 = float(np.linalg.norm(r3))
    if norm_r3 < 1e-12:
        return None
    r3 = r3 / norm_r3
    r2 = np.cross(r3, r1)
    t = np.array([(h3[0] - cx * h3[2]) / focal, (h3[1] - cy * h3[2]) / focal, h3[2]]) / norm_a
    if -float(np.dot(r3, t)) < 0:
        r1, r2, t = -r1, -r2, -t
    return focal, cx, cy, r1, r2, r3, t


def _project_at_height(camera, x: float, y: float, z: float) -> tuple[float, float] | None:
    focal, cx, cy, r1, r2, r3, t = camera
    point = r1 * x + r2 * y + r3 * z + t
    if point[2] <= 1e-12:
        return None
    return (focal * point[0] / point[2] + cx, focal * point[1] / point[2] + cy)


def project_hoops(homography: list[list[float]], court_standard: str, width: int, height: int) -> list[HoopROI]:
    points = hoop_court_points(court_standard)
    try:
        inverse = np.linalg.inv(np.asarray(homography, dtype=float)).tolist()
    except (np.linalg.LinAlgError, ValueError, TypeError) as exc:
        raise Invalid("homography is not invertible") from exc
    camera = _camera_projection(homography, width, height)
    hoops = []
    for side, (court_x, court_y) in zip(("left", "right"), points, strict=True):
        rim = _project_at_height(camera, court_x, court_y, RIM_HEIGHT_M) if camera is not None else None
        rim_edge = (
            _project_at_height(camera, court_x, court_y + RIM_RADIUS_M, RIM_HEIGHT_M) if camera is not None else None
        )
        if rim is not None and rim_edge is not None:
            u, v = rim
            rim_u, rim_v = rim_edge
        else:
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


def box_at(times: list[float], boxes: list[tuple], t: float) -> tuple[float, float, float, float] | None:
    idx = bisect.bisect_left(times, t)
    best = None
    best_dt = math.inf
    for j in (idx - 1, idx):
        if 0 <= j < len(boxes):
            dt = abs(times[j] - t)
            if dt <= BOX_TIME_TOLERANCE_S and dt < best_dt:
                best = boxes[j][1:]
                best_dt = dt
    return best


def _is_stationary_ball_track(track: ArtifactTrack) -> bool:
    if len(track.boxes) < STATIC_BALL_MIN_BOXES:
        return False
    centers = [box_center((box[1], box[2], box[3], box[4])) for box in track.boxes]
    xs = [center[0] for center in centers]
    ys = [center[1] for center in centers]
    return max(xs) - min(xs) < STATIC_BALL_MAX_RANGE_PX and max(ys) - min(ys) < STATIC_BALL_MAX_RANGE_PX


def ball_positions(tracks: Iterable[ArtifactTrack]) -> list[tuple[float, float, float]]:
    samples: list[tuple[float, float, float]] = []
    for track in tracks:
        if track.kind != "ball" or _is_stationary_ball_track(track):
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
