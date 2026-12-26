import math
from typing import cast

from hoopstats import calibration
from hoopstats.errors import Invalid
from hoopstats.games import COURT_STANDARDS
from hoopstats.pipeline import geometry
from hoopstats.pipeline.detectors.base import DetectedEvent, DetectorContext
from hoopstats.pipeline.geometry import box_center, point_in_box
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
            try:
                hoops = geometry.project_hoops(homography, court_standard, width, height, hoop_offsets=hoop_offsets)
            except Invalid:
                continue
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
    players: list[Player],
    ball_samples: list[tuple[float, float, float]],
    start_s: float,
    end_s: float,
) -> tuple[ArtifactTrack, list[float], list[Box], tuple[float, float, float, float], float] | None:
    window = geometry.window_samples(ball_samples, start_s, end_s)
    if not window:
        return None
    best = None
    for track, times, boxes in players:
        if not times or times[0] > end_s or times[-1] < start_s:
            continue
        for t, cx, cy in window:
            box = geometry.box_at(times, boxes, t)
            if box is None:
                continue
            if point_in_box((cx, cy), box, EXPANDED_BOX_MARGIN) and (best is None or t > best[0]):
                best = (t, track, times, boxes, box)
    if best is None:
        return None
    return best[1], best[2], best[3], best[4], best[0]


def _nearest_shooter(
    players: list[Player],
    ball_samples: list[tuple[float, float, float]],
    start_s: float,
    end_s: float,
) -> tuple[ArtifactTrack, list[float], list[Box], tuple[float, float, float, float], float, float, float] | None:
    window = geometry.window_samples(ball_samples, start_s, end_s)
    best = None
    for t, cx, cy in window:
        for track, times, boxes in players:
            if not times or times[0] > t or times[-1] < t:
                continue
            box = geometry.box_at(times, boxes, t)
            if box is None:
                continue
            x0, y0, x1, y1 = box
            dx = max(x0 - cx, 0.0, cx - x1)
            dy = max(y0 - cy, 0.0, cy - y1)
            dist = math.hypot(dx, dy)
            if best is None or dist < best[0] or (dist == best[0] and t > best[1][4]):
                best = (dist, (track, times, boxes, box, t, dist, min(x1 - x0, y1 - y0)))
    if best is None:
        return None
    return best[1]


def _release_time(
    times: list[float],
    boxes: list[Box],
    ball_samples: list[tuple[float, float, float]],
    start_s: float,
    end_s: float,
) -> float | None:
    latest = None
    for t, cx, cy in geometry.window_samples(ball_samples, start_s, end_s):
        box = geometry.box_at(times, boxes, t)
        if box is not None and point_in_box((cx, cy), box):
            latest = t
    return latest


def _grounded_foot_box(
    times: list[float], boxes: list[Box], anchor_t: float
) -> tuple[float, float, float, float] | None:
    near = [box for box in boxes if anchor_t - GROUNDED_FOOT_WINDOW_S <= box[0] <= anchor_t + GROUNDED_FOOT_WINDOW_S]
    if near:
        # The lowest box bottom in the image is the closest contact with the floor.
        chosen = max(near, key=lambda box: box[4])
        return (chosen[1], chosen[2], chosen[3], chosen[4])
    return geometry.box_at(times, boxes, anchor_t)


def _free_throw_shooter(
    ctx: DetectorContext,
    homography: list[list[float]],
    players: list[Player],
    visit_start_t: float,
) -> tuple[ArtifactTrack, list[float], list[Box], float, str] | None:
    length, width = COURT_STANDARDS[ctx.court_standard]
    ft_y = width / 2.0
    window_start = visit_start_t - POSSESSION_WINDOW_S
    best: tuple[tuple[float, float], ArtifactTrack, list[float], list[Box], float, str] | None = None
    for track, times, boxes in players:
        if not times or times[0] > visit_start_t + 0.2 or times[-1] < window_start:
            continue
        near: list[tuple[float, float, str]] = []
        for box in boxes:
            t = box[0]
            if not (window_start <= t <= visit_start_t + 0.2):
                continue
            try:
                x, y = calibration.project(homography, (box[1] + box[3]) / 2.0, box[4])
            except Invalid:
                continue
            dl = math.hypot(x - 5.8, y - ft_y)
            dr = math.hypot(x - (length - 5.8), y - ft_y)
            side = "left" if dl < dr else "right"
            distance = min(dl, dr)
            if distance <= FREE_THROW_DWELL_RADIUS_M:
                near.append((t, distance, side))
        if not near:
            continue
        if visit_start_t - near[-1][0] > FREE_THROW_RECENT_S:
            continue
        dwell = near[-1][0] - near[0][0]
        if dwell < FREE_THROW_MIN_DWELL_S:
            continue
        score = (dwell, -min(d for _t, d, _s in near))
        if best is None or score > best[0]:
            best = (score, track, times, boxes, near[-1][0], near[-1][2])
    if best is None:
        return None
    _score, track, times, boxes, last_near, side = best
    return track, times, boxes, last_near, side


def _lane_lineup_count(
    ctx: DetectorContext,
    homography: list[list[float]],
    players: list[Player],
    visit_start_t: float,
    side: str,
) -> int:
    if side == "left":
        x_low, x_high = 0.6, 5.6
    else:
        x_low, x_high = COURT_STANDARDS[ctx.court_standard][0] - 5.6, COURT_STANDARDS[ctx.court_standard][0] - 0.6
    window_start = visit_start_t - FREE_THROW_LANE_WINDOW_S
    window_end = visit_start_t + 0.2
    count = 0
    for _track, times, boxes in players:
        if not times or times[0] > window_end or times[-1] < window_start:
            continue
        points = []
        for box in boxes:
            if not (window_start <= box[0] <= window_end):
                continue
            try:
                x, y = calibration.project(homography, (box[1] + box[3]) / 2.0, box[4])
            except Invalid:
                continue
            points.append((x, y))
        if len(points) < FREE_THROW_LANE_MIN_BOXES:
            continue
        if not all(x_low <= x <= x_high and (4.0 <= y <= 6.0 or 9.0 <= y <= 11.0) for x, y in points):
            continue
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        if math.hypot(max(xs) - min(xs), max(ys) - min(ys)) <= FREE_THROW_LANE_MAX_SPREAD_M:
            count += 1
    return count


def _lane_lineup_ready(
    ctx: DetectorContext,
    homography: list[list[float]],
    players: list[Player],
    visit_start_t: float,
    side: str,
) -> bool:
    return any(
        _lane_lineup_count(ctx, homography, players, visit_start_t - backoff, side) >= FREE_THROW_LANE_MIN_PLAYERS
        for backoff in FREE_THROW_LANE_CHECK_BACKOFFS_S
    )


def _find_possession_shooter(
    players: list[Player],
    trajectory: list[tuple[float, float, float]],
    window_start: float,
    anchor_t: float,
) -> tuple[ArtifactTrack, tuple[float, float, float, float]] | None:
    window = geometry.window_samples(trajectory, window_start, anchor_t)
    if not window:
        return None
    hits: dict[int, tuple[int, float, Player]] = {}
    for t, cx, cy in window:
        for track, times, boxes in players:
            box = geometry.box_at(times, boxes, t)
            if box is None or not point_in_box((cx, cy), box, EXPANDED_BOX_MARGIN):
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
    players: list[Player],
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
    players: list[Player],
    trajectory: list[tuple[float, float, float]],
    view_start: float,
    view_end: float | None,
) -> DetectedEvent | None:
    """Recover a free throw whose ball track ends just short of the rim."""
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
    players: list[Player],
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
    traj_window = geometry.window_samples(attribution_trajectory, window_start, visit_start_t)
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


def detect(
    ctx: DetectorContext,
    *,
    ball_samples: list[tuple[float, float, float]] | None = None,
    players: list[Player] | None = None,
) -> list[DetectedEvent]:
    if not isinstance(ctx.calibration, dict):
        return []
    views = _calibration_views(ctx.calibration, ctx.court_standard, ctx.width, ctx.height)
    if not views:
        return []
    min_size = MIN_BALL_MEDIAN_SIZE_PX * ctx.width / BALL_SIZE_REFERENCE_WIDTH
    trajectories = geometry.ball_trajectories(ctx.tracks, min_median_size=min_size)
    if not trajectories:
        return []
    all_samples = geometry.ball_positions(ctx.tracks) if ball_samples is None else ball_samples
    sample_sizes: dict[tuple[float, float, float], float] = {}
    for track in ctx.tracks:
        if track.kind != "ball" or not track.boxes:
            continue
        for box in track.boxes:
            cx, cy = box_center((box[1], box[2], box[3], box[4]))
            sample_sizes[(float(box[0]), cx, cy)] = max(box[3] - box[1], box[4] - box[2])

    if players is None:
        players = geometry.player_timelines(ctx.tracks)

    candidates: list[tuple[str, float, DetectedEvent]] = []
    for homography, hoops, view_start, view_end in views:
        for hoop in hoops:
            min_hoop_size = max(min_size, hoop.ball_diameter_px * MIN_BALL_SIZE_HOOP_FRACTION)
            for trajectory, median_size in trajectories:
                if median_size < min_hoop_size:
                    continue
                i = 0
                n = len(trajectory)
                saw_visit = False
                while i < n:
                    _t, cx, cy = trajectory[i]
                    if math.hypot(cx - hoop.u, cy - hoop.v) > VISIT_RADIUS_FACTOR * hoop.radius_px:
                        i += 1
                        continue
                    saw_visit = True
                    first = i
                    while i < n:
                        _ti, cxi, cyi = trajectory[i]
                        if math.hypot(cxi - hoop.u, cyi - hoop.v) > VISIT_RADIUS_FACTOR * hoop.radius_px:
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
                    recovered = _recover_free_throw_tail(
                        ctx, hoop, homography, players, trajectory, view_start, view_end
                    )
                    if recovered is not None:
                        candidates.append((hoop.side, recovered.start_s, recovered))
                        continue
                    tail = _extrapolate_tail(trajectory, hoop, view_start, view_end)
                    if tail is None:
                        continue
                    extension, first_ext, last_ext, _enter_t = tail
                    extended = [*trajectory, *extension]
                    extended_sizes = dict(sample_sizes)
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

    kept: list[tuple[str, float, DetectedEvent]] = []
    for side, visit_start, event in sorted(candidates, key=lambda item: item[1]):
        duplicate = None
        for index, (_kept_side, kept_start, _kept_event) in enumerate(kept):
            if abs(visit_start - kept_start) < COOLDOWN_S:
                duplicate = index
                break
        if duplicate is None:
            kept.append((side, visit_start, event))
            continue
        _kept_side, _kept_start, kept_event = kept[duplicate]
        if (event.payload["made"], event.confidence) > (kept_event.payload["made"], kept_event.confidence):
            kept[duplicate] = (side, visit_start, event)
    merged: list[tuple[str, float, DetectedEvent]] = []
    for side, visit_start, event in kept:
        duplicate = None
        for index, (prev_side, prev_start, prev_event) in enumerate(merged):
            if prev_side != side or visit_start - prev_start > DUPLICATE_MERGE_WINDOW_S:
                continue
            same_track = event.track_id is not None and event.track_id == prev_event.track_id
            same_spot = False
            if event.type == prev_event.type == "shot":
                ex, ey = event.payload.get("x"), event.payload.get("y")
                px, py = prev_event.payload.get("x"), prev_event.payload.get("y")
                if all(isinstance(val, (int, float)) for val in (ex, ey, px, py)):
                    same_spot = math.hypot(cast(float, ex) - cast(float, px), cast(float, ey) - cast(float, py)) <= 0.5
            if same_track or same_spot:
                duplicate = index
                break
        if duplicate is None:
            merged.append((side, visit_start, event))
            continue
        prev_event = merged[duplicate][2]
        if (event.payload.get("made", False), event.confidence) > (
            prev_event.payload.get("made", False),
            prev_event.confidence,
        ):
            merged[duplicate] = (side, visit_start, event)
    return [event for _side, _visit_start, event in merged]
