import math
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from operator import itemgetter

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
_TIME_KEY = itemgetter(0)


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
    # The corner 3-point lines run parallel to the sidelines from each baseline to the arc,
    # so any on-court point outside corner_half_width is a 3-pointer regardless of x.
    if abs(y - hoop_y) > corner_half_width:
        return True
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


Box = tuple[float, float, float, float, float]
PlayerTimeline = tuple[ArtifactTrack, list[float], list[Box]]


def calibration_views(
    cal: dict,
    court_standard: str,
    width: int,
    height: int,
) -> list[tuple[list[list[float]], list[HoopROI], float, float | None]]:
    """Return active (homography, hoops, start_s, end_s) views from a game's calibration."""

    def valid_time(value) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

    segments = cal.get("segments")
    if isinstance(segments, list) and segments:
        views = []
        # Split views commonly reuse one homography; project each distinct matrix/offset pair once.
        projections: dict[object, list[HoopROI] | None] = {}
        for raw in segments:
            if not isinstance(raw, dict):
                continue
            homography = raw.get("homography")
            start_val = raw.get("start_s", 0.0)
            end_val = raw.get("end_s")
            if not homography or not valid_time(start_val) or (end_val is not None and not valid_time(end_val)):
                continue
            start_s = float(start_val)
            end_s = float(end_val) if end_val is not None else None
            if end_s is not None and end_s <= start_s:
                continue
            hoop_offsets = None
            raw_offsets = raw.get("hoop_offsets_px")
            if isinstance(raw_offsets, dict):
                hoop_offsets = {}
                for side in ("left", "right"):
                    value = raw_offsets.get(side)
                    if (
                        isinstance(value, (list, tuple))
                        and len(value) == 2
                        and all(
                            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in value
                        )
                    ):
                        hoop_offsets[side] = (float(value[0]), float(value[1]))
            projection_key: object | None = None
            shaped_homography = homography
            if (
                isinstance(shaped_homography, (list, tuple))
                and len(shaped_homography) == 3
                and all(isinstance(row, (list, tuple)) and len(row) == 3 for row in shaped_homography)
            ):
                try:
                    projection_key = (
                        tuple(tuple(float(v) for v in row) for row in shaped_homography),
                        tuple(sorted((side, tuple(value)) for side, value in hoop_offsets.items()))
                        if hoop_offsets
                        else None,
                    )
                except (TypeError, ValueError):
                    projection_key = None
            if projection_key is not None and projection_key in projections:
                hoops = projections[projection_key]
            else:
                try:
                    hoops = project_hoops(homography, court_standard, width, height, hoop_offsets=hoop_offsets)
                except Invalid:
                    hoops = None
                if projection_key is not None:
                    projections[projection_key] = hoops
            if hoops:
                views.append((homography, hoops, start_s, end_s))
        if views:
            return views
    valid_from = cal.get("valid_from_s")
    start_s = float(valid_from) if valid_time(valid_from) and valid_from is not None else 0.0
    homography = cal.get("homography")
    if not homography:
        return []
    try:
        hoops = project_hoops(homography, court_standard, width, height)
    except Invalid:
        return []
    return [(homography, hoops, start_s, None)] if hoops else []


def on_court_ratios(
    tracks: Iterable[ArtifactTrack],
    views: list[tuple[list[list[float]], list[HoopROI], float, float | None]],
    court_standard: str,
) -> dict[int, float]:
    """Vectorized fraction of each player track's boxes projecting inside the court."""
    dimensions = COURT_STANDARDS.get(court_standard)
    if dimensions is None or not views:
        return {}
    court_length, court_width = dimensions
    ratios: dict[int, float] = {}
    for track in tracks:
        if track.kind != "player" or not track.boxes:
            continue
        boxes = np.asarray(track.boxes, dtype=np.float64)
        if boxes.ndim != 2 or boxes.shape[1] != 5 or boxes.shape[0] == 0:
            continue
        times = boxes[:, 0]
        u = (boxes[:, 1] + boxes[:, 3]) * 0.5
        v = boxes[:, 4]
        seen = np.zeros(boxes.shape[0], dtype=bool)
        inside = np.zeros(boxes.shape[0], dtype=bool)
        unassigned = np.ones(boxes.shape[0], dtype=bool)
        for homography, _hoops, start_s, end_s in views:
            in_view = times >= start_s
            if end_s is not None:
                in_view &= times < end_s
            mask = in_view & unassigned
            if not mask.any():
                continue
            unassigned[mask] = False
            indices = np.flatnonzero(mask)
            us = u[mask]
            vs = v[mask]
            h = np.asarray(homography, dtype=np.float64)
            if h.shape != (3, 3):
                continue
            denom = h[2, 0] * us + h[2, 1] * vs + h[2, 2]
            valid = np.abs(denom) >= 1e-12
            if not valid.any():
                continue
            xs = np.full(us.shape, np.nan, dtype=np.float64)
            ys = np.full(us.shape, np.nan, dtype=np.float64)
            d = denom[valid]
            uu = us[valid]
            vv = vs[valid]
            xs[valid] = (h[0, 0] * uu + h[0, 1] * vv + h[0, 2]) / d
            ys[valid] = (h[1, 0] * uu + h[1, 1] * vv + h[1, 2]) / d
            finite = valid & np.isfinite(xs) & np.isfinite(ys)
            seen[indices[finite]] = True
            in_bounds = finite & (xs >= 0.0) & (xs <= court_length) & (ys >= 0.0) & (ys <= court_width)
            inside[indices[in_bounds]] = True
        total_seen = int(np.count_nonzero(seen))
        if total_seen:
            ratios[track.db_track_id] = int(np.count_nonzero(inside)) / total_seen
    return ratios


class BallSamples(list[tuple[float, float, float]]):
    """Ball positions plus the per-track data derived from the same scan."""

    __slots__ = ("trajectories", "trajectory_bounds", "sample_sizes", "all_samples")

    def __init__(
        self,
        samples: list[tuple[float, float, float]],
        trajectories: list[tuple[list[tuple[float, float, float]], float]],
        trajectory_bounds: list[tuple[float, float, float, float]],
        sample_sizes: dict[tuple[float, float, float], float],
        all_samples: list[tuple[float, float, float]] | None = None,
    ) -> None:
        super().__init__(samples)
        self.trajectories = trajectories
        self.trajectory_bounds = trajectory_bounds
        self.sample_sizes = sample_sizes
        self.all_samples = samples if all_samples is None else all_samples


class PlayerTimelines(list[PlayerTimeline]):
    """Player timelines with a lazy time-bucket index for overlap queries."""

    BUCKET_S = 2.0
    MAX_BUCKETS = 512
    __slots__ = ("_index", "_wide", "_by_id")

    def __init__(self, players: Iterable[PlayerTimeline] = ()) -> None:
        super().__init__(players)
        self._index: dict[int, list[int]] | None = None
        self._wide: list[int] | None = None
        self._by_id: dict[int, PlayerTimeline] | None = None

    def _build_index(self) -> None:
        buckets: dict[int, list[int]] = {}
        wide: list[int] = []
        bucket_s = self.BUCKET_S
        max_buckets = self.MAX_BUCKETS
        isfinite = math.isfinite
        floor = math.floor
        for i, player in enumerate(self):
            times = player[1]
            if not times:
                continue
            first, last = times[0], times[-1]
            if not (isfinite(first) and isfinite(last)) or first > last:
                wide.append(i)
                continue
            if first >= 0.0:
                start = int(first / bucket_s)
            else:
                start = floor(first / bucket_s)
            if last >= 0.0:
                end = int(last / bucket_s)
            else:
                end = floor(last / bucket_s)
            if end - start > max_buckets:
                wide.append(i)
                continue
            for key in range(start, end + 1):
                bucket = buckets.get(key)
                if bucket is None:
                    buckets[key] = [i]
                else:
                    bucket.append(i)
        self._index = buckets
        self._wide = wide

    def active(self, start_s: float, end_s: float) -> list[PlayerTimeline]:
        if not (math.isfinite(start_s) and math.isfinite(end_s)) or end_s < start_s:
            return [player for player in self if player[1] and player[1][0] <= end_s and player[1][-1] >= start_s]
        if self._index is None:
            self._build_index()
        first_key = math.floor(start_s / self.BUCKET_S)
        last_key = math.floor(end_s / self.BUCKET_S)
        if last_key - first_key > self.MAX_BUCKETS:
            return [player for player in self if player[1] and player[1][0] <= end_s and player[1][-1] >= start_s]
        index = self._index
        assert index is not None
        candidates: set[int] = set(self._wide) if self._wide else set()
        for key in range(first_key, last_key + 1):
            bucket = index.get(key)
            if bucket:
                candidates.update(bucket)
        if not candidates:
            return []
        return [
            self[i] for i in sorted(candidates) if self[i][1] and self[i][1][0] <= end_s and self[i][1][-1] >= start_s
        ]

    def by_id(self, track_id: int) -> PlayerTimeline | None:
        if self._by_id is None:
            self._by_id = {player[0].db_track_id: player for player in self}
        return self._by_id.get(track_id)


def box_at(times: list[float], boxes: list[tuple], t: float) -> tuple[float, float, float, float] | None:
    idx = bisect_left(times, t)
    best = None
    best_dt = math.inf
    count = len(boxes)
    if idx > 0 and idx - 1 < count:
        dt = abs(times[idx - 1] - t)
        if dt <= BOX_TIME_TOLERANCE_S and dt < best_dt:
            best = boxes[idx - 1][1:]
            best_dt = dt
    if idx < count:
        dt = abs(times[idx] - t)
        if dt <= BOX_TIME_TOLERANCE_S and dt < best_dt:
            best = boxes[idx][1:]
    return best


def window_box_hits(
    players: Iterable[PlayerTimeline],
    window: list[tuple[float, float, float]],
    *,
    allow_edge_tolerance: bool = False,
) -> Iterator[tuple[float, float, float, PlayerTimeline, tuple[float, float, float, float]]]:
    """Yield each earliest nearest box for every player covering a window sample."""
    if not window:
        return
    player_list = list(players)
    sorted_window = all(window[i][0] >= window[i - 1][0] for i in range(1, len(window)))
    if not sorted_window:
        for t, cx, cy in window:
            for player in player_list:
                times = player[1]
                if not times or (not allow_edge_tolerance and (times[0] > t or times[-1] < t)):
                    continue
                box = box_at(times, player[2], t)
                if box is not None:
                    yield t, cx, cy, player, box
        return
    pointers = [bisect_left(player[1], window[0][0]) if player[1] else 0 for player in player_list]
    for t, cx, cy in window:
        for index, player in enumerate(player_list):
            times = player[1]
            if not times or (not allow_edge_tolerance and (times[0] > t or times[-1] < t)):
                continue
            boxes = player[2]
            pos = pointers[index]
            while pos < len(times) and times[pos] < t:
                pos += 1
            pointers[index] = pos
            count = len(boxes)
            best = None
            best_dt = math.inf
            if pos > 0 and pos - 1 < count:
                dt = abs(times[pos - 1] - t)
                if dt <= BOX_TIME_TOLERANCE_S and dt < best_dt:
                    best = boxes[pos - 1][1:]
                    best_dt = dt
            if pos < count:
                dt = abs(times[pos] - t)
                if dt <= BOX_TIME_TOLERANCE_S and dt < best_dt:
                    best = boxes[pos][1:]
            if best is not None:
                yield t, cx, cy, player, best


def _is_stationary_ball_track(track: ArtifactTrack) -> bool:
    if len(track.boxes) < STATIC_BALL_MIN_BOXES:
        return False
    centers = [box_center((box[1], box[2], box[3], box[4])) for box in track.boxes]
    xs = [center[0] for center in centers]
    ys = [center[1] for center in centers]
    return max(xs) - min(xs) < STATIC_BALL_MAX_RANGE_PX and max(ys) - min(ys) < STATIC_BALL_MAX_RANGE_PX


def _ball_data(tracks: Iterable[ArtifactTrack]) -> BallSamples:
    sample_sizes: dict[tuple[float, float, float], float] = {}
    trajectories: list[tuple[list[tuple[float, float, float]], float]] = []
    trajectory_bounds: list[tuple[float, float, float, float]] = []
    track_samples: list[tuple[float, float, float]] = []
    half = 0.5
    for track in tracks:
        if track.kind != "ball" or not track.boxes:
            continue
        boxes = track.boxes
        check_static = len(boxes) >= STATIC_BALL_MIN_BOXES
        min_x = math.inf
        max_x = -math.inf
        min_y = math.inf
        max_y = -math.inf
        sizes: list[float] = []
        samples: list[tuple[float, float, float]] = []
        last_t: float | None = None
        prev_t = -math.inf
        monotonic = True
        for box in boxes:
            t = float(box[0])
            if t < prev_t:
                monotonic = False
            prev_t = t
            cx = (box[1] + box[3]) * half
            cy = (box[2] + box[4]) * half
            w = box[3] - box[1]
            h = box[4] - box[2]
            size = w if w >= h else h
            sample = (t, cx, cy)
            sample_sizes[sample] = size
            sizes.append(size)
            if cx < min_x:
                min_x = cx
            if cx > max_x:
                max_x = cx
            if cy < min_y:
                min_y = cy
            if cy > max_y:
                max_y = cy
            if monotonic and (last_t is None or t != last_t):
                samples.append(sample)
                last_t = t
        if check_static and max_x - min_x < STATIC_BALL_MAX_RANGE_PX and max_y - min_y < STATIC_BALL_MAX_RANGE_PX:
            continue
        if not monotonic:
            samples = []
            last_t = None
            for box in sorted(boxes, key=_TIME_KEY):
                t = float(box[0])
                if last_t is not None and t == last_t:
                    continue
                samples.append((t, (box[1] + box[3]) * half, (box[2] + box[4]) * half))
                last_t = t
        if samples:
            track_samples.extend(samples)
            sizes.sort()
            mid = len(sizes) // 2
            median_size = float(sizes[mid]) if len(sizes) % 2 else (float(sizes[mid - 1]) + float(sizes[mid])) * half
            trajectories.append((samples, median_size))
            trajectory_bounds.append((min_x, max_x, min_y, max_y))
    track_samples.sort(key=_TIME_KEY)
    deduped: list[tuple[float, float, float]] = []
    last_sample_t: float | None = None
    for sample in track_samples:
        if last_sample_t is not None and sample[0] == last_sample_t:
            continue
        deduped.append(sample)
        last_sample_t = sample[0]
    return BallSamples(deduped, trajectories, trajectory_bounds, sample_sizes, track_samples)


def ball_trajectories(
    tracks: Iterable[ArtifactTrack], *, min_median_size: float = 0.0
) -> list[tuple[list[tuple[float, float, float]], float]]:
    """Return each plausible ball track with its median box size in pixels."""
    trajectories = _ball_data(tracks).trajectories
    return [item for item in trajectories if not (item[1] < min_median_size)]


def ball_tracks(
    tracks: Iterable[ArtifactTrack], *, min_median_size: float = 0.0
) -> list[list[tuple[float, float, float]]]:
    """Return each plausible ball track as its own time-ordered sample list."""
    return [samples for samples, _size in ball_trajectories(tracks, min_median_size=min_median_size)]


def window_samples(samples: list[tuple], start_s: float, end_s: float, *, include_start: bool = True) -> list[tuple]:
    """Return the time-ordered slice of samples inside an inclusive time window."""
    if not samples or end_s < start_s:
        return []
    lo = (bisect_left if include_start else bisect_right)(samples, start_s, key=_TIME_KEY)
    hi = bisect_right(samples, end_s, key=_TIME_KEY)
    return samples[lo:hi]


def player_timelines(tracks: Iterable[ArtifactTrack]) -> PlayerTimelines:
    players: list[PlayerTimeline] = []
    for track in tracks:
        if track.kind != "player" or not track.boxes:
            continue
        boxes = track.boxes
        times = [box[0] for box in boxes]
        if len(times) > 1:
            ordered = sorted(times)
            if ordered != times:
                order = sorted(range(len(times)), key=times.__getitem__)
                boxes = [boxes[i] for i in order]
                times = ordered
        players.append((track, times, boxes))
    return PlayerTimelines(players)


def ball_positions(tracks: Iterable[ArtifactTrack]) -> BallSamples:
    return _ball_data(tracks)
