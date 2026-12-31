import random
from dataclasses import replace

import pytest

from hoopstats.events import CandidateEvent
from hoopstats.pipeline import geometry
from hoopstats.pipeline.detectors import DetectedEvent, DetectorContext, assist, rebound
from hoopstats.pipeline.tracking import ArtifactTrack

W, H = 640, 420


def _track(tid, kind, boxes, team=None):
    return ArtifactTrack(db_track_id=tid, kind=kind, team_id=team, boxes=boxes)


def _ctx(tracks):
    return DetectorContext(
        game_id=1, duration_s=20.0, court_standard="FIBA", calibration=None, width=W, height=H, tracks=tracks
    )


def _shot_ev(made=True, track_id=1, team_id=10, start_s=5.0, end_s=None, *, x=5.0, y=7.0, hoop=None):
    hoop_x, hoop_y = hoop if hoop is not None else (None, None)
    return DetectedEvent(
        type="shot",
        start_s=start_s,
        end_s=end_s,
        payload={"made": made, "points": 2, "x": x, "y": y},
        confidence=0.95,
        detector="trajectory-shot",
        detector_version="1",
        track_id=track_id,
        team_id=team_id,
        hoop_x=hoop_x,
        hoop_y=hoop_y,
    )


def _box(cx, cy=200):
    return (cx - 20, cy - 60, cx + 20, cy)


def test_assist_found_from_pass_chain():
    teammate = _track(2, "player", [(t, *_box(300)) for t in (2.0, 2.2, 2.6, 3.0, 3.2)], team=10)
    shooter = _track(1, "player", [(t, *_box(400)) for t in (3.4, 3.6, 3.8, 4.0, 4.2, 4.4, 4.6, 4.8, 5.0)], team=10)
    ball = _track(
        3,
        "ball",
        [
            (2.0, 298, 198, 302, 202),
            (2.2, 298, 198, 302, 202),
            (2.6, 300, 198, 304, 202),  # in teammate hands
            (3.0, 400, 198, 404, 202),
            (3.2, 400, 198, 404, 202),  # arrives at shooter
            (3.6, 400, 150, 404, 154),
            (4.0, 420, 120, 424, 124),
        ],
    )
    got = assist.detect(_ctx([teammate, shooter, ball]), [_shot_ev()])
    assert len(got) == 1
    ev = got[0]
    assert ev.type == "assist" and ev.track_id == 2 and ev.team_id == 10 and ev.start_s == 5.0
    assert ev.related is not None and ev.related.type == "shot"
    assert ev.payload == {} and ev.confidence < 0.8
    assert (ev.detector, ev.detector_version) == (assist.DETECTOR_NAME, assist.DETECTOR_VERSION)


def test_assist_requires_same_team_and_pass_to_shooter():
    teammate = _track(2, "player", [(t, *_box(300)) for t in (2.0, 2.4, 2.8, 3.0)], team=20)  # opponent
    shooter = _track(1, "player", [(t, *_box(400)) for t in (3.4, 3.6, 4.0, 4.4, 4.8, 5.0)], team=10)
    ball = _track(
        3,
        "ball",
        [
            (2.0, 298, 198, 302, 202),
            (2.4, 298, 198, 302, 202),
            (3.4, 400, 198, 404, 202),
            (3.6, 400, 198, 404, 202),
            (4.0, 420, 120, 424, 124),
        ],
    )
    assert assist.detect(_ctx([teammate, shooter, ball]), [_shot_ev()]) == []
    assert assist.detect(_ctx([teammate, shooter, ball]), [_shot_ev(made=False)]) == []
    # teammate had the ball, but it went to nobody on the shooting team before the shot
    teammate_same = _track(2, "player", [(t, *_box(300)) for t in (2.0, 2.4, 2.8, 3.0)], team=10)
    shooter_far = _track(1, "player", [(t, *_box(500)) for t in (3.4, 3.6, 4.0, 4.4, 4.8, 5.0)], team=10)
    ball2 = _track(3, "ball", [(2.0, 298, 198, 302, 202), (2.4, 298, 198, 302, 202), (3.0, 420, 120, 424, 124)])
    assert assist.detect(_ctx([teammate_same, shooter_far, ball2]), [_shot_ev()]) == []


def test_rebound_after_miss():
    player = _track(4, "player", [(t, *_box(200)) for t in (5.4, 5.6, 5.8, 6.0, 6.2)], team=20)
    ball = _track(
        3,
        "ball",
        [
            (5.0, 500, 100, 504, 104),
            (5.2, 400, 150, 404, 154),
            (5.6, 196, 198, 204, 202),
            (5.8, 198, 198, 202, 202),
            (6.0, 199, 198, 201, 202),
        ],
    )
    got = rebound.detect(_ctx([player, ball]), [_shot_ev(made=False)])
    assert len(got) == 1
    ev = got[0]
    assert ev.type == "rebound" and ev.track_id == 4 and ev.team_id == 20
    assert ev.start_s == pytest.approx(5.6) and ev.payload == {} and ev.confidence >= 0.8
    assert ev.related is not None and ev.related.type == "shot"


def test_rebound_requires_confident_parent_shot():
    player = _track(4, "player", [(t, *_box(200)) for t in (5.4, 5.6, 5.8, 6.0, 6.2)], team=20)
    ball = _track(
        3,
        "ball",
        [
            (5.0, 500, 100, 504, 104),
            (5.2, 400, 150, 404, 154),
            (5.6, 196, 198, 204, 202),
            (5.8, 198, 198, 202, 202),
            (6.0, 199, 198, 201, 202),
        ],
    )
    weak = replace(_shot_ev(made=False), confidence=0.84)
    assert rebound.detect(_ctx([player, ball]), [weak]) == []
    strong = replace(_shot_ev(made=False), confidence=0.85)
    assert len(rebound.detect(_ctx([player, ball]), [strong])) == 1


def test_rebound_rejects_implausibly_long_parent_miss_flight():
    player = _track(4, "player", [(t, *_box(200)) for t in (8.2, 8.4, 8.6)], team=20)
    ball = _track(
        3,
        "ball",
        [
            (8.2, 196, 198, 204, 202),
            (8.4, 198, 198, 202, 202),
        ],
    )
    assert rebound.detect(_ctx([player, ball]), [_shot_ev(made=False, start_s=5.0, end_s=8.0)]) == []
    plausible = rebound.detect(_ctx([player, ball]), [_shot_ev(made=False, start_s=5.0, end_s=7.0)])
    assert len(plausible) == 1


def test_rebound_gain_after_max_delay_is_rejected():
    player = _track(4, "player", [(t, *_box(200)) for t in (7.6, 7.8, 8.0)], team=20)
    ball = _track(
        3,
        "ball",
        [
            (7.6, 196, 198, 204, 202),
            (7.8, 198, 198, 202, 202),
            (8.0, 199, 198, 201, 202),
        ],
    )
    assert rebound.detect(_ctx([player, ball]), [_shot_ev(made=False, start_s=5.0)]) == []


def test_run_all_drops_rebounds_without_delivered_parent(monkeypatch):
    import hoopstats.pipeline.detectors as pkg

    delivered_shot = _shot_ev(made=False)
    orphan = DetectedEvent(
        type="rebound",
        start_s=5.4,
        payload={},
        confidence=0.9,
        detector=rebound.DETECTOR_NAME,
        detector_version=rebound.DETECTOR_VERSION,
        track_id=4,
        team_id=20,
    )
    foreign_parent = DetectedEvent(
        type="rebound",
        start_s=5.6,
        payload={},
        confidence=0.9,
        detector=rebound.DETECTOR_NAME,
        detector_version=rebound.DETECTOR_VERSION,
        track_id=4,
        team_id=20,
        related=_shot_ev(made=False, start_s=1.0),
    )
    valid = DetectedEvent(
        type="rebound",
        start_s=5.8,
        payload={},
        confidence=0.9,
        detector=rebound.DETECTOR_NAME,
        detector_version=rebound.DETECTOR_VERSION,
        track_id=4,
        team_id=20,
        related=delivered_shot,
    )
    monkeypatch.setattr(pkg.shot, "detect", lambda c, **kwargs: [delivered_shot])
    monkeypatch.setattr(pkg.assist, "detect", lambda c, shots, **kwargs: [])
    monkeypatch.setattr(pkg.rebound, "detect", lambda c, shots, **kwargs: [orphan, foreign_parent, valid])
    out = pkg.run_all(_ctx([]))
    assert [(event.type, event.start_s, event.related_index) for event in out] == [
        ("shot", 5.0, None),
        ("rebound", 5.8, 0),
    ]


def test_rebound_needs_two_samples_and_miss():
    player = _track(4, "player", [(t, *_box(200)) for t in (5.4, 5.6, 5.8, 6.0)], team=20)
    one_sample = _track(3, "ball", [(5.0, 500, 100, 504, 104), (5.6, 198, 198, 202, 202), (6.2, 500, 100, 504, 104)])
    assert rebound.detect(_ctx([player, one_sample]), [_shot_ev(made=False)]) == []
    two_samples = _track(3, "ball", [(5.0, 500, 100, 504, 104), (5.6, 198, 198, 202, 202), (5.8, 198, 198, 202, 202)])
    assert rebound.detect(_ctx([player, two_samples]), [_shot_ev(made=True)]) == []
    assert rebound.detect(_ctx([player, two_samples]), []) == []


def test_run_all_suppresses_impossible_shot_sequences_and_distant_shots(monkeypatch):
    import hoopstats.pipeline.detectors as pkg
    from hoopstats.pipeline.detectors import DetectedEvent

    def ev(start, made, conf, x, hoop_x):
        return DetectedEvent(
            type="shot",
            start_s=start,
            payload={"made": made, "points": 3, "x": x, "y": 7.0},
            confidence=conf,
            detector="trajectory-shot",
            detector_version="1",
            hoop_x=hoop_x,
            hoop_y=7.5,
        )

    kept = ev(10.0, True, 0.9, 5.0, 1.575)
    opposite = ev(11.0, True, 0.9, 20.0, 26.425)
    distant = ev(20.0, False, 0.9, 20.0, 1.575)
    monkeypatch.setattr(pkg.shot, "detect", lambda c, **kwargs: [kept, opposite, distant])
    monkeypatch.setattr(pkg.assist, "detect", lambda c, shots, **kwargs: [])
    monkeypatch.setattr(pkg.rebound, "detect", lambda c, shots, **kwargs: [])
    out = pkg.run_all(_ctx([]))
    assert [c.start_s for c in out] == [10.0]


def test_live_player_gate_rejects_shot_with_no_players_on_court():
    import hoopstats.pipeline.detectors as pkg
    from hoopstats import calibration
    from hoopstats.pipeline import geometry
    from hoopstats.pipeline.detectors import DetectedEvent

    pts = [
        {"u": 40, "v": 40, "x": 0, "y": 0},
        {"u": 600, "v": 40, "x": 28, "y": 0},
        {"u": 600, "v": 340, "x": 28, "y": 15},
        {"u": 40, "v": 340, "x": 0, "y": 15},
    ]
    ctx = _ctx([_track(i, "player", [(t, 0, 0, 10, 10) for t in (4.9, 5.0, 5.2)]) for i in range(1, 7)])
    ctx = DetectorContext(
        game_id=1,
        duration_s=20.0,
        court_standard="FIBA",
        calibration={"source": "manual", "homography": calibration.compute_homography(pts)},
        width=640,
        height=420,
        tracks=ctx.tracks,
    )
    event = DetectedEvent(
        type="shot",
        start_s=5.0,
        payload={"made": False, "points": 2, "x": 5.0, "y": 7.0},
        confidence=0.9,
        detector="trajectory-shot",
        detector_version="1",
        hoop_x=1.575,
        hoop_y=7.5,
    )
    players = geometry.player_timelines(ctx.tracks)
    assert pkg._filter_shots(ctx, [event], players) == []


def test_live_player_gate_skips_when_calibration_does_not_cover_event():
    import hoopstats.pipeline.detectors as pkg
    from hoopstats import calibration
    from hoopstats.pipeline import geometry
    from hoopstats.pipeline.detectors import DetectedEvent

    pts = [
        {"u": 40, "v": 40, "x": 0, "y": 0},
        {"u": 600, "v": 40, "x": 28, "y": 0},
        {"u": 600, "v": 340, "x": 28, "y": 15},
        {"u": 40, "v": 340, "x": 0, "y": 15},
    ]
    homography = calibration.compute_homography(pts)
    tracks = [_track(i, "player", [(t, 0, 0, 10, 10) for t in (4.9, 5.0, 5.2)]) for i in range(1, 7)]
    ctx = DetectorContext(
        game_id=1,
        duration_s=20.0,
        court_standard="FIBA",
        calibration={
            "source": "manual",
            "homography": homography,
            "segments": [{"start_s": 10.0, "end_s": 20.0, "homography": homography}],
        },
        width=640,
        height=420,
        tracks=tracks,
    )
    event = DetectedEvent(
        type="shot",
        start_s=5.0,
        payload={"made": False, "points": 2, "x": 5.0, "y": 7.0},
        confidence=0.9,
        detector="trajectory-shot",
        detector_version="1",
        hoop_x=1.575,
        hoop_y=7.5,
    )
    players = geometry.player_timelines(ctx.tracks)
    assert pkg._scene_players(ctx, players, (4.5, 7.0)) == (None, None)
    assert pkg._filter_shots(ctx, [event], players) == [event]


def test_run_all_registers_detectors_and_relations(monkeypatch):
    assert set(__import__("hoopstats.pipeline.detectors", fromlist=["DETECTOR_REGISTRY"]).DETECTOR_REGISTRY) == {
        "shot",
        "assist",
        "rebound",
    }
    ctx = _ctx([])
    shot_ev = _shot_ev()
    assist_ev = DetectedEvent(
        type="assist",
        start_s=5.0,
        payload={},
        confidence=0.7,
        detector="d",
        detector_version="1",
        track_id=2,
        team_id=10,
        related=shot_ev,
    )
    rebound_ev = DetectedEvent(
        type="rebound",
        start_s=5.6,
        payload={},
        confidence=0.6,
        detector="d",
        detector_version="1",
        track_id=4,
        team_id=20,
        related=shot_ev,
    )
    import hoopstats.pipeline.detectors as pkg

    captured = {}

    def fake_shot(c, **kwargs):
        captured["shot_views"] = kwargs.get("views")
        return [shot_ev]

    def fake_rebound(c, shots, **kwargs):
        captured["rebound_views"] = kwargs.get("views")
        return [rebound_ev]

    monkeypatch.setattr(pkg.shot, "detect", fake_shot)
    monkeypatch.setattr(pkg.assist, "detect", lambda c, shots, **kwargs: [assist_ev])
    monkeypatch.setattr(pkg.rebound, "detect", fake_rebound)
    out = pkg.run_all(ctx)
    assert [c.type for c in out] == ["shot", "assist", "rebound"]
    assert all(isinstance(c, CandidateEvent) for c in out)
    assert out[0].related_index is None
    assert out[1].related_index == 0 and out[2].related_index == 0
    assert captured["rebound_views"] is captured["shot_views"]


def test_rebound_uses_passed_calibration_views(monkeypatch):
    cal, _near_x, rebounder, ball = _near_rebound_tracks()
    ctx = _calibrated_ctx(cal, rebounder, ball)
    views = geometry.calibration_views(cal, "FIBA", 640, 420)
    monkeypatch.setattr(geometry, "calibration_views", lambda *args, **kwargs: pytest.fail("recomputed views"))
    got = rebound.detect(ctx, [_shot_ev(made=False, end_s=5.0, hoop=(1.575, 7.5))], views=views)
    assert len(got) == 1


def test_rebound_window_starts_when_shot_reaches_rim():
    player = _track(4, "player", [(t, *_box(200)) for t in (5.1, 5.2, 5.8, 5.9)], team=20)
    flight = _track(
        3,
        "ball",
        [
            (5.1, 196, 198, 204, 202),
            (5.2, 198, 198, 202, 202),
            (5.8, 198, 198, 202, 202),
            (5.9, 199, 198, 201, 202),
        ],
    )
    got = rebound.detect(_ctx([player, flight]), [_shot_ev(made=False, end_s=5.5)])
    assert got[0].start_s == pytest.approx(5.8)
    only_flight = _track(3, "ball", [(5.1, 196, 198, 204, 202), (5.2, 198, 198, 202, 202)])
    assert rebound.detect(_ctx([player, only_flight]), [_shot_ev(made=False, end_s=5.5)]) == []


def _player_timeline(tid, boxes, team=20):
    track = _track(tid, "player", boxes, team=team)
    return track, [box[0] for box in boxes], boxes


def test_rebound_nearest_gain_parity_with_full_player_scan(monkeypatch):
    monkeypatch.setattr(rebound, "NEAREST_MAX_GAP_RATIO", 0.5)
    rng = random.Random(1234)
    window_start, window_end = 5.0, 9.0
    players = [
        _player_timeline(1, []),
        _player_timeline(2, [(t, *_box(200)) for t in (2.0, 3.0, 4.999)]),
        _player_timeline(3, [(t, *_box(200)) for t in (9.001, 10.0)]),
        _player_timeline(4, [(5.0, *_box(200))]),
        _player_timeline(5, [(9.0, *_box(200))]),
        _player_timeline(6, [(4.0, *_box(200)), (10.0, *_box(200))]),
        _player_timeline(7, [(t, *_box(200)) for t in (4.0, 5.2, 5.8, 8.5, 10.0)]),
    ]
    for tid in range(8, 20):
        boxes = []
        for _ in range(rng.randint(0, 6)):
            t = round(rng.uniform(0.0, 14.0), 2)
            cx, cy = rng.uniform(0.0, 400.0), rng.uniform(0.0, 250.0)
            size = rng.uniform(5.0, 60.0)
            boxes.append((t, cx, cy, cx + size, cy + size * rng.uniform(0.5, 2.0)))
        boxes.sort(key=lambda box: box[0])
        players.append(_player_timeline(tid, boxes))
    active = [p for p in players if p[1] and p[1][0] <= window_end and p[1][-1] >= window_start]
    for _ in range(100):
        window = [
            (round(rng.uniform(window_start, window_end), 2), rng.uniform(0.0, 400.0), rng.uniform(0.0, 250.0))
            for _ in range(rng.randint(1, 8))
        ]
        window.sort()
        assert rebound._nearest_gain(active, window) == rebound._nearest_gain(players, window)


def test_rebound_fallback_scans_only_active_players(monkeypatch):
    players = [
        _player_timeline(1, []),
        _player_timeline(2, [(t, *_box(200)) for t in (1.0, 4.999)]),
        _player_timeline(3, [(t, *_box(200)) for t in (9.001, 12.0)]),
        _player_timeline(4, [(5.0, *_box(200))]),
        _player_timeline(5, [(9.0, *_box(200))]),
        _player_timeline(6, [(t, *_box(600)) for t in (4.0, 5.5, 8.0, 10.0)]),
    ]
    seen = []

    def fake_nearest(player_list, window):
        seen.append([p[0].db_track_id for p in player_list])
        return None

    monkeypatch.setattr(rebound, "_nearest_gain", fake_nearest)
    ball_samples = [(5.5, 100.0, 100.0), (6.0, 100.0, 100.0)]
    assert rebound.detect(_ctx([]), [_shot_ev(made=False)], ball_samples=ball_samples, players=players) == []
    assert seen == [[4, 5, 6]]


def test_concurrent_ball_clutter_does_not_mask_assist_or_double_count_rebound():
    teammate = _track(2, "player", [(t, *_box(300)) for t in (4.2, 4.6)], team=10)
    shooter = _track(1, "player", [(t, *_box(400)) for t in (4.4, 4.6, 4.8, 5.0)], team=10)
    # An earlier clutter track shares timestamps with the real ball track.
    clutter = _track(10, "ball", [(4.2, 10, 10, 14, 14), (4.6, 10, 10, 14, 14), (4.8, 10, 10, 14, 14)])
    real_ball = _track(
        20,
        "ball",
        [
            (4.2, 298, 198, 302, 202),
            (4.6, 300, 198, 304, 202),
            (4.8, 398, 198, 402, 202),
            (4.9, 400, 150, 404, 154),
        ],
    )
    assists = assist.detect(_ctx([teammate, shooter, clutter, real_ball]), [_shot_ev()])
    assert len(assists) == 1 and assists[0].track_id == 2

    # Two concurrent ball boxes at the exact same timestamp must not count as MIN_SAMPLES=2.
    rebounder = _track(4, "player", [(t, *_box(200)) for t in (5.0, 5.2, 5.4)], team=20)
    same_t_a = _track(30, "ball", [(5.2, 196, 196, 200, 200)])
    same_t_b = _track(31, "ball", [(5.2, 200, 196, 204, 200)])
    assert rebound.detect(_ctx([rebounder, same_t_a, same_t_b]), [_shot_ev(made=False)]) == []


def _rebound_cal():
    from hoopstats import calibration

    scale, ox, oy = 20.0, 40.0, 40.0
    H = calibration.compute_homography(
        [
            {"u": ox, "v": oy, "x": 0.0, "y": 0.0},
            {"u": ox + 28 * scale, "v": oy, "x": 28.0, "y": 0.0},
            {"u": ox + 28 * scale, "v": oy + 15 * scale, "x": 28.0, "y": 15.0},
            {"u": ox, "v": oy + 15 * scale, "x": 0.0, "y": 15.0},
        ]
    )
    return {"source": "manual", "homography": H}, scale, ox, oy


def test_rebound_far_from_hoop_or_out_of_bounds_is_capped_for_review():
    cal, scale, ox, oy = _rebound_cal()
    # Rebounder at court (25.0, 7.5) is ~23.4 m away from a missed shot at the left hoop (1.575, 7.5).
    far_x = ox + 25.0 * scale
    far_y = oy + 7.5 * scale
    far_player = _track(4, "player", [(t, far_x - 15, far_y - 60, far_x + 15, far_y) for t in (5.0, 5.2, 5.4)], team=20)
    ball = _track(
        3,
        "ball",
        [(5.2, far_x - 2, far_y - 30, far_x + 2, far_y - 26), (5.4, far_x - 2, far_y - 30, far_x + 2, far_y - 26)],
    )
    ctx = DetectorContext(
        game_id=1,
        duration_s=20.0,
        court_standard="FIBA",
        calibration=cal,
        width=640,
        height=420,
        tracks=[far_player, ball],
    )
    got = rebound.detect(ctx, [_shot_ev(made=False, end_s=5.0)])
    assert len(got) == 1
    assert got[0].confidence == pytest.approx(rebound.UNTRUSTED_REBOUND_CONFIDENCE_CAP)
    assert got[0].confidence < 0.80

    # A rebounder projected past the sideline margin is capped even when near the left hoop.
    oob_x = ox + 29.0 * scale
    oob_player = _track(4, "player", [(t, oob_x - 15, far_y - 60, oob_x + 15, far_y) for t in (5.2, 5.4, 5.6)], team=20)
    oob_ball = _track(
        3,
        "ball",
        [(5.4, oob_x - 2, far_y - 30, oob_x + 2, far_y - 26), (5.6, oob_x - 2, far_y - 30, oob_x + 2, far_y - 26)],
    )
    oob_ctx = DetectorContext(
        game_id=1,
        duration_s=20.0,
        court_standard="FIBA",
        calibration=cal,
        width=640,
        height=420,
        tracks=[oob_player, oob_ball],
    )
    oob = rebound.detect(oob_ctx, [_shot_ev(made=False, end_s=5.0)])
    assert len(oob) == 1
    assert oob[0].confidence == pytest.approx(rebound.UNTRUSTED_REBOUND_CONFIDENCE_CAP)
    assert oob[0].confidence < 0.80


def _near_rebound_tracks():
    cal, scale, ox, oy = _rebound_cal()
    x = ox + 2.5 * scale
    y = oy + 7.5 * scale
    rebounder = _track(4, "player", [(t, x - 15, y - 60, x + 15, y) for t in (5.0, 5.2, 5.4)], team=20)
    ball = _track(
        3,
        "ball",
        [
            (5.2, x - 2, y - 30, x + 2, y - 26),
            (5.4, x - 2, y - 30, x + 2, y - 26),
        ],
    )
    return cal, x, rebounder, ball


def _calibrated_ctx(calibration, rebounder, ball):
    return DetectorContext(
        game_id=1,
        duration_s=20.0,
        court_standard="FIBA",
        calibration=calibration,
        width=640,
        height=420,
        tracks=[rebounder, ball],
    )


def test_rebound_uses_attacked_hoop_instead_of_nearest_hoop_to_shooter():
    cal, _near_x, rebounder, ball = _near_rebound_tracks()
    ctx = _calibrated_ctx(cal, rebounder, ball)
    # Deep heave from x=20 attacking the left hoop (1.575, 7.5); nearest hoop to the shooter is the right hoop.
    got = rebound.detect(ctx, [_shot_ev(made=False, end_s=5.0, x=20.0, y=7.5, hoop=(1.575, 7.5))])
    assert len(got) == 1 and got[0].confidence >= 0.80
    # Legacy events without hoop coordinates still fall back to the shooter's nearest hoop.
    legacy = rebound.detect(ctx, [_shot_ev(made=False, end_s=5.0, x=20.0, y=7.5)])
    assert len(legacy) == 1
    assert legacy[0].confidence == pytest.approx(rebound.UNTRUSTED_REBOUND_CONFIDENCE_CAP)


def test_rebound_location_gate_is_fail_closed_on_view_gap_or_invalid_projection():
    cal, near_x, rebounder, ball = _near_rebound_tracks()
    shot_ev = _shot_ev(made=False, end_s=5.0, hoop=(1.575, 7.5))

    gap_cal = {
        **cal,
        "segments": [
            {"start_s": 0.0, "end_s": 4.0, "homography": cal["homography"]},
            {"start_s": 6.0, "end_s": 10.0, "homography": cal["homography"]},
        ],
    }
    gap = rebound.detect(_calibrated_ctx(gap_cal, rebounder, ball), [shot_ev])
    assert len(gap) == 1 and gap[0].confidence == pytest.approx(rebound.UNTRUSTED_REBOUND_CONFIDENCE_CAP)

    # Valid homography for rim projection, but the rebounder's foot pixel projects to infinity.
    singular = [list(row) for row in cal["homography"]]
    singular[2] = [1.0, 0.0, -near_x]
    singular_ctx = _calibrated_ctx({"source": "manual", "homography": singular}, rebounder, ball)
    invalid = rebound.detect(singular_ctx, [shot_ev])
    assert len(invalid) == 1 and invalid[0].confidence == pytest.approx(rebound.UNTRUSTED_REBOUND_CONFIDENCE_CAP)


def test_rebound_malformed_shot_or_unusable_calibration_fails_closed():
    cal, _near_x, rebounder, ball = _near_rebound_tracks()
    ctx = _calibrated_ctx(cal, rebounder, ball)
    malformed = DetectedEvent(
        type="shot",
        start_s=5.0,
        payload={"made": False, "points": 2},
        confidence=0.95,
        detector="test",
        detector_version="1",
        track_id=1,
        team_id=10,
    )
    got = rebound.detect(ctx, [malformed])
    assert len(got) == 1 and got[0].confidence == pytest.approx(rebound.UNTRUSTED_REBOUND_CONFIDENCE_CAP)

    unusable = rebound.detect(
        _calibrated_ctx({"source": "manual"}, rebounder, ball),
        [_shot_ev(made=False, end_s=5.0, hoop=(1.575, 7.5))],
    )
    assert len(unusable) == 1 and unusable[0].confidence == pytest.approx(rebound.UNTRUSTED_REBOUND_CONFIDENCE_CAP)


def test_rebound_location_gate_missing_box_at_gain_is_fail_closed():
    cal, scale, ox, oy = _rebound_cal()
    near_x = ox + 2.5 * scale
    near_y = oy + 7.5 * scale
    ctx = DetectorContext(
        game_id=1,
        duration_s=20.0,
        court_standard="FIBA",
        calibration=cal,
        width=640,
        height=420,
        tracks=[],
    )
    track = _track(4, "player", [(4.0, near_x - 15, near_y - 60, near_x + 15, near_y)], team=20)
    timeline = (track, [4.0], [(4.0, near_x - 15, near_y - 60, near_x + 15, near_y)])
    views = geometry.calibration_views(cal, "FIBA", 640, 420)
    shot_ev = _shot_ev(made=False, end_s=5.0, hoop=(1.575, 7.5))
    assert rebound._rebound_location_trustworthy(ctx, views, shot_ev, timeline, 5.2, 0.2) is False


def test_rebound_fallback_matches_player_timeline_by_identity(monkeypatch):
    cal, scale, ox, oy = _rebound_cal()
    near_x = ox + 2.5 * scale
    near_y = oy + 7.5 * scale
    far_x = ox + 29.0 * scale
    far_track = _track(
        None, "player", [(t, far_x - 15, near_y - 60, far_x + 15, near_y) for t in (5.0, 5.2, 5.4)], team=10
    )
    near_track = _track(
        None, "player", [(t, near_x - 15, near_y - 60, near_x + 15, near_y) for t in (5.0, 5.2, 5.4)], team=20
    )
    ctx = DetectorContext(
        game_id=1,
        duration_s=20.0,
        court_standard="FIBA",
        calibration=cal,
        width=640,
        height=420,
        tracks=[far_track, near_track],
    )
    players = geometry.player_timelines(ctx.tracks)
    monkeypatch.setattr(rebound, "_nearest_gain", lambda active, window: (5.2, near_track, 0.0))
    got = rebound.detect(
        ctx,
        [_shot_ev(made=False, end_s=5.0, hoop=(1.575, 7.5))],
        ball_samples=[(5.2, 10.0, 10.0), (5.4, 10.0, 10.0)],
        players=players,
    )
    assert len(got) == 1
    assert got[0].team_id == 20
    assert got[0].confidence >= 0.80


def _rebound_setup(court_x, court_y=7.5):
    cal, scale, ox, oy = _rebound_cal()
    cx = ox + court_x * scale
    cy = oy + court_y * scale
    rebounder = _track(4, "player", [(t, cx - 15, cy - 60, cx + 15, cy) for t in (5.0, 5.2, 5.4)], team=20)
    ball = _track(
        3,
        "ball",
        [
            (5.2, cx - 2, cy - 30, cx + 2, cy - 26),
            (5.4, cx - 2, cy - 30, cx + 2, cy - 26),
        ],
    )
    ctx = DetectorContext(
        game_id=1,
        duration_s=20.0,
        court_standard="FIBA",
        calibration=cal,
        width=640,
        height=420,
        tracks=[rebounder, ball],
    )
    return ctx


def _free_throw_ev(*, end_s=5.0, hoop=None, confidence=0.84):
    hoop_x, hoop_y = hoop if hoop is not None else (None, None)
    return DetectedEvent(
        type="free_throw",
        start_s=5.0,
        end_s=end_s,
        payload={"made": False},
        confidence=confidence,
        detector="trajectory-shot",
        detector_version="1",
        track_id=1,
        team_id=10,
        hoop_x=hoop_x,
        hoop_y=hoop_y,
    )


def test_rebound_free_throw_miss_uses_location_gate():
    far = rebound.detect(_rebound_setup(25.0), [_free_throw_ev(hoop=(1.575, 7.5))])
    assert len(far) == 1 and far[0].confidence == pytest.approx(rebound.UNTRUSTED_REBOUND_CONFIDENCE_CAP)

    near = rebound.detect(_rebound_setup(2.5), [_free_throw_ev(hoop=(1.575, 7.5))])
    assert len(near) == 1 and near[0].confidence >= 0.80

    legacy = rebound.detect(_rebound_setup(2.5), [_free_throw_ev()])
    assert len(legacy) == 1 and legacy[0].confidence == pytest.approx(rebound.UNTRUSTED_REBOUND_CONFIDENCE_CAP)

    too_weak = _free_throw_ev(hoop=(1.575, 7.5), confidence=0.79)
    assert rebound.detect(_rebound_setup(2.5), [too_weak]) == []


def test_rebound_legacy_shot_out_of_bounds_fails_closed():
    ctx = _rebound_setup(25.0)
    valid = rebound.detect(ctx, [_shot_ev(made=False, end_s=5.0, x=25.0, y=7.5)])
    assert len(valid) == 1 and valid[0].confidence >= 0.80
    invalid = rebound.detect(ctx, [_shot_ev(made=False, end_s=5.0, x=999.0, y=7.5)])
    assert len(invalid) == 1 and invalid[0].confidence == pytest.approx(rebound.UNTRUSTED_REBOUND_CONFIDENCE_CAP)


@pytest.mark.parametrize(
    ("event_type", "payload", "hoop", "expected"),
    [
        ("shot", {"made": False, "points": 2, "x": 2.5, "y": 7.5}, None, True),
        ("shot", {"made": False, "points": 2, "x": 25.0, "y": 7.5}, None, False),
        ("shot", {"made": False, "points": 2, "x": 999.0, "y": 7.5}, None, False),
        ("shot", {"made": False, "points": 2, "x": 2.5, "y": 99.0}, None, False),
        ("free_throw", {"made": False}, (1.575, 7.5), True),
        ("free_throw", {"made": False}, None, False),
    ],
)
def test_rebound_location_gate_independent_expectations(event_type, payload, hoop, expected):
    cal, scale, ox, oy = _rebound_cal()
    x = ox + 2.5 * scale
    y = oy + 7.5 * scale
    track = _track(4, "player", [(5.0, x - 15, y - 60, x + 15, y)], team=20)
    timeline = (track, [5.0], [(5.0, x - 15, y - 60, x + 15, y)])
    ctx = DetectorContext(
        game_id=1,
        duration_s=20.0,
        court_standard="FIBA",
        calibration=cal,
        width=640,
        height=420,
        tracks=[track],
    )
    hoop_x, hoop_y = hoop if hoop is not None else (None, None)
    ev = DetectedEvent(
        type=event_type,
        start_s=5.0,
        payload=payload,
        confidence=0.95,
        detector="test",
        detector_version="1",
        track_id=1,
        team_id=10,
        hoop_x=hoop_x,
        hoop_y=hoop_y,
    )
    views = geometry.calibration_views(cal, "FIBA", 640, 420)
    assert rebound._rebound_location_trustworthy(ctx, views, ev, timeline, 5.0, 0.2) is expected
