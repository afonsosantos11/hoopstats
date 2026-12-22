import bisect

from hoopstats.pipeline import geometry
from hoopstats.pipeline.detectors.base import DetectedEvent, DetectorContext
from hoopstats.pipeline.geometry import point_in_box

DETECTOR_NAME = "possession-assist"
DETECTOR_VERSION = "1"

LOOKBACK_S = 5.0
SHOT_POSSESSION_WINDOW_S = 2.0
EXPANDED_BOX_MARGIN = 0.2
BOX_TIME_TOLERANCE_S = 0.05

Box = tuple[float, float, float, float]
TrackedBox = tuple[float, float, float, float, float]


def _sort_track(track) -> tuple[list[float], list[TrackedBox]]:
    boxes = sorted(track.boxes, key=lambda b: b[0])
    return [b[0] for b in boxes], boxes


def _box_at(times: list[float], boxes: list[TrackedBox], t: float) -> Box | None:
    idx = bisect.bisect_left(times, t)
    best: Box | None = None
    best_dt = None
    for j in (idx - 1, idx):
        if 0 <= j < len(boxes):
            dt = abs(times[j] - t)
            if dt <= BOX_TIME_TOLERANCE_S and (best_dt is None or dt < best_dt):
                best = boxes[j][1:]
                best_dt = dt
    return best


def detect(ctx: DetectorContext, shots: list[DetectedEvent]) -> list[DetectedEvent]:
    ball_samples = geometry.ball_positions(ctx.tracks)
    if len(ball_samples) < 2:
        return []

    players = []
    player_by_id = {}
    for track in ctx.tracks:
        if track.kind != "player" or not track.boxes:
            continue
        times, boxes = _sort_track(track)
        players.append((track, times, boxes))
        player_by_id[track.db_track_id] = (track, times, boxes)

    events: list[DetectedEvent] = []
    for shot in shots:
        if shot.type != "shot" or shot.payload.get("made") is not True or shot.track_id is None:
            continue
        shooter = player_by_id.get(shot.track_id)
        if shooter is None:
            continue
        _shooter_track, shooter_times, shooter_boxes = shooter
        lookback_start = shot.start_s - LOOKBACK_S
        possession_start = shot.start_s - SHOT_POSSESSION_WINDOW_S

        best = None
        for track, times, boxes in players:
            if track.team_id is None or track.team_id != shot.team_id:
                continue
            if track.db_track_id == shot.track_id:
                continue
            t_m = None
            for t, cx, cy in ball_samples:
                if not lookback_start <= t <= shot.start_s:
                    continue
                box = _box_at(times, boxes, t)
                if box is not None and point_in_box((cx, cy), box, EXPANDED_BOX_MARGIN):
                    if t_m is None or t > t_m:
                        t_m = t
            if t_m is None:
                continue
            received_t = None
            for t, cx, cy in ball_samples:
                if not (t_m < t <= shot.start_s and t >= possession_start):
                    continue
                box = _box_at(shooter_times, shooter_boxes, t)
                if box is not None and point_in_box((cx, cy), box, EXPANDED_BOX_MARGIN):
                    received_t = t
                    break
            if received_t is not None and (best is None or t_m > best[0]):
                best = (t_m, track, received_t)

        if best is None:
            continue
        t_m, teammate, received_t = best
        recent_holder = 1.0 if shot.start_s - t_m <= SHOT_POSSESSION_WINDOW_S else 0.0
        recent_receive = 1.0 if shot.start_s - received_t <= 1.0 else 0.0
        confidence = round(min(0.95, 0.55 + 0.15 * recent_holder + 0.15 * recent_receive), 2)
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
