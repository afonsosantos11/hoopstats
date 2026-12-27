import bisect
import math
import random

import numpy as np

from hoopstats import calibration
from hoopstats.errors import Invalid
from hoopstats.pipeline import geometry
from hoopstats.pipeline.detectors import DetectedEvent, assist, base, rebound, run_all, shot
from hoopstats.pipeline.tracking import ArtifactTrack
from tests.test_shot_detector import OX, OY, SCALE, H, W, _ball, _ctx, _homography, _three_pt_made
from tests.test_shot_detector import _player as _shot_player


def _player_box(x_court, y_court):
    cx = OX + x_court * SCALE
    y1 = OY + y_court * SCALE
    return (cx - 15.0, y1 - 60.0, cx + 15.0, y1)


# ---- naive reference implementations (the pre-optimization detector behavior) ----


def _old_box_center(box):
    x0, y0, x1, y1 = box
    return ((x0 + x1) / 2.0, (y0 + y1) / 2.0)


def _old_expanded_box(box, margin_fraction=0.2):
    x0, y0, x1, y1 = box
    mx = (x1 - x0) * margin_fraction
    my = (y1 - y0) * margin_fraction
    return (x0 - mx, y0 - my, x1 + mx, y1 + my)


def _old_point_in_box(point, box, margin_fraction=0.0):
    x, y = point
    x0, y0, x1, y1 = _old_expanded_box(box, margin_fraction)
    return x0 <= x <= x1 and y0 <= y <= y1


def _old_box_at(times, boxes, t):
    idx = bisect.bisect_left(times, t)
    best = None
    best_dt = math.inf
    for j in (idx - 1, idx):
        if 0 <= j < len(boxes):
            dt = abs(times[j] - t)
            if dt <= geometry.BOX_TIME_TOLERANCE_S and dt < best_dt:
                best = boxes[j][1:]
                best_dt = dt
    return best


def _old_is_stationary(track):
    if len(track.boxes) < geometry.STATIC_BALL_MIN_BOXES:
        return False
    centers = [_old_box_center((b[1], b[2], b[3], b[4])) for b in track.boxes]
    xs = [c[0] for c in centers]
    ys = [c[1] for c in centers]
    return (
        max(xs) - min(xs) < geometry.STATIC_BALL_MAX_RANGE_PX and max(ys) - min(ys) < geometry.STATIC_BALL_MAX_RANGE_PX
    )


def _old_ball_positions(tracks):
    samples = []
    for track in tracks:
        if track.kind != "ball" or _old_is_stationary(track):
            continue
        for box in track.boxes:
            t = float(box[0])
            cx, cy = _old_box_center((box[1], box[2], box[3], box[4]))
            samples.append((t, cx, cy))
    samples.sort(key=lambda sample: sample[0])
    deduped = []
    last_t = None
    for sample in samples:
        if last_t is not None and sample[0] == last_t:
            continue
        deduped.append(sample)
        last_t = sample[0]
    return deduped


def _old_ball_trajectories(tracks, *, min_median_size=0.0):
    trajectories = []
    for track in tracks:
        if track.kind != "ball" or not track.boxes or _old_is_stationary(track):
            continue
        sizes = [max(box[3] - box[1], box[4] - box[2]) for box in track.boxes]
        median_size = float(np.median(sizes))
        if median_size < min_median_size:
            continue
        samples = []
        last_t = None
        for box in sorted(track.boxes, key=lambda item: item[0]):
            t = float(box[0])
            if last_t is not None and t == last_t:
                continue
            cx, cy = _old_box_center((box[1], box[2], box[3], box[4]))
            samples.append((t, cx, cy))
            last_t = t
        if samples:
            trajectories.append((samples, median_size))
    return trajectories


def _old_sample_sizes(tracks):
    sample_sizes = {}
    for track in tracks:
        if track.kind != "ball" or not track.boxes:
            continue
        for box in track.boxes:
            cx, cy = _old_box_center((box[1], box[2], box[3], box[4]))
            sample_sizes[(float(box[0]), cx, cy)] = max(box[3] - box[1], box[4] - box[2])
    return sample_sizes


def _old_ball_data(tracks):
    tracks = list(tracks)
    trajectories = _old_ball_trajectories(tracks, min_median_size=-math.inf)
    bounds = []
    for track in tracks:
        if track.kind != "ball" or not track.boxes or _old_is_stationary(track):
            continue
        centers = [_old_box_center((b[1], b[2], b[3], b[4])) for b in track.boxes]
        xs = [c[0] for c in centers]
        ys = [c[1] for c in centers]
        bounds.append((min(xs), max(xs), min(ys), max(ys)))
    return geometry.BallSamples(_old_ball_positions(tracks), trajectories, bounds, _old_sample_sizes(tracks))


def _old_radius_runs(trajectory, u, v, radius, hypot):
    runs = []
    start = None
    for index, (_t, cx, cy) in enumerate(trajectory):
        inside = not (hypot(cx - u, cy - v) > radius)
        if inside:
            if start is None:
                start = index
        elif start is not None:
            runs.append((start, index - 1))
            start = None
    if start is not None:
        runs.append((start, len(trajectory) - 1))
    return runs


def _old_tail_candidates(
    ctx,
    hoop,
    homography,
    players,
    trajectory,
    median_size,
    all_samples,
    sample_sizes,
    tail_point,
    view_start,
    view_end,
    radius,
):
    if tail_point is None:
        return []
    x2, y2 = tail_point
    distance = math.hypot(hoop.u - x2, hoop.v - y2)
    if not (radius < distance <= shot.FREE_THROW_TAIL_APPROACH_RADIUS_FACTOR * hoop.radius_px):
        return []
    tail = shot._extrapolate_tail(trajectory, hoop, view_start, view_end)
    if tail is None:
        return []
    recovered = shot._recover_free_throw_tail(
        ctx, hoop, homography, players, trajectory, view_start, view_end, tail=tail
    )
    if recovered is not None:
        return [recovered]
    extension, first_ext, last_ext, _enter_t = tail
    first_idx = len(trajectory) + first_ext
    last_idx = len(trajectory) + last_ext
    extended = list(trajectory) + list(extension)
    extended_sizes = dict(sample_sizes)
    for sample in extension:
        extended_sizes[sample] = max(median_size, hoop.ball_diameter_px)
    event = shot._process_visit(
        ctx,
        hoop,
        homography,
        players,
        extended,
        all_samples,
        first_idx,
        last_idx,
        extended_sizes,
        extrapolated=True,
        attribution_length=len(trajectory),
    )
    return [] if event is None else [event]


def _old_shot_detect(ctx, *, ball_samples=None, players=None):
    if not isinstance(ctx.calibration, dict):
        return []
    views = shot._calibration_views(ctx.calibration, ctx.court_standard, ctx.width, ctx.height)
    if not views:
        return []
    min_size = shot.MIN_BALL_MEDIAN_SIZE_PX * ctx.width / shot.BALL_SIZE_REFERENCE_WIDTH
    if ball_samples is None:
        ball_samples = geometry.ball_positions(ctx.tracks)
    prepared = ball_samples if isinstance(ball_samples, geometry.BallSamples) else geometry._ball_data(ctx.tracks)
    trajectories = prepared.trajectories
    trajectory_bounds = prepared.trajectory_bounds
    sample_sizes = prepared.sample_sizes
    if not trajectories:
        return []
    all_samples = ball_samples
    trajectory_tails = []
    for trajectory, _median_size in trajectories:
        if len(trajectory) < 3:
            trajectory_tails.append(None)
            continue
        (t0, _x0, _y0), (t1, _x1, _y1), (t2, x2, y2) = trajectory[-3:]
        gap_a = t1 - t0
        gap_b = t2 - t1
        if (
            0.02 <= gap_a <= shot.FREE_THROW_TAIL_MAX_SAMPLE_GAP_S
            and 0.02 <= gap_b <= shot.FREE_THROW_TAIL_MAX_SAMPLE_GAP_S
            and abs(gap_a - gap_b) <= shot.FREE_THROW_TAIL_GAP_TOLERANCE * max(gap_a, gap_b)
        ):
            trajectory_tails.append((x2, y2))
        else:
            trajectory_tails.append(None)
    if players is None:
        players = geometry.player_timelines(ctx.tracks)
    candidates = []
    hypot = math.hypot
    for homography, hoops, view_start, view_end in views:
        for hoop in hoops:
            min_hoop_size = max(min_size, hoop.ball_diameter_px * shot.MIN_BALL_SIZE_HOOP_FRACTION)
            radius = shot.VISIT_RADIUS_FACTOR * hoop.radius_px
            bound_margin = 1e-9 * max(1.0, abs(hoop.u), abs(hoop.v), radius)
            for trajectory_index, (trajectory, median_size) in enumerate(trajectories):
                if median_size < min_hoop_size:
                    continue
                min_x, max_x, min_y, max_y = trajectory_bounds[trajectory_index]
                overlaps_hoop = not (
                    max_x < hoop.u - radius - bound_margin
                    or min_x > hoop.u + radius + bound_margin
                    or max_y < hoop.v - radius - bound_margin
                    or min_y > hoop.v + radius + bound_margin
                )
                visits = _old_radius_runs(trajectory, hoop.u, hoop.v, radius, hypot) if overlaps_hoop else []
                for first, last in visits:
                    visit_start = trajectory[first][0]
                    if visit_start < view_start or (view_end is not None and visit_start >= view_end):
                        continue
                    event = shot._process_visit(
                        ctx, hoop, homography, players, trajectory, all_samples, first, last, sample_sizes
                    )
                    if event is not None:
                        candidates.append((hoop.side, visit_start, event))
                if not visits:
                    tail_events = _old_tail_candidates(
                        ctx,
                        hoop,
                        homography,
                        players,
                        trajectory,
                        median_size,
                        all_samples,
                        sample_sizes,
                        trajectory_tails[trajectory_index],
                        view_start,
                        view_end,
                        radius,
                    )
                    candidates.extend((hoop.side, event.start_s, event) for event in tail_events)
    return shot._dedupe_candidates(candidates)


def _old_find_shooter(players, ball_samples, start_s, end_s):
    window = geometry.window_samples(ball_samples, start_s, end_s)
    if not window:
        return None
    best = None
    for track, times, boxes in players:
        if not times or times[0] > end_s or times[-1] < start_s:
            continue
        for t, cx, cy in window:
            box = _old_box_at(times, boxes, t)
            if box is None:
                continue
            if _old_point_in_box((cx, cy), box, shot.EXPANDED_BOX_MARGIN) and (best is None or t > best[0]):
                best = (t, track, times, boxes, box)
    if best is None:
        return None
    return best[1], best[2], best[3], best[4], best[0]


def _old_nearest_shooter(players, ball_samples, start_s, end_s):
    best = None
    for t, cx, cy in geometry.window_samples(ball_samples, start_s, end_s):
        hits = []
        for player in players:
            track, times, boxes = player
            if not times or not (times[0] <= t <= times[-1]):
                continue
            box = _old_box_at(times, boxes, t)
            if box is not None:
                hits.append((player, box))
        for (track, times, boxes), box in hits:
            x0, y0, x1, y1 = box
            dist = math.hypot(max(x0 - cx, 0.0, cx - x1), max(y0 - cy, 0.0, cy - y1))
            if best is None or dist < best[0] or (dist == best[0] and t > best[1][4]):
                best = (dist, (track, times, boxes, box, t, dist, min(x1 - x0, y1 - y0)))
    return None if best is None else best[1]


def _old_release_time(times, boxes, ball_samples, start_s, end_s):
    latest = None
    for t, cx, cy in geometry.window_samples(ball_samples, start_s, end_s):
        box = _old_box_at(times, boxes, t)
        if box is not None and _old_point_in_box((cx, cy), box):
            latest = t
    return latest


def _old_grounded_foot_box(times, boxes, anchor_t):
    near = [
        box
        for box in boxes
        if anchor_t - shot.GROUNDED_FOOT_WINDOW_S <= box[0] <= anchor_t + shot.GROUNDED_FOOT_WINDOW_S
    ]
    if near:
        chosen = max(near, key=lambda box: box[4])
        return (chosen[1], chosen[2], chosen[3], chosen[4])
    return _old_box_at(times, boxes, anchor_t)


def _old_free_throw_shooter(ctx, homography, players, visit_start_t):
    length, width = __import__("hoopstats.games", fromlist=["COURT_STANDARDS"]).COURT_STANDARDS[ctx.court_standard]
    ft_y = width / 2.0
    window_start = visit_start_t - shot.POSSESSION_WINDOW_S
    best = None
    for track, times, boxes in players:
        if not times or times[0] > visit_start_t + 0.2 or times[-1] < window_start:
            continue
        near = []
        for box in boxes:
            t = box[0]
            if not (window_start <= t <= visit_start_t + 0.2):
                continue
            try:
                x, y = calibration.project(homography, (box[1] + box[3]) / 2.0, box[4])
            except Invalid:
                continue
            dl = math.hypot(x - 5.8, y - ft_y)
            dr = math.hypot(x - (length - 5.8), y - ft_y)
            side = "left" if dl < dr else "right"
            distance = min(dl, dr)
            if distance <= shot.FREE_THROW_DWELL_RADIUS_M:
                near.append((t, distance, side))
        if not near:
            continue
        if visit_start_t - near[-1][0] > shot.FREE_THROW_RECENT_S:
            continue
        dwell = near[-1][0] - near[0][0]
        if dwell < shot.FREE_THROW_MIN_DWELL_S:
            continue
        score = (dwell, -min(d for _t, d, _s in near))
        if best is None or score > best[0]:
            best = (score, track, times, boxes, near[-1][0], near[-1][2])
    if best is None:
        return None
    _score, track, times, boxes, last_near, side = best
    return track, times, boxes, last_near, side


def _old_lane_lineup_count(ctx, homography, players, visit_start_t, side):
    from hoopstats.games import COURT_STANDARDS

    if side == "left":
        x_low, x_high = 0.6, 5.6
    else:
        x_low, x_high = COURT_STANDARDS[ctx.court_standard][0] - 5.6, COURT_STANDARDS[ctx.court_standard][0] - 0.6
    window_start = visit_start_t - shot.FREE_THROW_LANE_WINDOW_S
    window_end = visit_start_t + 0.2
    count = 0
    for _track, times, boxes in players:
        if not times or times[0] > window_end or times[-1] < window_start:
            continue
        points = []
        for box in boxes:
            if not (window_start <= box[0] <= window_end):
                continue
            try:
                x, y = calibration.project(homography, (box[1] + box[3]) / 2.0, box[4])
            except Invalid:
                continue
            points.append((x, y))
        if len(points) < shot.FREE_THROW_LANE_MIN_BOXES:
            continue
        if not all(x_low <= x <= x_high and (4.0 <= y <= 6.0 or 9.0 <= y <= 11.0) for x, y in points):
            continue
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        if math.hypot(max(xs) - min(xs), max(ys) - min(ys)) <= shot.FREE_THROW_LANE_MAX_SPREAD_M:
            count += 1
    return count


def _old_nearest_gain(players, window):
    best = None
    grouped = rebound._group_by_time(window)
    for track, times, boxes in players:
        run = 0
        run_start = 0.0
        run_gap = 0.0
        for t, points in grouped:
            if not times or not (times[0] <= t <= times[-1]):
                run = 0
                continue
            box = _old_box_at(times, boxes, t)
            if box is None:
                run = 0
                continue
            x0, y0, x1, y1 = box
            size = min(x1 - x0, y1 - y0)
            best_gap = math.inf
            for cx, cy in points:
                gap = math.hypot(max(x0 - cx, 0.0, cx - x1), max(y0 - cy, 0.0, cy - y1))
                if 0.0 < gap <= rebound.NEAREST_MAX_GAP_RATIO * size and gap < best_gap:
                    best_gap = gap
            if not math.isfinite(best_gap):
                run = 0
                continue
            if run == 0:
                run_start = t
                run_gap = best_gap
            run += 1
            if run >= rebound.MIN_SAMPLES:
                candidate = (run_start, run_gap, track, run_gap / max(1.0, size))
                if best is None or (candidate[0], candidate[1]) < (best[0], best[1]):
                    best = candidate
    return None if best is None else (best[0], best[2], best[3])


def _old_samples(ball_samples):
    return ball_samples.all_samples if isinstance(ball_samples, geometry.BallSamples) else ball_samples


def _old_assist_detect(ctx, shots, *, ball_samples=None, players=None):
    if ball_samples is None:
        ball_samples = geometry.ball_positions(ctx.tracks)
    samples = _old_samples(ball_samples)
    if len(samples) < 2:
        return []
    if players is None:
        players = geometry.player_timelines(ctx.tracks)
    player_by_id = {track.db_track_id: (track, times, boxes) for track, times, boxes in players}
    events = []
    for shot_ev in shots:
        if shot_ev.type != "shot" or shot_ev.payload.get("made") is not True or shot_ev.track_id is None:
            continue
        shooter = player_by_id.get(shot_ev.track_id)
        if shooter is None:
            continue
        _shooter_track, shooter_times, shooter_boxes = shooter
        lookback_start = shot_ev.start_s - assist.LOOKBACK_S
        possession_start = shot_ev.start_s - assist.SHOT_POSSESSION_WINDOW_S
        window = geometry.window_samples(samples, lookback_start, shot_ev.start_s)
        best = None
        for track, times, boxes in players:
            if track.team_id is None or track.team_id != shot_ev.team_id:
                continue
            if track.db_track_id == shot_ev.track_id:
                continue
            if not times or times[0] > shot_ev.start_s or times[-1] < lookback_start:
                continue
            t_m = None
            for t, cx, cy in window:
                box = _old_box_at(times, boxes, t)
                if box is not None and _old_point_in_box((cx, cy), box, assist.EXPANDED_BOX_MARGIN):
                    if t_m is None or t > t_m:
                        t_m = t
            if t_m is None:
                continue
            received_t = None
            for t, cx, cy in window:
                if not (t_m < t <= shot_ev.start_s and t >= possession_start):
                    continue
                box = _old_box_at(shooter_times, shooter_boxes, t)
                if box is not None and _old_point_in_box((cx, cy), box, assist.EXPANDED_BOX_MARGIN):
                    received_t = t
                    break
            if received_t is not None:
                contested = False
                for t, cx, cy in window:
                    if not (t_m < t < received_t):
                        continue
                    for opp_track, opp_times, opp_boxes in players:
                        if opp_track.team_id is None or opp_track.team_id == shot_ev.team_id:
                            continue
                        opp_box = _old_box_at(opp_times, opp_boxes, t)
                        if opp_box is not None and _old_point_in_box((cx, cy), opp_box, assist.EXPANDED_BOX_MARGIN):
                            contested = True
                            break
                    if contested:
                        break
                if not contested and (best is None or t_m > best[0]):
                    best = (t_m, track, received_t)
        if best is None:
            continue
        t_m, teammate, received_t = best
        recent_holder = 1.0 if shot_ev.start_s - t_m <= assist.SHOT_POSSESSION_WINDOW_S else 0.0
        recent_receive = 1.0 if shot_ev.start_s - received_t <= 1.0 else 0.0
        confidence = round(min(0.95, 0.78 + 0.10 * recent_holder + 0.07 * recent_receive), 2)
        events.append(_old_event("assist", shot_ev.start_s, confidence, teammate, shot_ev))
    return events


def _old_gain_time(times, boxes, window):
    streak = []
    for t, points in rebound._group_by_time(window):
        box = _old_box_at(times, boxes, t)
        if box is not None and any(_old_point_in_box(pt, box, rebound.EXPANDED_BOX_MARGIN) for pt in points):
            streak.append(t)
        else:
            streak = []
        if len(streak) >= rebound.MIN_SAMPLES:
            return streak[0]
    return None


def _old_event(event_type, start_s, confidence, player, related):
    return DetectedEvent(
        event_type,
        start_s,
        {},
        confidence,
        assist.DETECTOR_NAME if event_type == "assist" else rebound.DETECTOR_NAME,
        "1",
        None,
        player.db_track_id,
        player.team_id,
        related,
    )


def _old_rebound_location_trustworthy(ctx, views, shot_ev, timeline, gain_t, delay):
    if not views:
        return not isinstance(ctx.calibration, dict)
    homography = None
    for h, _hoops, start_s, end_s in views:
        if gain_t >= start_s and (end_s is None or gain_t < end_s):
            homography = h
            break
    if homography is None:
        return False
    _track, times, boxes = timeline
    box = _old_box_at(times, boxes, gain_t)
    if box is None:
        return False
    try:
        rx, ry = calibration.project(homography, (box[0] + box[2]) * 0.5, box[3])
    except Invalid:
        return False
    if not (math.isfinite(rx) and math.isfinite(ry)):
        return False
    length, width = rebound.COURT_STANDARDS[ctx.court_standard]
    if not (
        -rebound.COURT_MARGIN_M <= rx <= length + rebound.COURT_MARGIN_M
        and -rebound.COURT_MARGIN_M <= ry <= width + rebound.COURT_MARGIN_M
    ):
        return False
    if shot_ev.type == "shot":
        hx, hy = shot_ev.hoop_x, shot_ev.hoop_y
        if not (hx is not None and hy is not None and math.isfinite(hx) and math.isfinite(hy)):
            sx, sy = shot_ev.payload.get("x"), shot_ev.payload.get("y")
            if not (
                isinstance(sx, (int, float))
                and not isinstance(sx, bool)
                and isinstance(sy, (int, float))
                and not isinstance(sy, bool)
                and math.isfinite(sx)
                and math.isfinite(sy)
            ):
                return False
            hoops = geometry.hoop_court_points(ctx.court_standard)
            hx, hy = min(hoops, key=lambda hp: math.hypot(sx - hp[0], sy - hp[1]))
        dist = math.hypot(rx - hx, ry - hy)
        if dist > rebound.MAX_PLAUSIBLE_REBOUND_DISTANCE_M:
            return False
        if delay < rebound.IMPLAUSIBLE_FAST_REBOUND_S and dist > rebound.IMPLAUSIBLE_FAST_REBOUND_DISTANCE_M:
            return False
    return True


def _old_rebound_detect(ctx, shots, *, ball_samples=None, players=None):
    if ball_samples is None:
        ball_samples = geometry.ball_positions(ctx.tracks)
    samples = _old_samples(ball_samples)
    if not samples:
        return []
    if players is None:
        players = geometry.player_timelines(ctx.tracks)
    views = (
        geometry.calibration_views(ctx.calibration, ctx.court_standard, ctx.width, ctx.height)
        if isinstance(ctx.calibration, dict)
        else []
    )
    events = []
    for shot_ev in shots:
        if shot_ev.type not in ("shot", "free_throw") or shot_ev.payload.get("made") is not False:
            continue
        window_start = shot_ev.end_s if shot_ev.end_s is not None else shot_ev.start_s
        window_end = window_start + rebound.WINDOW_S
        window = geometry.window_samples(samples, window_start, window_end, include_start=False)
        if len(window) < rebound.MIN_SAMPLES:
            continue
        active = [
            player for player in players if player[1] and player[1][0] <= window_end and player[1][-1] >= window_start
        ]
        best = None
        for timeline in active:
            track, times, boxes = timeline
            gain_t = _old_gain_time(times, boxes, window)
            if gain_t is not None and (best is None or gain_t < best[0]):
                best = (gain_t, timeline)
        if best is None:
            fallback = _old_nearest_gain(active, window)
            if fallback is None:
                continue
            gain_t, player, gap_ratio = fallback
            timeline = next((p for p in active if p[0] is player), None)
            delay = max(0.0, gain_t - window_start)
            confidence = round(
                min(0.95, 0.74 + 0.14 * (1.0 - min(1.0, gap_ratio)) + 0.06 * max(0.0, 1.0 - delay / rebound.WINDOW_S)),
                2,
            )
        else:
            gain_t, timeline = best
            player = timeline[0]
            delay = max(0.0, gain_t - window_start)
            confidence = round(min(0.96, 0.88 + 0.07 * max(0.0, 1.0 - delay / rebound.WINDOW_S)), 2)
        if timeline is None or not _old_rebound_location_trustworthy(ctx, views, shot_ev, timeline, gain_t, delay):
            confidence = min(confidence, rebound.UNTRUSTED_REBOUND_CONFIDENCE_CAP)
        events.append(_old_event("rebound", float(gain_t), confidence, player, shot_ev))
    return events


def _install_reference(monkeypatch):
    monkeypatch.setattr(geometry, "_ball_data", _old_ball_data)
    monkeypatch.setattr(geometry, "ball_positions", _old_ball_data)
    monkeypatch.setattr(
        geometry,
        "ball_trajectories",
        lambda tracks, *, min_median_size=0.0: _old_ball_trajectories(tracks, min_median_size=min_median_size),
    )
    monkeypatch.setattr(geometry, "box_at", _old_box_at)
    monkeypatch.setattr(shot, "_find_shooter", _old_find_shooter)
    monkeypatch.setattr(shot, "_nearest_shooter", _old_nearest_shooter)
    monkeypatch.setattr(shot, "_free_throw_shooter", _old_free_throw_shooter)
    monkeypatch.setattr(shot, "_lane_lineup_count", _old_lane_lineup_count)
    monkeypatch.setattr(shot, "_release_time", _old_release_time)
    monkeypatch.setattr(shot, "_grounded_foot_box", _old_grounded_foot_box)
    monkeypatch.setattr(assist, "detect", _old_assist_detect)
    monkeypatch.setattr(rebound, "_nearest_gain", _old_nearest_gain)
    monkeypatch.setattr(rebound, "detect", _old_rebound_detect)


# ---- tests ----


def test_player_timeline_index_matches_full_scan_randomized():
    rng = random.Random(20261225)
    for _case in range(40):
        players = []
        for tid in range(rng.randint(0, 20)):
            if rng.random() < 0.15:
                times = []
            elif rng.random() < 0.1:
                # Very long track exercises the wide-interval fallback.
                times = [-1000.0, 100000.0]
            elif rng.random() < 0.1:
                # Inverted handcrafted interval keeps the exact list-comprehension semantics.
                times = [rng.uniform(0, 10), rng.uniform(-10, 0)]
            else:
                start = rng.uniform(-15.0, 15.0)
                span = rng.choice([0.0, 0.1, 0.4, 2.0, 10.0, 70.0])
                times = [start, start + span] if rng.random() < 0.7 else [start]
            boxes = [(t, 0.0, 0.0, 1.0, 1.0) for t in times]
            track = ArtifactTrack(db_track_id=tid % 15, kind="player", team_id=tid, boxes=boxes)
            players.append((track, times, boxes))
        index = geometry.PlayerTimelines(players)
        assert index._index is None
        for _ in range(50):
            if rng.random() < 0.1:
                lo, hi = rng.uniform(-20, 20), rng.uniform(-20, 20)
            else:
                a = rng.uniform(-20.0, 25.0)
                b = a + rng.choice([0.0, 0.05, 0.5, 2.0, 5.0, 800.0])
                lo, hi = a, b
            expected = [p for p in players if p[1] and p[1][0] <= hi and p[1][-1] >= lo]
            assert index.active(lo, hi) == expected
        # Wide bucket interval, nonfinite queries fall back to exact filtering.
        assert index.active(-1e9, 1e9) == [p for p in players if p[1] and p[1][0] <= 1e9 and p[1][-1] >= -1e9]
        assert index.active(0.0, math.nan) == [p for p in players if p[1] and p[1][0] <= math.nan and p[1][-1] >= 0.0]
        for tid in range(16):
            expected = {p[0].db_track_id: p for p in players}.get(tid)
            assert index.by_id(tid) == expected


def test_player_timeline_index_boundaries_gaps_overlaps_and_order():
    tracks = [
        _shot_player(5.0, 7.0, tid=10, times=[1.0]),
        _shot_player(5.0, 7.0, tid=11, times=[0.0, 1.0]),
        _shot_player(5.0, 7.0, tid=12, times=[1.0, 2.0]),
        _shot_player(5.0, 7.0, tid=13, times=[0.0, 0.4, 3.0]),
        _shot_player(5.0, 7.0, tid=14, times=[]),
    ]
    players = geometry.player_timelines(tracks)
    assert [p[0].db_track_id for p in players.active(1.0, 1.0)] == [10, 11, 12, 13]
    assert [p[0].db_track_id for p in players.active(0.4, 1.0)] == [10, 11, 12, 13]
    assert [p[0].db_track_id for p in players.active(1.001, 1.999)] == [12, 13]
    assert [p[0].db_track_id for p in players.active(2.0, 3.0)] == [12, 13]
    assert [p[0].db_track_id for p in players.active(3.0, 3.5)] == [13]
    assert [p[0].db_track_id for p in players.active(4.0, 5.0)] == []
    assert [p[0].db_track_id for p in players.active(2.0, 1.0)] == [12, 13]


def test_player_timelines_sorts_stably_for_out_of_order_boxes():
    boxes = [
        (2.0, 10.0, 20.0, 30.0, 40.0),
        (1.0, 1.0, 2.0, 3.0, 4.0),
        (2.0, 50.0, 60.0, 70.0, 80.0),
        (1.0, 5.0, 6.0, 7.0, 8.0),
        (0.5, 9.0, 10.0, 11.0, 12.0),
    ]
    track = ArtifactTrack(db_track_id=1, kind="player", team_id=10, boxes=boxes)
    players = geometry.player_timelines([track])
    assert isinstance(players, geometry.PlayerTimelines)
    assert len(players) == 1
    _t, times, sorted_boxes = players[0]
    assert times == [0.5, 1.0, 1.0, 2.0, 2.0]
    assert sorted_boxes == [boxes[4], boxes[1], boxes[3], boxes[0], boxes[2]]


def test_box_at_boundaries_ties_and_randomized():
    times = [0.0, 1.0, 1.0, 2.0, 3.0]
    boxes = [(t, t, t, t + 10.0, t + 10.0) for t in times]
    assert geometry.box_at(times, boxes, 0.0) == (0.0, 0.0, 10.0, 10.0)
    assert geometry.box_at(times, boxes, 0.05) == (0.0, 0.0, 10.0, 10.0)
    assert geometry.box_at(times, boxes, 0.051) is None
    assert geometry.box_at(times, boxes, 1.04) == (1.0, 1.0, 11.0, 11.0)
    assert geometry.box_at(times, boxes, 1.0) == (1.0, 1.0, 11.0, 11.0)
    assert geometry.box_at(times, boxes, 2.04) == (2.0, 2.0, 12.0, 12.0)
    assert geometry.box_at(times, boxes, 2.06) is None
    assert geometry.box_at([0.0, 0.2], [(0.0, 0, 0, 1, 1), (0.2, 2, 2, 3, 3)], 0.1) is None
    # Equal distance picks the earlier (idx - 1) box, matching the old loop.
    assert geometry.box_at([-0.05, 0.05], [(-0.05, 0, 0, 1, 1), (0.05, 2, 2, 3, 3)], 0.0) == (0, 0, 1, 1)
    rng = random.Random(17)
    for _ in range(200):
        t = round(rng.uniform(-5, 5), 2)
        times = sorted(round(rng.uniform(-5, 5), 2) for _ in range(rng.randint(1, 6)))
        boxes = [(x, i, i, i + 1.0, i + 1.0) for i, x in enumerate(times)]
        probe = t + rng.choice([0.0, 0.05, -0.05, 0.051, -0.051, rng.uniform(-0.1, 0.1)])
        assert geometry.box_at(times, boxes, probe) == _old_box_at(times, boxes, probe)


def test_ball_data_matches_naive_reference_randomized():
    rng = random.Random(424242)
    for _case in range(80):
        tracks = []
        for tid in range(rng.randint(0, 12)):
            kind = rng.choice(["ball", "ball", "ball", "player", "referee"])
            n = rng.randint(0, 14)
            boxes = []
            if kind == "ball" and rng.random() < 0.35:
                # Stationary long ball track (must be skipped by positions/trajectories,
                # but still included in sample_sizes like the old detector did).
                base_t = rng.uniform(0, 5)
                cx = rng.uniform(0, 100)
                cy = rng.uniform(0, 100)
                for i in range(rng.randint(8, 14)):
                    boxes.append((base_t + i * 0.1, cx - 3, cy - 3, cx + 3, cy + 3))
            else:
                base_t = rng.uniform(-3, 3)
                cx = rng.uniform(-50, 650)
                cy = rng.uniform(-50, 450)
                for i in range(n):
                    t = round(base_t + i * rng.choice([0.0, 0.05, 0.1, 0.3]), 4)
                    if rng.random() < 0.25:
                        t = round(base_t + rng.uniform(-1, 15), 4)
                    w = rng.choice([0.0, 4.0, 6.0, 8.0, 20.0, rng.uniform(0.5, 30.0)])
                    h = rng.choice([0.0, 4.0, 6.0, 8.0, 20.0, rng.uniform(0.5, 30.0)])
                    cx += rng.uniform(-10, 10)
                    cy += rng.uniform(-10, 10)
                    box = (t, cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
                    if rng.random() < 0.05:
                        # Integer coordinates still compare exactly like numpy median did.
                        box = tuple(int(v) for v in box)
                    boxes.append(box)
                if rng.random() < 0.2:
                    rng.shuffle(boxes)
            tracks.append(ArtifactTrack(db_track_id=tid, kind=kind, team_id=10, boxes=boxes))
        got = geometry.ball_positions(tracks)
        assert got == _old_ball_positions(tracks)
        assert got.trajectories == _old_ball_trajectories(tracks, min_median_size=-math.inf)
        assert got.sample_sizes == _old_sample_sizes(tracks)
        expected = _old_ball_data(tracks)
        assert got.trajectory_bounds == expected.trajectory_bounds
        for threshold in (0.0, 4.0, 6.0, 100.0, -1.0):
            assert geometry.ball_trajectories(tracks, min_median_size=threshold) == _old_ball_trajectories(
                tracks, min_median_size=threshold
            )
        assert geometry.ball_tracks(tracks) == [samples for samples, _size in _old_ball_trajectories(tracks)]


def test_ball_median_matches_numpy_exactly_even_and_odd():
    rng = random.Random(999)
    for count in range(1, 25):
        for _ in range(10):
            sizes = [rng.uniform(0.1, 100.0) for _ in range(count)]
            boxes = [(i * 0.1, 100.0, 100.0, 100.0 + size, 100.0 + size) for i, size in enumerate(sizes)]
            track = ArtifactTrack(db_track_id=1, kind="ball", team_id=None, boxes=boxes)
            got = geometry.ball_trajectories([track])
            expected = _old_ball_trajectories([track])
            assert got == expected


def _random_player_box_at_court(rng, x_court, y_court, width=30.0, height=60.0):
    cx = OX + x_court * SCALE + rng.uniform(-3, 3)
    y1 = OY + y_court * SCALE + rng.uniform(-3, 3)
    return (cx - width / 2, y1 - height, cx + width / 2, y1)


def _random_player_tracks_for_helpers(rng):
    tracks = []
    players_specs = []
    # Put several players right on the free-throw line and in the lane, plus random ones.
    anchors = [
        (5.8, 7.5),
        (22.2, 7.5),
        (2.5, 5.0),
        (3.5, 10.0),
        (12.0, 5.0),
        (15.0, 10.0),
        (8.0, 7.5),
    ]
    for i in range(rng.randint(3, 12)):
        if i < 4:
            ax, ay = anchors[i % len(anchors)]
            x, y = ax + rng.uniform(-0.2, 0.2), ay + rng.uniform(-0.2, 0.2)
        else:
            x, y = rng.uniform(0.5, 27.5), rng.uniform(0.5, 14.5)
        times = []
        t = rng.uniform(-2.0, 8.0)
        for _ in range(rng.randint(0, 18)):
            times.append(round(t + rng.choice([0.0, 0.05, 0.1, 0.2, 0.3, rng.uniform(0, 0.3)]), 3))
            t += 0.1
        if rng.random() < 0.1:
            times.append(times[0] if times else 0.0)
        if rng.random() < 0.25:
            rng.shuffle(times)
        boxes = []
        for time in times:
            if rng.random() < 0.05:
                time = time + 5.0
            boxes.append((time, *_random_player_box_at_court(rng, x, y)))
        tracks.append(ArtifactTrack(db_track_id=i + 1, kind="player", team_id=10 + (i % 2), boxes=boxes))
        players_specs.append((i + 1, x, y))
    if rng.random() < 0.5:
        tracks.append(ArtifactTrack(db_track_id=999, kind="player", team_id=10, boxes=[]))
    return tracks


def _random_ball_samples(rng, players):
    # Mix ball samples centered on player boxes (to force hits) with random free samples.
    samples = set()
    candidate_boxes = [box for p in players for box in p[2]]
    for _ in range(rng.randint(0, 45)):
        if candidate_boxes and rng.random() < 0.7:
            box = rng.choice(candidate_boxes)
            t = box[0] + rng.choice([0.0, 0.0, 0.05, -0.05, 0.051, -0.051, 0.1, -0.1, rng.uniform(-0.2, 0.2)])
            cx = (box[1] + box[3]) / 2 + rng.choice([0.0, 0.0, rng.uniform(-20, 20)])
            cy = (box[2] + box[4]) / 2 + rng.choice([0.0, 0.0, rng.uniform(-20, 20)])
        else:
            t = rng.uniform(-2.0, 10.0)
            cx, cy = rng.uniform(0, 640), rng.uniform(0, 420)
        samples.add((round(t, 6), round(cx, 6), round(cy, 6)))
    return sorted(samples)


def test_shot_helpers_match_naive_reference_randomized():
    rng = random.Random(5150)
    for _case in range(35):
        tracks = _random_player_tracks_for_helpers(rng)
        ctx = _ctx(tracks)
        players = geometry.player_timelines(tracks)
        players_list = list(players)
        ball_samples = _random_ball_samples(rng, players_list)
        homography = _homography()
        queries = []
        for _ in range(8):
            a = rng.uniform(-2.0, 10.0)
            b = a + rng.choice([-0.5, 0.0, 0.1, 0.3, 1.5, 3.0, 6.0])
            if rng.random() < 0.2:
                # Exact endpoint of a player interval or ball sample.
                all_times = [p[1][0] for p in players_list if p[1]] + [p[1][-1] for p in players_list if p[1]]
                all_times += [s[0] for s in ball_samples]
                if all_times:
                    a = rng.choice(all_times)
                    b = a + rng.choice([0.0, 0.1, 3.0])
            queries.append((a, b))
        for start_s, end_s in queries:
            assert shot._find_shooter(players, ball_samples, start_s, end_s) == _old_find_shooter(
                players_list, ball_samples, start_s, end_s
            )
            assert shot._nearest_shooter(players, ball_samples, start_s, end_s) == _old_nearest_shooter(
                players_list, ball_samples, start_s, end_s
            )
            assert shot._find_shooter(players_list, ball_samples, start_s, end_s) == _old_find_shooter(
                players_list, ball_samples, start_s, end_s
            )
            assert shot._free_throw_shooter(ctx, homography, players, start_s) == _old_free_throw_shooter(
                ctx, homography, players_list, start_s
            )
            for side in ("left", "right"):
                assert shot._lane_lineup_count(ctx, homography, players, start_s, side) == _old_lane_lineup_count(
                    ctx, homography, players_list, start_s, side
                )
            if players_list:
                track, times, boxes = rng.choice(players_list)
                assert shot._release_time(times, boxes, ball_samples, start_s, end_s) == _old_release_time(
                    times, boxes, ball_samples, start_s, end_s
                )
                anchor = start_s
                assert shot._grounded_foot_box(times, boxes, anchor) == _old_grounded_foot_box(times, boxes, anchor)
                if times:
                    exact_anchor = times[0]
                    assert shot._grounded_foot_box(times, boxes, exact_anchor) == _old_grounded_foot_box(
                        times, boxes, exact_anchor
                    )
                    assert shot._grounded_foot_box(times, boxes, times[0] - 1.0) == _old_grounded_foot_box(
                        times, boxes, times[0] - 1.0
                    )
                    assert shot._grounded_foot_box(times, boxes, times[0] + 1.0) == _old_grounded_foot_box(
                        times, boxes, times[0] + 1.0
                    )
        window = [(round(rng.uniform(-2, 10), 3), rng.uniform(0, 640), rng.uniform(0, 420)) for _ in range(20)]
        window.sort()
        assert rebound._nearest_gain(players, window) == _old_nearest_gain(players_list, window)
        assert rebound._nearest_gain(players_list, window) == _old_nearest_gain(players_list, window)


def _random_play_context(rng):
    tracks = []
    team_home = rng.choice([10, 20])
    team_away = 30 - team_home
    side = rng.choice(["left", "right"])
    hoop_u, hoop_v = (
        (OX + 1.575 * SCALE, OY + 7.5 * SCALE)
        if side == "left"
        else (
            OX + (28 - 1.575) * SCALE,
            OY + 7.5 * SCALE,
        )
    )
    start_t = round(rng.uniform(1.0, 4.0), 2)
    points = []
    if side == "left":
        shooter_x = rng.choice([5.8, 5.8, rng.uniform(2.0, 12.0)])
    else:
        shooter_x = rng.choice([22.2, 22.2, rng.uniform(16.0, 26.0)])
    shooter_y = rng.choice([7.5, 7.5, rng.uniform(2.0, 13.0)])
    sx = OX + shooter_x * SCALE
    sy = OY + shooter_y * SCALE - 20.0
    made = rng.random() < 0.55
    free_throw = rng.random() < 0.25
    if free_throw:
        shooter_x = 5.8 if side == "left" else 22.2
        shooter_y = 7.5
    # Ball starts in a teammate/shooter hand then travels toward the rim.
    for i in range(rng.randint(2, 5)):
        t = round(start_t - 0.8 + i * 0.1, 2)
        jitter = rng.uniform(-8, 8)
        points.append((t, sx + jitter, sy + rng.uniform(-5, 5)))
    flight_times = [round(start_t - 0.4 + i * 0.1, 2) for i in range(rng.randint(3, 9))]
    end_x = hoop_u if made else hoop_u + rng.choice([-18.0, 18.0, 25.0])
    end_y = hoop_v - 6.0 if made else hoop_v + rng.uniform(-5, 30)
    last = points[-1]
    for idx, t in enumerate(flight_times):
        frac = (idx + 1) / len(flight_times)
        u = last[1] + (end_x - last[1]) * frac + rng.uniform(-10, 10)
        v = last[2] + (end_y - last[2]) * frac - 25.0 * math.sin(math.pi * frac) + rng.uniform(-10, 10)
        points.append((t, u, v))
    if made:
        points.append((round(flight_times[-1] + 0.1, 2), hoop_u + rng.uniform(-3, 3), hoop_v + 15.0))
    ball_boxes = []
    for t, cx, cy in points:
        size = rng.choice([6.0, 8.0, 10.0, 16.0])
        ball_boxes.append((t, cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2))
    if rng.random() < 0.3:
        rng.shuffle(ball_boxes)
    tracks.append(ArtifactTrack(db_track_id=500, kind="ball", team_id=None, boxes=ball_boxes))
    if rng.random() < 0.25:
        tracks.append(
            ArtifactTrack(
                db_track_id=501,
                kind="ball",
                team_id=None,
                boxes=[(5.0 + i * 0.1, 300, 200, 304, 204) for i in range(9)],
            )
        )
    # Shooter track.
    shooter_times = [round(start_t - 0.6 + i * 0.1, 2) for i in range(rng.randint(8, 16))]
    if rng.random() < 0.2:
        rng.shuffle(shooter_times)
    shooter_boxes = []
    for t in shooter_times:
        if rng.random() < 0.1:
            continue
        shooter_boxes.append((t, *_player_box(shooter_x, shooter_y)))
    tracks.append(ArtifactTrack(db_track_id=1, kind="player", team_id=team_home, boxes=shooter_boxes))
    # Teammate / lane / rebounder players around the ball and rim.
    count = rng.randint(2, 5)
    for i in range(count):
        tid = i + 2
        team = team_home if i == 0 else team_away
        if i == 0 and rng.random() < 0.7:
            # Teammate has the ball before the shot.
            x, y = (points[0][1] - OX) / SCALE, (points[0][2] - OY) / SCALE
        elif free_throw and i in (1, 2):
            x, y = (2.5, 5.0) if side == "left" else (25.5, 5.0)
            if i == 2:
                y = 10.0
        elif not made and i == 1:
            x, y = (hoop_u - OX) / SCALE + rng.uniform(-1, 1), (hoop_v - OY) / SCALE + rng.uniform(0.5, 2.0)
        else:
            x, y = rng.uniform(1.5, 26.5), rng.uniform(1.5, 13.5)
        times = [round(start_t - 1.5 + j * 0.1, 2) for j in range(rng.randint(8, 25))]
        if rng.random() < 0.2:
            rng.shuffle(times)
        boxes = []
        for t in times:
            if rng.random() < 0.15:
                continue
            move = 0.0 if t < start_t + 0.2 else rng.uniform(-1.2, 1.2)
            boxes.append((t, *_player_box(x + move, y)))
        tracks.append(ArtifactTrack(db_track_id=tid, kind="player", team_id=team, boxes=boxes))
    return _ctx(tracks)


def test_run_all_matches_reference_detectors_randomized(monkeypatch):
    rng = random.Random(777)
    total_events = 0
    for _case in range(45):
        ctx = _random_play_context(rng)
        optimized = run_all(ctx)
        with monkeypatch.context() as m:
            _install_reference(m)
            expected = run_all(ctx)
        assert optimized == expected
        total_events += len(optimized)
        # Widening every trajectory bound disables bbox skipping; output must not change.
        prepared = geometry.ball_positions(ctx.tracks)
        widened = geometry.BallSamples(
            list(prepared),
            prepared.trajectories,
            [(-math.inf, math.inf, -math.inf, math.inf)] * len(prepared.trajectories),
            prepared.sample_sizes,
        )
        assert shot.detect(ctx, ball_samples=prepared) == shot.detect(ctx, ball_samples=widened)
    assert total_events > 0


def _detected_shot(kind, made, start_s, track_id, team_id, end_s=None):
    payload = {"made": made, "points": 2, "x": 5.0, "y": 7.0} if kind == "shot" else {"made": made}
    return DetectedEvent(
        type=kind,
        start_s=start_s,
        end_s=end_s,
        payload=payload,
        confidence=0.9,
        detector="test",
        detector_version="1",
        track_id=track_id,
        team_id=team_id,
    )


def test_assist_and_rebound_match_naive_reference_randomized():
    rng = random.Random(8080)
    rebound_events = 0
    for _case in range(25):
        tracks = _random_player_tracks_for_helpers(rng)
        ctx = _ctx(tracks)
        players = geometry.player_timelines(tracks)
        players_list = list(players)
        raw_samples = _random_ball_samples(rng, players_list)
        # Add concurrent clutter at the same timestamps as real samples; all_samples must preserve both.
        full_samples = sorted(
            [
                *raw_samples,
                *[(t, 0.0 if x >= 320 else 639.0, 0.0 if y >= 210 else 419.0) for t, x, y in raw_samples[::2]],
            ]
        )
        deduped = []
        last_t = None
        for sample in full_samples:
            if sample[0] != last_t:
                deduped.append(sample)
                last_t = sample[0]
        ball_samples = geometry.BallSamples(deduped, [], [], {}, all_samples=full_samples)
        shots = []
        for _i in range(rng.randint(1, 8)):
            kind = rng.choice(["shot", "shot", "shot", "free_throw", "rebound"])
            start = round(rng.uniform(-1.0, 8.0), 3)
            track_id = rng.choice([None, 1, 2, 3, 4, 5, 6, 7, 8, 999])
            team_id = rng.choice([None, 10, 20])
            end_s = None
            if kind == "shot" and rng.random() < 0.5:
                end_s = start + round(rng.uniform(0.1, 1.0), 3)
            if kind == "shot" and rng.random() < 0.5:
                made = True
            else:
                made = False
            shots.append(_detected_shot(kind, made, start, track_id, team_id, end_s))
        expected_assists = _old_assist_detect(ctx, shots, ball_samples=full_samples, players=players_list)
        got_assists = assist.detect(ctx, shots, ball_samples=ball_samples, players=players)
        assert got_assists == expected_assists
        expected_rebounds = _old_rebound_detect(ctx, shots, ball_samples=full_samples, players=players_list)
        got_rebounds = rebound.detect(ctx, shots, ball_samples=ball_samples, players=players)
        assert got_rebounds == expected_rebounds
        # Also exercise the plain-list fallback path and lazy default player timelines.
        assert assist.detect(ctx, shots, ball_samples=full_samples, players=players_list) == expected_assists
        assert rebound.detect(ctx, shots, ball_samples=full_samples, players=players_list) == expected_rebounds
        assert assist.detect(ctx, shots, ball_samples=ball_samples, players=players_list) == expected_assists
        assert rebound.detect(ctx, shots, ball_samples=ball_samples, players=players_list) == expected_rebounds
        if _case < 5:
            assert assist.detect(ctx, shots, ball_samples=ball_samples) == expected_assists
            assert rebound.detect(ctx, shots, ball_samples=ball_samples) == expected_rebounds
        rebound_events += len(got_rebounds)
    assert rebound_events > 0


def test_deterministic_assist_and_rebound_scenarios_match_reference():
    teammate = ArtifactTrack(
        db_track_id=2,
        kind="player",
        team_id=10,
        boxes=[(t, *_player_box(5.0, 7.5)) for t in (2.0, 2.2, 2.6, 3.0, 3.2)],
    )
    shooter = ArtifactTrack(
        db_track_id=1,
        kind="player",
        team_id=10,
        boxes=[(t, *_player_box(18.0, 7.5)) for t in (3.4, 3.6, 3.8, 4.0, 4.2, 4.4, 4.6, 4.8, 5.0)],
    )
    ball = ArtifactTrack(
        db_track_id=3,
        kind="ball",
        team_id=None,
        boxes=[
            (2.0, 138, 158, 142, 162),
            (2.2, 138, 158, 142, 162),
            (2.6, 138, 158, 142, 162),
            (3.0, 398, 158, 402, 162),
            (3.2, 398, 158, 402, 162),
            (4.0, 410, 150, 414, 154),
        ],
    )
    shot_ev = _detected_shot("shot", True, 5.0, 1, 10)
    ctx = _ctx([teammate, shooter, ball])
    players = geometry.player_timelines(ctx.tracks)
    got = assist.detect(ctx, [shot_ev], players=players)
    expected = _old_assist_detect(ctx, [shot_ev], players=list(players))
    assert got == expected
    assert len(got) == 1 and got[0].track_id == 2

    rebounder = ArtifactTrack(
        db_track_id=4,
        kind="player",
        team_id=20,
        boxes=[(round(5.4 + i * 0.1, 1), *_player_box(5.0, 7.5)) for i in range(11)],
    )
    rebound_ball = ArtifactTrack(
        db_track_id=5,
        kind="ball",
        team_id=None,
        boxes=[(t, 136, 156, 144, 164) for t in (5.0, 5.4, 5.6, 5.8, 6.0, 6.2, 6.4)],
    )
    miss = _detected_shot("shot", False, 5.0, 1, 10, end_s=5.5)
    rebound_ctx = _ctx([rebounder, rebound_ball])
    rebound_players = geometry.player_timelines(rebound_ctx.tracks)
    got_rebounds = rebound.detect(rebound_ctx, [miss], players=rebound_players)
    expected_rebounds = _old_rebound_detect(rebound_ctx, [miss], players=list(rebound_players))
    assert got_rebounds == expected_rebounds
    assert len(got_rebounds) == 1 and got_rebounds[0].track_id == 4


def _tail_event_context():
    shooter = _shot_player(10.0, 7.5, tid=4, team_id=10, times=tuple(i * 0.1 for i in range(13)))
    ball = _ball(
        [
            (0.0, 240, 160),
            (0.2, 240, 160),
            (0.4, 240, 160),
            (0.7, 150, 120),
            (0.8, 120, 140),
            (0.9, 90, 170),
        ]
    )
    return _ctx([shooter, ball])


def test_tail_extension_sample_sizes_match_full_copy_and_default(monkeypatch):
    ctx = _tail_event_context()
    prepared = geometry.ball_positions(ctx.tracks)
    baseline = shot.detect(ctx, ball_samples=prepared)
    assert len(baseline) == 1 and baseline[0].payload["made"] is True

    calls = []
    real_process_visit = shot._process_visit

    def capture(*args, **kwargs):
        result = real_process_visit(*args, **kwargs)
        if kwargs.get("extrapolated"):
            calls.append((args, kwargs, result))
        return result

    monkeypatch.setattr(shot, "_process_visit", capture)
    events = shot.detect(ctx, ball_samples=prepared)
    assert events == baseline
    assert len(calls) == 1
    args, kwargs, result = calls[0]
    hoop = args[1]
    extended = args[4]
    restricted_sizes = args[8]
    attribution_length = kwargs["attribution_length"]
    original_trajectory = extended[:attribution_length]
    extension = extended[attribution_length:]
    median_size = prepared.trajectories[0][1]
    extension_size = max(median_size, hoop.ball_diameter_px)
    expected_sizes = {sample: prepared.sample_sizes.get(sample, 0.0) for sample in extended}
    for sample in extension:
        expected_sizes[sample] = extension_size
    assert restricted_sizes == expected_sizes
    assert set(restricted_sizes) == set(extended)
    full_sizes = dict(prepared.sample_sizes)
    for sample in extension:
        full_sizes[sample] = extension_size
    full_result = real_process_visit(*args[:8], full_sizes, **kwargs)
    assert full_result == result
    assert events == [full_result]

    unrelated = {(2000.0 + index, 300.0, 200.0): 50.0 for index in range(400)}
    modified_sizes = dict(unrelated)
    for sample in original_trajectory[2:]:
        modified_sizes[sample] = 7.0
    for sample in extension:
        modified_sizes[sample] = 0.01
    variant = geometry.BallSamples(list(prepared), prepared.trajectories, prepared.trajectory_bounds, modified_sizes)
    calls.clear()
    variant_events = shot.detect(ctx, ball_samples=variant)
    assert variant_events == events
    assert len(calls) == 1
    variant_args, variant_kwargs, variant_result = calls[0]
    variant_sizes = variant_args[8]
    expected_variant = {sample: modified_sizes.get(sample, 0.0) for sample in extended}
    for sample in extension:
        expected_variant[sample] = extension_size
    assert variant_sizes == expected_variant
    assert variant_sizes[original_trajectory[0]] == 0.0
    assert variant_sizes[original_trajectory[1]] == 0.0
    assert not (set(variant_sizes) & set(unrelated))
    full_variant_sizes = dict(modified_sizes)
    for sample in extension:
        full_variant_sizes[sample] = extension_size
    full_variant_result = real_process_visit(*variant_args[:8], full_variant_sizes, **variant_kwargs)
    assert full_variant_result == variant_result == events[0]


def test_detect_many_tail_trajectories_keeps_same_events():
    ctx = _tail_event_context()
    prepared = geometry.ball_positions(ctx.tracks)
    baseline = shot.detect(ctx, ball_samples=prepared)
    assert len(baseline) == 1 and baseline[0].payload["made"] is True

    trajectories = list(prepared.trajectories)
    bounds = list(prepared.trajectory_bounds)
    sizes = dict(prepared.sample_sizes)
    samples = list(prepared)
    for index in range(1000):
        base_t = 100.0 + index
        trajectory = [
            (base_t + offset, 71.5 + distance, 190.0) for offset, distance in ((0.0, 56.0), (0.1, 48.0), (0.2, 40.0))
        ]
        trajectories.append((trajectory, 6.0))
        xs = [sample[1] for sample in trajectory]
        ys = [sample[2] for sample in trajectory]
        bounds.append((min(xs), max(xs), min(ys), max(ys)))
        for sample in trajectory:
            sizes[sample] = 6.0
        samples.extend(trajectory)
    many = geometry.BallSamples(samples, trajectories, bounds, sizes)
    assert shot.detect(ctx, ball_samples=many) == baseline


def _mapping_event(kind, related=None, tag=0):
    return DetectedEvent(
        type=kind,
        start_s=float(tag),
        payload={},
        confidence=0.5,
        detector="d",
        detector_version="1",
        related=related,
    )


def _old_related_index(detected, event):
    if event.related is None:
        return None
    return next((i for i, candidate in enumerate(detected) if candidate is event.related), None)


def test_run_all_related_index_matches_identity_first_occurrence(monkeypatch):
    first = _mapping_event("shot", tag=1)
    equal_copy = _mapping_event("shot", tag=1)
    assert first == equal_copy and first is not equal_copy
    second = _mapping_event("shot", tag=2)
    missing = _mapping_event("shot", tag=99)
    events = [
        first,
        equal_copy,
        second,
        first,
        _mapping_event("assist", first),
        _mapping_event("assist", equal_copy),
        _mapping_event("assist", missing),
        _mapping_event("assist", None),
        _mapping_event("rebound", second),
        _mapping_event("rebound", first),
    ]
    shots = events[:4]
    assists = events[4:8]
    rebounds = events[8:]
    import hoopstats.pipeline.detectors as pkg

    monkeypatch.setattr(pkg.shot, "detect", lambda c, **kwargs: shots)
    monkeypatch.setattr(pkg.assist, "detect", lambda c, _shots, **kwargs: assists)
    monkeypatch.setattr(pkg.rebound, "detect", lambda c, _shots, **kwargs: rebounds)
    out = run_all(_ctx([]))
    assert [c.related_index for c in out] == [_old_related_index(events, event) for event in events]
    assert [c.related_index for c in out] == [None, None, None, None, 0, 1, None, None, 2, 0]


def test_run_all_related_index_handles_ten_thousand_events(monkeypatch):
    import hoopstats.pipeline.detectors as pkg

    count = 10_000
    shots = [_mapping_event("shot", tag=i) for i in range(count)]
    assists = [_mapping_event("assist", shots[i % count], tag=i) for i in range(count)]
    monkeypatch.setattr(pkg.shot, "detect", lambda c, **kwargs: shots)
    monkeypatch.setattr(pkg.assist, "detect", lambda c, _shots, **kwargs: assists)
    monkeypatch.setattr(pkg.rebound, "detect", lambda c, _shots, **kwargs: [])
    out = run_all(_ctx([]))
    assert len(out) == 2 * count
    assert all(c.related_index is None for c in out[:count])
    assert [c.related_index for c in out[count:]] == list(range(count))


def _view_ctx(tracks, segments, *, duration_s=10.0):
    homography = _homography()
    return base.DetectorContext(
        game_id=1,
        duration_s=duration_s,
        court_standard="FIBA",
        calibration={
            "source": "manual",
            "homography": homography,
            "segments": [{"start_s": start_s, "end_s": end_s, "homography": homography} for start_s, end_s in segments],
        },
        width=W,
        height=H,
        tracks=tracks,
    )


def _check_shot_index(ctx, *, ball_samples=None, players=None):
    got = shot.detect(ctx, ball_samples=ball_samples, players=players)
    expected = _old_shot_detect(ctx, ball_samples=ball_samples, players=players)
    assert got == expected
    return got


def test_shot_view_index_matches_brute_force_across_views_and_partitions():
    rng = random.Random(314159)
    total_events = 0
    for case in range(8):
        ctx = _random_play_context(rng)
        prepared = geometry.ball_positions(ctx.tracks)
        players = geometry.player_timelines(ctx.tracks)
        baseline = _check_shot_index(ctx, ball_samples=prepared, players=players)
        total_events += len(baseline)
        event_times = sorted({e.start_s for e in baseline} | {e.end_s for e in baseline if e.end_s is not None})
        split = event_times[len(event_times) // 2] if event_times else 5.0
        segment_cases = [
            [(0.0, 10.0)],
            [(0.0, None)],
            [(-3.0, None)],
            [(0.0, split), (split, 10.0)],
            [(-5.0, -1.0), (-1.0, split), (split, 10.0)],
            [(0.0, 10.0), (0.0, 10.0)],
            [(0.0, 7.0), (5.0, 10.0), (2.0, None)],
            [(0.0, 10.0), (3.0, 3.0), (4.0, 2.0)],
            [(-2000.0, 2000.0), (0.0, 10.0), (1.0, 2.0)],
            [(-2000.0, None), (0.0, 5.0), (5.0, 10.0)],
        ]
        for nseg in (2, 3, 5, 10, 50):
            edges = [0.0] + sorted(rng.uniform(0.0, 10.0) for _ in range(nseg - 1)) + [10.0]
            segment_cases.append([(edges[i], edges[i + 1]) for i in range(nseg)])
        if case == 0:
            edges = [0.0] + [10.0 * i / 200 for i in range(1, 200)] + [10.0]
            segment_cases.append([(edges[i], edges[i + 1]) for i in range(200)])
        for segments in segment_cases:
            view_ctx = _view_ctx(ctx.tracks, segments)
            got = _check_shot_index(view_ctx, ball_samples=prepared, players=players)
            if segments == [(0.0, 10.0), (0.0, 10.0)]:
                assert got == baseline
        invalid_ctx = _view_ctx(ctx.tracks, [(3.0, 3.0), (4.0, 2.0)])
        assert _check_shot_index(invalid_ctx, ball_samples=prepared, players=players) == baseline
    assert total_events > 0


def test_shot_view_index_tail_recovery_and_strict_view_boundaries():
    ctx = _tail_event_context()
    prepared = geometry.ball_positions(ctx.tracks)
    players = geometry.player_timelines(ctx.tracks)
    baseline = _check_shot_index(ctx, ball_samples=prepared, players=players)
    assert len(baseline) == 1 and baseline[0].payload["made"] is True
    views = shot._calibration_views(ctx.calibration, ctx.court_standard, ctx.width, ctx.height)
    enter_t = None
    for hoop in views[0][1]:
        tail = shot._extrapolate_tail(prepared.trajectories[0][0], hoop, 0.0, None)
        if tail is not None:
            enter_t = tail[3]
            break
    assert enter_t is not None
    last_t = prepared.trajectories[0][0][-1][0]
    after_enter_t = math.nextafter(enter_t, math.inf)
    cases = [
        [(0.0, enter_t)],
        [(0.0, after_enter_t)],
        [(enter_t, None)],
        [(last_t, None)],
        [(last_t, enter_t)],
        [(last_t, after_enter_t)],
        [(enter_t + 0.01, None)],
        [(-1.0, 0.5), (0.5, enter_t - 0.01)],
        [(0.8, enter_t + 0.1), (0.9, enter_t + 0.2), (enter_t, None)],
    ]
    results = []
    extra_views = [(20.0, 21.0), (21.0, 22.0)]
    for segments in cases:
        view_ctx = _view_ctx(ctx.tracks, [*segments, *extra_views])
        results.append(_check_shot_index(view_ctx, ball_samples=prepared, players=players))
    assert results[0] == []
    assert len(results[1]) == 1
    assert len(results[2]) == 1
    assert len(results[3]) == 1
    assert results[4] == []


def test_shot_view_index_handles_unusual_direct_ball_samples():
    def bounds_for(trajectory):
        if not trajectory:
            return (0.0, 0.0, 0.0, 0.0)
        xs = [sample[1] for sample in trajectory]
        ys = [sample[2] for sample in trajectory]
        return (min(xs), max(xs), min(ys), max(ys))

    def check(ctx, players, base_sizes, trajectories):
        bounds = [bounds_for(trajectory) for trajectory, _size in trajectories]
        samples = [sample for trajectory, _size in trajectories for sample in trajectory]
        ball = geometry.BallSamples(samples, trajectories, bounds, dict(base_sizes))
        return _check_shot_index(ctx, ball_samples=ball, players=players)

    tail_ctx = _view_ctx(_tail_event_context().tracks, [(0.0, 3.0), (3.0, 6.0), (6.0, 10.0)])
    tail_prepared = geometry.ball_positions(tail_ctx.tracks)
    tail_players = geometry.player_timelines(tail_ctx.tracks)
    tail_trajectory, tail_size = tail_prepared.trajectories[0]
    tail_sizes = tail_prepared.sample_sizes
    base_tail = check(tail_ctx, tail_players, tail_sizes, [(list(tail_trajectory), tail_size)])
    assert len(base_tail) == 1
    unsorted_tail = [tail_trajectory[2], tail_trajectory[0], tail_trajectory[1], *tail_trajectory[3:]]
    assert len(check(tail_ctx, tail_players, tail_sizes, [(unsorted_tail, tail_size)])) == 1
    long_span_tail = [(-300.0, 9999.0, 9999.0), *tail_trajectory]
    assert len(check(tail_ctx, tail_players, tail_sizes, [(long_span_tail, tail_size)])) == 1
    future_head_tail = [(100.0, 9999.0, 9999.0), *tail_trajectory]
    assert len(check(tail_ctx, tail_players, tail_sizes, [(future_head_tail, tail_size)])) == 1
    assert len(check(tail_ctx, tail_players, tail_sizes, [([], tail_size), (list(tail_trajectory), tail_size)])) == 1
    assert check(tail_ctx, tail_players, tail_sizes, [(list(tail_trajectory), 0.1)]) == []
    empty = geometry.BallSamples([], [], [], {})
    assert _check_shot_index(tail_ctx, ball_samples=empty, players=tail_players) == []

    shot_tracks = list(_three_pt_made())
    shot_ctx = _view_ctx(shot_tracks, [(0.0, 3.0), (3.0, 6.0), (6.0, 10.0)])
    shot_prepared = geometry.ball_positions(shot_tracks)
    shot_players = geometry.player_timelines(shot_tracks)
    shot_trajectory, shot_size = shot_prepared.trajectories[0]
    shot_sizes = shot_prepared.sample_sizes
    base_shot = check(shot_ctx, shot_players, shot_sizes, [(list(shot_trajectory), shot_size)])
    assert len(base_shot) > 0
    nan_tail = [*shot_trajectory, (math.nan, 9999.0, 9999.0)]
    assert len(check(shot_ctx, shot_players, shot_sizes, [(nan_tail, shot_size)])) == len(base_shot)
    nan_head = [(math.nan, 9999.0, 9999.0), *shot_trajectory]
    assert len(check(shot_ctx, shot_players, shot_sizes, [(nan_head, shot_size)])) == len(base_shot)
    unsorted_shot = [shot_trajectory[-1], *shot_trajectory[:-1]]
    check(shot_ctx, shot_players, shot_sizes, [(unsorted_shot, shot_size)])
    check(shot_ctx, shot_players, shot_sizes, [(list(shot_trajectory), 0.1)])


def test_calibration_views_reuses_projection_for_repeated_homography(monkeypatch):
    homography = _homography()
    scaled = [[value * 2.0 for value in row] for row in homography]
    singular = [[0.0, 0.0, 0.0] for _ in range(3)]
    calls = []
    real_project = geometry.project_hoops

    def counted_project(*args, **kwargs):
        calls.append(1)
        return real_project(*args, **kwargs)

    monkeypatch.setattr(geometry, "project_hoops", counted_project)
    calibration_data = {
        "segments": [
            {"start_s": 0.0, "end_s": 1.0, "homography": homography},
            {"start_s": 1.0, "end_s": 2.0, "homography": [row[:] for row in homography]},
            {
                "start_s": 2.0,
                "end_s": 3.0,
                "homography": homography,
                "hoop_offsets_px": {"left": [-12.0, 0.0]},
            },
            {
                "start_s": 3.0,
                "end_s": 4.0,
                "homography": homography,
                "hoop_offsets_px": {"left": [-12.0, 0.0]},
            },
            {"start_s": 4.0, "end_s": 5.0, "homography": scaled},
            {"start_s": 5.0, "end_s": 6.0, "homography": singular},
            {"start_s": 6.0, "end_s": 7.0, "homography": [row[:] for row in singular]},
            {"start_s": 7.0, "end_s": 7.0, "homography": homography},
        ]
    }
    views = shot._calibration_views(calibration_data, "FIBA", W, H)
    expected = real_project(homography, "FIBA", W, H)
    offset_expected = real_project(homography, "FIBA", W, H, hoop_offsets={"left": (-12.0, 0.0)})
    assert len(views) == 5
    assert len(calls) == 4
    assert views[0][1] == expected and views[1][1] == expected
    assert views[2][1] == offset_expected and views[3][1] == offset_expected
    assert views[4][1] == real_project(scaled, "FIBA", W, H)


def test_calibration_views_does_not_alias_malformed_homography_keys():
    valid = [[1, 8, 0], [8, 2, 7], [1, 0, 8]]
    malformed = ["180", "827", "108"]
    for first, second in ((malformed, valid), (valid, malformed)):
        views = shot._calibration_views(
            {
                "segments": [
                    {"start_s": 0.0, "end_s": 1.0, "homography": first},
                    {"start_s": 1.0, "end_s": 2.0, "homography": second},
                ]
            },
            "FIBA",
            640,
            420,
        )
        assert len(views) == 1
        assert views[0][0] == valid


def test_shot_view_index_randomized_segments_match_brute_force():
    rng = random.Random(424242)
    total_events = 0
    for case in range(12):
        ctx = _random_play_context(rng)
        prepared = geometry.ball_positions(ctx.tracks)
        players = geometry.player_timelines(ctx.tracks)
        baseline = _check_shot_index(ctx, ball_samples=prepared, players=players)
        total_events += len(baseline)
        nseg = (1, 2, 3, 5, 10, 50, 200)[case % 7]
        if nseg == 1:
            start_s = rng.choice([-5.0, 0.0, 1.0])
            end_s = rng.choice([None, 10.0, 20.0])
            segments = [(start_s, end_s)]
        else:
            edges = [0.0] + sorted(rng.uniform(-1.0, 11.0) for _ in range(nseg - 1)) + [10.0]
            segments = [(edges[i], edges[i + 1]) for i in range(nseg)]
            if case % 3 == 0:
                segments.append((rng.uniform(-2.0, 5.0), rng.uniform(5.0, 12.0)))
            if case % 4 == 0:
                segments.extend([(4.0, 4.0), (5.0, 2.0)])
        view_ctx = _view_ctx(ctx.tracks, segments)
        _check_shot_index(view_ctx, ball_samples=prepared, players=players)
    assert total_events > 0
