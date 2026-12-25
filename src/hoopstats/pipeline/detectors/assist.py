import math
from bisect import bisect_left

from hoopstats.pipeline import geometry
from hoopstats.pipeline.detectors.base import DetectedEvent, DetectorContext

DETECTOR_NAME = "possession-assist"
DETECTOR_VERSION = "1"

LOOKBACK_S = 5.0
SHOT_POSSESSION_WINDOW_S = 2.0
EXPANDED_BOX_MARGIN = 0.6

TrackedBox = tuple[float, float, float, float, float]
Players = list[geometry.PlayerTimeline] | geometry.PlayerTimelines


def detect(
    ctx: DetectorContext,
    shots: list[DetectedEvent],
    *,
    ball_samples: list[tuple[float, float, float]] | None = None,
    players: Players | None = None,
) -> list[DetectedEvent]:
    if ball_samples is None:
        ball_samples = geometry.ball_positions(ctx.tracks)
    if len(ball_samples) < 2:
        return []

    if players is None:
        players = geometry.player_timelines(ctx.tracks)
    indexed_players = players if isinstance(players, geometry.PlayerTimelines) else None
    player_by_id = (
        None
        if indexed_players is not None
        else {track.db_track_id: (track, times, boxes) for track, times, boxes in players}
    )

    events: list[DetectedEvent] = []
    tolerance = geometry.BOX_TIME_TOLERANCE_S
    margin = EXPANDED_BOX_MARGIN
    for shot in shots:
        if shot.type != "shot" or shot.payload.get("made") is not True or shot.track_id is None:
            continue
        if indexed_players is not None:
            shooter = indexed_players.by_id(shot.track_id)
        else:
            assert player_by_id is not None
            shooter = player_by_id.get(shot.track_id)
        if shooter is None:
            continue
        _shooter_track, shooter_times, shooter_boxes = shooter
        lookback_start = shot.start_s - LOOKBACK_S
        possession_start = shot.start_s - SHOT_POSSESSION_WINDOW_S

        window = geometry.window_samples(ball_samples, lookback_start, shot.start_s)
        shooter_count = len(shooter_boxes)
        shooter_hits = []
        for t, cx, cy in window:
            idx = bisect_left(shooter_times, t)
            best_dt = math.inf
            found = False
            if idx > 0 and idx - 1 < shooter_count:
                dt = t - shooter_times[idx - 1]
                if dt <= tolerance and dt < best_dt:
                    x0, y0, x1, y1 = shooter_boxes[idx - 1][1:]
                    best_dt = dt
                    found = True
            if idx < shooter_count:
                dt = shooter_times[idx] - t
                if dt <= tolerance and dt < best_dt:
                    x0, y0, x1, y1 = shooter_boxes[idx][1:]
                    found = True
            if not found:
                continue
            mx = (x1 - x0) * margin
            my = (y1 - y0) * margin
            if x0 - mx <= cx <= x1 + mx and y0 - my <= cy <= y1 + my:
                shooter_hits.append(t)
        candidates = indexed_players.active(lookback_start, shot.start_s) if indexed_players is not None else players
        best = None
        for track, times, boxes in candidates:
            if track.team_id is None or track.team_id != shot.team_id:
                continue
            if track.db_track_id == shot.track_id:
                continue
            if not times or times[0] > shot.start_s or times[-1] < lookback_start:
                continue
            t_m = None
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
                if not found:
                    continue
                mx = (x1 - x0) * margin
                my = (y1 - y0) * margin
                if x0 - mx <= cx <= x1 + mx and y0 - my <= cy <= y1 + my:
                    if t_m is None or t > t_m:
                        t_m = t
            if t_m is None:
                continue
            received_t = None
            for t in shooter_hits:
                if not (t_m < t <= shot.start_s and t >= possession_start):
                    continue
                received_t = t
                break
            if received_t is not None and (best is None or t_m > best[0]):
                best = (t_m, track, received_t)

        if best is None:
            continue
        t_m, teammate, received_t = best
        recent_holder = 1.0 if shot.start_s - t_m <= SHOT_POSSESSION_WINDOW_S else 0.0
        recent_receive = 1.0 if shot.start_s - received_t <= 1.0 else 0.0
        confidence = round(min(0.95, 0.78 + 0.10 * recent_holder + 0.07 * recent_receive), 2)
        events.append(
            DetectedEvent(
                type="assist",
                start_s=shot.start_s,
                payload={},
                confidence=confidence,
                detector=DETECTOR_NAME,
                detector_version=DETECTOR_VERSION,
                track_id=teammate.db_track_id,
                team_id=teammate.team_id,
                related=shot,
            )
        )
    return events
