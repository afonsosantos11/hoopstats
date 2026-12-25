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
