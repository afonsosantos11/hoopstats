import bisect

from hoopstats.pipeline.detectors.base import DetectedEvent, DetectorContext
from hoopstats.pipeline.geometry import box_center, point_in_box

DETECTOR_NAME = "possession-rebound"
DETECTOR_VERSION = "1"

WINDOW_S = 4.0
MIN_SAMPLES = 2
EXPANDED_BOX_MARGIN = 0.2
BOX_TIME_TOLERANCE_S = 0.05


def _box_at(times: list[float], boxes: list[tuple], t: float) -> tuple | None:
    idx = bisect.bisect_left(times, t)
    best = None
    best_dt = None
    for j in (idx - 1, idx):
        if 0 <= j < len(boxes):
            dt = abs(times[j] - t)
            if dt <= BOX_TIME_TOLERANCE_S and (best_dt is None or dt < best_dt):
                best = boxes[j][1:]
                best_dt = dt
    return best


def detect(ctx: DetectorContext, shots: list[DetectedEvent]) -> list[DetectedEvent]:
    ball = next((t for t in ctx.tracks if t.kind == "ball" and t.boxes), None)
    if ball is None:
        return []
    ball_samples = []
    for box in sorted(ball.boxes, key=lambda b: b[0]):
        cx, cy = box_center((box[1], box[2], box[3], box[4]))
        ball_samples.append((float(box[0]), cx, cy))

    players = []
    for track in ctx.tracks:
        if track.kind != "player" or not track.boxes:
            continue
        boxes = sorted(track.boxes, key=lambda b: b[0])
        players.append((track, [b[0] for b in boxes], boxes))

    events: list[DetectedEvent] = []
    for shot in shots:
        if shot.type != "shot" or shot.payload.get("made") is not False:
            continue
        window_start = shot.start_s
        window_end = shot.start_s + WINDOW_S
        best = None
        for track, times, boxes in players:
            run_start = None
            run_length = 0
            gain_t = None
            for t, cx, cy in ball_samples:
                if not (window_start < t <= window_end):
                    continue
                box = _box_at(times, boxes, t)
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
            continue
        gain_t, player = best
        events.append(
            DetectedEvent(
                type="rebound",
                start_s=float(gain_t),
                payload={},
                confidence=0.6,
                detector=DETECTOR_NAME,
                detector_version=DETECTOR_VERSION,
                track_id=player.db_track_id,
                team_id=player.team_id,
                related=shot,
            )
        )
    return events
