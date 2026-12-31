from hoopstats.pipeline import geometry
from hoopstats.pipeline.detectors.base import DetectedEvent, DetectorContext

DETECTOR_NAME = "possession-assist"
DETECTOR_VERSION = "1"

LOOKBACK_S = 5.0
SHOT_POSSESSION_WINDOW_S = 2.0
EXPANDED_BOX_MARGIN = 0.6

TrackedBox = tuple[float, float, float, float, float]
Players = list[geometry.PlayerTimeline] | geometry.PlayerTimelines


def _player_window_hits(
    window: list[tuple[float, float, float]],
    cache: dict[int, list[tuple[float, float, float, tuple[float, float, float, float]]]],
    player: geometry.PlayerTimeline,
) -> list[tuple[float, float, float, tuple[float, float, float, float]]]:
    key = player[0].db_track_id
    hits = cache.get(key)
    if hits is None:
        hits = [
            (t, cx, cy, box)
            for t, cx, cy, _player, box in geometry.window_box_hits([player], window, allow_edge_tolerance=True)
        ]
        cache[key] = hits
    return hits


def detect(
    ctx: DetectorContext,
    shots: list[DetectedEvent],
    *,
    ball_samples: list[tuple[float, float, float]] | None = None,
    players: Players | None = None,
) -> list[DetectedEvent]:
    if ball_samples is None:
        ball_samples = geometry.ball_positions(ctx.tracks)
    samples = ball_samples.all_samples if isinstance(ball_samples, geometry.BallSamples) else ball_samples
    if len(samples) < 2:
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
    in_box = geometry.point_in_box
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
        lookback_start = shot.start_s - LOOKBACK_S
        possession_start = shot.start_s - SHOT_POSSESSION_WINDOW_S

        window = geometry.window_samples(samples, lookback_start, shot.start_s)
        hit_cache: dict[int, list[tuple[float, float, float, tuple[float, float, float, float]]]] = {}

        shooter_hits = [
            t
            for t, cx, cy, box in _player_window_hits(window, hit_cache, shooter)
            if in_box((cx, cy), box, EXPANDED_BOX_MARGIN)
        ]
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
            for t, cx, cy, box in _player_window_hits(window, hit_cache, (track, times, boxes)):
                if in_box((cx, cy), box, EXPANDED_BOX_MARGIN) and (t_m is None or t > t_m):
                    t_m = t
            if t_m is None:
                continue
            received_t = None
            for t in shooter_hits:
                if not (t_m < t <= shot.start_s and t >= possession_start):
                    continue
                received_t = t
                break
            if received_t is not None:
                opp_candidates = indexed_players.active(t_m, received_t) if indexed_players is not None else players
                contested = False
                for opp in opp_candidates:
                    if opp[0].team_id is None or opp[0].team_id == shot.team_id:
                        continue
                    for t, cx, cy, box in _player_window_hits(window, hit_cache, opp):
                        if t_m < t < received_t and in_box((cx, cy), box, EXPANDED_BOX_MARGIN):
                            contested = True
                            break
                    if contested:
                        break
                if not contested and (best is None or t_m > best[0]):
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
