import math
from bisect import bisect_left, bisect_right
from typing import Any

from hoopstats.events import CandidateEvent
from hoopstats.games import COURT_STANDARDS
from hoopstats.pipeline import geometry
from hoopstats.pipeline.detectors import assist, rebound, shot
from hoopstats.pipeline.detectors.base import DetectedEvent, DetectorContext

DETECTOR_REGISTRY = {"shot": shot, "assist": assist, "rebound": rebound}
MIN_SHOT_SEPARATION_S = 2.0
MIN_LIVE_PLAYERS = 3
LIVE_GATE_MIN_TRACKS = 6
LIVE_WINDOW_BEFORE_S = 0.5
LIVE_WINDOW_AFTER_S = 2.0


def _scene_players(ctx: DetectorContext, players, seconds: tuple[float, float], views=None) -> tuple[int | None, Any]:
    start_s, end_s = seconds
    if views is None:
        views = (
            geometry.calibration_views(ctx.calibration, ctx.court_standard, ctx.width, ctx.height)
            if isinstance(ctx.calibration, dict)
            else []
        )
    if not views:
        return None, None
    homography = None
    for h, _hoops, view_start, view_end in views:
        if view_start <= start_s and (view_end is None or start_s < view_end):
            homography = h
            break
    if homography is None:
        return None, None
    length, width = COURT_STANDARDS[ctx.court_standard]
    active = players.active(start_s, end_s) if hasattr(players, "active") else players
    h00, h01, h02 = homography[0]
    h10, h11, h12 = homography[1]
    h20, h21, h22 = homography[2]
    count = 0
    for _track, times, boxes in active:
        if not times or times[0] > end_s or times[-1] < start_s:
            continue
        inside = 0
        seen = 0
        lo = bisect_left(times, start_s)
        hi = bisect_right(times, end_s)
        for box in boxes[lo:hi]:
            seen += 1
            u = (box[1] + box[3]) / 2.0
            v = box[4]
            denom = h20 * u + h21 * v + h22
            if abs(denom) < 1e-12:
                continue
            x = (h00 * u + h01 * v + h02) / denom
            y = (h10 * u + h11 * v + h12) / denom
            if 0.0 <= x <= length and 0.0 <= y <= width:
                inside += 1
        if seen and inside >= max(2, seen // 2):
            count += 1
    return count, homography


def _shots_conflict(first: DetectedEvent, second: DetectedEvent) -> bool:
    if abs(first.start_s - second.start_s) >= MIN_SHOT_SEPARATION_S:
        return False
    if first.hoop_x is not None and second.hoop_x is not None and abs(first.hoop_x - second.hoop_x) > 5.0:
        return True
    x1, y1 = first.payload.get("x"), first.payload.get("y")
    x2, y2 = second.payload.get("x"), second.payload.get("y")
    if (
        isinstance(x1, (int, float))
        and isinstance(y1, (int, float))
        and isinstance(x2, (int, float))
        and isinstance(y2, (int, float))
        and not any(isinstance(value, bool) for value in (x1, y1, x2, y2))
    ):
        return math.hypot(float(x1) - float(x2), float(y1) - float(y2)) <= 1.0
    return first.hoop_x is not None and first.hoop_x == second.hoop_x


def _filter_shots(ctx: DetectorContext, candidates: list[DetectedEvent], players, views=None) -> list[DetectedEvent]:
    if views is None:
        views = (
            geometry.calibration_views(ctx.calibration, ctx.court_standard, ctx.width, ctx.height)
            if isinstance(ctx.calibration, dict)
            else []
        )
    live_gate_enabled = sum(1 for track in ctx.tracks if track.kind == "player") >= LIVE_GATE_MIN_TRACKS
    kept: list[DetectedEvent] = []
    for event in candidates:
        if event.type == "shot" and event.hoop_x is not None and event.hoop_y is not None:
            x, y = event.payload.get("x"), event.payload.get("y")
            if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                if math.hypot(x - event.hoop_x, y - event.hoop_y) > shot.MAX_PLAUSIBLE_SHOT_DISTANCE_M:
                    continue
        if event.type in ("shot", "free_throw") and live_gate_enabled:
            count, homography = _scene_players(
                ctx,
                players,
                (event.start_s - LIVE_WINDOW_BEFORE_S, event.start_s + LIVE_WINDOW_AFTER_S),
                views,
            )
            if homography is not None and count is not None and count < MIN_LIVE_PLAYERS:
                continue
        kept.append(event)
    # Keep the strongest shot when two claimed shots overlap impossibly (same spot duplicate or opposite hoops).
    ranked = sorted(kept, key=lambda event: (-event.confidence, event.start_s))
    drop: set[int] = set()
    survivors: list[DetectedEvent] = []
    for event in ranked:
        if event.type == "shot" and any(other.type == "shot" and _shots_conflict(event, other) for other in survivors):
            drop.add(id(event))
            continue
        survivors.append(event)
    return [event for event in kept if id(event) not in drop]


def run_all(ctx: DetectorContext) -> list[CandidateEvent]:
    ball_samples = geometry.ball_positions(ctx.tracks)
    players = geometry.player_timelines(ctx.tracks)
    views = (
        geometry.calibration_views(ctx.calibration, ctx.court_standard, ctx.width, ctx.height)
        if isinstance(ctx.calibration, dict)
        else []
    )
    shots = shot.detect(ctx, ball_samples=ball_samples, players=players, views=views)
    shots = _filter_shots(ctx, shots, players, views=views)
    assists = assist.detect(ctx, shots, ball_samples=ball_samples, players=players)
    rebounds = rebound.detect(ctx, shots, ball_samples=ball_samples, players=players, views=views)
    verified = {id(event) for event in shots}
    rebounds = [event for event in rebounds if event.related is not None and id(event.related) in verified]
    detected = [*shots, *assists, *rebounds]
    index_by_id: dict[int, int] = {}
    for i, candidate in enumerate(detected):
        index_by_id.setdefault(id(candidate), i)
    return [
        CandidateEvent(
            type=event.type,
            start_s=event.start_s,
            confidence=event.confidence,
            detector=event.detector,
            detector_version=event.detector_version,
            payload=event.payload,
            end_s=event.end_s,
            track_id=event.track_id,
            team_id=event.team_id,
            related_index=(index_by_id.get(id(event.related)) if event.related is not None else None),
        )
        for event in detected
    ]


__all__ = ["DetectedEvent", "DetectorContext", "DETECTOR_REGISTRY", "run_all"]
