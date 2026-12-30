import math
import random

import pytest

from hoopstats import calibration
from hoopstats.pipeline import geometry
from hoopstats.pipeline.detectors import base, shot
from hoopstats.pipeline.tracking import ArtifactTrack

W, H = 640, 420
SCALE = 20.0
OX, OY = 40.0, 40.0


def _homography():
    pts = [
        {"u": OX, "v": OY, "x": 0, "y": 0},
        {"u": OX + 28 * SCALE, "v": OY, "x": 28, "y": 0},
        {"u": OX + 28 * SCALE, "v": OY + 15 * SCALE, "x": 28, "y": 15},
        {"u": OX, "v": OY + 15 * SCALE, "x": 0, "y": 15},
    ]
    return calibration.compute_homography(pts)


def _ctx(tracks, cal=True, standard="FIBA"):
    return base.DetectorContext(
        game_id=1,
        duration_s=10.0,
        court_standard=standard,
        calibration={"source": "manual", "homography": _homography()} if cal else None,
        width=W,
        height=H,
        tracks=tracks,
    )


def _player(x_court, y_court=7.5, tid=1, team_id=10, times=(0.0, 0.1, 0.2, 0.3, 0.4, 0.5)):
    cx = OX + x_court * SCALE
    y1 = OY + y_court * SCALE
    x0, x1, y0 = cx - 15, cx + 15, y1 - 60
    return ArtifactTrack(db_track_id=tid, kind="player", team_id=team_id, boxes=[(t, x0, y0, x1, y1) for t in times])


def _ball(points, tid=99, kind="ball"):
    return ArtifactTrack(
        db_track_id=tid, kind=kind, team_id=None, boxes=[(t, cx - 3, cy - 3, cx + 3, cy + 3) for t, cx, cy in points]
    )


def _moving_player(x_court, y_court, move_t, tid=1, team_id=10):
    times = [round(-0.4 + i * 0.1, 2) for i in range(24)]
    boxes = []
    for t in times:
        x = x_court if t < move_t else 10.0
        cx = OX + x * SCALE
        y1 = OY + y_court * SCALE
        boxes.append((t, cx - 15, y1 - 60, cx + 15, y1))
    return ArtifactTrack(db_track_id=tid, kind="player", team_id=team_id, boxes=boxes)


LEFT_HOOP = (OX + 1.575 * SCALE, OY + 7.5 * SCALE)  # (71.5, 190)
RIGHT_HOOP = (OX + 26.425 * SCALE, OY + 7.5 * SCALE)  # (568.5, 190)


def _three_pt_made():
    shooter = _player(18.0, 7.5)
    sx = OX + 18.0 * SCALE  # (400, 190); box x 385..415, y 130..190
    pts = [
        (0.0, sx, 160),
        (0.2, sx, 160),
        (0.4, sx, 160),
        (0.5, sx, 160),
        (0.6, 430, 130),
        (0.7, 470, 115),
        (0.8, 510, 130),
        (0.9, 550, 170),
        (1.0, RIGHT_HOOP[0], RIGHT_HOOP[1]),
        (1.1, RIGHT_HOOP[0], RIGHT_HOOP[1] + 20),
    ]
    return shooter, _ball(pts)


def test_made_three_pointer_with_clear_shooter():
    shooter, ball = _three_pt_made()
    got = shot.detect(_ctx([shooter, ball]))
    assert len(got) == 1
    ev = got[0]
    assert ev.type == "shot" and ev.payload["made"] is True and ev.payload["points"] == 3
    assert ev.payload["x"] == pytest.approx(18.0, abs=0.5) and ev.payload["y"] == pytest.approx(7.5, abs=0.5)
    assert ev.hoop_x == pytest.approx(26.425) and ev.hoop_y == pytest.approx(7.5)
    assert ev.track_id == 1 and ev.team_id == 10
    assert ev.confidence == pytest.approx(0.98)
    assert ev.start_s == pytest.approx(0.5) and ev.end_s == pytest.approx(1.0)
    assert (ev.detector, ev.detector_version) == (shot.DETECTOR_NAME, shot.DETECTOR_VERSION)


def test_clean_make_confirms_even_when_ball_is_only_in_expanded_box():
    shooter = _player(18.0, 7.5)
    # Ball only inside expanded box (x=419 is between the box edge 415 and the expanded edge 421), not inside the box itself
    pts = [
        (0.0, 419, 160),
        (0.2, 419, 160),
        (0.4, 419, 160),
        (0.5, 419, 160),
        (0.6, 470, 120),
        (0.7, 500, 110),
        (0.8, 530, 130),
        (0.9, 555, 170),
        (1.0, RIGHT_HOOP[0], RIGHT_HOOP[1]),
        (1.1, RIGHT_HOOP[0], RIGHT_HOOP[1] + 20),
    ]
    got = shot.detect(_ctx([shooter, _ball(pts)]))
    assert len(got) == 1
    assert got[0].confidence >= 0.85


def test_weak_miss_with_distant_shooter_and_short_track_stays_pending():
    shooter = _player(18.0, 7.5)
    pts = [
        (0.0, 480, 100),
        (0.1, 560, 170),
        (0.2, 580, 200),
    ]
    got = shot.detect(_ctx([shooter, _ball(pts)]))
    assert len(got) == 1
    assert got[0].payload["made"] is False
    assert got[0].confidence < 0.85


def test_missed_shot_two_pointer():
    shooter = _player(5.0, 7.5, tid=2)
    sho, sy = OX + 5.0 * SCALE, LEFT_HOOP[1] - 20  # x=140, y=170
    pts = [
        (0.0, sho, sy),
        (0.2, sho, sy),
        (0.4, sho, sy),
        (0.6, 110, 120),
        (0.8, 80, 150),
        (0.9, LEFT_HOOP[0] - 8, LEFT_HOOP[1] + 6),
        (1.0, LEFT_HOOP[0] - 20, LEFT_HOOP[1] + 24),
    ]
    got = shot.detect(_ctx([shooter, _ball(pts)]))
    assert len(got) == 1
    ev = got[0]
    assert ev.payload["made"] is False and ev.payload["points"] == 2
    assert ev.track_id == 2


def test_no_shooter_or_no_calibration_or_out_of_court():
    _, ball = _three_pt_made()
    assert shot.detect(_ctx([ball])) == []
    shooter, ball = _three_pt_made()
    assert shot.detect(_ctx([shooter, ball], cal=False)) == []
    # shooter's feet map outside the court (y = 20 m > 15 m), so no location can be assigned
    outside = ArtifactTrack(
        db_track_id=3,
        kind="player",
        team_id=10,
        boxes=[(t, 400 - 15, 380, 400 + 15, 440) for t in (0.0, 0.2, 0.4, 0.5)],
    )
    pts = [
        (0.0, 400, 410),
        (0.2, 400, 410),
        (0.4, 400, 410),
        (0.5, 400, 410),
        (0.6, 430, 330),
        (0.7, 470, 260),
        (0.8, 510, 220),
        (0.9, 550, 200),
        (1.0, RIGHT_HOOP[0], RIGHT_HOOP[1]),
        (1.1, RIGHT_HOOP[0], RIGHT_HOOP[1] + 20),
    ]
    assert shot.detect(_ctx([outside, _ball(pts)])) == []


def test_hoop_projection_and_boundaries():
    hoops = geometry.project_hoops(_homography(), "FIBA", W, H)
    assert [(h.side, round(h.u, 1), round(h.v, 1)) for h in hoops] == [("left", 71.5, 190.0), ("right", 568.5, 190.0)]
    assert all(4.0 <= h.radius_px <= 5.0 for h in hoops)
    shifted = geometry.project_hoops(_homography(), "FIBA", W, H, hoop_offsets={"left": (-12.0, 3.0)})
    assert (shifted[0].u, shifted[0].v) == pytest.approx((hoops[0].u - 12.0, hoops[0].v + 3.0))
    assert shifted[1] == hoops[1]
    zoom = calibration.compute_homography(
        [
            {"u": 0, "v": 0, "x": 0, "y": 5},
            {"u": 640, "v": 0, "x": 8, "y": 5},
            {"u": 640, "v": 480, "x": 8, "y": 11},
            {"u": 0, "v": 480, "x": 0, "y": 11},
        ]
    )
    visible = geometry.project_hoops(zoom, "FIBA", W, H)
    assert [h.side for h in visible] == ["left"]
    assert geometry.hoop_court_points("FIBA") == [(1.575, 7.5), (26.425, 7.5)]
    assert geometry.hoop_court_points("NBA") == [(1.6, 7.62), (27.05, 7.62)]


def test_window_samples_uses_inclusive_time_bounds():
    samples = [(1.0, 10.0, 20.0), (2.0, 30.0, 40.0), (3.0, 50.0, 60.0)]
    assert geometry.window_samples(samples, 1.0, 2.0) == samples[:2]
    assert geometry.window_samples(samples, 2.0, 2.0) == [samples[1]]
    assert geometry.window_samples(samples, 2.0, 3.0, include_start=False) == [samples[2]]
    assert geometry.window_samples(samples, 4.0, 5.0) == []
    assert geometry.window_samples([], 0.0, 1.0) == []


def test_run_all_prepares_shared_ball_samples_once(monkeypatch):
    from hoopstats.pipeline.detectors import run_all

    calls = []
    original = geometry.ball_positions

    def spy(tracks):
        calls.append(1)
        return original(tracks)

    monkeypatch.setattr(geometry, "ball_positions", spy)
    assert run_all(_ctx([])) == []
    assert calls == [1]


def test_ball_positions_merges_sorts_and_dedupes_multiple_ball_tracks():
    first = ArtifactTrack(
        db_track_id=1, kind="ball", team_id=None, boxes=[(1.0, 100, 100, 110, 110), (0.0, 0, 0, 10, 10)]
    )
    second = ArtifactTrack(db_track_id=2, kind="ball", team_id=None, boxes=[(1.0, 0, 0, 10, 10), (2.0, 50, 50, 60, 60)])
    player = ArtifactTrack(db_track_id=3, kind="player", team_id=10, boxes=[(0.5, 0, 0, 10, 10)])
    got = geometry.ball_positions([first, second, player])
    assert got == [(0.0, 5.0, 5.0), (1.0, 105.0, 105.0), (2.0, 55.0, 55.0)]
    assert geometry.ball_positions([]) == []


def test_ball_positions_ignores_long_stationary_false_tracks():
    static = ArtifactTrack(
        db_track_id=1,
        kind="ball",
        team_id=None,
        boxes=[(i * 0.1, 100 + i, 100, 110 + i, 110) for i in range(10)],
    )
    short_static = ArtifactTrack(
        db_track_id=2,
        kind="ball",
        team_id=None,
        boxes=[(10 + i * 0.1, 300, 300, 308, 308) for i in range(7)],
    )
    moving = ArtifactTrack(
        db_track_id=3,
        kind="ball",
        team_id=None,
        boxes=[(20 + i * 0.1, 400 + 10 * i, 400, 408 + 10 * i, 408) for i in range(10)],
    )
    got = geometry.ball_positions([static, short_static, moving])
    assert [sample[0] for sample in got if sample[1] < 250] == []
    assert len([sample for sample in got if 295 <= sample[1] <= 315]) == 7
    assert len([sample for sample in got if sample[1] >= 400]) == 10
    assert len(got) == 17


def test_made_shot_across_split_ball_tracks():
    shooter, ball = _three_pt_made()
    early = ArtifactTrack(db_track_id=98, kind="ball", team_id=None, boxes=list(ball.boxes[:4]))
    arc = ArtifactTrack(db_track_id=99, kind="ball", team_id=None, boxes=list(ball.boxes[4:]))
    got = shot.detect(_ctx([shooter, early, arc]))
    assert len(got) == 1
    event = got[0]
    assert event.payload["made"] is True and event.payload["points"] == 3
    assert event.track_id == 1


def test_non_invertible_homography_returns_no_candidates():
    shooter, ball = _three_pt_made()
    ctx = base.DetectorContext(
        game_id=1,
        duration_s=10.0,
        court_standard="FIBA",
        calibration={"source": "manual", "homography": [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]},
        width=W,
        height=H,
        tracks=[shooter, ball],
    )
    assert shot.detect(ctx) == []


def test_box_at_picks_nearest_box_within_tolerance():
    boxes = [(0.0, 0, 0, 10, 10), (0.06, 20, 20, 30, 30), (0.3, 40, 40, 50, 50)]
    times = [b[0] for b in boxes]
    assert geometry.box_at(times, boxes, 0.05) == (20, 20, 30, 30)
    assert geometry.box_at(times, boxes, 0.09) == (20, 20, 30, 30)
    assert geometry.box_at(times, boxes, 0.2) is None


def test_corner_shot_outside_straight_line_is_three_pointer():
    shooter = _player(2.5, 14.5)
    sx = OX + 2.5 * SCALE  # (90, 330); box x 75..105, y 270..330
    pts = [
        (0.0, sx, 320),
        (0.2, sx, 320),
        (0.4, sx, 320),
        (0.5, sx, 320),
        (0.6, sx + 10, 250),
        (0.7, sx, 180),
        (0.8, sx - 12, 185),
        (0.9, LEFT_HOOP[0], LEFT_HOOP[1]),
        (1.0, LEFT_HOOP[0], LEFT_HOOP[1] + 20),
    ]
    got = shot.detect(_ctx([shooter, _ball(pts)]))
    assert len(got) == 1
    assert got[0].payload["made"] is True and got[0].payload["points"] == 3
    # The straight corner segment runs from the baseline to the arc, so anywhere beyond
    # corner_half_width from the hoop centerline (y < 0.90 / y > 14.10 FIBA; 0.91 / 14.33 NBA) is a 3.
    assert geometry.is_three_point("FIBA", 1.575, 7.5, 1.575, 0.89) is True
    assert geometry.is_three_point("FIBA", 1.575, 7.5, 1.575, 0.91) is False
    assert geometry.is_three_point("FIBA", 1.575, 7.5, 2.5, 14.5) is True
    assert geometry.is_three_point("FIBA", 1.575, 7.5, 2.5, 13.8) is False
    assert geometry.is_three_point("FIBA", 26.425, 7.5, 26.425, 0.89) is True
    assert geometry.is_three_point("FIBA", 26.425, 7.5, 26.425, 0.91) is False
    assert geometry.is_three_point("NBA", 1.6, 7.62, 1.6, 0.90) is True
    assert geometry.is_three_point("NBA", 1.6, 7.62, 1.6, 0.92) is False
    assert geometry.is_three_point("NBA", 1.6, 7.62, 2.5, 14.8) is True
    assert geometry.is_three_point("NBA", 1.6, 7.62, 2.5, 14.0) is False
    assert geometry.is_three_point("NBA", 1.6, 7.62, 4.5, 14.8) is True


def test_projected_rims_use_rim_height_for_angled_cameras():
    import numpy as np

    width, height = 1280, 720
    focal, cx, cy = 800.0, width / 2, height / 2
    position = np.array([14.0, -8.0, 7.0])
    target = np.array([14.0, 7.5, 0.0])
    forward = target - position
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, np.array([0.0, 0.0, 1.0]))
    right /= np.linalg.norm(right)
    up = np.cross(right, forward)
    R = np.vstack([right, -up, forward])
    t = -R @ position

    def project_point(x, y, z):
        cam = R @ np.array([x, y, z]) + t
        return focal * cam[0] / cam[2] + cx, focal * cam[1] / cam[2] + cy

    H = calibration.compute_homography(
        [
            {"u": u, "v": v, "x": x, "y": y}
            for (x, y) in ((0, 0), (28, 0), (28, 15), (0, 15))
            for u, v in (project_point(x, y, 0.0),)
        ]
    )

    hoops = geometry.project_hoops(H, "FIBA", width, height)
    assert [h.side for h in hoops] == ["left", "right"]
    for hoop in hoops:
        expected = project_point(hoop.court_x, hoop.court_y, geometry.RIM_HEIGHT_M)
        floor = project_point(hoop.court_x, hoop.court_y, 0.0)
        assert (hoop.u, hoop.v) == pytest.approx(expected, abs=1e-6)
        assert abs(hoop.v - floor[1]) > 1.0


def test_made_shot_interpolates_ball_x_at_rim_plane():
    shooter = _player(18.0, 7.5)
    sx = OX + 18.0 * SCALE
    base = [
        (0.0, sx, 160),
        (0.2, sx, 160),
        (0.4, sx, 160),
        (0.5, sx, 160),
        (0.6, 430, 130),
        (0.7, 470, 115),
        (0.8, 530, 150),
    ]
    inside = _ball([*base, (0.9, RIGHT_HOOP[0] + 8, 180), (1.0, RIGHT_HOOP[0] - 2, 200)])
    got = shot.detect(_ctx([shooter, inside]))
    assert len(got) == 1 and got[0].payload["made"] is True

    outside = _ball([*base, (0.9, RIGHT_HOOP[0], 180), (1.0, RIGHT_HOOP[0] + 20, 200)])
    got = shot.detect(_ctx([shooter, outside]))
    assert len(got) == 1 and got[0].payload["made"] is False


def test_tiny_trailing_blob_cannot_create_a_made_shot():
    shooter, ball = _three_pt_made()
    boxes = []
    for t, x0, y0, x1, y1 in ball.boxes:
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        r = 3.0
        if t == ball.boxes[-1][0]:
            r = 0.25
        boxes.append((t, cx - r, cy - r, cx + r, cy + r))
    tiny_tail = ArtifactTrack(db_track_id=99, kind="ball", team_id=None, boxes=boxes)
    got = shot.detect(_ctx([shooter, tiny_tail]))
    assert all(not (e.type == "shot" and e.payload["made"]) for e in got)


def test_shot_that_bounces_back_clearly_above_rim_is_a_miss():
    shooter, ball = _three_pt_made()
    pts = [(box[0], (box[1] + box[3]) / 2, (box[2] + box[4]) / 2) for box in ball.boxes[:-2]]
    pts.extend(
        [
            (1.0, RIGHT_HOOP[0] + 4, RIGHT_HOOP[1] + 10),
            (1.1, RIGHT_HOOP[0] + 25, RIGHT_HOOP[1] - 30),
        ]
    )
    got = shot.detect(_ctx([shooter, _ball(pts)]))
    assert len(got) == 1
    assert got[0].payload["made"] is False


def test_made_shot_entering_visit_below_rim_then_crossing_down():
    shooter = _player(10.0, 7.5)
    sx = OX + 10.0 * SCALE  # (240, 190); box x 225..255, y 130..190
    pts = [
        (0.0, sx, 160),
        (0.2, sx, 160),
        (0.4, sx, 160),
        (0.5, sx, 160),
        (0.6, 545, 210),
        (0.7, 560, 196),
        (0.8, 568, 180),
        (0.9, 568, 170),
        (1.0, 570, 200),
    ]
    got = shot.detect(_ctx([shooter, _ball(pts)]))
    assert len(got) == 1
    assert got[0].payload["made"] is True


def test_noise_ball_track_at_same_times_does_not_hide_shot():
    shooter, ball = _three_pt_made()
    noise = _ball([(box[0], 100 + 10 * i, 100) for i, box in enumerate(ball.boxes[:4])], tid=100)
    got = shot.detect(_ctx([shooter, noise, ball]))
    assert len(got) == 1
    assert got[0].payload["made"] is True


def test_shooter_attributed_to_nearest_player_when_ball_stays_above_box():
    shooter = _player(18.0, 7.5, tid=7)  # box x 385..415, y 130..190
    pts = [
        (0.0, 425, 110),
        (0.1, 450, 105),
        (0.2, 490, 110),
        (0.3, 530, 140),
        (0.4, 555, 170),
        (0.5, RIGHT_HOOP[0], RIGHT_HOOP[1]),
        (0.6, RIGHT_HOOP[0], RIGHT_HOOP[1] + 25),
    ]
    got = shot.detect(_ctx([shooter, _ball(pts)]))
    assert len(got) == 1
    ev = got[0]
    assert ev.track_id == 7 and ev.team_id == 10
    assert ev.payload["made"] is True
    assert ev.confidence >= 0.85
    assert ev.start_s == pytest.approx(0.0)


def test_calibration_valid_from_ignores_earlier_visits():
    shooter, ball = _three_pt_made()
    ctx = base.DetectorContext(
        game_id=1,
        duration_s=10.0,
        court_standard="FIBA",
        calibration={"source": "manual", "homography": _homography(), "valid_from_s": 2.0},
        width=W,
        height=H,
        tracks=[shooter, ball],
    )
    assert shot.detect(ctx) == []


def test_shot_from_free_throw_line_is_classified_as_free_throw():
    shooter = _player(5.8, 7.5, tid=4)
    sx = OX + 5.8 * SCALE
    pts = [
        (0.0, sx, 160),
        (0.2, sx, 160),
        (0.4, sx, 160),
        (0.6, 130, 140),
        (0.8, 100, 160),
        (0.9, LEFT_HOOP[0], LEFT_HOOP[1]),
        (1.0, LEFT_HOOP[0], LEFT_HOOP[1] + 25),
    ]
    got = shot.detect(_ctx([shooter, _ball(pts)]))
    assert len(got) == 1
    ev = got[0]
    assert ev.type == "free_throw"
    assert ev.payload == {"made": True}
    assert ev.track_id == 4
    assert ev.hoop_x == pytest.approx(1.575) and ev.hoop_y == pytest.approx(7.5)


def test_free_throw_candidate_requires_ball_possession():
    shooter = _player(5.8, 7.5, tid=4, times=tuple(i * 0.1 for i in range(20)))
    ctx = _ctx([shooter])
    players = geometry.player_timelines(ctx.tracks)
    trajectory = [(0.4, 200.0, 100.0), (0.5, 210.0, 100.0)]
    assert not shot._free_throw_candidate_is_shooter(ctx, _homography(), players, trajectory, 0.0, 0.5, shooter, "left")


def test_dead_ball_near_free_throw_line_without_possession_is_rejected():
    shooter = _player(22.2, 7.5, tid=4, team_id=10, times=tuple(i * 0.1 for i in range(30)))
    ball = _ball(
        [
            (0.8, 480, 160),
            (1.0, 530, 140),
            (1.2, 560, 160),
            (1.3, RIGHT_HOOP[0], RIGHT_HOOP[1]),
            (1.4, RIGHT_HOOP[0], RIGHT_HOOP[1] + 20),
        ]
    )
    assert shot.detect(_ctx([shooter, ball])) == []


def test_live_jump_shot_from_free_throw_line_with_approach_stays_a_shot():
    shooter = _player(22.2, 7.5, tid=4, team_id=10, times=tuple(i * 0.1 for i in range(30)))
    others = [
        _player(10.0, y, tid=5 + i, team_id=20, times=tuple(i * 0.1 for i in range(30)))
        for i, y in enumerate((4.0, 7.5, 11.0))
    ]
    ball = _ball(
        [
            (0.8, 480, 160),
            (1.0, 530, 140),
            (1.2, 560, 160),
            (1.3, RIGHT_HOOP[0], RIGHT_HOOP[1]),
            (1.4, RIGHT_HOOP[0], RIGHT_HOOP[1] + 20),
        ]
    )
    got = shot.detect(_ctx([shooter, *others, ball]))
    assert len(got) == 1 and got[0].type == "shot"


def test_dead_ball_near_free_throw_line_with_inactive_player_tracks_is_rejected():
    shooter = _player(22.2, 7.5, tid=4, team_id=10, times=tuple(i * 0.1 for i in range(30)))
    inactive = [
        _player(10.0, y, tid=5 + i, team_id=20, times=tuple(5.0 + i * 0.1 for i in range(5)))
        for i, y in enumerate((4.0, 7.5, 11.0))
    ]
    ball = _ball(
        [
            (0.8, 480, 160),
            (1.0, 530, 140),
            (1.2, 560, 160),
            (1.3, RIGHT_HOOP[0], RIGHT_HOOP[1]),
            (1.4, RIGHT_HOOP[0], RIGHT_HOOP[1] + 20),
        ]
    )
    assert shot.detect(_ctx([shooter, *inactive, ball])) == []


def test_free_throw_detected_when_lane_players_break_at_release():
    shooter = _player(5.8, 7.5, tid=4, team_id=10, times=tuple(i * 0.1 for i in range(20)))
    lane_a = _moving_player(2.5, 5.0, move_t=0.8, tid=5, team_id=20)
    lane_b = _moving_player(3.5, 10.0, move_t=0.8, tid=6, team_id=10)
    ball = _ball([(0.4, 156, 160), (0.5, 156, 160), (0.8, 150, 100), (0.9, 125, 115), (1.0, 80, 180)])
    got = shot.detect(_ctx([shooter, lane_a, lane_b, ball]))
    assert len(got) == 1
    ev = got[0]
    assert ev.type == "free_throw" and ev.track_id == 4 and ev.team_id == 10
    assert ev.payload == {"made": False}
    assert ev.confidence <= shot.WEAK_ATTRIBUTION_CONFIDENCE_CAP


def test_free_throw_with_lane_and_no_ball_in_hand_samples_stays_free_throw():
    shooter = _player(5.8, 7.5, tid=4, team_id=10, times=tuple(i * 0.1 for i in range(20)))
    lane_a = _moving_player(2.5, 5.0, move_t=0.8, tid=5, team_id=20)
    lane_b = _moving_player(3.5, 10.0, move_t=0.8, tid=6, team_id=10)
    ball = _ball([(0.4, 130, 110), (0.5, 120, 105), (0.6, 110, 100), (0.8, 150, 100), (0.9, 125, 115), (1.0, 80, 180)])
    got = shot.detect(_ctx([shooter, lane_a, lane_b, ball]))
    assert len(got) == 1
    ev = got[0]
    assert ev.type == "free_throw" and ev.track_id == 4 and ev.team_id == 10
    assert ev.confidence <= shot.WEAK_ATTRIBUTION_CONFIDENCE_CAP


def test_free_throw_lane_does_not_trust_ball_track_starting_below_rim():
    shooter = _player(5.8, 7.5, tid=4, team_id=10, times=tuple(i * 0.1 for i in range(20)))
    lane_a = _moving_player(2.5, 5.0, move_t=99.0, tid=5, team_id=20)
    lane_b = _moving_player(3.5, 10.0, move_t=99.0, tid=6, team_id=10)
    ball = _ball([(0.7, 130, 210), (0.9, 78, 195), (1.1, 130, 210)])
    assert shot.detect(_ctx([shooter, lane_a, lane_b, ball])) == []


def test_partial_ball_track_short_of_rim_recovers_pending_free_throw():
    shooter = _player(5.8, 7.5, tid=4, team_id=10, times=tuple(i * 0.1 for i in range(20)))
    lane_a = _player(2.5, 5.0, tid=5, team_id=20, times=tuple(i * 0.1 for i in range(20)))
    lane_b = _player(3.5, 10.0, tid=6, team_id=10, times=tuple(i * 0.1 for i in range(20)))
    ball = _ball([(0.4, 156, 160), (0.5, 156, 160), (0.8, 150, 100), (0.9, 125, 115), (1.0, 100, 140)])
    got = shot.detect(_ctx([shooter, lane_a, lane_b, ball]))
    assert len(got) == 1
    ev = got[0]
    assert ev.type == "free_throw" and ev.track_id == 4 and ev.team_id == 10
    assert ev.payload == {"made": False}
    assert ev.confidence < 0.85
    assert ev.hoop_x == pytest.approx(1.575) and ev.hoop_y == pytest.approx(7.5)


def test_decelerating_ball_tail_uses_linear_recovery_for_free_throw():
    shooter = _player(5.8, 7.5, tid=4, team_id=10, times=tuple(i * 0.1 for i in range(20)))
    lane_a = _player(2.5, 5.0, tid=5, team_id=20, times=tuple(i * 0.1 for i in range(20)))
    lane_b = _player(3.5, 10.0, tid=6, team_id=10, times=tuple(i * 0.1 for i in range(20)))
    ball = _ball([(0.4, 156, 160), (0.5, 156, 160), (0.8, 150, 100), (0.9, 130, 127), (1.0, 110, 148)])
    got = shot.detect(_ctx([shooter, lane_a, lane_b, ball]))
    assert len(got) == 1
    assert got[0].type == "free_throw" and got[0].track_id == 4
    assert got[0].confidence < 0.85


def test_short_single_sample_rim_start_blip_is_rejected():
    shooter = _player(1.575, 7.5, tid=4, team_id=10, times=(0.0, 0.1, 0.2, 0.3))
    ball = _ball(
        [
            (0.0, LEFT_HOOP[0], LEFT_HOOP[1] + 5),
            (0.1, LEFT_HOOP[0], LEFT_HOOP[1] + 30),
            (0.2, LEFT_HOOP[0] - 10, LEFT_HOOP[1] + 40),
            (0.3, LEFT_HOOP[0] + 40, LEFT_HOOP[1] + 20),
        ]
    )
    assert shot.detect(_ctx([shooter, ball])) == []

    # The same isolated rim contact after a sustained track still carries enough evidence.
    sustained = _ball(
        [
            (0.0, LEFT_HOOP[0], LEFT_HOOP[1] + 5),
            (0.1, LEFT_HOOP[0], LEFT_HOOP[1] + 30),
            (0.2, LEFT_HOOP[0] - 10, LEFT_HOOP[1] + 40),
            (0.3, LEFT_HOOP[0] + 40, LEFT_HOOP[1] + 20),
            (0.5, LEFT_HOOP[0] + 50, LEFT_HOOP[1] + 30),
            (0.6, LEFT_HOOP[0] + 60, LEFT_HOOP[1] + 40),
        ]
    )
    got = shot.detect(_ctx([_player(1.575, 7.5, tid=4, team_id=10, times=tuple(i * 0.1 for i in range(7))), sustained]))
    assert len(got) == 1 and got[0].type == "shot" and got[0].track_id == 4


def test_stitched_ball_track_recovers_shot_after_large_gap():
    shooter = _player(1.575, 7.5, tid=4, team_id=10, times=tuple(i * 0.1 for i in range(20)))
    visit = [
        (0.8, LEFT_HOOP[0] + 10, LEFT_HOOP[1] - 5),
        (1.0, LEFT_HOOP[0] + 10, LEFT_HOOP[1] + 5),
    ]
    stitched = _ball(
        [
            (0.0, LEFT_HOOP[0], LEFT_HOOP[1] + 20),
            (0.2, LEFT_HOOP[0], LEFT_HOOP[1] + 40),
            *visit,
        ]
    )
    got = shot.detect(_ctx([shooter, stitched]))
    assert len(got) == 1
    ev = got[0]
    assert ev.type == "shot" and ev.payload["made"] is False and ev.payload["points"] == 2
    assert ev.start_s == pytest.approx(0.8)
    assert ev.track_id == 4

    # A short gap stays part of the same track and keeps the below-rim approach rejection.
    continuous = _ball(
        [
            (0.0, LEFT_HOOP[0], LEFT_HOOP[1] + 20),
            (0.4, LEFT_HOOP[0], LEFT_HOOP[1] + 40),
            (0.8, LEFT_HOOP[0] + 10, LEFT_HOOP[1] - 5),
            (1.0, LEFT_HOOP[0] + 10, LEFT_HOOP[1] + 5),
        ]
    )
    assert shot.detect(_ctx([shooter, continuous])) == []


def test_ball_tail_short_of_rim_recovers_pending_shot():
    shooter = _player(10.0, 7.5, tid=4, team_id=10, times=tuple(i * 0.1 for i in range(13)))
    ball = _ball(
        [
            (0.0, 240, 160),
            (0.2, 240, 160),
            (0.4, 240, 160),
            (0.7, 160, 120),
            (0.8, 130, 140),
            (0.9, 100, 170),
        ]
    )
    got = shot.detect(_ctx([shooter, ball]))
    recovered = [e for e in got if e.track_id == 4]
    assert len(recovered) == 1
    ev = recovered[0]
    assert ev.type == "shot"
    assert ev.confidence < 0.85


def test_off_court_shooter_candidate_rejected_for_tail_recovery():
    shooter = _player(5.0, 16.6, tid=4, team_id=10, times=tuple(i * 0.1 for i in range(13)))
    ball = _ball(
        [
            (0.0, 140, 352),
            (0.2, 140, 352),
            (0.4, 140, 352),
            (0.7, 183.3, 146.7),
            (0.8, 155.4, 157.5),
            (0.9, 127.4, 168.3),
        ]
    )
    assert shot.detect(_ctx([shooter, ball])) == []


def test_tail_attribution_ignores_synthetic_samples_inside_bystander():
    shooter = _player(10.0, 7.5, tid=4, team_id=10, times=tuple(i * 0.1 for i in range(13)))
    bystander = _player(1.5, 7.5, tid=7, team_id=20, times=tuple(i * 0.1 for i in range(13)))
    ball = _ball(
        [
            (0.0, 240, 160),
            (0.2, 240, 160),
            (0.4, 240, 160),
            (0.7, 160, 120),
            (0.8, 130, 140),
            (0.9, 100, 170),
        ]
    )
    got = shot.detect(_ctx([shooter, bystander, ball]))
    ev = next(e for e in got if e.track_id in (4, 7))
    assert ev.track_id == 4 and ev.team_id == 10


def test_calibration_segments_restrict_shot_times():
    shooter, ball = _three_pt_made()
    ctx = base.DetectorContext(
        game_id=1,
        duration_s=10.0,
        court_standard="FIBA",
        calibration={
            "source": "manual",
            "homography": _homography(),
            "segments": [{"start_s": 2.0, "end_s": 5.0, "homography": _homography()}],
        },
        width=W,
        height=H,
        tracks=[shooter, ball],
    )
    assert shot.detect(ctx) == []
    ok = base.DetectorContext(
        game_id=1,
        duration_s=10.0,
        court_standard="FIBA",
        calibration={
            "source": "manual",
            "homography": _homography(),
            "segments": [{"start_s": 0.0, "end_s": 2.0, "homography": _homography()}],
        },
        width=W,
        height=H,
        tracks=[shooter, ball],
    )
    got = shot.detect(ok)
    assert len(got) == 1 and got[0].payload["points"] == 3


def test_ball_track_too_small_for_hoop_scale_is_rejected():
    shooter, ball = _three_pt_made()
    tiny_points = []
    for t, x0, y0, x1, y1 in ball.boxes:
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        tiny_points.append((t, cx - 0.5, cy - 0.5, cx + 0.5, cy + 0.5))
    tiny = ArtifactTrack(db_track_id=98, kind="ball", team_id=None, boxes=tiny_points)
    assert shot.detect(_ctx([shooter, tiny])) == []


def test_late_ball_handler_is_credited_over_earlier_passer():
    passer = _player(5.0, 7.5, tid=1, team_id=10, times=(0.0, 0.2, 0.4))
    shooter = _player(18.0, 7.5, tid=2, team_id=20, times=(0.0, 0.2, 0.4, 0.5, 0.6))
    sx = OX + 18.0 * SCALE
    pts = [
        (0.0, 140, 160),
        (0.2, 140, 160),
        (0.4, sx, 160),
        (0.5, sx, 160),
        (0.6, 430, 130),
        (0.7, 470, 115),
        (0.8, 510, 130),
        (0.9, 550, 170),
        (1.0, RIGHT_HOOP[0], RIGHT_HOOP[1]),
        (1.1, RIGHT_HOOP[0], RIGHT_HOOP[1] + 20),
    ]
    got = shot.detect(_ctx([passer, shooter, _ball(pts)]))
    assert len(got) == 1
    ev = got[0]
    assert ev.track_id == 2 and ev.team_id == 20
    assert ev.payload["made"] is True and ev.payload["points"] == 3
    assert ev.payload["x"] == pytest.approx(18.0, abs=0.5)
    assert ev.start_s == pytest.approx(0.5)


def test_far_fallback_shooter_made_shot_stays_pending():
    # Ball track only appears near the right hoop; the nearest player is across the court.
    distant = _player(5.0, 7.5, tid=3, team_id=10, times=tuple(i * 0.1 for i in range(0, 12)))
    pts = [
        (0.0, 470, 115),
        (0.1, 490, 110),
        (0.2, 510, 125),
        (0.3, 530, 145),
        (0.4, 550, 170),
        (0.5, RIGHT_HOOP[0], RIGHT_HOOP[1]),
        (0.6, RIGHT_HOOP[0], RIGHT_HOOP[1] + 20),
    ]
    got = shot.detect(_ctx([distant, _ball(pts)]))
    assert len(got) == 1
    assert got[0].payload["made"] is True
    assert got[0].confidence < 0.85


def test_implausibly_distant_shooter_is_not_auto_confirmed():
    shooter = _player(5.0, 7.5, tid=4, team_id=10, times=(0.0, 0.2, 0.4, 0.5))
    sx = OX + 5.0 * SCALE
    # Ball is only inside the expanded box margin, never inside the box itself.
    pts = [
        (0.0, sx + 20, 160),
        (0.2, sx + 20, 160),
        (0.4, sx + 20, 160),
        (0.5, sx + 20, 160),
        (0.6, 300, 130),
        (0.7, 420, 110),
        (0.8, 500, 120),
        (0.9, 550, 165),
        (1.0, RIGHT_HOOP[0], RIGHT_HOOP[1]),
        (1.1, RIGHT_HOOP[0], RIGHT_HOOP[1] + 20),
    ]
    got = shot.detect(_ctx([shooter, _ball(pts)]))
    assert len(got) == 1
    assert got[0].payload["made"] is True and got[0].payload["points"] == 3
    assert got[0].confidence < 0.85


def test_dwelling_bystander_at_free_throw_line_does_not_reclassify_live_shot():
    shooter, ball = _three_pt_made()
    bystander = _player(5.8, 7.5, tid=7, team_id=20, times=tuple(i * 0.1 for i in range(21)))
    got = shot.detect(_ctx([shooter, bystander, ball]))
    assert len(got) == 1
    ev = got[0]
    assert ev.type == "shot" and ev.payload["points"] == 3
    assert ev.track_id == 1 and ev.team_id == 10


def test_bystander_at_free_throw_line_does_not_reclassify_nearby_shooter_shot():
    shooter = _player(20.2, tid=1, team_id=10, times=tuple(round(i * 0.1, 2) for i in range(7)))
    bystander = _player(22.2, tid=7, team_id=20, times=tuple(i * 0.1 for i in range(21)))
    lane_a = _player(25.5, 5.0, tid=8, team_id=20, times=tuple(round(-0.4 + i * 0.1, 2) for i in range(24)))
    lane_b = _player(24.5, 10.0, tid=9, team_id=10, times=tuple(round(-0.4 + i * 0.1, 2) for i in range(24)))
    sx = OX + 20.2 * SCALE
    pts = [
        (0.0, sx, 160),
        (0.2, sx, 160),
        (0.4, sx, 160),
        (0.5, sx, 160),
        (0.6, 470, 130),
        (0.7, 500, 115),
        (0.8, 530, 130),
        (0.9, 555, 170),
        (1.0, RIGHT_HOOP[0], RIGHT_HOOP[1]),
        (1.1, RIGHT_HOOP[0], RIGHT_HOOP[1] + 20),
    ]
    got = shot.detect(_ctx([shooter, bystander, lane_a, lane_b, _ball(pts)]))
    assert len(got) == 1
    assert got[0].type == "shot" and got[0].payload["points"] == 2


def test_bystander_at_free_throw_line_does_not_recover_tail_as_free_throw():
    shooter = _player(18.0, tid=1, team_id=10, times=tuple(round(i * 0.1, 2) for i in range(7)))
    bystander = _player(22.2, tid=7, team_id=20, times=tuple(i * 0.1 for i in range(21)))
    lane_a = _player(25.5, 5.0, tid=8, team_id=20, times=tuple(round(-0.4 + i * 0.1, 2) for i in range(24)))
    lane_b = _player(24.5, 10.0, tid=9, team_id=10, times=tuple(round(-0.4 + i * 0.1, 2) for i in range(24)))
    sx = OX + 18.0 * SCALE
    pts = [
        (0.0, sx, 160),
        (0.2, sx, 160),
        (0.4, sx, 160),
        (0.6, 430, 130),
        (0.8, 510, 130),
        (0.9, 540, 150),
        (1.0, 548, 165),
    ]
    got = shot.detect(_ctx([shooter, bystander, lane_a, lane_b, _ball(pts)]))
    assert len(got) == 1
    assert got[0].type == "shot"


def test_free_throw_fallback_requires_stationary_lane_lineup():
    shooter = _player(5.8, 7.5, tid=5, team_id=10, times=tuple(i * 0.1 for i in range(13)))
    lane_a = _player(2.5, 5.0, tid=6, team_id=20, times=tuple(i * 0.1 for i in range(13)))
    lane_b = _player(3.5, 10.0, tid=7, team_id=10, times=tuple(i * 0.1 for i in range(13)))
    pts = [
        (0.0, 156, 160),
        (0.1, 156, 160),
        (0.2, 62, 140),
        (0.4, 72, 130),
        (0.6, 85, 160),
        (0.8, 73, 185),
        (1.0, LEFT_HOOP[0], LEFT_HOOP[1] - 6),
        (1.1, LEFT_HOOP[0], LEFT_HOOP[1] + 20),
    ]
    got = shot.detect(_ctx([shooter, lane_a, lane_b, _ball(pts)]))
    free_throws = [e for e in got if e.type == "free_throw"]
    assert len(free_throws) == 1
    assert free_throws[0].confidence == pytest.approx(shot.WEAK_ATTRIBUTION_CONFIDENCE_CAP)


def test_small_boundary_overshoot_recovers_two_pointer():
    # A small overshoot behind the baseline under the rim clamps to (0.0, 7.5), a 2-pointer,
    # and its confidence is capped for review because the spot had to be clamped.
    shooter = _player(-0.4, 7.5, tid=3, team_id=10)
    sx = OX + -0.4 * SCALE
    sy = OY + 7.5 * SCALE
    pts = [
        (0.0, sx, sy - 8),
        (0.2, sx, sy - 8),
        (0.4, sx, sy - 8),
        (0.5, sx, sy - 8),
        (0.6, 45, 180),
        (0.7, 55, 175),
        (0.8, 65, 180),
        (0.9, LEFT_HOOP[0], LEFT_HOOP[1] - 6),
        (1.0, LEFT_HOOP[0], LEFT_HOOP[1] + 20),
    ]
    got = shot.detect(_ctx([shooter, _ball(pts)]))
    assert len(got) == 1
    assert got[0].type == "shot" and got[0].payload["points"] == 2
    assert got[0].payload["x"] == pytest.approx(0.0, abs=0.01)
    assert got[0].payload["y"] == pytest.approx(7.5, abs=0.5)
    assert got[0].confidence == pytest.approx(shot.WEAK_ATTRIBUTION_CONFIDENCE_CAP)
    assert got[0].confidence < 0.85


def test_implausibly_distant_clear_shooter_is_capped_for_review():
    # Shooter holds the ball clearly inside their box, but stands > 12 m from the right hoop.
    shooter = _player(10.0, 7.5, tid=4, team_id=10, times=(0.0, 0.2, 0.4, 0.5))
    sx = OX + 10.0 * SCALE
    pts = [
        (0.0, sx, 160),
        (0.2, sx, 160),
        (0.4, sx, 160),
        (0.5, sx, 160),
        (0.6, 320, 130),
        (0.7, 420, 110),
        (0.8, 500, 120),
        (0.9, 550, 165),
        (1.0, RIGHT_HOOP[0], RIGHT_HOOP[1]),
        (1.1, RIGHT_HOOP[0], RIGHT_HOOP[1] + 20),
    ]
    got = shot.detect(_ctx([shooter, _ball(pts)]))
    assert len(got) == 1
    assert got[0].payload["made"] is True and got[0].payload["points"] == 3
    assert got[0].confidence == pytest.approx(shot.WEAK_ATTRIBUTION_CONFIDENCE_CAP)
    assert got[0].confidence < 0.85


def test_grounded_foot_box_ignores_far_sprint_drift():
    # Release at t=1.0; a much lower box at t=1.9 (0.9s later) must not pull the shot spot down-court.
    times = [0.0, 0.8, 1.0, 1.2, 1.9]
    boxes = [
        (0.0, 90.0, 140.0, 120.0, 200.0),
        (0.8, 90.0, 145.0, 120.0, 205.0),
        (1.0, 90.0, 140.0, 120.0, 200.0),
        (1.2, 90.0, 148.0, 120.0, 208.0),
        (1.9, 90.0, 240.0, 120.0, 300.0),
    ]
    chosen = shot._grounded_foot_box(times, boxes, 1.0)
    assert chosen == (90.0, 148.0, 120.0, 208.0)


def test_boundary_overshoot_mapping_to_three_pointer_is_rejected():
    shooter = _player(5.0, 15.4, tid=3, team_id=10)
    sx = OX + 5.0 * SCALE
    sy = OY + 15.4 * SCALE
    pts = [
        (0.0, sx, sy - 8),
        (0.2, sx, sy - 8),
        (0.4, sx, sy - 8),
        (0.5, sx, sy - 8),
        (0.6, 130, 300),
        (0.7, 110, 250),
        (0.8, 85, 210),
        (0.9, LEFT_HOOP[0], LEFT_HOOP[1] - 6),
        (1.0, LEFT_HOOP[0], LEFT_HOOP[1] + 20),
    ]
    assert shot.detect(_ctx([shooter, _ball(pts)])) == []


def _reference_same_call(a, b):
    if a.type == b.type == "shot":
        x1, y1, x2, y2 = a.payload.get("x"), a.payload.get("y"), b.payload.get("x"), b.payload.get("y")
        if (
            all(isinstance(v, (int, float)) for v in (x1, y1, x2, y2))
            and math.hypot(float(x1) - float(x2), float(y1) - float(y2)) <= 0.5
        ):
            return True
    return a.track_id is not None and a.track_id == b.track_id


def _legacy_dedupe(candidates):
    kept = []
    for entry in sorted(candidates, key=lambda item: item[1]):
        _side, visit_start, event = entry
        matches = [i for i, old in enumerate(kept) if abs(visit_start - old[1]) < shot.COOLDOWN_S]
        if matches:
            i = matches[0]
            if (event.payload["made"], event.confidence) > (kept[i][2].payload["made"], kept[i][2].confidence):
                kept[i] = entry
        else:
            kept.append(entry)
    merged = []
    for entry in kept:
        side, visit_start, event = entry
        matches = [
            i
            for i, old in enumerate(merged)
            if old[0] == side
            and not (visit_start - old[1] > shot.DUPLICATE_MERGE_WINDOW_S)
            and _reference_same_call(event, old[2])
        ]
        if matches:
            i = matches[0]
            previous = merged[i][2]
            if (event.payload.get("made", False), event.confidence) > (
                previous.payload.get("made", False),
                previous.confidence,
            ):
                merged[i] = entry
        else:
            merged.append(entry)
    return [entry[2] for entry in merged]


def _dedupe_event(start_s, *, event_type="shot", made=False, confidence=0.5, track_id=None, extra=None):
    payload = {"made": made}
    if extra:
        payload.update(extra)
    return base.DetectedEvent(
        type=event_type,
        start_s=start_s,
        payload=payload,
        confidence=confidence,
        detector=shot.DETECTOR_NAME,
        detector_version=shot.DETECTOR_VERSION,
        track_id=track_id,
    )


def _assert_dedupe_parity(candidates, label=""):
    expected = _legacy_dedupe(candidates)
    got = shot._dedupe_candidates(candidates)
    assert [id(event) for event in got] == [id(event) for event in expected], label


_SPOT_VALUES = [
    None,
    "x",
    True,
    False,
    0.0,
    0.25,
    0.3,
    0.4,
    0.5,
    0.499999999999,
    0.500000000001,
    0.6,
    -0.5,
    float("nan"),
    float("inf"),
    float("-inf"),
]
_MERGE_OFFSETS = [0.0, 0.25, 0.5, 0.999999999, 1.0, 1.000000001, 1.5, 2.0, 2.499999999, 2.5, 2.500000001, 3.0]


def _random_dedupe_candidates(rng, n):
    mode = rng.choice(("random", "clusters", "grid"))
    if mode == "random":
        starts = [rng.uniform(-1.0, n * 2.0) for _ in range(n)]
    elif mode == "clusters":
        starts = []
        t = rng.uniform(-3.0, 3.0)
        for _ in range(n):
            t += rng.choice(_MERGE_OFFSETS) if rng.random() < 0.35 else rng.uniform(-0.1, 3.0)
            starts.append(t)
    else:
        starts = [rng.choice([0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 5.0, 6.0]) for _ in range(n)]
    candidates = []
    for t in starts:
        event_type = rng.choice(("shot", "shot", "free_throw", "rebound"))
        extra = {}
        if event_type == "shot" or rng.random() < 0.3:
            if rng.random() < 0.9:
                extra["x"] = rng.choice(_SPOT_VALUES)
            if rng.random() < 0.9:
                extra["y"] = rng.choice(_SPOT_VALUES)
        if rng.random() < 0.2:
            extra["x"] = rng.choice([0.0, 0.3, 0.5, 0.499999999999, 0.500000000001])
            extra["y"] = rng.choice([0.0, 0.4, 0.5, 0.499999999999, 0.500000000001])
        event = _dedupe_event(
            t,
            event_type=event_type,
            made=rng.choice((True, False)),
            confidence=rng.choice((0.5, 0.5, 0.8, 0.85, 0.98)),
            track_id=rng.choice((None, None, 1, 2)),
            extra=extra,
        )
        candidates.append((rng.choice(("left", "right")), t, event))
    return candidates


@pytest.mark.parametrize("seed", [0, 1, 2, 17, 200, 1000, 2000])
@pytest.mark.parametrize("n", [0, 1, 2, 5, 12, 40, 120])
def test_shot_dedupe_matches_reference_on_random_and_clustered_candidates(seed, n):
    rng = random.Random(seed * 1000 + n)
    _assert_dedupe_parity(_random_dedupe_candidates(rng, n), f"seed={seed} n={n}")


def test_shot_dedupe_matches_reference_on_edge_cases():
    edges = {
        "empty": [],
        "cooldown_boundaries_and_ties": [
            ("left", 0.0, _dedupe_event(0.0, made=False, confidence=0.5, track_id=1)),
            ("right", 0.0, _dedupe_event(0.0, made=True, confidence=0.9, track_id=2)),
            ("right", 0.5, _dedupe_event(0.5, made=True, confidence=0.9, track_id=2)),
            ("left", 0.999999999, _dedupe_event(0.999999999, made=False, confidence=0.5, track_id=1)),
            ("left", 1.0, _dedupe_event(1.0, made=True, confidence=0.8, track_id=3)),
            ("left", 1.0, _dedupe_event(1.0, made=True, confidence=0.8, track_id=3)),
            ("left", 1.5, _dedupe_event(1.5, made=True, confidence=0.7, track_id=3)),
            ("right", 2.5, _dedupe_event(2.5, made=False, confidence=0.2, track_id=4)),
            ("right", 3.5, _dedupe_event(3.5, made=True, confidence=0.8, track_id=4)),
        ],
        "merge_track_and_replacements": [
            ("left", 0.0, _dedupe_event(0.0, made=False, confidence=0.5, track_id=1)),
            ("left", 1.0, _dedupe_event(1.0, made=True, confidence=0.9, track_id=1, extra={"x": 9.0, "y": 9.0})),
            ("left", 2.5, _dedupe_event(2.5, made=True, confidence=0.9, track_id=1, extra={"x": 9.0, "y": 9.0})),
            ("left", 2.500000001, _dedupe_event(2.500000001, made=False, confidence=0.1, track_id=1)),
            ("right", 3.5, _dedupe_event(3.5, made=False, confidence=0.4, track_id=1)),
            ("right", 4.5, _dedupe_event(4.5, made=True, confidence=0.7, track_id=1)),
        ],
        "merge_spot_thresholds_and_types": [
            ("left", 0.0, _dedupe_event(0.0, extra={"x": 0.0, "y": 0.0})),
            ("left", 1.0, _dedupe_event(1.0, made=True, confidence=0.9, extra={"x": 0.3, "y": 0.4})),
            ("left", 2.0, _dedupe_event(2.0, extra={"x": 0.5, "y": 0.0})),
            ("left", 3.0, _dedupe_event(3.0, extra={"x": 0.500000000001, "y": 0.0})),
            ("left", 4.0, _dedupe_event(4.0, event_type="free_throw", extra={"x": 0.500000000001, "y": 0.0})),
            ("right", 5.0, _dedupe_event(5.0, extra={"x": 0.500000000001, "y": 0.0})),
            ("right", 6.0, _dedupe_event(6.0, event_type="rebound", extra={"x": 0.5, "y": 0.0})),
        ],
        "merge_spot_odd_payloads": [
            ("left", 0.0, _dedupe_event(0.0, extra={"x": True, "y": False, "made": True})),
            ("left", 1.0, _dedupe_event(1.0, extra={"x": 1.0, "y": 0.0})),
            ("left", 2.0, _dedupe_event(2.0, extra={"x": "1", "y": 0.0})),
            ("left", 3.0, _dedupe_event(3.0, extra={"x": None, "y": 0.0})),
            ("left", 4.0, _dedupe_event(4.0, extra={})),
            ("left", 5.0, _dedupe_event(5.0, extra={"x": float("nan"), "y": float("nan")})),
            ("left", 6.0, _dedupe_event(6.0, extra={"x": float("inf"), "y": 0.0})),
            ("left", 7.0, _dedupe_event(7.0, extra={"x": float("-inf"), "y": 0.0})),
            ("left", 8.0, _dedupe_event(8.0, extra={"x": float("inf"), "y": 0.0}, track_id=7)),
            ("left", 9.0, _dedupe_event(9.0, extra={"x": float("nan"), "y": 1.0}, track_id=7)),
        ],
        "merge_window_exact_boundary": [
            ("left", 0.0, _dedupe_event(0.0, track_id=1)),
            ("left", 1.0, _dedupe_event(1.0, track_id=1)),
            ("left", 2.5, _dedupe_event(2.5, track_id=1)),
            ("right", 3.5, _dedupe_event(3.5, track_id=2)),
            ("right", 6.000000001, _dedupe_event(6.000000001, track_id=2)),
        ],
        "non_finite_times": [
            ("left", float("-inf"), _dedupe_event(float("-inf"), track_id=1)),
            ("left", float("-inf"), _dedupe_event(float("-inf"), made=True, track_id=1)),
            ("left", 0.0, _dedupe_event(0.0, track_id=1)),
            ("left", 1.0, _dedupe_event(1.0, made=True, track_id=1)),
            ("left", 2.5, _dedupe_event(2.5, track_id=1)),
            ("right", float("inf"), _dedupe_event(float("inf"), track_id=2)),
            ("right", float("inf"), _dedupe_event(float("inf"), made=True, track_id=2)),
        ],
        "nan_times_fallback": [
            ("left", float("nan"), _dedupe_event(float("nan"), track_id=1)),
            ("left", 0.0, _dedupe_event(0.0, track_id=1)),
            ("left", 0.5, _dedupe_event(0.5, made=True, track_id=1)),
            ("right", float("nan"), _dedupe_event(float("nan"), made=True, track_id=2)),
            ("left", 1.2, _dedupe_event(1.2, track_id=2)),
            ("left", float("nan"), _dedupe_event(float("nan"), track_id=3)),
            ("left", 2.0, _dedupe_event(2.0, extra={"x": 1.0, "y": 2.0})),
        ],
    }
    for label, candidates in edges.items():
        _assert_dedupe_parity(candidates, label)


def test_shot_dedupe_handles_thousands_of_unique_candidates():
    events = [
        _dedupe_event(i * 1.5, made=i % 2 == 0, confidence=0.5, extra={"x": float(i), "y": 0.0}) for i in range(5000)
    ]
    candidates = [("left" if i % 2 else "right", i * 1.5, event) for i, event in enumerate(events)]
    candidates.reverse()
    got = shot._dedupe_candidates(candidates)
    assert len(got) == 5000
    assert [id(event) for event in got] == [id(event) for event in events]
