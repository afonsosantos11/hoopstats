import math

from hoopstats import calibration
from hoopstats.errors import Invalid
from hoopstats.games import COURT_STANDARDS
from hoopstats.pipeline import geometry
from hoopstats.pipeline.detectors.base import DetectedEvent, DetectorContext

DETECTOR_NAME = "possession-rebound"
DETECTOR_VERSION = "1"

WINDOW_S = 4.0
MAX_REBOUND_DELAY_S = 2.5
MIN_PARENT_CONFIDENCE = 0.85
MIN_FREE_THROW_PARENT_CONFIDENCE = 0.80
# Release-to-rim flights longer than this are not plausible missed shots to rebound.
MAX_PARENT_MISS_FLIGHT_S = 2.5
MIN_SAMPLES = 2
EXPANDED_BOX_MARGIN = 0.2
NEAREST_MAX_GAP_RATIO = 0.2
MAX_PLAUSIBLE_REBOUND_DISTANCE_M = 10.0
IMPLAUSIBLE_FAST_REBOUND_S = 0.25
IMPLAUSIBLE_FAST_REBOUND_DISTANCE_M = 6.0
COURT_MARGIN_M = 0.8
UNTRUSTED_REBOUND_CONFIDENCE_CAP = 0.74
Players = list[geometry.PlayerTimeline] | geometry.PlayerTimelines


def _group_by_time(window: list[tuple[float, float, float]]) -> list[tuple[float, list[tuple[float, float]]]]:
    grouped: list[tuple[float, list[tuple[float, float]]]] = []
    for t, cx, cy in window:
        if grouped and grouped[-1][0] == t:
            grouped[-1][1].append((cx, cy))
        else:
            grouped.append((t, [(cx, cy)]))
    return grouped


def _nearest_gain(players: Players, window: list[tuple[float, float, float]]):
    if not window:
        return None
    grouped = _group_by_time(window)
    lo = grouped[0][0]
    hi = grouped[-1][0]
    if isinstance(players, geometry.PlayerTimelines):
        candidates = players.active(lo, hi)
    else:
        candidates = [player for player in players if player[1] and player[1][0] <= hi and player[1][-1] >= lo]
    best = None
    hypot = math.hypot
    for track, times, boxes in candidates:
        run = 0
        run_start = 0.0
        run_gap = 0.0
        for t, points in grouped:
            if not times or times[0] > t or times[-1] < t:
                run = 0
                continue
            box = geometry.box_at(times, boxes, t)
            if box is None:
                run = 0
                continue
            x0, y0, x1, y1 = box
            size = min(x1 - x0, y1 - y0)
            best_gap = math.inf
            for cx, cy in points:
                gap = hypot(max(x0 - cx, 0.0, cx - x1), max(y0 - cy, 0.0, cy - y1))
                if 0.0 < gap <= NEAREST_MAX_GAP_RATIO * size and gap < best_gap:
                    best_gap = gap
            if not math.isfinite(best_gap):
                run = 0
                continue
            if run == 0:
                run_start = t
                run_gap = best_gap
            run += 1
            if run >= MIN_SAMPLES:
                candidate = (run_start, run_gap, track, run_gap / max(1.0, size))
                if best is None or (candidate[0], candidate[1]) < (best[0], best[1]):
                    best = candidate
    if best is None:
        return None
    return best[0], best[2], best[3]


def _rebound_location_trustworthy(
    ctx: DetectorContext,
    views: list[tuple[list[list[float]], list[geometry.HoopROI], float, float | None]],
    shot: DetectedEvent,
    player_timeline: geometry.PlayerTimeline,
    gain_t: float,
    delay: float,
) -> bool:
    if not views:
        return not isinstance(ctx.calibration, dict)
    homography = None
    for h, _hoops, start_s, end_s in views:
        if gain_t >= start_s and (end_s is None or gain_t < end_s):
            homography = h
            break
    if homography is None:
        return False
    _track, times, boxes = player_timeline
    box = geometry.box_at(times, boxes, gain_t)
    if box is None:
        return False
    try:
        rx, ry = calibration.project(homography, (box[0] + box[2]) * 0.5, box[3])
    except Invalid:
        return False
    if not (math.isfinite(rx) and math.isfinite(ry)):
        return False
    length, width = COURT_STANDARDS[ctx.court_standard]
    if not (-COURT_MARGIN_M <= rx <= length + COURT_MARGIN_M and -COURT_MARGIN_M <= ry <= width + COURT_MARGIN_M):
        return False
    if shot.type in ("shot", "free_throw"):
        hx, hy = shot.hoop_x, shot.hoop_y
        if not (hx is not None and hy is not None and math.isfinite(hx) and math.isfinite(hy)):
            sx, sy = shot.payload.get("x"), shot.payload.get("y")
            if not (
                isinstance(sx, (int, float))
                and not isinstance(sx, bool)
                and isinstance(sy, (int, float))
                and not isinstance(sy, bool)
                and math.isfinite(sx)
                and math.isfinite(sy)
                and 0.0 <= sx <= length
                and 0.0 <= sy <= width
            ):
                return False
            hoops = geometry.hoop_court_points(ctx.court_standard)
            hx, hy = min(hoops, key=lambda hp: math.hypot(sx - hp[0], sy - hp[1]))
        dist = math.hypot(rx - hx, ry - hy)
        if dist > MAX_PLAUSIBLE_REBOUND_DISTANCE_M:
            return False
        if delay < IMPLAUSIBLE_FAST_REBOUND_S and dist > IMPLAUSIBLE_FAST_REBOUND_DISTANCE_M:
            return False
    return True


def detect(
    ctx: DetectorContext,
    shots: list[DetectedEvent],
    *,
    ball_samples: list[tuple[float, float, float]] | None = None,
    players: Players | None = None,
    views: list[tuple[list[list[float]], list[geometry.HoopROI], float, float | None]] | None = None,
) -> list[DetectedEvent]:
    if ball_samples is None:
        ball_samples = geometry.ball_positions(ctx.tracks)
    samples = ball_samples.all_samples if isinstance(ball_samples, geometry.BallSamples) else ball_samples
    if not samples:
        return []

    if players is None:
        players = geometry.player_timelines(ctx.tracks)

    if views is None:
        views = (
            geometry.calibration_views(ctx.calibration, ctx.court_standard, ctx.width, ctx.height)
            if isinstance(ctx.calibration, dict)
            else []
        )
    events: list[DetectedEvent] = []
    box_at = geometry.box_at
    in_box = geometry.point_in_box
    for shot in shots:
        if shot.type not in ("shot", "free_throw") or shot.payload.get("made") is not False:
            continue
        min_parent = MIN_FREE_THROW_PARENT_CONFIDENCE if shot.type == "free_throw" else MIN_PARENT_CONFIDENCE
        if shot.confidence < min_parent:
            continue
        if shot.end_s is not None and shot.end_s - shot.start_s > MAX_PARENT_MISS_FLIGHT_S:
            continue
        # The ball is not available for a rebound until it reaches the rim.
        window_start = shot.end_s if shot.end_s is not None else shot.start_s
        window_end = window_start + WINDOW_S
        window = geometry.window_samples(samples, window_start, window_end, include_start=False)
        if len(window) < MIN_SAMPLES:
            continue
        grouped = _group_by_time(window)
        if len(grouped) < MIN_SAMPLES:
            continue
        if isinstance(players, geometry.PlayerTimelines):
            active_players = players.active(window_start, window_end)
        else:
            active_players = [p for p in players if p[1] and p[1][0] <= window_end and p[1][-1] >= window_start]
        best = None
        for timeline in active_players:
            track, times, boxes = timeline
            run_start = None
            run_length = 0
            gain_t = None
            for t, points in grouped:
                box = box_at(times, boxes, t)
                inside = box is not None and any(in_box(pt, box, EXPANDED_BOX_MARGIN) for pt in points)
                if inside:
                    if run_length == 0:
                        run_start = t
                    run_length += 1
                    if run_length >= MIN_SAMPLES:
                        gain_t = run_start
                        break
                else:
                    run_length = 0
                    run_start = None
            if gain_t is not None and (best is None or gain_t < best[0]):
                best = (gain_t, timeline)
        if best is None:
            fallback = _nearest_gain(active_players, window)
            if fallback is None:
                continue
            gain_t, player, gap_ratio = fallback
            player_timeline = next((p for p in active_players if p[0] is player), None)
            delay = max(0.0, gain_t - window_start)
            confidence = round(
                min(0.95, 0.74 + 0.14 * (1.0 - min(1.0, gap_ratio)) + 0.06 * max(0.0, 1.0 - delay / WINDOW_S)), 2
            )
        else:
            gain_t, player_timeline = best
            player = player_timeline[0]
            delay = max(0.0, gain_t - window_start)
            confidence = round(min(0.96, 0.88 + 0.07 * max(0.0, 1.0 - delay / WINDOW_S)), 2)
        if delay > MAX_REBOUND_DELAY_S:
            continue
        if player_timeline is None or not _rebound_location_trustworthy(
            ctx, views, shot, player_timeline, gain_t, delay
        ):
            confidence = min(confidence, UNTRUSTED_REBOUND_CONFIDENCE_CAP)
        events.append(
            DetectedEvent(
                type="rebound",
                start_s=float(gain_t),
                payload={},
                confidence=confidence,
                detector=DETECTOR_NAME,
                detector_version=DETECTOR_VERSION,
                track_id=player.db_track_id,
                team_id=player.team_id,
                related=shot,
            )
        )
    return events
