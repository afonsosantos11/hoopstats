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
CIRCLE_RADIUS = {"FIBA": 1.80, "NBA": 1.8288}
CENTER_CIRCLE_RADIUS = CIRCLE_RADIUS["FIBA"]
FREE_THROW_CIRCLE_RADIUS = CIRCLE_RADIUS["FIBA"]
KEY_LENGTH = {"FIBA": 5.8, "NBA": 5.79}
KEY_WIDTH = {"FIBA": 4.9, "NBA": 4.88}
COURT_GUIDE_MARGIN = 0.25
CIRCLE_SAMPLES = 64
ARC_SAMPLES = 48


@dataclass(frozen=True)
class HoopROI:
    side: str
    court_x: float
    court_y: float
    u: float
    v: float
    radius_px: float
    ball_diameter_px: float = 0.0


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


def project_hoops(
    homography: list[list[float]],
    court_standard: str,
    width: int,
    height: int,
    *,
    hoop_offsets: dict[str, tuple[float, float]] | None = None,
) -> list[HoopROI]:
    """Project rim-height hoop centers from a pixel-to-court calibration homography."""
    points = hoop_court_points(court_standard)
    try:
        inverse = np.linalg.inv(np.asarray(homography, dtype=float)).tolist()
    except (np.linalg.LinAlgError, ValueError, TypeError) as exc:
        raise Invalid("homography is not invertible") from exc
    camera = _camera_projection(inverse, width, height)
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
        radius_px = float(np.hypot(rim_u - u, rim_v - v))
        offset = hoop_offsets.get(side) if hoop_offsets else None
        if offset is not None:
            u += float(offset[0])
            v += float(offset[1])
        if not (0 <= u <= width and 0 <= v <= height):
            continue
        ball_diameter_px = 0.0
        if camera is not None:
            focal, _cx, _cy, r1, r2, r3, t = camera
            matrix = np.column_stack([r1, r2, r3])
            try:
                center = -np.linalg.solve(matrix, t)
                rim_point = np.array([court_x, court_y, RIM_HEIGHT_M])
                distance = float(np.linalg.norm(rim_point - center))
                if distance > 1e-6:
                    ball_diameter_px = float(focal * 0.24 / distance)
            except np.linalg.LinAlgError:
                ball_diameter_px = 0.0
        hoops.append(HoopROI(side, court_x, court_y, float(u), float(v), radius_px, ball_diameter_px))
    return hoops


def _circle_points(cx: float, cy: float, radius: float) -> list[tuple[float, float]]:
    return [
        (
            cx + radius * math.cos(2 * math.pi * i / CIRCLE_SAMPLES),
            cy + radius * math.sin(2 * math.pi * i / CIRCLE_SAMPLES),
        )
        for i in range(CIRCLE_SAMPLES + 1)
    ]


def _rectangle_points(x0: float, y0: float, x1: float, y1: float) -> list[tuple[float, float]]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]


def _three_point_points(court_standard: str, side: str) -> list[tuple[float, float]]:
    length, width = COURT_STANDARDS[court_standard]
    offset = HOOP_DISTANCE_FROM_BASELINE[court_standard]
    radius = THREE_POINT_DISTANCE[court_standard]
    center_y = width / 2
    corner_half_width = center_y - THREE_POINT_CORNER_DISTANCE[court_standard]
    straight_x = math.sqrt(radius**2 - corner_half_width**2)
    theta = math.atan2(corner_half_width, straight_x)
    if side == "left":
        hoop_x = offset
        baseline_x = 0.0
        arc_angles = [theta - 2 * theta * i / ARC_SAMPLES for i in range(ARC_SAMPLES + 1)]
    else:
        hoop_x = length - offset
        baseline_x = length
        arc_angles = [math.pi - theta + 2 * theta * i / ARC_SAMPLES for i in range(ARC_SAMPLES + 1)]
    direction = 1.0 if side == "left" else -1.0
    points = [(baseline_x, center_y + corner_half_width)]
    points.append((hoop_x + direction * straight_x, center_y + corner_half_width))
    points.extend((hoop_x + radius * math.cos(angle), center_y + radius * math.sin(angle)) for angle in arc_angles)
    points.append((baseline_x, center_y - corner_half_width))
    return points


def court_markings(court_standard: str) -> list[tuple[str, list[tuple[float, float]]]]:
    if court_standard not in COURT_STANDARDS or court_standard not in THREE_POINT_DISTANCE:
        raise Invalid(f"unknown court standard {court_standard!r}")
    length, width = COURT_STANDARDS[court_standard]
    center_x, center_y = length / 2, width / 2
    key_length = KEY_LENGTH[court_standard]
    key_width = KEY_WIDTH[court_standard]
    key_y0, key_y1 = center_y - key_width / 2, center_y + key_width / 2
    circle_radius = CIRCLE_RADIUS[court_standard]
    return [
        ("boundary", _rectangle_points(0.0, 0.0, length, width)),
        ("center_line", [(center_x, 0.0), (center_x, width)]),
        ("center_circle", _circle_points(center_x, center_y, circle_radius)),
        ("left_key", _rectangle_points(0.0, key_y0, key_length, key_y1)),
        ("right_key", _rectangle_points(length - key_length, key_y0, length, key_y1)),
        (
            "left_free_throw_circle",
            _circle_points(key_length, center_y, circle_radius),
        ),
        (
            "right_free_throw_circle",
            _circle_points(length - key_length, center_y, circle_radius),
        ),
        ("left_three_point", _three_point_points(court_standard, "left")),
        ("right_three_point", _three_point_points(court_standard, "right")),
    ]


def _clip_segment(
    p0: tuple[float, float],
    p1: tuple[float, float],
    min_u: float,
    max_u: float,
    min_v: float,
    max_v: float,
) -> tuple[tuple[float, float], tuple[float, float]] | None:
    u0, v0 = p0
    du, dv = p1[0] - u0, p1[1] - v0
    t0, t1 = 0.0, 1.0
    for p, q in ((-du, u0 - min_u), (du, max_u - u0), (-dv, v0 - min_v), (dv, max_v - v0)):
        if p == 0:
            if q < 0:
                return None
            continue
        r = q / p
        if p < 0:
            if r > t1:
                return None
            t0 = max(t0, r)
        else:
            if r < t0:
                return None
            t1 = min(t1, r)
    return (u0 + t0 * du, v0 + t0 * dv), (u0 + t1 * du, v0 + t1 * dv)


def project_guides(
    homography: list[list[float]], court_standard: str, width: int, height: int
) -> list[dict[str, object]]:
    markings = court_markings(court_standard)
    try:
        inverse = np.linalg.inv(np.asarray(homography, dtype=float)).tolist()
    except (np.linalg.LinAlgError, ValueError, TypeError) as exc:
        raise Invalid("homography is not invertible") from exc
    margin_x = COURT_GUIDE_MARGIN * width
    margin_y = COURT_GUIDE_MARGIN * height
    min_u, max_u = -margin_x, width + margin_x
    min_v, max_v = -margin_y, height + margin_y
    guides: list[dict[str, object]] = []
    for name, court_points in markings:
        projected: list[tuple[float, float]] = []
        try:
            for x, y in court_points:
                u, v = calibration.project(inverse, x, y)
                if not (math.isfinite(u) and math.isfinite(v)):
                    raise Invalid("point projects to infinity")
                projected.append((u, v))
        except Invalid:
            continue
        current: list[list[float]] = []
        for start, end in zip(projected, projected[1:], strict=False):
            clipped = _clip_segment(start, end, min_u, max_u, min_v, max_v)
            if clipped is None:
                if len(current) >= 2:
                    guides.append({"name": name, "points": current})
                current = []
                continue
            a, b = clipped
            if not current:
                current.append([a[0], a[1]])
            current.append([b[0], b[1]])
        if len(current) >= 2:
            guides.append({"name": name, "points": current})
    return guides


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


def ball_trajectories(
    tracks: Iterable[ArtifactTrack], *, min_median_size: float = 0.0
) -> list[tuple[list[tuple[float, float, float]], float]]:
    """Return each plausible ball track with its median box size in pixels."""
    trajectories: list[tuple[list[tuple[float, float, float]], float]] = []
    for track in tracks:
        if track.kind != "ball" or not track.boxes or _is_stationary_ball_track(track):
            continue
        sizes = [max(box[3] - box[1], box[4] - box[2]) for box in track.boxes]
        median_size = float(np.median(sizes))
        if median_size < min_median_size:
            continue
        samples: list[tuple[float, float, float]] = []
        last_t: float | None = None
        for box in sorted(track.boxes, key=lambda item: item[0]):
            t = float(box[0])
            if last_t is not None and t == last_t:
                continue
            cx, cy = box_center((box[1], box[2], box[3], box[4]))
            samples.append((t, cx, cy))
            last_t = t
        if samples:
            trajectories.append((samples, median_size))
    return trajectories


def window_samples(samples: list[tuple], start_s: float, end_s: float, *, include_start: bool = True) -> list[tuple]:
    """Return the time-ordered slice of samples inside an inclusive time window."""
    if not samples or end_s < start_s:
        return []
    lo = (bisect.bisect_left if include_start else bisect.bisect_right)(samples, start_s, key=lambda sample: sample[0])
    hi = bisect.bisect_right(samples, end_s, key=lambda sample: sample[0])
    return samples[lo:hi]


def player_timelines(
    tracks: Iterable[ArtifactTrack],
) -> list[tuple[ArtifactTrack, list[float], list[tuple]]]:
    players = []
    for track in tracks:
        if track.kind != "player" or not track.boxes:
            continue
        boxes = sorted(track.boxes, key=lambda box: box[0])
        players.append((track, [box[0] for box in boxes], boxes))
    return players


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
