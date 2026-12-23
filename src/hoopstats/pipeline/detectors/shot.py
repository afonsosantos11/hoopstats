import math

from hoopstats import calibration
from hoopstats.errors import Invalid
from hoopstats.games import COURT_STANDARDS
from hoopstats.pipeline import geometry
from hoopstats.pipeline.detectors.base import DetectedEvent, DetectorContext
from hoopstats.pipeline.geometry import box_center, point_in_box
from hoopstats.pipeline.tracking import ArtifactTrack

DETECTOR_NAME = "trajectory-shot"
DETECTOR_VERSION = "1"

VISIT_RADIUS_FACTOR = 4.5
CLEAN_RADIUS_FACTOR = 0.6
CLEAN_MISS_RADIUS_FACTOR = 1.5
COOLDOWN_S = 1.0
POSSESSION_WINDOW_S = 3.0
EXPANDED_BOX_MARGIN = 0.2
NEAREST_RELEASE_WINDOW_S = 0.3
MIN_BALL_MEDIAN_SIZE_PX = 4.0
BALL_SIZE_REFERENCE_WIDTH = 1920.0
OUT_OF_COURT_MARGIN_M = 3.0
# Projected hoop coordinates carry sub-pixel float noise; keep an exact-center crossing a crossing.
CROSSING_EPS_PX = 1e-6

Box = tuple[float, float, float, float, float]
Player = tuple[ArtifactTrack, list[float], list[Box]]


def _window_samples(
    ball_samples: list[tuple[float, float, float]], start_s: float, end_s: float
) -> list[tuple[float, float, float]]:
    return [sample for sample in ball_samples if start_s <= sample[0] <= end_s]


def _active_players(players: list[Player], start_s: float, end_s: float) -> list[Player]:
    return [player for player in players if player[1] and player[1][0] <= end_s and player[1][-1] >= start_s]


def _find_shooter(
    players: list[Player],
    ball_samples: list[tuple[float, float, float]],
    start_s: float,
    end_s: float,
) -> tuple[ArtifactTrack, list[float], list[Box], tuple[float, float, float, float]] | None:
    window = _window_samples(ball_samples, start_s, end_s)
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
    return best[1], best[2], best[3], best[4]


def _nearest_shooter(
    players: list[Player],
    ball_samples: list[tuple[float, float, float]],
    start_s: float,
    end_s: float,
) -> tuple[ArtifactTrack, list[float], list[Box], tuple[float, float, float, float], float] | None:
    window = _window_samples(ball_samples, start_s, end_s)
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
                best = (dist, (track, times, boxes, box, t))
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
    for t, cx, cy in _window_samples(ball_samples, start_s, end_s):
        box = geometry.box_at(times, boxes, t)
        if box is not None and point_in_box((cx, cy), box):
            latest = t
    return latest


def _process_visit(
    ctx: DetectorContext,
    hoop: geometry.HoopROI,
    homography: list[list[float]],
    players: list[Player],
    trajectory: list[tuple[float, float, float]],
    all_samples: list[tuple[float, float, float]],
    first: int,
    last: int,
) -> DetectedEvent | None:
    visit_start_t = trajectory[first][0]
    visit_last_t = trajectory[last][0]

    made = False
    cross_cx = None
    cross_t = None
    range_end = min(last, len(trajectory) - 2)
    for k in range(max(0, first - 1), range_end + 1):
        t_k, cx_k, cy_k = trajectory[k]
        _t_next, cx_next, cy_next = trajectory[k + 1]
        if cy_k <= hoop.v + CROSSING_EPS_PX and cy_next > hoop.v + CROSSING_EPS_PX:
            frac = (hoop.v - cy_k) / (cy_next - cy_k) if cy_next != cy_k else 0.0
            crossing_cx = cx_k + frac * (cx_next - cx_k)
            if abs(crossing_cx - hoop.u) <= hoop.radius_px:
                made = True
                cross_cx = crossing_cx
                cross_t = t_k
                break

    if first > 0:
        prev_t, _prev_cx, prev_cy = trajectory[first - 1]
        if visit_start_t - prev_t > 1.0 or (not made and prev_cy >= hoop.v):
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
    shooter = _find_shooter(players, trajectory, window_start, visit_start_t)
    release_pool = trajectory
    if shooter is None:
        shooter = _find_shooter(players, all_samples, window_start, visit_start_t)
        release_pool = all_samples
    fallback_release: float | None = None
    if shooter is None:
        earliest = _earliest_sample(trajectory, window_start, visit_start_t)
        if earliest is not None:
            nearest = _nearest_shooter(players, trajectory, earliest, earliest + NEAREST_RELEASE_WINDOW_S)
            if nearest is not None:
                shooter = nearest[:4]
                fallback_release = nearest[4]
    if shooter is None:
        return None
    track, times, boxes, box = shooter
    if fallback_release is not None:
        shooter_clear = False
        release_t = fallback_release
    else:
        release = _release_time(times, boxes, release_pool, window_start, visit_start_t)
        if release is None and release_pool is not trajectory:
            release = _release_time(times, boxes, trajectory, window_start, visit_start_t)
        if release is None:
            shooter_clear = False
            release_t = visit_start_t
        else:
            shooter_clear = True
            release_t = release

    foot_u = box_center(box)[0]
    foot_v = box[3]
    try:
        x, y = calibration.project(homography, foot_u, foot_v)
    except Invalid:
        return None
    length, width = COURT_STANDARDS[ctx.court_standard]
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    # Airborne shooter boxes can project slightly beyond the baseline; clamp only small overshoots.
    if not (-OUT_OF_COURT_MARGIN_M <= x <= length + OUT_OF_COURT_MARGIN_M):
        return None
    if not (-OUT_OF_COURT_MARGIN_M <= y <= width + OUT_OF_COURT_MARGIN_M):
        return None
    x = min(max(x, 0.0), length)
    y = min(max(y, 0.0), width)

    points = 3 if geometry.is_three_point(ctx.court_standard, hoop.court_x, hoop.court_y, x, y) else 2
    confidence = round(min(0.98, 0.6 + (0.2 if shooter_clear else 0.0) + (0.2 if clean else 0.0)), 2)
    end_t = cross_t if cross_t is not None else visit_last_t
    if not all(math.isfinite(val) for val in (x, y, release_t, end_t, confidence)):
        return None
    return DetectedEvent(
        type="shot",
        start_s=release_t,
        end_s=end_t if end_t > release_t else None,
        payload={"made": made, "points": points, "x": float(x), "y": float(y)},
        confidence=confidence,
        detector=DETECTOR_NAME,
        detector_version=DETECTOR_VERSION,
        track_id=track.db_track_id,
        team_id=track.team_id,
    )


def detect(ctx: DetectorContext) -> list[DetectedEvent]:
    if not isinstance(ctx.calibration, dict):
        return []
    homography = ctx.calibration.get("homography")
    if not homography:
        return []
    try:
        hoops = geometry.project_hoops(homography, ctx.court_standard, ctx.width, ctx.height)
    except Invalid:
        return []
    if not hoops:
        return []
    valid_from = ctx.calibration.get("valid_from_s")
    if isinstance(valid_from, bool) or not isinstance(valid_from, (int, float)) or not math.isfinite(valid_from):
        valid_from = None
    min_size = MIN_BALL_MEDIAN_SIZE_PX * ctx.width / BALL_SIZE_REFERENCE_WIDTH
    trajectories = geometry.ball_tracks(ctx.tracks, min_median_size=min_size)
    if not trajectories:
        return []
    all_samples = geometry.ball_positions(ctx.tracks)

    players = []
    for track in ctx.tracks:
        if track.kind != "player" or not track.boxes:
            continue
        boxes = sorted(track.boxes, key=lambda b: b[0])
        players.append((track, [b[0] for b in boxes], boxes))

    candidates: list[tuple[str, float, DetectedEvent]] = []
    for hoop in hoops:
        for trajectory in trajectories:
            i = 0
            n = len(trajectory)
            while i < n:
                _t, cx, cy = trajectory[i]
                if math.hypot(cx - hoop.u, cy - hoop.v) > VISIT_RADIUS_FACTOR * hoop.radius_px:
                    i += 1
                    continue
                first = i
                while i < n:
                    _ti, cxi, cyi = trajectory[i]
                    if math.hypot(cxi - hoop.u, cyi - hoop.v) > VISIT_RADIUS_FACTOR * hoop.radius_px:
                        break
                    i += 1
                last = i - 1
                visit_start = trajectory[first][0]
                if valid_from is not None and visit_start < valid_from:
                    continue
                event = _process_visit(ctx, hoop, homography, players, trajectory, all_samples, first, last)
                if event is not None:
                    candidates.append((hoop.side, visit_start, event))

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
    return [event for _side, _visit_start, event in kept]
