import bisect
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

VISIT_RADIUS_FACTOR = 3.0
CLEAN_RADIUS_FACTOR = 0.6
CLEAN_MISS_RADIUS_FACTOR = 1.5
COOLDOWN_S = 1.0
POSSESSION_WINDOW_S = 3.0
BOX_TIME_TOLERANCE_S = 0.05
EXPANDED_BOX_MARGIN = 0.2
# Projected hoop coordinates carry sub-pixel float noise; keep an exact-center crossing a crossing.
CROSSING_EPS_PX = 1e-6

Box = tuple[float, float, float, float, float]
Player = tuple[ArtifactTrack, list[float], list[Box]]


def _box_at(times: list[float], boxes: list[Box], t: float) -> Box | None:
    idx = bisect.bisect_left(times, t)
    best = None
    best_dt = math.inf
    for j in (idx - 1, idx):
        if 0 <= j < len(boxes):
            dt = abs(times[j] - t)
            if dt <= BOX_TIME_TOLERANCE_S and dt < best_dt:
                best = boxes[j]
                best_dt = dt
    return best


def _find_shooter(
    players: list[Player],
    ball_samples: list[tuple[float, float, float]],
    start_s: float,
    end_s: float,
) -> tuple[ArtifactTrack, list[float], list[Box], Box] | None:
    best = None
    for track, times, boxes in players:
        for t, cx, cy in ball_samples:
            if not start_s <= t <= end_s:
                continue
            box = _box_at(times, boxes, t)
            if box is None:
                continue
            if point_in_box((cx, cy), box[1:], EXPANDED_BOX_MARGIN) and (best is None or t > best[0]):
                best = (t, track, times, boxes, box)
    if best is None:
        return None
    return best[1], best[2], best[3], best[4]


def _release_time(
    times: list[float],
    boxes: list[Box],
    ball_samples: list[tuple[float, float, float]],
    start_s: float,
    end_s: float,
) -> float | None:
    latest = None
    for t, cx, cy in ball_samples:
        if not start_s <= t <= end_s:
            continue
        box = _box_at(times, boxes, t)
        if box is not None and point_in_box((cx, cy), box[1:]):
            latest = t
    return latest


def _process_visit(
    ctx: DetectorContext,
    hoop: geometry.HoopROI,
    homography: list[list[float]],
    players: list[Player],
    ball_samples: list[tuple[float, float, float]],
    first: int,
    last: int,
) -> DetectedEvent | None:
    visit_start_t = ball_samples[first][0]
    visit_last_t = ball_samples[last][0]

    if first > 0:
        prev_t, _prev_cx, prev_cy = ball_samples[first - 1]
        if prev_cy >= hoop.v or visit_start_t - prev_t > 1.0:
            return None

    made = False
    cross_cx = None
    range_end = min(last, len(ball_samples) - 2)
    for k in range(max(0, first - 1), range_end + 1):
        _t_k, cx_k, cy_k = ball_samples[k]
        _t_next, _cx_next, cy_next = ball_samples[k + 1]
        if (
            cy_k <= hoop.v + CROSSING_EPS_PX
            and cy_next > hoop.v + CROSSING_EPS_PX
            and abs(cx_k - hoop.u) <= hoop.radius_px
        ):
            made = True
            cross_cx = cx_k
            break

    if made:
        clean = cross_cx is not None and abs(cross_cx - hoop.u) <= CLEAN_RADIUS_FACTOR * hoop.radius_px
    else:
        clean = any(
            math.hypot(ball_samples[k][1] - hoop.u, ball_samples[k][2] - hoop.v)
            <= CLEAN_MISS_RADIUS_FACTOR * hoop.radius_px
            for k in range(first, last + 1)
        )

    window_start = visit_start_t - POSSESSION_WINDOW_S
    shooter = _find_shooter(players, ball_samples, window_start, visit_start_t)
    if shooter is None:
        return None
    track, times, boxes, box = shooter
    release = _release_time(times, boxes, ball_samples, window_start, visit_start_t)
    if release is None:
        shooter_clear = False
        release_t = visit_start_t
    else:
        shooter_clear = True
        release_t = release

    foot_u = box_center(box[1:])[0]
    foot_v = box[4]
    try:
        x, y = calibration.project(homography, foot_u, foot_v)
    except Invalid:
        return None
    length, width = COURT_STANDARDS[ctx.court_standard]
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    if not (0.0 <= x <= length and 0.0 <= y <= width):
        return None

    distance = math.hypot(x - hoop.court_x, y - hoop.court_y)
    points = 3 if distance > geometry.THREE_POINT_DISTANCE[ctx.court_standard] else 2
    confidence = round(min(0.98, 0.6 + (0.2 if shooter_clear else 0.0) + (0.2 if clean else 0.0)), 2)
    if not all(math.isfinite(val) for val in (x, y, release_t, visit_last_t, confidence)):
        return None
    return DetectedEvent(
        type="shot",
        start_s=release_t,
        end_s=visit_last_t if visit_last_t > release_t else None,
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
    hoops = geometry.project_hoops(homography, ctx.court_standard, ctx.width, ctx.height)
    if not hoops:
        return []
    ball = next((t for t in ctx.tracks if t.kind == "ball" and len(t.boxes) >= 2), None)
    if ball is None:
        return []

    ball_samples = []
    for box in sorted(ball.boxes, key=lambda b: b[0]):
        t = float(box[0])
        cx, cy = box_center((box[1], box[2], box[3], box[4]))
        ball_samples.append((t, cx, cy))

    players = []
    for track in ctx.tracks:
        if track.kind != "player" or not track.boxes:
            continue
        boxes = sorted(track.boxes, key=lambda b: b[0])
        players.append((track, [b[0] for b in boxes], boxes))

    events: list[DetectedEvent] = []
    for hoop in hoops:
        i = 0
        n = len(ball_samples)
        while i < n:
            _t, cx, cy = ball_samples[i]
            if math.hypot(cx - hoop.u, cy - hoop.v) > VISIT_RADIUS_FACTOR * hoop.radius_px:
                i += 1
                continue
            first = i
            while i < n:
                _ti, cxi, cyi = ball_samples[i]
                if math.hypot(cxi - hoop.u, cyi - hoop.v) > VISIT_RADIUS_FACTOR * hoop.radius_px:
                    break
                i += 1
            last = i - 1
            event = _process_visit(ctx, hoop, homography, players, ball_samples, first, last)
            if event is not None:
                events.append(event)
            visit_end_t = ball_samples[last][0]
            while i < n and ball_samples[i][0] < visit_end_t + COOLDOWN_S:
                i += 1
    return events
