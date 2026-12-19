import sys
import types

import numpy as np
import pytest

from hoopstats import games, rosters, tracks
from hoopstats.errors import Invalid
from hoopstats.pipeline import detect, tracking


class FakeDetector:
    def __init__(self, script):
        self.script = script
        self.i = 0

    def detect(self, frame):
        out = self.script[self.i] if self.i < len(self.script) else []
        self.i += 1
        return out


def _frames(n=20, fps=10.0, width=320, height=240, color=(120, 120, 120)):
    out = []
    for i in range(n):
        frame = np.zeros((height, width, 3), np.uint8)
        frame[:, :] = color
        out.append((i, i / fps, frame))
    return out


def test_yolo_adapter_with_fake_module(monkeypatch):
    calls = {}

    class FakeBox:
        def __init__(self, xyxy, conf, cls):
            self.xyxy = [np.array(xyxy, dtype=float)]
            self.conf = [conf]
            self.cls = [cls]

    class FakeResult:
        names = {0: "person", 32: "sports ball", 2: "car"}
        boxes = [FakeBox([1, 2, 30, 60], 0.9, 0), FakeBox([5, 6, 10, 12], 0.8, 32), FakeBox([0, 0, 5, 5], 0.7, 2)]

    class FakeYOLO:
        def __init__(self, name):
            calls["model"] = name

        def predict(self, frame, verbose=False, conf=0.25):
            calls["predict"] = (verbose, conf)
            return [FakeResult()]

    mod = types.ModuleType("ultralytics")
    mod.YOLO = FakeYOLO
    monkeypatch.setitem(sys.modules, "ultralytics", mod)
    det = detect.YoloDetector("yolo11n.pt")
    got = det.detect(np.zeros((10, 10, 3), np.uint8))
    assert calls["model"] == "yolo11n.pt"
    assert [(d.label, d.bbox, d.confidence) for d in got] == [
        ("player", (1.0, 2.0, 30.0, 60.0), 0.9),
        ("ball", (5.0, 6.0, 10.0, 12.0), 0.8),
    ]


def test_yolo_adapter_missing_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "ultralytics", None)
    with pytest.raises(Invalid) as exc:
        detect.YoloDetector()
    assert "uv sync --extra cv" in str(exc.value)


def _player_box(cx, cy=200, h=60, w=30):
    return (cx - w / 2, cy - h, cx + w / 2, cy)


def test_tracking_keeps_identity_across_gaps_and_filters_short_tracks():
    D = detect.Detection
    script = []
    for i in range(12):
        dets = []
        if i not in (2, 3, 4):  # player A missing for 3 frames, must survive (MAX_PLAYER_MISSES=10)
            dets.append(D("player", _player_box(100 + 2 * i), 0.9))
        if i in (6, 7, 8):
            dets.append(D("ball", (200, 100, 210, 110), 0.8))
        if i == 1:
            dets.append(D("player", _player_box(300, cy=100), 0.9))  # one-frame ghost, filtered
        script.append(dets)
    result = tracking.track_video(_frames(12), FakeDetector(script), fps=10.0, width=320, height=240)
    assert result.frames == 12 and result.width == 320 and result.fps == 10.0
    players = [t for t in result.tracks if t.kind == "player"]
    assert len(players) == 1
    assert len(players[0].boxes) == 9
    assert [b[0] for b in players[0].boxes] == [0.0, 0.1, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1]
    balls = [t for t in result.tracks if t.kind == "ball"]
    assert len(balls) == 1 and len(balls[0].boxes) == 3


def test_tracking_splits_when_gap_exceeds_max_misses():
    D = detect.Detection
    script = []
    for i in range(30):
        if 5 <= i < 20:
            script.append([])  # 15 frames missing > MAX_PLAYER_MISSES (10)
        else:
            script.append([D("player", _player_box(100 + (i % 2)), 0.9)])
    result = tracking.track_video(_frames(30), FakeDetector(script), fps=10.0, width=320, height=240)
    players = [t for t in result.tracks if t.kind == "player"]
    assert len(players) == 2
    assert players[0].boxes[-1][0] < players[1].boxes[0][0]


def test_color_samples_and_crops_collected():
    D = detect.Detection
    script = [[D("player", _player_box(100), 0.9)] for _ in range(60)]
    frames = []
    for i in range(60):
        frame = np.zeros((240, 320, 3), np.uint8)
        frame[150:200, 90:110] = (30, 30, 220)  # red torso (BGR)
        frames.append((i, i / 10.0, frame))
    result = tracking.track_video(frames, FakeDetector(script), fps=10.0, width=320, height=240)
    tr = result.tracks[0]
    assert len(tr.color_samples) >= 8
    assert len(tr.crops) == 3  # sampled at t=0, 2.0, 4.0 with a 2 s interval over 6 s
    assert tr.crops[0][1].shape[2] == 3
    sample = tr.color_samples[0]
    assert sample[1] > sample[2]  # Lab 'a' high for red


def test_classify_teams_and_referee():
    def tr(kind, samples):
        return tracking.TrackedTrack(kind=kind, boxes=[(0.0, 0, 0, 1, 1)], color_samples=samples, crops=[])

    red = np.array([120.0, 200.0, 160.0])
    blue = np.array([120.0, 140.0, 220.0])
    result = tracking.TrackingResult(
        fps=10.0,
        width=320,
        height=240,
        frames=1,
        tracks=[
            tr("player", [red + 2, red - 1]),
            tr("player", [red + 1]),
            tr("player", [red]),
            tr("player", [blue + 1]),
            tr("player", [blue - 2]),
            tr("player", [np.array([120.0, 128.0, 128.0])]),  # grey referee far from both
        ],
    )
    tracking.classify_teams(result, home_team_id=7, away_team_id=8)
    reds, blues, ref = result.tracks[:3], result.tracks[3:5], result.tracks[5]
    red_teams = {t.team_id for t in reds}
    blue_teams = {t.team_id for t in blues}
    assert len(red_teams) == 1 and len(blue_teams) == 1
    assert red_teams <= {7, 8} and blue_teams <= {7, 8} and red_teams != blue_teams
    assert ref.kind == "referee" and ref.team_id is None


def test_classify_teams_fewer_than_two_tracks_leaves_unassigned():
    result = tracking.TrackingResult(
        fps=10.0,
        width=320,
        height=240,
        frames=1,
        tracks=[
            tracking.TrackedTrack(
                kind="player",
                boxes=[(0.0, 0, 0, 1, 1)],
                color_samples=[np.array([120.0, 200.0, 160.0])],
                crops=[],
            ),
        ],
    )
    tracking.classify_teams(result, home_team_id=7, away_team_id=8)
    assert result.tracks[0].team_id is None and result.tracks[0].kind == "player"


def test_store_tracks_and_artifact_roundtrip(conn, settings):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    g = games.create_game(conn, "G", h["id"], a["id"])
    rosters.add_player(conn, h["id"], "Ana", "23")
    result = tracking.TrackingResult(
        fps=10.0,
        width=320,
        height=240,
        frames=3,
        tracks=[
            tracking.TrackedTrack(
                kind="player",
                boxes=[(0.0, 10, 20, 30, 60), (0.2, 11, 20, 31, 60)],
                color_samples=[],
                crops=[],
                team_id=h["id"],
            ),
            tracking.TrackedTrack(kind="ball", boxes=[(0.1, 40, 40, 44, 44)], color_samples=[], crops=[], team_id=None),
            tracking.TrackedTrack(
                kind="referee",
                boxes=[(0.0, 50, 50, 60, 70), (0.2, 51, 50, 61, 70)],
                color_samples=[],
                crops=[],
                team_id=None,
            ),
        ],
    )
    tracking.store_tracks(conn, g["id"], result)
    listed = tracks.list_tracks(conn, g["id"])
    assert [(t["kind"], t["team_id"]) for t in listed] == [("player", h["id"]), ("ball", None), ("referee", None)]
    assert all(t["segments"][0]["end_s"] > t["segments"][0]["start_s"] for t in listed)
    assert result.tracks[0].db_track_id == listed[0]["id"]

    path = tracking.write_artifact(settings, g["id"], result)
    assert path.name == "tracking.json"
    loaded = tracking.load_artifact(settings, g["id"])
    assert loaded is not None
    assert (loaded.width, loaded.height, loaded.frames) == (320, 240, 3)
    assert [(t.db_track_id, t.kind, t.team_id) for t in loaded.tracks] == [
        (listed[0]["id"], "player", h["id"]),
        (listed[1]["id"], "ball", None),
        (listed[2]["id"], "referee", None),
    ]
    assert loaded.tracks[0].boxes == [(0.0, 10.0, 20.0, 30.0, 60.0), (0.2, 11.0, 20.0, 31.0, 60.0)]
    assert tracking.load_artifact(settings, 999) is None
    bad = tracking.artifact_path(settings, g["id"])
    bad.write_text("{not json")
    with pytest.raises(Invalid):
        tracking.load_artifact(settings, g["id"])
