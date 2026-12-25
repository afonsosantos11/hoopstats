import math

from hoopstats.pipeline import geometry
from hoopstats.pipeline.detectors.base import DetectedEvent, DetectorContext
from hoopstats.pipeline.geometry import point_in_box

DETECTOR_NAME = "possession-rebound"
DETECTOR_VERSION = "1"

WINDOW_S = 4.0
MIN_SAMPLES = 2
EXPANDED_BOX_MARGIN = 0.2
NEAREST_MAX_GAP_RATIO = 0.2


def _nearest_gain(players, window):
    best = None
    for track, times, boxes in players:
        run = 0
        run_start = None
        run_gap = 0.0
        for t, cx, cy in window:
            if not times or times[0] > t or times[-1] < t:
                run = 0
                continue
            box = geometry.box_at(times, boxes, t)
            if box is None:
                run = 0
                continue
            x0, y0, x1, y1 = box
            gap = math.hypot(max(x0 - cx, 0.0, cx - x1), max(y0 - cy, 0.0, cy - y1))
            size = min(x1 - x0, y1 - y0)
            if gap <= 0.0 or gap > NEAREST_MAX_GAP_RATIO * size:
                run = 0
                continue
            if run == 0:
                run_start = t
                run_gap = gap
            run += 1
            if run >= MIN_SAMPLES:
                candidate = (run_start, run_gap, track, run_gap / max(1.0, size))
                if best is None or (candidate[0], candidate[1]) < (best[0], best[1]):
                    best = candidate
    if best is None:
        return None
    return best[0], best[2], best[3]


def detect(
    ctx: DetectorContext,
    shots: list[DetectedEvent],
    *,
    ball_samples: list[tuple[float, float, float]] | None = None,
    players: list[tuple] | None = None,
) -> list[DetectedEvent]:
    if ball_samples is None:
        ball_samples = geometry.ball_positions(ctx.tracks)
    if not ball_samples:
        return []

    if players is None:
        players = geometry.player_timelines(ctx.tracks)

    events: list[DetectedEvent] = []
    for shot in shots:
        if shot.type not in ("shot", "free_throw") or shot.payload.get("made") is not False:
            continue
        # The ball is not available for a rebound until it reaches the rim.
        window_start = shot.end_s if shot.end_s is not None else shot.start_s
        window_end = window_start + WINDOW_S
        window = geometry.window_samples(ball_samples, window_start, window_end, include_start=False)
        if len(window) < MIN_SAMPLES:
            continue
        best = None
        for track, times, boxes in players:
            if not times or times[0] > window_end or times[-1] < window_start:
                continue
            run_start = None
            run_length = 0
            gain_t = None
            for t, cx, cy in window:
                box = geometry.box_at(times, boxes, t)
                inside = box is not None and point_in_box((cx, cy), box, EXPANDED_BOX_MARGIN)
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
            fallback = _nearest_gain(players, window)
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
