import random

import pytest

from hoopstats.events import CandidateEvent
from hoopstats.pipeline.detectors import DetectedEvent, DetectorContext, assist, rebound
from hoopstats.pipeline.tracking import ArtifactTrack

W, H = 640, 420


def _track(tid, kind, boxes, team=None):
    return ArtifactTrack(db_track_id=tid, kind=kind, team_id=team, boxes=boxes)


def _ctx(tracks):
    return DetectorContext(
        game_id=1, duration_s=20.0, court_standard="FIBA", calibration=None, width=W, height=H, tracks=tracks
    )


def _shot_ev(made=True, track_id=1, team_id=10, start_s=5.0, end_s=None):
    return DetectedEvent(
        type="shot",
        start_s=start_s,
        end_s=end_s,
        payload={"made": made, "points": 2, "x": 5.0, "y": 7.0},
        confidence=0.95,
        detector="trajectory-shot",
        detector_version="1",
        track_id=track_id,
        team_id=team_id,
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


def test_rebound_needs_two_samples_and_miss():
    player = _track(4, "player", [(t, *_box(200)) for t in (5.4, 5.6, 5.8, 6.0)], team=20)
    one_sample = _track(3, "ball", [(5.0, 500, 100, 504, 104), (5.6, 198, 198, 202, 202), (6.2, 500, 100, 504, 104)])
    assert rebound.detect(_ctx([player, one_sample]), [_shot_ev(made=False)]) == []
    two_samples = _track(3, "ball", [(5.0, 500, 100, 504, 104), (5.6, 198, 198, 202, 202), (5.8, 198, 198, 202, 202)])
    assert rebound.detect(_ctx([player, two_samples]), [_shot_ev(made=True)]) == []
    assert rebound.detect(_ctx([player, two_samples]), []) == []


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

    monkeypatch.setattr(pkg.shot, "detect", lambda c, **kwargs: [shot_ev])
    monkeypatch.setattr(pkg.assist, "detect", lambda c, shots, **kwargs: [assist_ev])
    monkeypatch.setattr(pkg.rebound, "detect", lambda c, shots, **kwargs: [rebound_ev])
    out = pkg.run_all(ctx)
    assert [c.type for c in out] == ["shot", "assist", "rebound"]
    assert all(isinstance(c, CandidateEvent) for c in out)
    assert out[0].related_index is None
    assert out[1].related_index == 0 and out[2].related_index == 0


def test_assist_and_rebound_confidence_scales_with_evidence():
    teammate = _track(2, "player", [(t, *_box(300)) for t in (4.2, 4.6)], team=10)
    shooter = _track(1, "player", [(t, *_box(400)) for t in (4.4, 4.6, 4.8, 5.0)], team=10)
    ball = _track(
        3,
        "ball",
        [
            (4.2, 298, 198, 302, 202),
            (4.6, 300, 198, 304, 202),
            (4.8, 398, 198, 402, 202),
            (4.9, 400, 150, 404, 154),
        ],
    )
    assists = assist.detect(_ctx([teammate, shooter, ball]), [_shot_ev()])
    assert len(assists) == 1 and assists[0].confidence >= 0.8

    rebounder = _track(4, "player", [(t, *_box(200)) for t in (5.0, 5.1, 5.2)], team=20)
    quick = _track(3, "ball", [(5.1, 198, 198, 202, 202), (5.2, 198, 198, 202, 202)])
    rebounds = rebound.detect(_ctx([rebounder, quick]), [_shot_ev(made=False)])
    assert len(rebounds) == 1 and rebounds[0].confidence >= 0.8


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
    assert rebound.detect(_ctx([player, flight]), [_shot_ev(made=False, end_s=5.5)]) != []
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
