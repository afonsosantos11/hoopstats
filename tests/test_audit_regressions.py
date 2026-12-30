import io
import json
import subprocess

import pytest

from hoopstats import calibration, events, games, rosters, tracks
from hoopstats.errors import Conflict, Invalid
from hoopstats.pipeline import geometry, identity, runner, state, tracking, video
from hoopstats.pipeline.detectors import DetectedEvent, DetectorContext, assist, rebound, shot
from hoopstats.pipeline.tracking import ArtifactTrack, TrackedTrack, TrackingResult
from tests.helpers import make_candidate, setup_game


def _ready(conn):
    g, p1, p2 = setup_game(conn)
    team_id = p1["team_id"]
    track = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=team_id)
    return g, p1, p2, track["id"]


def test_upload_rejects_html_suffix_and_serves_nosniff(client, settings):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    r = client.post(
        f"/api/games/{g['id']}/video", files={"file": ("x.html", b"<script>alert(1)</script>", "text/html")}
    )
    assert r.status_code == 422
    assert not (settings.data_dir / "games" / str(g["id"]) / "source.mp4").exists()
    ok = client.post(f"/api/games/{g['id']}/video", files={"file": ("x.mp4", b"video", "video/mp4")})
    assert ok.status_code == 200
    served = client.get(f"/api/games/{g['id']}/video")
    assert served.status_code == 200
    assert served.headers["content-type"].startswith("video/")
    assert served.headers["x-content-type-options"] == "nosniff"


def test_save_video_clears_derived_state_and_periods(conn, settings):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    g = games.create_game(conn, "G", h["id"], a["id"])
    games.save_video(conn, settings, g["id"], "first.mp4", io.BytesIO(b"old"))
    games.set_periods(conn, g["id"], [{"label": "Q1", "start_s": 0, "end_s": 600}])
    t = tracks.create_track(conn, g["id"], "player", 0, 30, team_id=h["id"])
    conn.execute(
        "INSERT INTO events (game_id, type, status, source, confidence, track_id, team_id, start_s, payload_json) "
        "VALUES (?, 'shot', 'pending', 'auto', 0.9, ?, ?, 1.0, '{\"made\": true, \"points\": 2}')",
        (g["id"], t["id"], h["id"]),
    )
    conn.execute(
        "INSERT INTO jersey_reads (track_id, at_s, number, confidence) VALUES (?, 1.0, '23', 0.9)",
        (t["id"],),
    )
    conn.execute(
        "INSERT INTO processing (game_id, kind, stage, status, progress, updated_at) "
        "VALUES (?, 'full', 'done', 'done', 1.0, datetime('now'))",
        (g["id"],),
    )
    conn.commit()

    updated = games.save_video(conn, settings, g["id"], "second.mp4", io.BytesIO(b"new"))

    assert updated["periods"] == []
    assert conn.execute("SELECT COUNT(*) FROM tracks WHERE game_id = ?", (g["id"],)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM track_segments WHERE track_id = ?", (t["id"],)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM events WHERE game_id = ?", (g["id"],)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM jersey_reads").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM processing WHERE game_id = ?", (g["id"],)).fetchone()[0] == 0


def test_save_video_rejects_active_analysis(conn, settings):
    g, _, _ = setup_game(conn)
    conn.execute(
        "INSERT INTO processing (game_id, kind, stage, status, progress, updated_at) "
        "VALUES (?, 'full', 'tracking', 'running', 0.5, datetime('now'))",
        (g["id"],),
    )
    conn.commit()
    with pytest.raises(Conflict):
        games.save_video(conn, settings, g["id"], "new.mp4", io.BytesIO(b"new"))


def test_pending_auto_edit_survives_redetect_replacement(conn):
    g, p1, p2, tid = _ready(conn)
    events.replace_pending_auto_events(
        conn, g["id"], [make_candidate(confidence=0.4, track_id=tid)], {"shot": 0.85}, confirm=True
    )
    pending = events.list_events(conn, g["id"], status="pending")[0]
    events.update_event(conn, pending["id"], {"player_id": p1["id"], "payload": {"made": False, "points": 2}})

    kept = runner.exclude_decided(conn, g["id"], [make_candidate(confidence=0.9, track_id=tid)])
    assert kept == []  # the edited pending row is protected from regeneration

    events.replace_pending_auto_events(conn, g["id"], [], {"shot": 0.85}, confirm=True)
    still = events.get_event(conn, pending["id"])
    assert still["player_id"] == p1["id"]
    assert still["payload"]["made"] is False


def test_pending_auto_edit_keeps_link_to_regenerated_shot(conn):
    g, p1, p2, tid = _ready(conn)
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            make_candidate(confidence=0.4, track_id=tid),
            events.CandidateEvent(
                type="assist",
                start_s=10.0,
                confidence=0.4,
                detector="d",
                detector_version="1",
                payload={},
                track_id=tid,
                related_index=0,
            ),
        ],
        {"shot": 0.85, "assist": 0.8},
        confirm=True,
    )
    shot = [e for e in events.list_events(conn, g["id"]) if e["type"] == "shot"][0]
    assist = [e for e in events.list_events(conn, g["id"]) if e["type"] == "assist"][0]
    assert assist["related_event_id"] == shot["id"]

    edited = events.update_event(conn, assist["id"], {"player_id": p1["id"]})
    assert edited["reopened_at"] is not None

    events.replace_pending_auto_events(
        conn, g["id"], [make_candidate(confidence=0.4, track_id=tid)], {"shot": 0.85}, confirm=True
    )
    new_shot = [e for e in events.list_events(conn, g["id"]) if e["type"] == "shot"][0]
    repaired = events.get_event(conn, assist["id"])
    assert new_shot["id"] != shot["id"]
    assert repaired["related_event_id"] == new_shot["id"]
    assert repaired["player_id"] == p1["id"]


def test_confirming_shot_does_not_promote_unresolved_linked_child(conn):
    g, p1, p2, tid = _ready(conn)
    teamless = tracks.create_track(conn, g["id"], "player", 0, 100)
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            make_candidate(confidence=0.5, track_id=tid),
            events.CandidateEvent(
                type="assist",
                start_s=10.0,
                confidence=0.95,
                detector="d",
                detector_version="1",
                payload={},
                track_id=teamless["id"],
                related_index=0,
            ),
        ],
        {"shot": 0.85, "assist": 0.8},
        confirm=True,
    )
    shot = [e for e in events.list_events(conn, g["id"]) if e["type"] == "shot"][0]
    assist = [e for e in events.list_events(conn, g["id"]) if e["type"] == "assist"][0]
    assert shot["status"] == assist["status"] == "pending"

    events.update_event(conn, shot["id"], {"status": "confirmed"})

    assert events.get_event(conn, assist["id"])["status"] == "pending"


def test_confirming_linked_child_requires_confirmed_shot(conn):
    g, p1, p2, tid = _ready(conn)
    events.replace_pending_auto_events(
        conn, g["id"], [make_candidate(confidence=0.5, track_id=tid)], {"shot": 0.85}, confirm=True
    )
    shot = events.list_events(conn, g["id"], type="shot")[0]
    conn.execute(
        "INSERT INTO events (game_id, type, status, source, confidence, track_id, team_id, start_s, payload_json, related_event_id) "
        "VALUES (?, 'assist', 'pending', 'auto', 0.95, ?, ?, 10.0, '{}', ?)",
        (g["id"], tid, p1["team_id"], shot["id"]),
    )
    conn.commit()
    assist = [e for e in events.list_events(conn, g["id"]) if e["type"] == "assist"][0]
    with pytest.raises(Invalid):
        events.update_event(conn, assist["id"], {"status": "confirmed"})


def test_deleting_manual_shot_rejects_linked_auto_children(conn):
    g, p1, p2, tid = _ready(conn)
    manual = events.create_manual_event(conn, g["id"], "shot", 10.0, {"made": True, "points": 2}, player_id=p1["id"])
    conn.execute(
        "INSERT INTO events (game_id, type, status, source, confidence, track_id, team_id, start_s, payload_json, related_event_id) "
        "VALUES (?, 'assist', 'confirmed', 'auto', 0.95, ?, ?, 10.0, '{}', ?)",
        (g["id"], tid, p1["team_id"], manual["id"]),
    )
    conn.commit()
    assist = [e for e in events.list_events(conn, g["id"]) if e["type"] == "assist"][0]

    events.delete_manual_event(conn, manual["id"])

    assert events.get_event(conn, assist["id"])["status"] == "rejected"


def test_rotated_video_probe_and_frames_use_display_dimensions(tmp_path):
    if subprocess.run(["ffmpeg", "-version"], capture_output=True).returncode != 0:
        pytest.skip("ffmpeg required")
    raw = tmp_path / "raw.mp4"
    rotated = tmp_path / "rotated.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x120:rate=10:duration=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(raw),
        ],
        check=True,
    )
    result = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-display_rotation", "90", "-i", str(raw), "-c", "copy", str(rotated)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        pytest.skip(f"ffmpeg cannot write display rotation: {result.stderr}")
    info = video.probe_video(rotated)
    assert (info.width, info.height) == (120, 160)
    frame = video.extract_frame(rotated, 0.0, info.width, info.height)
    assert frame.shape == (info.height, info.width, 3)


@pytest.mark.parametrize("field", ["start_s", "end_s"])
def test_api_rejects_bool_event_times(client, field):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    payload = {"type": "turnover", "team_id": h["id"], "start_s": 1.0, field: True}
    if field == "start_s":
        payload[field] = True
    r = client.post(f"/api/games/{g['id']}/events", json=payload)
    assert r.status_code == 422


def test_api_rejects_bool_periods_and_calibration_and_split(client, conn):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    r = client.put(f"/api/games/{g['id']}/periods", json={"periods": [{"label": "Q1", "start_s": True, "end_s": 10}]})
    assert r.status_code == 422
    r = client.post(
        "/api/calibration/preview",
        json={
            "court_standard": "FIBA",
            "width": 1920,
            "height": 1080,
            "points": [
                {"u": True, "v": 0, "x": 0, "y": 0},
                {"u": 100, "v": 0, "x": 28, "y": 0},
                {"u": 100, "v": 100, "x": 28, "y": 15},
                {"u": 0, "v": 100, "x": 0, "y": 15},
            ],
        },
    )
    assert r.status_code == 422
    t = tracks.create_track(conn, g["id"], "player", 0, 10, team_id=h["id"])
    seg = conn.execute("SELECT id FROM track_segments WHERE track_id = ?", (t["id"],)).fetchone()
    r = client.post(f"/api/segments/{seg['id']}/split", json={"at_s": True})
    assert r.status_code == 422


def test_calibration_change_during_active_job_conflicts(client, conn, settings):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    games.save_video(conn, settings, g["id"], "v.mp4", io.BytesIO(b"v"))
    conn.execute(
        "INSERT INTO processing (game_id, kind, stage, status, progress, updated_at) "
        "VALUES (?, 'full', 'tracking', 'running', 0.5, datetime('now'))",
        (g["id"],),
    )
    conn.commit()
    r = client.put(
        f"/api/games/{g['id']}/calibration",
        json={
            "points": [
                {"u": 100, "v": 500, "x": 0, "y": 0},
                {"u": 900, "v": 500, "x": 28, "y": 0},
                {"u": 900, "v": 100, "x": 28, "y": 15},
                {"u": 100, "v": 100, "x": 0, "y": 15},
            ]
        },
    )
    assert r.status_code == 409


def test_reset_analysis_rejects_active_job(conn):
    g, _, _ = setup_game(conn)
    conn.execute(
        "INSERT INTO processing (game_id, kind, stage, status, progress, updated_at) "
        "VALUES (?, 'full', 'tracking', 'running', 0.5, datetime('now'))",
        (g["id"],),
    )
    conn.commit()
    with pytest.raises(Conflict):
        state.reset_analysis(conn, g["id"])


def test_start_analysis_clears_stale_artifact_without_processing_row(conn, settings):
    g, _, _ = setup_game(conn)
    games.save_video(conn, settings, g["id"], "v.mp4", io.BytesIO(b"v"))
    artifact = state.tracking_artifact_path(settings, g["id"])
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text("{}")
    state.start_analysis(conn, g["id"], settings)
    assert not artifact.exists()


def test_preview_guides_clips_line_segments_crossing_viewport():
    homography = calibration.compute_homography(
        [
            {"u": 100, "v": 500, "x": 0, "y": 0},
            {"u": 900, "v": 500, "x": 28, "y": 0},
            {"u": 900, "v": 100, "x": 28, "y": 15},
            {"u": 100, "v": 100, "x": 0, "y": 15},
        ]
    )
    guides = {g["name"]: g["points"] for g in geometry.project_guides(homography, "FIBA", 1000, 300)}
    assert "center_line" in guides
    assert len(guides["center_line"]) >= 2
    assert all(-250 <= u <= 1250 and -75 <= v <= 375 for u, v in guides["center_line"])


def test_hoop_offsets_are_applied_before_visibility_filter():
    homography = calibration.compute_homography(
        [
            {"u": 0, "v": 0, "x": 0, "y": 5},
            {"u": 640, "v": 0, "x": 8, "y": 5},
            {"u": 640, "v": 480, "x": 8, "y": 11},
            {"u": 0, "v": 480, "x": 0, "y": 11},
        ]
    )
    base = geometry.project_hoops(homography, "FIBA", 640, 420)
    assert [h.side for h in base] == ["left"]
    shifted = geometry.project_hoops(homography, "FIBA", 640, 420, hoop_offsets={"right": (-2000.0, 0.0)})
    assert [h.side for h in shifted] == ["left", "right"]


def _ctx(tracks):
    return DetectorContext(
        game_id=1,
        duration_s=20.0,
        court_standard="FIBA",
        calibration=None,
        width=640,
        height=420,
        tracks=tracks,
    )


def _track(tid, kind, boxes, team=None):
    return ArtifactTrack(db_track_id=tid, kind=kind, team_id=team, boxes=boxes)


def _box(cx, cy=200):
    return (cx - 20, cy - 60, cx + 20, cy)


def test_rebound_rejects_single_margin_only_sample():
    player = _track(4, "player", [(t, 180, 140, 220, 200) for t in (5.4, 5.6, 5.8, 6.0)], team=20)
    ball = _track(3, "ball", [(5.0, 500, 100, 504, 104), (5.6, 198, 202, 202, 206), (6.2, 500, 100, 504, 104)])
    miss = DetectedEvent(
        type="shot",
        start_s=5.0,
        end_s=5.5,
        payload={"made": False, "points": 2, "x": 5.0, "y": 7.0},
        confidence=0.95,
        detector="d",
        detector_version="1",
        track_id=1,
        team_id=10,
    )
    assert rebound.detect(_ctx([player, ball]), [miss]) == []


def test_rebound_detects_after_missed_free_throw():
    player = _track(4, "player", [(t, *_box(200)) for t in (5.4, 5.6, 5.8, 6.0, 6.2)], team=20)
    ball = _track(
        3,
        "ball",
        [(5.0, 500, 100, 504, 104), (5.6, 196, 198, 204, 202), (5.8, 198, 198, 202, 202)],
    )
    miss = DetectedEvent(
        type="free_throw",
        start_s=5.0,
        end_s=5.5,
        payload={"made": False},
        confidence=0.9,
        detector="d",
        detector_version="1",
        track_id=1,
        team_id=10,
    )
    assert len(rebound.detect(_ctx([player, ball]), [miss])) == 1


def test_assist_rejects_intervening_opponent_touch():
    teammate = _track(2, "player", [(t, *_box(300)) for t in (2.0, 2.4, 2.8, 3.0)], team=10)
    shooter = _track(1, "player", [(t, *_box(400)) for t in (3.4, 3.6, 4.0, 4.4, 4.8, 5.0)], team=10)
    opponent = _track(5, "player", [(t, *_box(420)) for t in (3.2, 3.3, 3.4)], team=20)
    ball = _track(
        3,
        "ball",
        [
            (2.8, 298, 198, 302, 202),
            (3.3, 420, 198, 424, 202),
            (4.2, 400, 198, 404, 202),
            (4.4, 400, 150, 404, 154),
        ],
    )
    made = DetectedEvent(
        type="shot",
        start_s=5.0,
        payload={"made": True, "points": 2, "x": 18.0, "y": 7.0},
        confidence=0.95,
        detector="d",
        detector_version="1",
        track_id=1,
        team_id=10,
    )
    assert assist.detect(_ctx([teammate, shooter, opponent, ball]), [made]) == []


def _shot_player(x_court, y_court=7.5, tid=1, team_id=10, times=(0.0, 0.1, 0.2, 0.3, 0.4, 0.5)):
    cx = 40.0 + x_court * 20.0
    y1 = 40.0 + y_court * 20.0
    return ArtifactTrack(
        db_track_id=tid,
        kind="player",
        team_id=team_id,
        boxes=[(t, cx - 15, y1 - 60, cx + 15, y1) for t in times],
    )


def _shot_ball(points, tid=99):
    return ArtifactTrack(
        db_track_id=tid,
        kind="ball",
        team_id=None,
        boxes=[(t, cx - 3, cy - 3, cx + 3, cy + 3) for t, cx, cy in points],
    )


def test_bystander_at_free_throw_line_with_lane_players_stays_live_shot():
    shooter = _shot_player(18.0)
    sx = 40.0 + 18.0 * 20.0
    pts = [
        (0.0, sx, 160),
        (0.2, sx, 160),
        (0.4, sx, 160),
        (0.5, sx, 160),
        (0.6, 430, 130),
        (0.7, 470, 115),
        (0.8, 510, 130),
        (0.9, 550, 170),
        (1.0, 568.5, 190),
        (1.1, 568.5, 210),
    ]
    bystander = _shot_player(5.8, tid=7, team_id=20, times=tuple(i * 0.1 for i in range(21)))
    lane_a = _shot_player(2.5, 5.0, tid=8, team_id=20, times=tuple(round(-0.4 + i * 0.1, 2) for i in range(24)))
    lane_b = _shot_player(3.5, 10.0, tid=9, team_id=10, times=tuple(round(-0.4 + i * 0.1, 2) for i in range(24)))
    homography = calibration.compute_homography(
        [
            {"u": 40, "v": 40, "x": 0, "y": 0},
            {"u": 600, "v": 40, "x": 28, "y": 0},
            {"u": 600, "v": 340, "x": 28, "y": 15},
            {"u": 40, "v": 340, "x": 0, "y": 15},
        ]
    )
    ctx = DetectorContext(
        game_id=1,
        duration_s=10.0,
        court_standard="FIBA",
        calibration={"source": "manual", "homography": homography},
        width=640,
        height=420,
        tracks=[shooter, bystander, lane_a, lane_b, _shot_ball(pts)],
    )
    got = shot.detect(ctx)
    assert len(got) == 1
    assert got[0].type == "shot"
    assert got[0].track_id == 1 and got[0].team_id == 10
    assert got[0].payload["points"] == 3


def test_made_shot_end_time_interpolates_crossing():
    homography = calibration.compute_homography(
        [
            {"u": 40, "v": 40, "x": 0, "y": 0},
            {"u": 600, "v": 40, "x": 28, "y": 0},
            {"u": 600, "v": 340, "x": 28, "y": 15},
            {"u": 40, "v": 340, "x": 0, "y": 15},
        ]
    )
    shooter = _track(
        1, "player", [(t, 385, 130, 415, 190) for t in (0.0, 0.2, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1)], team=10
    )
    ball = _track(
        99,
        "ball",
        [
            (0.0, 397, 157, 403, 163),
            (0.2, 397, 157, 403, 163),
            (0.4, 397, 157, 403, 163),
            (0.6, 427, 127, 433, 133),
            (0.7, 467, 112, 473, 118),
            (0.8, 507, 127, 513, 133),
            (0.9, 562, 177, 568, 183),
            (1.0, 566, 197, 572, 203),
            (1.1, 566, 217, 572, 223),
        ],
    )
    ctx = DetectorContext(
        game_id=1,
        duration_s=10.0,
        court_standard="FIBA",
        calibration={"source": "manual", "homography": homography},
        width=640,
        height=420,
        tracks=[shooter, ball],
    )
    got = [e for e in shot.detect(ctx) if e.type == "shot" and e.payload.get("made")]
    assert len(got) == 1
    assert got[0].end_s == pytest.approx(0.95, abs=0.02)


def test_discover_tessdata_ignores_missing_env_path(tmp_path, monkeypatch):
    missing = tmp_path / "missing"
    monkeypatch.setenv("TESSDATA_PREFIX", str(missing))
    monkeypatch.setattr(identity, "_resolve_binary", lambda binary: None)
    assert identity._discover_tessdata("missing") is None


def test_store_tracks_rejects_empty_boxes_and_zero_fps(conn):
    g, _, _ = setup_game(conn)
    empty = TrackingResult(
        fps=10.0,
        width=640,
        height=420,
        frames=1,
        tracks=[TrackedTrack("player", boxes=[], color_samples=[], crops=[])],
    )
    with pytest.raises(Invalid):
        tracking.store_tracks(conn, g["id"], empty)
    zero_fps = TrackingResult(
        fps=0.0,
        width=640,
        height=420,
        frames=1,
        tracks=[TrackedTrack("player", boxes=[(0.0, 10.0, 10.0, 20.0, 20.0)], color_samples=[], crops=[])],
    )
    with pytest.raises(Invalid):
        tracking.store_tracks(conn, g["id"], zero_fps)


def test_load_artifact_rejects_degenerate_boxes(conn, settings):
    g, _, _ = setup_game(conn)
    path = state.tracking_artifact_path(settings, g["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "fps": 10.0,
                "width": 640,
                "height": 420,
                "frames": 1,
                "tracks": [
                    {"db_track_id": 1, "kind": "player", "team_id": None, "boxes": [[0.0, 10.0, 10.0, 10.0, 20.0]]}
                ],
            }
        )
    )
    with pytest.raises(Invalid):
        tracking.load_artifact(settings, g["id"])


def test_missed_to_made_edit_restores_auto_rejected_assist(conn):
    g, p1, p2, tid = _ready(conn)
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            make_candidate(track_id=tid, payload={"made": True, "points": 3}),
            events.CandidateEvent(
                type="assist",
                start_s=10.0,
                confidence=0.9,
                detector="d",
                detector_version="1",
                payload={},
                track_id=tid,
                related_index=0,
            ),
        ],
        {"shot": 0.85, "assist": 0.8},
        confirm=True,
    )
    shot_event = [e for e in events.list_events(conn, g["id"]) if e["type"] == "shot"][0]
    assist_event = [e for e in events.list_events(conn, g["id"]) if e["type"] == "assist"][0]
    assert assist_event["status"] == "confirmed"
    events.update_event(conn, shot_event["id"], {"payload": {"made": False, "points": 3}})
    assert events.get_event(conn, assist_event["id"])["status"] == "rejected"
    events.update_event(conn, shot_event["id"], {"payload": {"made": True, "points": 3}})
    assert events.get_event(conn, assist_event["id"])["status"] == "pending"
