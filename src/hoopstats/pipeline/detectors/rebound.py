import math
from bisect import bisect_left

from hoopstats.pipeline import geometry
from hoopstats.pipeline.detectors.base import DetectedEvent, DetectorContext

DETECTOR_NAME = "possession-rebound"
DETECTOR_VERSION = "1"

WINDOW_S = 4.0
MIN_SAMPLES = 2
EXPANDED_BOX_MARGIN = 0.2
NEAREST_MAX_GAP_RATIO = 0.2
Players = list[geometry.PlayerTimeline] | geometry.PlayerTimelines


def _nearest_gain(players: Players, window: list[tuple[float, float, float]]):
    if not window:
        return None
    lo = min(t for t, _cx, _cy in window)
    hi = max(t for t, _cx, _cy in window)
    if isinstance(players, geometry.PlayerTimelines):
        candidates = players.active(lo, hi)
    else:
        candidates = [player for player in players if player[1] and player[1][0] <= hi and player[1][-1] >= lo]
    best = None
    tolerance = geometry.BOX_TIME_TOLERANCE_S
    hypot = math.hypot
    for t, cx, cy in window:
        for track, times, boxes in candidates:
            if not times or times[0] > t or times[-1] < t:
                continue
            idx = bisect_left(times, t)
            count = len(boxes)
            best_dt = math.inf
            found = False
            if idx > 0 and idx - 1 < count:
                dt = t - times[idx - 1]
                if dt <= tolerance and dt < best_dt:
                    x0, y0, x1, y1 = boxes[idx - 1][1:]
                    best_dt = dt
                    found = True
            if idx < count:
                dt = times[idx] - t
                if dt <= tolerance and dt < best_dt:
                    x0, y0, x1, y1 = boxes[idx][1:]
                    found = True
            if not found:
                continue
            gap = hypot(max(x0 - cx, 0.0, cx - x1), max(y0 - cy, 0.0, cy - y1))
            size = min(x1 - x0, y1 - y0)
            if gap <= 0.0 or gap > NEAREST_MAX_GAP_RATIO * size:
                continue
            gap_ratio = gap / max(1.0, size)
            if best is None or (t, gap) < (best[0], best[1]):
                best = (t, gap, track, gap_ratio)
    if best is None:
        return None
    return best[0], best[2], best[3]


def detect(
    ctx: DetectorContext,
    shots: list[DetectedEvent],
    *,
    ball_samples: list[tuple[float, float, float]] | None = None,
    players: Players | None = None,
) -> list[DetectedEvent]:
    if ball_samples is None:
        ball_samples = geometry.ball_positions(ctx.tracks)
    if not ball_samples:
        return []

    if players is None:
        players = geometry.player_timelines(ctx.tracks)

    events: list[DetectedEvent] = []
    tolerance = geometry.BOX_TIME_TOLERANCE_S
    margin = EXPANDED_BOX_MARGIN
    for shot in shots:
        if shot.type != "shot" or shot.payload.get("made") is not False:
            continue
        # The ball is not available for a rebound until it reaches the rim.
        window_start = shot.end_s if shot.end_s is not None else shot.start_s
        window_end = window_start + WINDOW_S
        window = geometry.window_samples(ball_samples, window_start, window_end, include_start=False)
        if len(window) < MIN_SAMPLES:
            continue
        if isinstance(players, geometry.PlayerTimelines):
            active_players = players.active(window_start, window_end)
        else:
            active_players = [p for p in players if p[1] and p[1][0] <= window_end and p[1][-1] >= window_start]
        best = None
        for track, times, boxes in active_players:
            run_start = None
            run_length = 0
            gain_t = None
            count = len(boxes)
            for t, cx, cy in window:
                idx = bisect_left(times, t)
                best_dt = math.inf
                found = False
                if idx > 0 and idx - 1 < count:
                    dt = t - times[idx - 1]
                    if dt <= tolerance and dt < best_dt:
                        x0, y0, x1, y1 = boxes[idx - 1][1:]
                        best_dt = dt
                        found = True
                if idx < count:
                    dt = times[idx] - t
                    if dt <= tolerance and dt < best_dt:
                        x0, y0, x1, y1 = boxes[idx][1:]
                        found = True
                if found:
                    mx = (x1 - x0) * margin
                    my = (y1 - y0) * margin
                    inside = x0 - mx <= cx <= x1 + mx and y0 - my <= cy <= y1 + my
                else:
                    inside = False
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
                best = (gain_t, track)
        if best is None:
            fallback = _nearest_gain(active_players, window)
            if fallback is None:
                continue
            gain_t, player, gap_ratio = fallback
            delay = max(0.0, gain_t - window_start)
            confidence = round(
                min(0.95, 0.74 + 0.14 * (1.0 - min(1.0, gap_ratio)) + 0.06 * max(0.0, 1.0 - delay / WINDOW_S)), 2
            )
        else:
            gain_t, player = best
            delay = max(0.0, gain_t - window_start)
            confidence = round(min(0.96, 0.88 + 0.07 * max(0.0, 1.0 - delay / WINDOW_S)), 2)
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
