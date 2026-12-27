import math
from bisect import bisect_left, bisect_right
from typing import cast

from hoopstats import calibration
from hoopstats.errors import Invalid
from hoopstats.games import COURT_STANDARDS
from hoopstats.pipeline import geometry
from hoopstats.pipeline.detectors.base import DetectedEvent, DetectorContext
from hoopstats.pipeline.geometry import box_center
from hoopstats.pipeline.tracking import ArtifactTrack

DETECTOR_NAME = "trajectory-shot"
DETECTOR_VERSION = "1"

VISIT_RADIUS_FACTOR = 3.5
CLEAN_RADIUS_FACTOR = 0.6
CLEAN_MISS_RADIUS_FACTOR = 1.5
COOLDOWN_S = 1.0
POSSESSION_WINDOW_S = 3.0
EXPANDED_BOX_MARGIN = 0.2
NEAREST_RELEASE_WINDOW_S = 0.3
NEAREST_GAP_RATIO_LIMIT = 1.5
MAX_PLAUSIBLE_SHOT_DISTANCE_M = 12.0
WEAK_ATTRIBUTION_CONFIDENCE_CAP = 0.84
FREE_THROW_DWELL_RADIUS_M = 0.80
FREE_THROW_MIN_DWELL_S = 1.0
FREE_THROW_RECENT_S = 1.2
FREE_THROW_LANE_MIN_PLAYERS = 2
FREE_THROW_LANE_WINDOW_S = 1.2
FREE_THROW_LANE_MAX_SPREAD_M = 0.6
FREE_THROW_LANE_MIN_BOXES = 6
# Lane players step off when the shot is released, before the ball reaches the rim.
FREE_THROW_LANE_CHECK_BACKOFFS_S = (0.0, 0.4, 0.8)
FREE_THROW_TAIL_MAX_SAMPLE_GAP_S = 0.3
FREE_THROW_TAIL_GAP_TOLERANCE = 0.35
FREE_THROW_TAIL_APPROACH_RADIUS_FACTOR = 14.0
FREE_THROW_TAIL_MAX_PERP_FACTOR = 4.0
FREE_THROW_TAIL_MIN_DIRECTION_COS = 0.8
FREE_THROW_TAIL_MAX_PREDICTION_S = 0.6
FREE_THROW_TAIL_PREDICTION_STEP_S = 0.02
GROUNDED_FOOT_WINDOW_S = 1.0
MIN_BALL_MEDIAN_SIZE_PX = 4.0
BALL_SIZE_REFERENCE_WIDTH = 1920.0
MIN_BALL_SIZE_HOOP_FRACTION = 0.4
DUPLICATE_MERGE_WINDOW_S = 2.5
# Projected hoop coordinates carry sub-pixel float noise; keep an exact-center crossing a crossing.
CROSSING_EPS_PX = 1e-6
# A ball that rebounds clearly above the rim right after a downward crossing has bounced out, not scored.
MADE_BOUNCE_CLEARANCE_FACTOR = 0.5
# A rim crossing supported only by a tiny trailing blob is ball-track noise, not a made basket.
MADE_MIN_CROSSING_SIZE_HOOP_FRACTION = 0.45

Box = tuple[float, float, float, float, float]
Player = tuple[ArtifactTrack, list[float], list[Box]]
Players = list[Player] | geometry.PlayerTimelines


def _window_samples(
    ball_samples: list[tuple[float, float, float]], start_s: float, end_s: float
) -> list[tuple[float, float, float]]:
    return geometry.window_samples(ball_samples, start_s, end_s)


def _active_players(players: Players, start_s: float, end_s: float) -> list[Player]:
    if isinstance(players, geometry.PlayerTimelines):
        return players.active(start_s, end_s)
    return [player for player in players if player[1] and player[1][0] <= end_s and player[1][-1] >= start_s]


def _calibration_views(
    calibration: dict,
    court_standard: str,
    width: int,
    height: int,
) -> list[tuple[list[list[float]], list[geometry.HoopROI], float, float | None]]:
    def valid_time(value) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

    segments = calibration.get("segments")
    if isinstance(segments, list) and segments:
        views = []
        # Split views commonly reuse one homography; project each distinct matrix/offset pair once.
        projections: dict[object, list[geometry.HoopROI] | None] = {}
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
                    hoops = geometry.project_hoops(homography, court_standard, width, height, hoop_offsets=hoop_offsets)
                except Invalid:
                    hoops = None
                if projection_key is not None:
                    projections[projection_key] = hoops
            if hoops:
                views.append((homography, hoops, start_s, end_s))
        if views:
            return views
    valid_from = calibration.get("valid_from_s")
    start_s = float(valid_from) if valid_time(valid_from) and valid_from is not None else 0.0
    homography = calibration.get("homography")
    if not homography:
        return []
    try:
        hoops = geometry.project_hoops(homography, court_standard, width, height)
    except Invalid:
        return []
    return [(homography, hoops, start_s, None)] if hoops else []


def _find_shooter(
    players: Players,
    ball_samples: list[tuple[float, float, float]],
    start_s: float,
    end_s: float,
) -> tuple[ArtifactTrack, list[float], list[Box], tuple[float, float, float, float], float] | None:
    window = _window_samples(ball_samples, start_s, end_s)
    if not window:
        return None
    best = None
    box_at = geometry.box_at
    in_box = geometry.point_in_box
    for track, times, boxes in _active_players(players, start_s, end_s):
        if not times or times[0] > end_s or times[-1] < start_s:
            continue
        for t, cx, cy in window:
            box = box_at(times, boxes, t)
            if box is None:
                continue
            if in_box((cx, cy), box, EXPANDED_BOX_MARGIN) and (best is None or t > best[0]):
                best = (t, track, times, boxes, box)
    if best is None:
        return None
    return best[1], best[2], best[3], best[4], best[0]


def _nearest_shooter(
    players: Players,
    ball_samples: list[tuple[float, float, float]],
    start_s: float,
    end_s: float,
) -> tuple[ArtifactTrack, list[float], list[Box], tuple[float, float, float, float], float, float, float] | None:
    window = _window_samples(ball_samples, start_s, end_s)
    if not window:
        return None
    candidates = _active_players(players, start_s, end_s)
    best = None
    hypot = math.hypot
    for t, cx, cy, (track, times, boxes), box in geometry.window_box_hits(candidates, window):
        x0, y0, x1, y1 = box
        dist = hypot(max(x0 - cx, 0.0, cx - x1), max(y0 - cy, 0.0, cy - y1))
        if best is None or dist < best[0] or (dist == best[0] and t > best[1][4]):
            best = (dist, (track, times, boxes, box, t, dist, min(x1 - x0, y1 - y0)))
    if best is None:
        return None
    return best[1]


def _earliest_sample(ball_samples: list[tuple[float, float, float]], start_s: float, end_s: float) -> float | None:
    for t, _cx, _cy in ball_samples:
        if start_s <= t <= end_s:
            return t
    return None


def _release_time(
    times: list[float],
    boxes: list[Box],
    ball_samples: list[tuple[float, float, float]],
    start_s: float,
    end_s: float,
) -> float | None:
    latest = None
    box_at = geometry.box_at
    in_box = geometry.point_in_box
    for t, cx, cy in _window_samples(ball_samples, start_s, end_s):
        box = box_at(times, boxes, t)
        if box is not None and in_box((cx, cy), box):
            latest = t
    return latest


def _grounded_foot_box(
    times: list[float], boxes: list[Box], anchor_t: float
) -> tuple[float, float, float, float] | None:
    lo = bisect_left(times, anchor_t - GROUNDED_FOOT_WINDOW_S)
    hi = bisect_right(times, anchor_t + GROUNDED_FOOT_WINDOW_S)
    chosen = None
    for box in boxes[lo:hi]:
        # The lowest box bottom in the image is the closest contact with the floor.
        if chosen is None or box[4] > chosen[4]:
            chosen = box
    if chosen is not None:
        return (chosen[1], chosen[2], chosen[3], chosen[4])
    return geometry.box_at(times, boxes, anchor_t)


def _project_box_feet(
    homography: list[list[float]],
    times: list[float],
    boxes: list[Box],
    window_start: float,
    window_end: float,
) -> list[tuple[float, float, float]]:
    h00, h01, h02 = homography[0]
    h10, h11, h12 = homography[1]
    h20, h21, h22 = homography[2]
    lo = bisect_left(times, window_start)
    hi = bisect_right(times, window_end)
    projected = []
    for box in boxes[lo:hi]:
        u = (box[1] + box[3]) / 2.0
        v = box[4]
        denom = h20 * u + h21 * v + h22
        if abs(denom) < 1e-12:
            continue
        projected.append((box[0], (h00 * u + h01 * v + h02) / denom, (h10 * u + h11 * v + h12) / denom))
    return projected


def _free_throw_shooter(
    ctx: DetectorContext,
    homography: list[list[float]],
    players: Players,
    visit_start_t: float,
) -> tuple[ArtifactTrack, list[float], list[Box], float, str] | None:
    length, width = COURT_STANDARDS[ctx.court_standard]
    ft_y = width / 2.0
    window_start = visit_start_t - POSSESSION_WINDOW_S
    window_end = visit_start_t + 0.2
    hypot = math.hypot
    left_x = 5.8
    right_x = length - 5.8
    dwell_radius = FREE_THROW_DWELL_RADIUS_M
    best: tuple[tuple[float, float], ArtifactTrack, list[float], list[Box], float, str] | None = None
    for track, times, boxes in _active_players(players, window_start, window_end):
        if not times or times[0] > window_end or times[-1] < window_start:
            continue
        first_near_t: float | None = None
        last_near_t: float | None = None
        last_side = ""
        min_distance = math.inf
        for t, x, y in _project_box_feet(homography, times, boxes, window_start, window_end):
            dl = hypot(x - left_x, y - ft_y)
            dr = hypot(x - right_x, y - ft_y)
            if dl < dr:
                side = "left"
                distance = dl
            else:
                side = "right"
                distance = dr
            if distance <= dwell_radius:
                if first_near_t is None:
                    first_near_t = t
                last_near_t = t
                last_side = side
                if distance < min_distance:
                    min_distance = distance
        if first_near_t is None or last_near_t is None:
            continue
        if visit_start_t - last_near_t > FREE_THROW_RECENT_S:
            continue
        dwell = last_near_t - first_near_t
        if dwell < FREE_THROW_MIN_DWELL_S:
            continue
        score = (dwell, -min_distance)
        if best is None or score > best[0]:
            best = (score, track, times, boxes, last_near_t, last_side)
    if best is None:
        return None
    _score, track, times, boxes, last_near, side = best
    return track, times, boxes, last_near, side


def _lane_lineup_count(
    ctx: DetectorContext,
    homography: list[list[float]],
    players: Players,
    visit_start_t: float,
    side: str,
) -> int:
    if side == "left":
        x_low, x_high = 0.6, 5.6
    else:
        x_low, x_high = COURT_STANDARDS[ctx.court_standard][0] - 5.6, COURT_STANDARDS[ctx.court_standard][0] - 0.6
    window_start = visit_start_t - FREE_THROW_LANE_WINDOW_S
    window_end = visit_start_t + 0.2
    hypot = math.hypot
    count = 0
    for _track, times, boxes in _active_players(players, window_start, window_end):
        if not times or times[0] > window_end or times[-1] < window_start:
            continue
        points = [(x, y) for _t, x, y in _project_box_feet(homography, times, boxes, window_start, window_end)]
        if len(points) < FREE_THROW_LANE_MIN_BOXES:
            continue
        min_x = max_x = points[0][0]
        min_y = max_y = points[0][1]
        valid = True
        for x, y in points:
            if not (x_low <= x <= x_high and (4.0 <= y <= 6.0 or 9.0 <= y <= 11.0)):
                valid = False
                break
            if x < min_x:
                min_x = x
            if x > max_x:
                max_x = x
            if y < min_y:
                min_y = y
            if y > max_y:
                max_y = y
        if valid and hypot(max_x - min_x, max_y - min_y) <= FREE_THROW_LANE_MAX_SPREAD_M:
            count += 1
    return count


def _lane_lineup_ready(
    ctx: DetectorContext,
    homography: list[list[float]],
    players: Players,
    visit_start_t: float,
    side: str,
) -> bool:
    return any(
        _lane_lineup_count(ctx, homography, players, visit_start_t - backoff, side) >= FREE_THROW_LANE_MIN_PLAYERS
        for backoff in FREE_THROW_LANE_CHECK_BACKOFFS_S
    )


def _find_possession_shooter(
    players: Players,
    trajectory: list[tuple[float, float, float]],
    window_start: float,
    anchor_t: float,
) -> tuple[ArtifactTrack, tuple[float, float, float, float]] | None:
    window = geometry.window_samples(trajectory, window_start, anchor_t)
    if not window:
        return None
    hits: dict[int, tuple[int, float, Player]] = {}
    candidates = _active_players(players, window_start, anchor_t)
    for t, cx, cy in window:
        for track, times, boxes in candidates:
            box = geometry.box_at(times, boxes, t)
            if box is None or not geometry.point_in_box((cx, cy), box, EXPANDED_BOX_MARGIN):
                continue
            count, first_t, player = hits.get(track.db_track_id, (0, t, (track, times, boxes)))
            hits[track.db_track_id] = (count + 1, min(first_t, t), player)
    # A single box crossing can be a flying ball passing over a player; possession needs multiple samples.
    plausible = [entry for entry in hits.values() if entry[0] >= 2]
    if not plausible:
        return None
    plausible.sort(key=lambda entry: (entry[1], -entry[0]))
    _count, first_t, (track, times, boxes) = plausible[0]
    box = geometry.box_at(times, boxes, first_t)
    if box is None:
        return None
    return track, box


def _free_throw_candidate_is_shooter(
    ctx: DetectorContext,
    homography: list[list[float]],
    players: Players,
    trajectory: list[tuple[float, float, float]],
    window_start: float,
    anchor_t: float,
    ft_track: ArtifactTrack,
    ft_side: str,
) -> bool:
    possession = _find_possession_shooter(players, trajectory, window_start, anchor_t)
    if possession is None:
        return True
    ball_shooter, box = possession
    if ball_shooter.db_track_id == ft_track.db_track_id:
        return True
    length, width = COURT_STANDARDS[ctx.court_standard]
    key_length = geometry.KEY_LENGTH[ctx.court_standard]
    try:
        bx, by = calibration.project(homography, (box[0] + box[2]) / 2.0, box[3])
    except Invalid:
        bx, by = key_length, width / 2.0
    line_x = key_length if ft_side == "left" else length - key_length
    return math.hypot(bx - line_x, by - width / 2.0) <= FREE_THROW_DWELL_RADIUS_M


def _extrapolate_tail(
    trajectory: list[tuple[float, float, float]],
    hoop: geometry.HoopROI,
    view_start: float,
    view_end: float | None,
) -> tuple[list[tuple[float, float, float]], int, int, float] | None:
    """Extrapolate a smooth ball tail that ends just short of the rim."""
    if len(trajectory) < 3:
        return None
    (t0, x0, y0), (t1, x1, y1), (t2, x2, y2) = trajectory[-3:]
    gap_a = t1 - t0
    gap_b = t2 - t1
    if not (
        0.02 <= gap_a <= FREE_THROW_TAIL_MAX_SAMPLE_GAP_S
        and 0.02 <= gap_b <= FREE_THROW_TAIL_MAX_SAMPLE_GAP_S
        and abs(gap_a - gap_b) <= FREE_THROW_TAIL_GAP_TOLERANCE * max(gap_a, gap_b)
    ):
        return None
    vx = (x2 - x1) / gap_b
    vy = (y2 - y1) / gap_b
    speed = math.hypot(vx, vy)
    if speed <= 0:
        return None
    dx = hoop.u - x2
    dy = hoop.v - y2
    distance = math.hypot(dx, dy)
    if not (VISIT_RADIUS_FACTOR * hoop.radius_px < distance <= FREE_THROW_TAIL_APPROACH_RADIUS_FACTOR * hoop.radius_px):
        return None
    if (dx * vx + dy * vy) / (distance * speed) < FREE_THROW_TAIL_MIN_DIRECTION_COS:
        return None
    if abs(vx * dy - vy * dx) / speed > FREE_THROW_TAIL_MAX_PERP_FACTOR * hoop.radius_px:
        return None
    h = 0.5 * (gap_a + gap_b)
    ay = (y2 - 2 * y1 + y0) / (h * h)
    if not math.isfinite(ay):
        return None
    # Late tracking samples can decelerate slightly; fall back to linear extrapolation.
    ay = max(0.0, ay)
    step = FREE_THROW_TAIL_PREDICTION_STEP_S
    steps = int(FREE_THROW_TAIL_MAX_PREDICTION_S / step)
    extension: list[tuple[float, float, float]] = []
    first_ext = None
    last_ext = None
    enter_t = None
    for k in range(1, steps + 1):
        dt = k * step
        px = x2 + vx * dt
        py = y2 + vy * dt + 0.5 * ay * dt * dt
        extension.append((t2 + dt, px, py))
        inside = math.hypot(px - hoop.u, py - hoop.v) <= VISIT_RADIUS_FACTOR * hoop.radius_px
        if inside:
            if first_ext is None:
                first_ext = len(extension) - 1
                enter_t = t2 + dt
            last_ext = len(extension) - 1
        elif first_ext is not None:
            break
        if py > hoop.v + 2 * hoop.radius_px:
            break
    if first_ext is None or last_ext is None or enter_t is None:
        return None
    if enter_t < view_start or (view_end is not None and enter_t >= view_end):
        return None
    return extension, first_ext, last_ext, enter_t


def _recover_free_throw_tail(
    ctx: DetectorContext,
    hoop: geometry.HoopROI,
    homography: list[list[float]],
    players: Players,
    trajectory: list[tuple[float, float, float]],
    view_start: float,
    view_end: float | None,
    *,
    tail: tuple[list[tuple[float, float, float]], int, int, float] | None = None,
) -> DetectedEvent | None:
    """Recover a free throw whose ball track ends just short of the rim."""
    if tail is None:
        tail = _extrapolate_tail(trajectory, hoop, view_start, view_end)
    if tail is None:
        return None
    _extension, _first_ext, _last_ext, enter_t = tail
    ft = _free_throw_shooter(ctx, homography, players, enter_t)
    if ft is None:
        return None
    ft_track, _times, _boxes, last_near, ft_side = ft
    if not _lane_lineup_ready(ctx, homography, players, enter_t, ft_side):
        return None
    if not _free_throw_candidate_is_shooter(
        ctx, homography, players, trajectory, enter_t - POSSESSION_WINDOW_S, enter_t, ft_track, ft_side
    ):
        return None
    start_t = min(enter_t, last_near)
    return DetectedEvent(
        type="free_throw",
        start_s=start_t,
        end_s=enter_t if enter_t > start_t else None,
        payload={"made": False},
        confidence=WEAK_ATTRIBUTION_CONFIDENCE_CAP,
        detector=DETECTOR_NAME,
        detector_version=DETECTOR_VERSION,
        track_id=ft_track.db_track_id,
        team_id=ft_track.team_id,
    )


def _process_visit(
    ctx: DetectorContext,
    hoop: geometry.HoopROI,
    homography: list[list[float]],
    players: Players,
    trajectory: list[tuple[float, float, float]],
    all_samples: list[tuple[float, float, float]],
    first: int,
    last: int,
    sample_sizes: dict[tuple[float, float, float], float],
    *,
    extrapolated: bool = False,
    attribution_length: int | None = None,
) -> DetectedEvent | None:
    visit_start_t = trajectory[first][0]
    visit_last_t = trajectory[last][0]
    attribution_trajectory = trajectory if attribution_length is None else trajectory[:attribution_length]

    made = False
    bounced_out = False
    cross_cx = None
    cross_t = None
    range_end = min(last, len(trajectory) - 2)
    for k in range(max(0, first - 1), range_end + 1):
        t_k, cx_k, cy_k = trajectory[k]
        t_next, cx_next, cy_next = trajectory[k + 1]
        if cy_k <= hoop.v + CROSSING_EPS_PX and cy_next > hoop.v + CROSSING_EPS_PX:
            frac = (hoop.v - cy_k) / (cy_next - cy_k) if cy_next != cy_k else 0.0
            crossing_cx = cx_k + frac * (cx_next - cx_k)
            if abs(crossing_cx - hoop.u) <= hoop.radius_px:
                crossing_size = (hoop.ball_diameter_px or hoop.radius_px) * MADE_MIN_CROSSING_SIZE_HOOP_FRACTION
                if sample_sizes.get(trajectory[k + 1], 0.0) < crossing_size:
                    continue
                if k + 2 < len(trajectory) and trajectory[k + 2][2] < (
                    hoop.v - MADE_BOUNCE_CLEARANCE_FACTOR * hoop.radius_px
                ):
                    bounced_out = True
                    continue
                made = True
                cross_cx = crossing_cx
                cross_t = t_k + frac * (t_next - t_k)
                break

    if first > 0:
        prev_t, _prev_cx, prev_cy = trajectory[first - 1]
        if visit_start_t - prev_t > 1.0 or (not made and not bounced_out and prev_cy >= hoop.v):
            return None

    if made:
        clean = cross_cx is not None and abs(cross_cx - hoop.u) <= CLEAN_RADIUS_FACTOR * hoop.radius_px
    else:
        clean = any(
            math.hypot(trajectory[k][1] - hoop.u, trajectory[k][2] - hoop.v)
            <= CLEAN_MISS_RADIUS_FACTOR * hoop.radius_px
            for k in range(first, last + 1)
        )

    window_start = visit_start_t - POSSESSION_WINDOW_S
    traj_window = _window_samples(attribution_trajectory, window_start, visit_start_t)
    if not traj_window:
        return None
    ft_shooter = _free_throw_shooter(ctx, homography, players, visit_start_t)
    if ft_shooter is not None:
        ft_track, _ft_times, _ft_boxes, last_near, ft_side = ft_shooter
        if not _lane_lineup_ready(ctx, homography, players, visit_start_t, ft_side):
            ft_shooter = None
        elif not _free_throw_candidate_is_shooter(
            ctx, homography, players, attribution_trajectory, window_start, visit_start_t, ft_track, ft_side
        ):
            ft_shooter = None
    if ft_shooter is not None:
        ft_track, _ft_times, _ft_boxes, last_near, _ft_side = ft_shooter
        end_t = cross_t if cross_t is not None else visit_last_t
        confidence = 0.80
        if made:
            confidence += 0.12
        elif clean:
            confidence += 0.08
        if len(trajectory) >= 4:
            confidence += 0.04
        confidence = round(min(WEAK_ATTRIBUTION_CONFIDENCE_CAP, confidence), 2)
        return DetectedEvent(
            type="free_throw",
            start_s=min(visit_start_t, last_near),
            end_s=end_t if end_t > min(visit_start_t, last_near) else None,
            payload={"made": made},
            confidence=confidence,
            detector=DETECTOR_NAME,
            detector_version=DETECTOR_VERSION,
            track_id=ft_track.db_track_id,
            team_id=ft_track.team_id,
        )
    stage = "trajectory"
    gap_ratio = 0.0
    found = _find_shooter(players, attribution_trajectory, window_start, visit_start_t)
    match_t = found[4] if found is not None else None
    shooter = found[:4] if found is not None else None
    if shooter is None:
        stage = "nearest"
        first_t = traj_window[0][0]
        nearest = _nearest_shooter(players, attribution_trajectory, first_t, first_t + NEAREST_RELEASE_WINDOW_S)
        if nearest is not None:
            track_n, times_n, boxes_n, box_n, match_t, gap, box_size = nearest
            shooter = (track_n, times_n, boxes_n, box_n)
            gap_ratio = gap / max(1.0, box_size)
    if shooter is None:
        stage = "global"
        found = _find_shooter(players, all_samples, window_start, visit_start_t)
        if found is None:
            return None
        shooter = found[:4]
        match_t = found[4]
    track, times, boxes, box = shooter
    if stage == "global":
        release = _release_time(times, boxes, all_samples, window_start, visit_start_t)
        if release is None:
            release = _release_time(times, boxes, attribution_trajectory, window_start, visit_start_t)
    else:
        release = _release_time(times, boxes, attribution_trajectory, window_start, visit_start_t)
        if release is None:
            anchor = match_t if match_t is not None else traj_window[0][0]
            end = min(visit_start_t, anchor + NEAREST_RELEASE_WINDOW_S)
            release = _release_time(times, boxes, all_samples, window_start, end)
    if release is None:
        shooter_clear = False
        release_t = traj_window[0][0]
    else:
        shooter_clear = True
        release_t = release

    grounded = _grounded_foot_box(times, boxes, release_t)
    if grounded is None:
        return None
    foot_u = box_center(grounded)[0]
    foot_v = grounded[3]
    try:
        x, y = calibration.project(homography, foot_u, foot_v)
    except Invalid:
        return None
    length, width = COURT_STANDARDS[ctx.court_standard]
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    if not (0.0 <= x <= length and 0.0 <= y <= width):
        # Tail-recovered attribution must be an on-court player; sideline spectators are not shooters.
        if extrapolated:
            return None
        if not (-0.8 <= x <= length + 0.8 and -0.8 <= y <= width + 0.8):
            return None
        x = min(max(x, 0.0), length)
        y = min(max(y, 0.0), width)
        if geometry.is_three_point(ctx.court_standard, hoop.court_x, hoop.court_y, x, y):
            return None

    confidence = 0.80
    if made:
        confidence += 0.12
    elif clean:
        confidence += 0.08
    if shooter_clear:
        confidence += 0.08
    elif stage == "trajectory":
        confidence += 0.06
    elif stage == "nearest" and gap_ratio <= NEAREST_GAP_RATIO_LIMIT:
        confidence += 0.06
    if len(trajectory) >= 4:
        confidence += 0.04
    weak_attribution = (
        stage == "global"
        or (stage == "nearest" and gap_ratio > NEAREST_GAP_RATIO_LIMIT)
        or (not shooter_clear and math.hypot(x - hoop.court_x, y - hoop.court_y) > MAX_PLAUSIBLE_SHOT_DISTANCE_M)
    )
    ceiling = WEAK_ATTRIBUTION_CONFIDENCE_CAP if weak_attribution or extrapolated else 0.98
    confidence = round(min(ceiling, confidence), 2)
    end_t = cross_t if cross_t is not None else visit_last_t
    if not all(math.isfinite(val) for val in (x, y, release_t, end_t, confidence)):
        return None
    ft_y = width / 2.0
    is_free_throw = min(math.hypot(x - 5.8, y - ft_y), math.hypot(x - (length - 5.8), y - ft_y)) <= 0.65
    if is_free_throw:
        event_type = "free_throw"
        payload: dict = {"made": made}
    else:
        event_type = "shot"
        points = 3 if geometry.is_three_point(ctx.court_standard, hoop.court_x, hoop.court_y, x, y) else 2
        payload = {"made": made, "points": points, "x": float(x), "y": float(y)}
    return DetectedEvent(
        type=event_type,
        start_s=release_t,
        end_s=end_t if end_t > release_t else None,
        payload=payload,
        confidence=confidence,
        detector=DETECTOR_NAME,
        detector_version=DETECTOR_VERSION,
        track_id=track.db_track_id,
        team_id=track.team_id,
    )


def _better_kept(event: DetectedEvent, previous: DetectedEvent) -> bool:
    return (event.payload["made"], event.confidence) > (previous.payload["made"], previous.confidence)


def _better_merged(event: DetectedEvent, previous: DetectedEvent) -> bool:
    return (event.payload.get("made", False), event.confidence) > (
        previous.payload.get("made", False),
        previous.confidence,
    )


def _same_merged_call(event: DetectedEvent, previous: DetectedEvent) -> bool:
    if event.track_id is not None and event.track_id == previous.track_id:
        return True
    if event.type != previous.type or event.type != "shot":
        return False
    coords = (event.payload.get("x"), event.payload.get("y"), previous.payload.get("x"), previous.payload.get("y"))
    if not all(isinstance(val, (int, float)) for val in coords):
        return False
    return (
        math.hypot(cast(float, coords[0]) - cast(float, coords[2]), cast(float, coords[1]) - cast(float, coords[3]))
        <= 0.5
    )


def _dedupe_candidates_slow(candidates: list[tuple[str, float, DetectedEvent]]) -> list[DetectedEvent]:
    kept: list[tuple[str, float, DetectedEvent]] = []
    for side, visit_start, event in sorted(candidates, key=lambda item: item[1]):
        for index, (_kept_side, kept_start, kept_event) in enumerate(kept):
            if abs(visit_start - kept_start) < COOLDOWN_S:
                if _better_kept(event, kept_event):
                    kept[index] = (side, visit_start, event)
                break
        else:
            kept.append((side, visit_start, event))
    merged: list[tuple[str, float, DetectedEvent]] = []
    for side, visit_start, event in kept:
        for index, (prev_side, prev_start, prev_event) in enumerate(merged):
            if (
                prev_side == side
                and not (visit_start - prev_start > DUPLICATE_MERGE_WINDOW_S)
                and _same_merged_call(event, prev_event)
            ):
                if _better_merged(event, prev_event):
                    merged[index] = (side, visit_start, event)
                break
        else:
            merged.append((side, visit_start, event))
    return [event for _side, _visit_start, event in merged]


def _dedupe_candidates(candidates: list[tuple[str, float, DetectedEvent]]) -> list[DetectedEvent]:
    # Python's sort is not ordered across NaNs, so keep the reference path for that edge case.
    if any(math.isnan(visit_start) for _side, visit_start, _event in candidates):
        return _dedupe_candidates_slow(candidates)
    kept: list[tuple[str, float, DetectedEvent]] = []
    # Candidates arrive sorted, so each newly kept entry starts at least COOLDOWN_S after the previous
    # kept entry and only the last kept entry can still match a future visit.
    for side, visit_start, event in sorted(candidates, key=lambda item: item[1]):
        if kept and abs(visit_start - kept[-1][1]) < COOLDOWN_S:
            if _better_kept(event, kept[-1][2]):
                kept[-1] = (side, visit_start, event)
            continue
        kept.append((side, visit_start, event))
    merged: list[tuple[str, float, DetectedEvent]] = []
    active: list[int] = []
    for side, visit_start, event in kept:
        # kept entries are at least COOLDOWN_S apart, so only a few merged entries fall in the merge window.
        active = [index for index in active if not (visit_start - merged[index][1] > DUPLICATE_MERGE_WINDOW_S)]
        for index in active:
            prev_side, _prev_start, prev_event = merged[index]
            if prev_side != side:
                continue
            if _same_merged_call(event, prev_event):
                if _better_merged(event, prev_event):
                    merged[index] = (side, visit_start, event)
                break
        else:
            merged.append((side, visit_start, event))
            active.append(len(merged) - 1)
    return [event for _side, _visit_start, event in merged]


def detect(
    ctx: DetectorContext,
    *,
    ball_samples: list[tuple[float, float, float]] | None = None,
    players: Players | None = None,
) -> list[DetectedEvent]:
    if not isinstance(ctx.calibration, dict):
        return []
    views = _calibration_views(ctx.calibration, ctx.court_standard, ctx.width, ctx.height)
    if not views:
        return []
    min_size = MIN_BALL_MEDIAN_SIZE_PX * ctx.width / BALL_SIZE_REFERENCE_WIDTH
    if ball_samples is None:
        ball_samples = geometry.ball_positions(ctx.tracks)
    prepared = ball_samples if isinstance(ball_samples, geometry.BallSamples) else geometry._ball_data(ctx.tracks)
    trajectories = prepared.trajectories
    trajectory_bounds = prepared.trajectory_bounds
    sample_sizes = prepared.sample_sizes
    if not trajectories:
        return []
    all_samples = ball_samples
    # For only one or two views, scanning trajectories as before is cheaper than building an index.
    use_view_index = len(views) > 2
    trajectory_tails: list[tuple[float, float] | None] = []
    trajectory_spans: list[tuple[float, float] | None] = []
    isfinite = math.isfinite
    for trajectory, _median_size in trajectories:
        if len(trajectory) < 3:
            trajectory_tails.append(None)
        else:
            (t0, _x0, _y0), (t1, _x1, _y1), (t2, x2, y2) = trajectory[-3:]
            gap_a = t1 - t0
            gap_b = t2 - t1
            if (
                0.02 <= gap_a <= FREE_THROW_TAIL_MAX_SAMPLE_GAP_S
                and 0.02 <= gap_b <= FREE_THROW_TAIL_MAX_SAMPLE_GAP_S
                and abs(gap_a - gap_b) <= FREE_THROW_TAIL_GAP_TOLERANCE * max(gap_a, gap_b)
            ):
                trajectory_tails.append((x2, y2))
            else:
                trajectory_tails.append(None)
        if not use_view_index:
            continue
        # A non-finite time (or empty track) stays unindexed so comparisons keep their original meaning.
        if not trajectory or not isfinite(trajectory[0][0]):
            trajectory_spans.append(None)
            continue
        min_t = trajectory[0][0]
        max_t = min_t
        finite = True
        for sample in trajectory:
            t = sample[0]
            if not isfinite(t):
                finite = False
                break
            if t < min_t:
                min_t = t
            elif t > max_t:
                max_t = t
        trajectory_spans.append((min_t, max_t) if finite else None)

    bucket_s = 1.0
    max_buckets = 256
    buckets: dict[int, list[int]] = {}
    wide: list[int] = []
    unindexed: list[int] = []
    floor = math.floor
    if use_view_index:
        for trajectory_index, (trajectory_samples, _median_size) in enumerate(trajectories):
            if not trajectory_samples:
                continue
            span = trajectory_spans[trajectory_index]
            if span is None:
                unindexed.append(trajectory_index)
                continue
            min_t, max_t = span
            end_t = max_t + FREE_THROW_TAIL_MAX_PREDICTION_S
            if not isfinite(end_t):
                wide.append(trajectory_index)
                continue
            start_key = floor(min_t / bucket_s)
            end_key = floor(end_t / bucket_s)
            if end_key - start_key > max_buckets:
                wide.append(trajectory_index)
                continue
            for key in range(start_key, end_key + 1):
                bucket = buckets.get(key)
                if bucket is None:
                    buckets[key] = [trajectory_index]
                else:
                    bucket.append(trajectory_index)
    max_bucket = max(buckets, default=0)
    full_scan_limit = max_buckets * 4

    def view_trajectory_indices(view_start: float, view_end: float | None) -> list[int] | range:
        if not use_view_index:
            return range(len(trajectories))
        start_key = floor(view_start / bucket_s)
        if view_end is None:
            end_key = max_bucket if max_bucket > start_key else start_key
        else:
            end_key = floor(view_end / bucket_s)
        if end_key < start_key:
            end_key = start_key
        if end_key - start_key > full_scan_limit:
            return range(len(trajectories))
        indexed: set[int] = set(unindexed)
        for key in range(start_key, end_key + 1):
            bucket = buckets.get(key)
            if bucket:
                indexed.update(bucket)
        indexed.update(wide)
        candidates: list[int] = []
        for index in sorted(indexed):
            span = trajectory_spans[index]
            if span is not None:
                min_t, max_t = span
                if view_end is not None and not (min_t < view_end):
                    continue
                if not (max_t + FREE_THROW_TAIL_MAX_PREDICTION_S >= view_start):
                    continue
            candidates.append(index)
        return candidates

    if players is None:
        players = geometry.player_timelines(ctx.tracks)

    candidates: list[tuple[str, float, DetectedEvent]] = []
    hypot = math.hypot
    for homography, hoops, view_start, view_end in views:
        view_trajectories = view_trajectory_indices(view_start, view_end)
        for hoop in hoops:
            min_hoop_size = max(min_size, hoop.ball_diameter_px * MIN_BALL_SIZE_HOOP_FRACTION)
            radius = VISIT_RADIUS_FACTOR * hoop.radius_px
            bound_margin = 1e-9 * max(1.0, abs(hoop.u), abs(hoop.v), radius)
            for trajectory_index in view_trajectories:
                trajectory, median_size = trajectories[trajectory_index]
                if median_size < min_hoop_size:
                    continue
                n = len(trajectory)
                saw_visit = False
                min_x, max_x, min_y, max_y = trajectory_bounds[trajectory_index]
                if not (
                    max_x < hoop.u - radius - bound_margin
                    or min_x > hoop.u + radius + bound_margin
                    or max_y < hoop.v - radius - bound_margin
                    or min_y > hoop.v + radius + bound_margin
                ):
                    i = 0
                    while i < n:
                        _t, cx, cy = trajectory[i]
                        if hypot(cx - hoop.u, cy - hoop.v) > radius:
                            i += 1
                            continue
                        saw_visit = True
                        first = i
                        while i < n:
                            _ti, cxi, cyi = trajectory[i]
                            if hypot(cxi - hoop.u, cyi - hoop.v) > radius:
                                break
                            i += 1
                        last = i - 1
                        visit_start = trajectory[first][0]
                        if visit_start < view_start or (view_end is not None and visit_start >= view_end):
                            continue
                        event = _process_visit(
                            ctx, hoop, homography, players, trajectory, all_samples, first, last, sample_sizes
                        )
                        if event is not None:
                            candidates.append((hoop.side, visit_start, event))
                if not saw_visit:
                    tail_point = trajectory_tails[trajectory_index]
                    if tail_point is None:
                        continue
                    x2, y2 = tail_point
                    distance = hypot(hoop.u - x2, hoop.v - y2)
                    if not (radius < distance <= FREE_THROW_TAIL_APPROACH_RADIUS_FACTOR * hoop.radius_px):
                        continue
                    tail = _extrapolate_tail(trajectory, hoop, view_start, view_end)
                    if tail is None:
                        continue
                    recovered = _recover_free_throw_tail(
                        ctx, hoop, homography, players, trajectory, view_start, view_end, tail=tail
                    )
                    if recovered is not None:
                        candidates.append((hoop.side, recovered.start_s, recovered))
                        continue
                    extension, first_ext, last_ext, _enter_t = tail
                    extended = [*trajectory, *extension]
                    extended_sizes = {sample: sample_sizes.get(sample, 0.0) for sample in extended}
                    for sample in extension:
                        extended_sizes[sample] = max(median_size, hoop.ball_diameter_px)
                    first_idx = len(trajectory) + first_ext
                    last_idx = len(trajectory) + last_ext
                    event = _process_visit(
                        ctx,
                        hoop,
                        homography,
                        players,
                        extended,
                        all_samples,
                        first_idx,
                        last_idx,
                        extended_sizes,
                        extrapolated=True,
                        attribution_length=len(trajectory),
                    )
                    if event is not None:
                        candidates.append((hoop.side, event.start_s, event))

    return _dedupe_candidates(candidates)
