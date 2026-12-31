import json
import math
import os
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from hoopstats import calibration, events, games, rosters, stats, tracks
from hoopstats.errors import Invalid
from hoopstats.pipeline import detect, identity, state, tracking
from hoopstats.pipeline.worker import PipelineWorker

W, H = 640, 420
SCALE, OX, OY = 20.0, 40.0, 40.0
FPS = 10


def _make_video(path, frames, width=W, height=H, fps=FPS):
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (width, height))
    assert writer.isOpened()
    for frame in frames:
        writer.write(frame)
    writer.release()


_VIDEO_BYTES: bytes | None = None


def _fixture_video_bytes() -> bytes:
    global _VIDEO_BYTES
    if _VIDEO_BYTES is None:
        frames = []
        for i in range(30):
            frame = np.zeros((H, W, 3), np.uint8)
            # home player (red torso) at image x=220, away player (blue torso) at x=420, ball near home player until t=0.5
            frame[100:160, 205:235] = (30, 30, 220)  # red (BGR)
            frame[120:180, 405:435] = (220, 30, 30)  # blue (BGR), below the arc so it does not graze the ball
            if i <= 5:
                frame[138:142, 218:222] = (240, 240, 240)
            frames.append(frame)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.avi"
            _make_video(path, frames)
            _VIDEO_BYTES = path.read_bytes()
    return _VIDEO_BYTES


def _fixture_game(conn, settings):
    n = conn.execute("SELECT COUNT(*) AS n FROM teams").fetchone()["n"]
    h = rosters.create_team(conn, f"Home{n}")
    a = rosters.create_team(conn, f"Away{n}")
    ana = rosters.add_player(conn, h["id"], "Ana", "23")
    bea = rosters.add_player(conn, a["id"], "Bea", "11")
    g = games.create_game(conn, "Game", h["id"], a["id"])
    path = games.game_dir(settings, g["id"]) / "source.avi"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_fixture_video_bytes())
    with conn:
        conn.execute("UPDATE games SET video_path = ? WHERE id = ?", (f"games/{g['id']}/source.avi", g["id"]))
    return g, h, a, ana, bea


def _manual_calibration(conn, game_id):
    pts = [
        {"u": OX, "v": OY, "x": 0, "y": 0},
        {"u": OX + 28 * SCALE, "v": OY, "x": 28, "y": 0},
        {"u": OX + 28 * SCALE, "v": OY + 15 * SCALE, "x": 28, "y": 15},
        {"u": OX, "v": OY + 15 * SCALE, "x": 0, "y": 15},
    ]
    calibration.set_game_calibration(conn, game_id, points=pts)


def _box(cx, cy1, h=60, w=30):
    return (cx - w / 2, cy1 - h, cx + w / 2, cy1)


class E2EDetector:
    """Home player (red, #23) at image x=220 and away player (blue, #11) at x=420.

    Ball stays in the home player's hands until t=0.5, arcs to the left hoop (71.5, 190)
    arriving at t=2.0, then drops to (71.5, 240). Foot of the home player maps to court (9, 6),
    so the shot is a 3 (distance to the left hoop 1.575, 7.5 is 7.58 m > 6.75 m).
    """

    def __init__(self, start=0):
        self.i = start

    def detect(self, frame):
        t = self.i / FPS
        self.i += 1
        home = detect.Detection("player", _box(220, 160), 0.95)
        away = detect.Detection("player", _box(420, 180), 0.95)
        if t <= 0.5:
            cx, cy = 220.0, 140.0
        elif t <= 2.0:
            u = (t - 0.5) / 1.5
            cx = 220.0 - 148.5 * u
            cy = 140.0 - 80.0 * math.sin(math.pi * u) + 50.0 * u
        else:
            cx, cy = 71.5, 240.0
        return [home, away, detect.Detection("ball", (cx - 4, cy - 4, cx + 4, cy + 4), 0.9)]


class ColorReader:
    available = True

    def read(self, crop):
        mean = crop.reshape(-1, 3).mean(axis=0)
        b, _, r = float(mean[0]), float(mean[1]), float(mean[2])
        if r > b + 40:
            return identity.JerseyReading("23", 0.95)
        if b > r + 40:
            return identity.JerseyReading("11", 0.95)
        return None


def test_run_analysis_end_to_end(conn, settings):
    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])
    worker = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    assert worker.run_once() is True
    proc = state.get_processing(conn, g["id"])
    assert (proc["status"], proc["stage"], proc["progress"]) == ("done", "done", 1.0)
    game = games.get_game(conn, g["id"])
    assert game["status"] == "ready" and game["duration_s"] == pytest.approx(3.0, abs=0.2)
    caps = game["capabilities"]
    assert caps["calibration"]["available"] is True and caps["calibration"]["source"] == "manual"
    assert caps["hoop_visible"] is True and caps["camera_moved"] is False
    assert caps["tracking"]["player_tracks"] == 2 and caps["tracking"]["ball_detected"] is True
    assert caps["tracking"]["model"] == "yolo11n.pt"
    assert caps["tracking"]["imgsz"] == 640
    assert caps["tracking"]["ball_conf"] == 0.1
    assert caps["jersey_ocr"] is True
    assert caps["detectors"] == {"shot": True, "assist": True, "rebound": True}
    assert "free_throw" in caps["manual_only"]
    listed = tracks.list_tracks(conn, g["id"])
    kinds = sorted(t["kind"] for t in listed)
    assert kinds == ["ball", "player", "player"]
    by_player = {t["segments"][0]["player_id"]: t for t in listed if t["kind"] == "player"}
    assert set(by_player) == {ana["id"], bea["id"]}
    assert len({t["team_id"] for t in listed if t["kind"] == "player"}) == 2
    shots = events.list_events(conn, g["id"], type="shot")
    assert len(shots) == 1
    shot = shots[0]
    assert shot["source"] == "auto" and shot["payload"]["made"] is True and shot["payload"]["points"] == 3
    assert shot["player_id"] == ana["id"] and shot["team_id"] == h["id"]
    assert shot["status"] == "pending"
    assert (shot["payload"]["x"], shot["payload"]["y"]) == (pytest.approx(9.0), pytest.approx(6.0))
    box = stats.game_stats(conn, g["id"])
    ana_row = [r for r in box["players"] if r["player_id"] == ana["id"]][0]
    assert ana_row["pts"] == 0 and box["teams"]["home"]["pts"] == 0 and box["teams"]["away"]["pts"] == 0


class InterruptingDetector(E2EDetector):
    def __init__(self, fail_at):
        super().__init__()
        self.fail_at = fail_at

    def detect(self, frame):
        if self.i == self.fail_at:
            raise RuntimeError("detector interrupted")
        return super().detect(frame)


class CountingDetector(E2EDetector):
    def __init__(self, start):
        super().__init__(start=start)
        self.calls = 0

    def detect(self, frame):
        self.calls += 1
        return super().detect(frame)


def _tracking_snapshot(conn, settings, game_id):
    artifact = tracking.load_artifact(settings, game_id)
    tracks_sig = sorted(
        ((t.kind, t.team_id, tuple(t.boxes)) for t in artifact.tracks),
        key=lambda item: (item[0], repr(item[1]), item[2]),
    )
    events_sig = sorted(
        (
            (
                e["type"],
                e["start_s"],
                e["end_s"],
                e["player_id"],
                e["team_id"],
                e["status"],
                e["payload"],
            )
            for e in events.list_events(conn, game_id)
        ),
        key=lambda item: (item[0], item[1], repr(item[6])),
    )
    return artifact.frames, tracks_sig, events_sig


def test_interrupted_tracking_resumes_from_checkpoint(conn, settings):
    from dataclasses import replace

    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    cfg = replace(settings, track_batch_size=4, track_checkpoint_interval_s=0.0)
    state.start_analysis(conn, g["id"])
    assert PipelineWorker(cfg, detector_factory=E2EDetector, jersey_reader_factory=ColorReader).run_once() is True
    assert state.get_processing(conn, g["id"])["status"] == "done"
    baseline_frames, baseline_tracks, baseline_events = _tracking_snapshot(conn, cfg, g["id"])

    state.restart_analysis(conn, g["id"], cfg)
    checkpoint = state.tracking_checkpoint_path(cfg, g["id"])
    assert not checkpoint.exists()
    worker = PipelineWorker(
        cfg, detector_factory=lambda: InterruptingDetector(fail_at=13), jersey_reader_factory=ColorReader
    )
    assert worker.run_once() is True
    proc = state.get_processing(conn, g["id"])
    assert proc["status"] == "failed" and "interrupted" in proc["error"]
    assert checkpoint.is_file()
    saved = json.loads(checkpoint.read_text())
    frames_done = saved["frames_done"]
    assert 0 < frames_done < baseline_frames

    started = state.start_analysis(conn, g["id"], cfg)
    assert started["status"] == "queued" and checkpoint.exists()

    resumed = []

    def resuming_factory():
        detector = CountingDetector(start=frames_done)
        resumed.append(detector)
        return detector

    worker2 = PipelineWorker(cfg, detector_factory=resuming_factory, jersey_reader_factory=ColorReader)
    assert worker2.run_once() is True
    assert state.get_processing(conn, g["id"])["status"] == "done"
    assert not checkpoint.exists()
    assert len(resumed) == 1 and resumed[0].calls == baseline_frames - frames_done
    frames, resumed_tracks, resumed_events = _tracking_snapshot(conn, cfg, g["id"])
    assert frames == baseline_frames
    assert resumed_tracks == baseline_tracks
    assert resumed_events == baseline_events
    assert len(tracks.list_tracks(conn, g["id"])) == 3


def test_run_analysis_ocrs_only_on_court_tracks(conn, settings, monkeypatch):
    from hoopstats.pipeline import runner

    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    red = np.full((8, 8, 3), (0, 0, 230), np.uint8)
    blue = np.full((8, 8, 3), (230, 0, 0), np.uint8)
    on_court_boxes = [(0.0, 190, 100, 250, 160), (0.1, 195, 100, 255, 160)]
    off_court_boxes = [(0.0, 900, 100, 960, 160), (0.1, 905, 100, 965, 160)]
    ball_boxes = [(0.0, 300, 100, 308, 108), (0.1, 310, 100, 318, 108), (0.2, 320, 100, 328, 108)]
    result = tracking.TrackingResult(
        fps=10.0,
        width=W,
        height=H,
        frames=10,
        tracks=[
            tracking.TrackedTrack(
                "player",
                on_court_boxes,
                [np.array([200.0, 100.0, 50.0])],
                [(0.0, red), (1.0, red)],
            ),
            tracking.TrackedTrack(
                "player",
                off_court_boxes,
                [np.array([50.0, 100.0, 200.0])],
                [(0.0, blue), (1.0, blue)],
            ),
            tracking.TrackedTrack("ball", ball_boxes, [], []),
        ],
    )

    def fake_track_video(frames, detector, **kwargs):
        return result

    monkeypatch.setattr(tracking, "track_video", fake_track_video)
    state.start_analysis(conn, g["id"])
    runner.run_analysis(conn, settings, g["id"], detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    assert state.get_processing(conn, g["id"])["status"] == "done"
    artifact = tracking.load_artifact(settings, g["id"])
    assert artifact is not None
    on_court_id = next(t.db_track_id for t in artifact.tracks if t.kind == "player" and t.boxes[0][1] < 640)
    off_court_id = next(t.db_track_id for t in artifact.tracks if t.kind == "player" and t.boxes[0][1] >= 640)
    reads = identity.list_jersey_reads(conn, g["id"])
    assert reads and {read["track_id"] for read in reads} == {on_court_id}
    assert off_court_id not in {read["track_id"] for read in reads}
    player_tracks = {track["id"]: track for track in tracks.list_tracks(conn, g["id"]) if track["kind"] == "player"}
    assert player_tracks[on_court_id]["segments"][0]["player_id"] == ana["id"]
    assert all(segment["player_id"] is None for segment in player_tracks[off_court_id]["segments"])


def test_run_analysis_does_not_pre_ocr_off_court_tracks_when_calibrated(conn, settings, monkeypatch):
    from hoopstats.pipeline import runner

    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    blue = np.full((8, 8, 3), (230, 0, 0), np.uint8)
    off_court_boxes = [(0.0, 900, 100, 960, 160), (0.1, 905, 100, 965, 160)]
    result = tracking.TrackingResult(
        fps=10.0,
        width=W,
        height=H,
        frames=10,
        tracks=[
            tracking.TrackedTrack(
                "player", off_court_boxes, [np.array([50.0, 100.0, 200.0])], [(0.0, blue), (1.0, blue)]
            )
        ],
    )

    monkeypatch.setattr(tracking, "track_video", lambda frames, detector, **kwargs: result)
    state.start_analysis(conn, g["id"])
    runner.run_analysis(conn, settings, g["id"], detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    assert state.get_processing(conn, g["id"])["status"] == "done"
    assert identity.list_jersey_reads(conn, g["id"]) == []
    player_tracks = [track for track in tracks.list_tracks(conn, g["id"]) if track["kind"] == "player"]
    assert all(segment["player_id"] is None for track in player_tracks for segment in track["segments"])


def test_run_analysis_ocrs_tracks_without_calibration(conn, settings, monkeypatch):
    from hoopstats.pipeline import runner

    g, h, a, ana, bea = _fixture_game(conn, settings)
    red = np.full((8, 8, 3), (0, 0, 230), np.uint8)
    player_boxes = [(0.0, 190, 100, 250, 160), (0.1, 195, 100, 255, 160)]
    ball_boxes = [(0.0, 300, 100, 308, 108), (0.1, 310, 100, 318, 108), (0.2, 320, 100, 328, 108)]
    result = tracking.TrackingResult(
        fps=10.0,
        width=W,
        height=H,
        frames=10,
        tracks=[
            tracking.TrackedTrack("player", player_boxes, [np.array([200.0, 100.0, 50.0])], [(0.0, red), (1.0, red)]),
            tracking.TrackedTrack("ball", ball_boxes, [], []),
        ],
    )

    monkeypatch.setattr(tracking, "track_video", lambda frames, detector, **kwargs: result)
    state.start_analysis(conn, g["id"])
    runner.run_analysis(conn, settings, g["id"], detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    assert state.get_processing(conn, g["id"])["status"] == "done"
    assert games.get_game(conn, g["id"])["capabilities"]["detectors"]["shot"] is False
    reads = identity.list_jersey_reads(conn, g["id"])
    assert reads and {read["number"] for read in reads} == {"23"}
    player_tracks = [track for track in tracks.list_tracks(conn, g["id"]) if track["kind"] == "player"]
    assert any(segment["player_id"] == ana["id"] for track in player_tracks for segment in track["segments"])


def test_tracking_progress_batches_and_custom_fps(conn, settings, monkeypatch):
    from dataclasses import replace

    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    cfg = replace(settings, track_fps=5.0, track_batch_size=4)
    state.start_analysis(conn, g["id"])
    seen = []
    identity_seen = []
    original_mark = state.mark_stage

    def spy(c, game_id, stage, progress, *, eta_s=None):
        if stage == "tracking":
            seen.append(progress)
        elif stage == "identity":
            identity_seen.append(progress)
        return original_mark(c, game_id, stage, progress, eta_s=eta_s)

    monkeypatch.setattr(state, "mark_stage", spy)
    worker = PipelineWorker(cfg, detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    assert worker.run_once() is True
    artifact = tracking.load_artifact(cfg, g["id"])
    assert artifact is not None and artifact.fps == 5.0
    assert seen[0] == 0.3
    assert seen == sorted(seen)
    assert any(0.3 < value <= 0.75 for value in seen[1:]), seen
    assert identity_seen[0] == 0.8
    assert any(0.8 < value <= 0.89 for value in identity_seen[1:]), identity_seen


def _run_tracking_eta(conn, settings, monkeypatch, done_steps, *, reported_frames=None):
    from dataclasses import replace
    from types import SimpleNamespace

    from hoopstats.pipeline import runner

    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    cfg = replace(settings, track_fps=10.0)
    state.start_analysis(conn, g["id"])
    state.claim_next_job(conn)
    if reported_frames is None:
        reported_frames = done_steps[-1]
    clock_values = [100.0 + 0.6 * i for i in range(len(done_steps))]
    clock = {"i": 0}

    def monotonic():
        i = clock["i"]
        clock["i"] += 1
        if i < len(clock_values):
            return clock_values[i]
        return clock_values[-1] + 0.6 * (i - len(clock_values) + 1)

    seen = []
    original_mark = state.mark_stage

    def spy(c, game_id, stage, progress, *, eta_s=None):
        if stage == "tracking":
            seen.append((progress, eta_s))
        return original_mark(c, game_id, stage, progress, eta_s=eta_s)

    monkeypatch.setattr(state, "mark_stage", spy)
    monkeypatch.setattr(runner, "time", SimpleNamespace(monotonic=monotonic))

    def fake_track_video(frames, detector, *, progress=None, **kwargs):
        for done in done_steps:
            progress(done)
        return tracking.TrackingResult(
            fps=cfg.track_fps,
            width=W,
            height=H,
            frames=reported_frames,
            tracks=[],
        )

    monkeypatch.setattr(tracking, "track_video", fake_track_video)
    runner.run_analysis(conn, cfg, g["id"], detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    assert state.get_processing(conn, g["id"])["status"] == "done"

    total = games.get_game(conn, g["id"])["duration_s"] * cfg.track_fps
    expected = [(0.3, None)]
    start_done = done_steps[0]
    start_at = clock_values[0]
    for done, now in zip(done_steps, clock_values, strict=True):
        frac = min(1.0, done / total)
        if frac >= 1.0:
            eta_s = 0.0
        else:
            processed = done - start_done
            elapsed = now - start_at
            remaining = max(0.0, total - done)
            if processed > 0 and elapsed >= 1.0:
                eta_s = round(remaining / (processed / elapsed), 1)
            else:
                eta_s = None
        expected.append((round(0.3 + 0.45 * frac, 4), eta_s))
    if reported_frames < total:
        expected.append((0.75, 0.0))
    assert len(seen) == len(expected)
    for actual, exp in zip(seen, expected, strict=True):
        assert actual[0] == pytest.approx(exp[0])
        assert actual[1] == exp[1]
    return seen, total


def test_runner_tracking_eta_waits_for_one_second_and_finishes_at_zero(conn, settings, monkeypatch):
    seen, _ = _run_tracking_eta(conn, settings, monkeypatch, (5, 10, 15, 20, 25, 1000))
    assert seen[0] == (0.3, None)
    assert seen[1][1] is None
    assert seen[2][1] is None
    assert seen[3][1] is not None and seen[3][1] > 0
    assert seen[-1][1] == 0.0


def test_runner_tracking_eta_uses_checkpoint_resume_baseline(conn, settings, monkeypatch):
    seen, total = _run_tracking_eta(conn, settings, monkeypatch, (12, 16, 20, 24, 28, 1000))
    assert seen[0] == (0.3, None)
    assert seen[1][1] is None
    assert seen[2][1] is None
    assert seen[3][1] == round(max(0.0, total - 20) / ((20 - 12) / 1.2), 1)
    assert seen[3][1] != round(max(0.0, total - 20) / (20 / 1.2), 1)
    assert seen[-1][1] == 0.0


def test_runner_tracking_eta_zeroes_when_frame_count_falls_short(conn, settings, monkeypatch):
    seen, total = _run_tracking_eta(conn, settings, monkeypatch, (5, 10), reported_frames=10)
    assert total > 10
    assert seen[-1] == (0.75, 0.0)


def test_run_analysis_uses_per_game_tracking_overrides_and_preserves_on_redetect(conn, settings, caplog, monkeypatch):
    from dataclasses import replace

    from hoopstats.pipeline import runner

    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    games.update_game(
        conn,
        g["id"],
        tracking_fps=5.0,
        tracking_batch_size=4,
        tracking_device="cpu",
        tracking_model="yolo11s.pt",
        tracking_imgsz=1280,
    )
    created = {}
    track_kwargs = {}
    original_track = tracking.track_video

    def spy_track(frames, detector, **kwargs):
        track_kwargs.update(kwargs)
        return original_track(frames, detector, **kwargs)

    monkeypatch.setattr(tracking, "track_video", spy_track)

    class BatchSpy(E2EDetector):
        def __init__(self, device=None):
            super().__init__()
            self.device = detect.resolve_device(device)
            self.batch_sizes = []

        def detect_batch(self, frames):
            self.batch_sizes.append(len(frames))
            return [self.detect(frame) for frame in frames]

    def factory(device=None, model_name=None, imgsz=None, ball_conf=None):
        created["device_arg"] = device
        created["model_arg"] = model_name
        created["imgsz_arg"] = imgsz
        created["ball_conf_arg"] = ball_conf
        created["detector"] = BatchSpy(device=device)
        return created["detector"]

    cfg = replace(
        settings,
        track_fps=7.0,
        track_batch_size=9,
        track_model="yolo11m.pt",
        track_imgsz=1920,
        track_ball_conf=0.06,
        ball_max_center_dist=80.0,
        ball_max_misses=5,
    )
    state.start_analysis(conn, g["id"])
    with caplog.at_level("INFO"):
        runner.run_analysis(conn, cfg, g["id"], detector_factory=factory, jersey_reader_factory=ColorReader)
    assert created["device_arg"] == "cpu"
    assert created["model_arg"] == "yolo11s.pt"
    assert created["imgsz_arg"] == 1280
    assert created["ball_conf_arg"] == 0.06
    detector = created["detector"]
    assert detector.device == "cpu"
    assert detector.batch_sizes and max(detector.batch_sizes) == 4
    assert track_kwargs["ball_max_center_dist"] == 80.0 and track_kwargs["ball_max_misses"] == 5
    assert track_kwargs["checkpoint_signature"]["model"] == "yolo11s.pt"
    assert track_kwargs["checkpoint_signature"]["imgsz"] == 1280
    assert track_kwargs["checkpoint_signature"]["ball_conf"] == 0.06
    assert track_kwargs["checkpoint_signature"]["ball_max_center_dist"] == 80.0
    assert track_kwargs["checkpoint_signature"]["ball_max_misses"] == 5
    artifact = tracking.load_artifact(cfg, g["id"])
    assert artifact.fps == 5.0
    caps = games.get_game(conn, g["id"])["capabilities"]
    assert caps["tracking"]["fps"] == 5.0
    assert caps["tracking"]["batch_size"] == 4
    assert caps["tracking"]["device"] == "cpu"
    assert caps["tracking"]["model"] == "yolo11s.pt"
    assert caps["tracking"]["imgsz"] == 1280
    assert caps["tracking"]["ball_conf"] == 0.06
    assert any(
        "fps=5.0 batch_size=4 device=cpu model=yolo11s.pt imgsz=1280 ball_conf=0.06" in r.message
        for r in caplog.records
    )

    assert state.schedule_redetect(conn, cfg, g["id"]) is True
    runner.run_redetect(conn, cfg, g["id"])
    redetected = games.get_game(conn, g["id"])["capabilities"]
    assert redetected["tracking"]["fps"] == 5.0
    assert redetected["tracking"]["batch_size"] == 4
    assert redetected["tracking"]["device"] == "cpu"
    assert redetected["tracking"]["model"] == "yolo11s.pt"
    assert redetected["tracking"]["imgsz"] == 1280
    assert redetected["tracking"]["ball_conf"] == 0.06


def test_build_detector_passes_device_only_when_overridden_and_handles_signatures():
    import functools

    from hoopstats.pipeline import runner

    def keyword_default(device="cpu"):
        return device

    assert runner._build_detector(keyword_default, None) == "cpu"
    assert runner._build_detector(keyword_default, "cuda:0") == "cuda:0"

    def takes_kwargs(**kwargs):
        return kwargs.get("device", "default")

    assert runner._build_detector(takes_kwargs, None) == "default"
    assert runner._build_detector(takes_kwargs, "cuda:1") == "cuda:1"

    def capture_kwargs(**kwargs):
        return kwargs

    assert runner._build_detector(capture_kwargs, None, model_name="yolo11s.pt", imgsz=1280, ball_conf=0.08) == {
        "model_name": "yolo11s.pt",
        "imgsz": 1280,
        "ball_conf": 0.08,
    }
    assert runner._build_detector(capture_kwargs, "cpu", model_name="yolo11s.pt", imgsz=1280, ball_conf=0.08) == {
        "device": "cpu",
        "model_name": "yolo11s.pt",
        "imgsz": 1280,
        "ball_conf": 0.08,
    }

    def tuned(device="cpu", model_name="yolo11n.pt", imgsz=640, ball_conf=0.10):
        return (device, model_name, imgsz, ball_conf)

    assert runner._build_detector(tuned, None, model_name="yolo11m.pt", imgsz=1920, ball_conf=0.07) == (
        "cpu",
        "yolo11m.pt",
        1920,
        0.07,
    )
    assert runner._build_detector(keyword_default, "mps", model_name="yolo11s.pt", imgsz=1280) == "mps"

    class ClassFactory:
        def __init__(self, device="cpu"):
            self.device = device

    assert runner._build_detector(ClassFactory, None).device == "cpu"
    assert runner._build_detector(ClassFactory, "mps").device == "mps"

    def base(device=None, marker="x"):
        return (device, marker)

    partial_factory = functools.partial(base, device="cpu")
    assert runner._build_detector(partial_factory, None) == ("cpu", "x")
    assert runner._build_detector(partial_factory, "cuda:0") == ("cuda:0", "x")

    def positional_only(device="cpu", /):
        return device

    assert runner._build_detector(positional_only, None) == "cpu"
    assert runner._build_detector(positional_only, "cuda:1") == "cuda:1"

    def prefixed_positional_only(prefix="p", device="cpu", /):
        return f"{prefix}:{device}"

    assert runner._build_detector(prefixed_positional_only, "mps") == "p:mps"

    def no_device():
        return "custom"

    assert runner._build_detector(no_device, None) == "custom"
    assert runner._build_detector(no_device, "cuda:0") == "custom"


def test_redetect_falls_back_to_artifact_fps_for_legacy_capabilities(conn, settings):
    from hoopstats.pipeline import runner

    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])
    assert PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader).run_once() is True
    legacy = games.get_game(conn, g["id"])["capabilities"]
    legacy["tracking"] = {"player_tracks": 2, "ball_detected": True, "far_players_small": False}
    games.set_capabilities(conn, g["id"], legacy)
    artifact = tracking.load_artifact(settings, g["id"])
    assert artifact is not None
    assert state.schedule_redetect(conn, settings, g["id"]) is True
    runner.run_redetect(conn, settings, g["id"])
    caps = games.get_game(conn, g["id"])["capabilities"]["tracking"]
    assert caps["fps"] == artifact.fps
    assert caps["batch_size"] is None and caps["device"] is None


def test_run_analysis_uses_settings_tracking_defaults(conn, settings):
    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])
    worker = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    assert worker.run_once() is True
    caps = games.get_game(conn, g["id"])["capabilities"]
    assert caps["tracking"]["fps"] == settings.track_fps
    assert caps["tracking"]["batch_size"] == settings.track_batch_size
    assert caps["tracking"]["device"] == "custom"


def test_exclude_decided_suppresses_only_decided_auto_events(conn):
    from hoopstats.pipeline import runner
    from tests.helpers import make_candidate, setup_game

    g, p1, p2 = setup_game(conn)
    tr = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=p1["team_id"])
    kw = dict(type="shot", payload={"made": True, "points": 2}, team_id=p1["team_id"], track_id=tr["id"])
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            make_candidate(**kw, start_s=10.0, confidence=0.9),
            make_candidate(**kw, start_s=20.0, confidence=0.1),
            make_candidate(**kw, start_s=30.0, confidence=0.9),
        ],
        {"shot": 0.85},
        confirm=True,
    )
    confirmed = [e for e in events.list_events(conn, g["id"]) if e["status"] == "confirmed"]
    events.update_event(conn, confirmed[0]["id"], {"status": "rejected"})
    cands = [
        make_candidate(**kw, start_s=10.2, confidence=0.9),  # matches rejected at 10.0
        make_candidate(**kw, start_s=20.0, confidence=0.9),  # pending is regenerated -> kept
        make_candidate(**kw, start_s=30.0, confidence=0.9),  # matches confirmed at 30.0
        make_candidate(**{**kw, "track_id": None}, start_s=30.0, confidence=0.9),  # different track_id -> kept
    ]
    kept = runner.exclude_decided(conn, g["id"], cands)
    assert [(c.start_s, c.track_id) for c in kept] == [(20.0, tr["id"]), (30.0, None)]


def test_exclude_decided_converts_and_remaps_relations(conn):
    from hoopstats.events import CandidateEvent
    from hoopstats.pipeline import runner
    from tests.helpers import make_candidate, setup_game

    g, p1, p2 = setup_game(conn)
    tr = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=p1["team_id"])
    kw = dict(type="shot", payload={"made": True, "points": 2}, team_id=p1["team_id"], track_id=tr["id"])
    events.replace_pending_auto_events(
        conn, g["id"], [make_candidate(**kw, start_s=10.0, confidence=0.95)], {"shot": 0.85}, confirm=True
    )  # auto-confirmed
    confirmed_id = events.list_events(conn, g["id"])[0]["id"]
    decided_shot = make_candidate(**kw, start_s=10.0, confidence=0.95)
    kept_shot = make_candidate(**kw, start_s=20.0, confidence=0.9)
    kept_assist = CandidateEvent(
        type="assist",
        start_s=20.0,
        confidence=0.7,
        detector="d",
        detector_version="1",
        payload={},
        track_id=tr["id"],
        team_id=p1["team_id"],
        related_index=1,
    )
    related_assist = CandidateEvent(
        type="assist",
        start_s=10.0,
        confidence=0.7,
        detector="d",
        detector_version="1",
        payload={},
        track_id=tr["id"],
        team_id=p1["team_id"],
        related_index=0,
    )
    kept = runner.exclude_decided(conn, g["id"], [decided_shot, kept_shot, kept_assist, related_assist])
    assert [(c.type, c.start_s) for c in kept] == [("shot", 20.0), ("assist", 20.0), ("assist", 10.0)]
    assert kept[1].related_index == 0 and kept[1].related_event_id is None
    assert kept[2].related_index is None and kept[2].related_event_id == confirmed_id


def test_set_video_meta_validates_and_persists(conn):
    from tests.helpers import setup_game

    game, _, _ = setup_game(conn)
    updated = games.set_video_meta(conn, game["id"], duration_s=12.5, fps=30.0)
    assert (updated["duration_s"], updated["fps"]) == (12.5, 30.0)
    for bad in (0, -1, float("nan"), float("inf"), True, "10"):
        with pytest.raises(Invalid):
            games.set_video_meta(conn, game["id"], duration_s=bad, fps=30.0)
        with pytest.raises(Invalid):
            games.set_video_meta(conn, game["id"], duration_s=12.5, fps=bad)


def test_update_artifact_teams_refreshes_from_db(conn, settings):
    from tests.helpers import setup_game

    g, p1, p2 = setup_game(conn)
    tr = tracks.create_track(conn, g["id"], "player", 0, 10, team_id=p1["team_id"])
    artifact = tracking.TrackingArtifact(
        fps=10.0,
        width=W,
        height=H,
        frames=1,
        tracks=[
            tracking.ArtifactTrack(
                db_track_id=tr["id"], kind="player", team_id=p1["team_id"], boxes=[(0.0, 0, 0, 10, 10)]
            ),
            tracking.ArtifactTrack(db_track_id=999, kind="player", team_id=p2["team_id"], boxes=[(0.0, 0, 0, 10, 10)]),
        ],
    )
    tracks.set_track_team(conn, tr["id"], p2["team_id"])
    updated = tracking.update_artifact_teams(settings, conn, g["id"], artifact)
    assert updated.tracks[0].team_id == p2["team_id"]
    assert updated.tracks[1].team_id == p2["team_id"]  # unknown id untouched
    loaded = tracking.load_artifact(settings, g["id"])
    assert [t.team_id for t in loaded.tracks] == [p2["team_id"], p2["team_id"]]


def test_run_analysis_writes_artifact_once(conn, settings, monkeypatch):
    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])
    writes = []
    original = tracking._write_artifact_file

    def spy(cfg, game_id, artifact):
        writes.append(game_id)
        return original(cfg, game_id, artifact)

    monkeypatch.setattr(tracking, "_write_artifact_file", spy)
    worker = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    assert worker.run_once() is True
    assert writes == [g["id"]]
    assert state.get_processing(conn, g["id"])["status"] == "done"


def test_run_analysis_failure_is_recorded_and_worker_survives(conn, settings):
    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])

    def broken_detector():
        raise Invalid("ultralytics is not installed; run `uv sync --extra cv`")

    worker = PipelineWorker(settings, detector_factory=broken_detector, jersey_reader_factory=identity.NullJerseyReader)
    assert worker.run_once() is True
    proc = state.get_processing(conn, g["id"])
    assert proc["status"] == "failed" and "ultralytics" in proc["error"]
    assert games.get_game(conn, g["id"])["status"] == "failed"

    # queue another good job for a second game and confirm worker keeps working
    g2, *_ = _fixture_game(conn, settings)
    _manual_calibration(conn, g2["id"])
    state.start_analysis(conn, g2["id"])
    worker2 = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    assert worker2.run_once() is True
    assert state.get_processing(conn, g2["id"])["status"] == "done"


def test_corrupted_video_fails_cleanly_and_worker_continues(conn, settings):
    bad, *_ = _fixture_game(conn, settings)
    (games.game_dir(settings, bad["id"]) / "source.avi").write_bytes(b"not a video")
    state.start_analysis(conn, bad["id"])
    worker = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    assert worker.run_once() is True
    proc = state.get_processing(conn, bad["id"])
    assert proc["status"] == "failed" and "video" in proc["error"].lower()
    game = games.get_game(conn, bad["id"])
    assert game["status"] == "failed" and game["capabilities"] == {} and game["duration_s"] is None
    assert tracks.list_tracks(conn, bad["id"]) == [] and events.list_events(conn, bad["id"]) == []

    good, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, good["id"])
    state.start_analysis(conn, good["id"])
    assert worker.run_once() is True
    assert state.get_processing(conn, good["id"])["status"] == "done"
    assert len(events.list_events(conn, good["id"], type="shot")) == 1


def test_missing_ffmpeg_fails_job_and_worker_continues(conn, settings, monkeypatch):
    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])
    worker = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    with monkeypatch.context() as patch:
        patch.setenv("PATH", "")
        assert worker.run_once() is True
    proc = state.get_processing(conn, g["id"])
    assert proc["status"] == "failed" and "ffmpeg/ffprobe not found on PATH" in proc["error"]
    assert games.get_game(conn, g["id"])["status"] == "failed"
    assert tracks.list_tracks(conn, g["id"]) == [] and events.list_events(conn, g["id"]) == []

    good, *_ = _fixture_game(conn, settings)
    _manual_calibration(conn, good["id"])
    state.start_analysis(conn, good["id"])
    assert worker.run_once() is True
    assert state.get_processing(conn, good["id"])["status"] == "done"


def test_yolo_inference_failure_is_recorded_and_worker_continues(conn, settings, monkeypatch):
    import sys
    import types
    from dataclasses import replace

    g, *_ = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])
    cfg = replace(settings, track_checkpoint_interval_s=0.0, motion_ball=False)

    models = []

    class FakeResult:
        names = {0: "person", 32: "sports ball"}

        class boxes:
            xyxy = np.zeros((0, 4))
            conf = np.zeros((0,))
            cls = np.zeros((0,))

    class FakeYOLO:
        names = {0: "person", 32: "sports ball"}

        def __init__(self, name):
            self.name = name
            self.calls = 0
            models.append(self)

        def predict(self, source, **kwargs):
            self.calls += 1
            if len(models) == 1 and self.calls == 2:
                raise RuntimeError("CUDA out of memory during YOLO inference")
            count = len(source) if isinstance(source, list) else 1
            return [FakeResult() for _ in range(count)]

    module = types.ModuleType("ultralytics")
    module.YOLO = FakeYOLO
    monkeypatch.setitem(sys.modules, "ultralytics", module)

    worker = PipelineWorker(cfg, jersey_reader_factory=identity.NullJerseyReader)
    assert worker.run_once() is True
    proc = state.get_processing(conn, g["id"])
    assert proc["status"] == "failed" and "CUDA out of memory during YOLO inference" in proc["error"]
    assert games.get_game(conn, g["id"])["status"] == "failed"
    checkpoint = state.tracking_checkpoint_path(cfg, g["id"])
    assert json.loads(checkpoint.read_text())["frames_done"] > 0
    assert not state.tracking_artifact_path(cfg, g["id"]).exists()
    assert tracks.list_tracks(conn, g["id"]) == [] and events.list_events(conn, g["id"]) == []

    good, *_ = _fixture_game(conn, settings)
    _manual_calibration(conn, good["id"])
    state.start_analysis(conn, good["id"])
    assert worker.run_once() is True
    assert state.get_processing(conn, good["id"])["status"] == "done"
    assert len(models) == 1 and models[0].calls > 2


def test_multiple_workers_process_queued_jobs_concurrently_without_duplicates(conn, settings, monkeypatch):
    import threading

    from hoopstats.pipeline import runner

    jobs = []
    corrupted = set()
    for i in range(6):
        g, h, a, ana, bea = _fixture_game(conn, settings)
        if i in (1, 4):
            (games.game_dir(settings, g["id"]) / "source.avi").write_bytes(b"not a video")
            corrupted.add(g["id"])
        else:
            _manual_calibration(conn, g["id"])
        state.start_analysis(conn, g["id"])
        jobs.append(g)

    worker_count = 3
    start_barrier = threading.Barrier(worker_count)
    job_barrier = threading.Barrier(worker_count)
    concurrent_phase = threading.Event()
    concurrent_phase.set()
    local = threading.local()
    lock = threading.Lock()
    calls = []
    errors = []
    original_run_analysis = runner.run_analysis

    def wrapped_run_analysis(c, cfg, game_id, **kwargs):
        with lock:
            calls.append(game_id)
        if concurrent_phase.is_set() and not getattr(local, "entered", False):
            local.entered = True
            job_barrier.wait(timeout=10)
        return original_run_analysis(c, cfg, game_id, **kwargs)

    monkeypatch.setattr(runner, "run_analysis", wrapped_run_analysis)
    workers = [
        PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
        for _ in range(worker_count)
    ]

    def run(worker):
        try:
            start_barrier.wait(timeout=10)
            while worker.run_once():
                pass
        except BaseException as exc:
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=run, args=(worker,)) for worker in workers]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        concurrent_phase.clear()
        assert not any(thread.is_alive() for thread in threads)
        assert errors == []
        assert sorted(calls) == sorted(g["id"] for g in jobs)
        assert len(calls) == len(jobs)

        for g in jobs:
            proc = state.get_processing(conn, g["id"])
            if g["id"] in corrupted:
                assert proc["status"] == "failed" and "video" in proc["error"].lower()
                assert games.get_game(conn, g["id"])["status"] == "failed"
                assert tracks.list_tracks(conn, g["id"]) == []
                assert events.list_events(conn, g["id"]) == []
            else:
                assert (proc["status"], proc["stage"], proc["progress"]) == ("done", "done", 1.0)
                assert games.get_game(conn, g["id"])["status"] == "ready"
                assert len(tracks.list_tracks(conn, g["id"])) == 3
                shots = events.list_events(conn, g["id"], type="shot")
                assert len(shots) == 1 and shots[0]["status"] == "pending"
                box = stats.game_stats(conn, g["id"])
                assert box["teams"]["home"]["pts"] == 0 and box["teams"]["away"]["pts"] == 0

        for worker in workers:
            assert worker.run_once() is False

        extra, *_ = _fixture_game(conn, settings)
        _manual_calibration(conn, extra["id"])
        state.start_analysis(conn, extra["id"])
        assert workers[0].run_once() is True
        assert state.get_processing(conn, extra["id"])["status"] == "done"
        assert len(tracks.list_tracks(conn, extra["id"])) == 3
    finally:
        concurrent_phase.clear()
        for worker in workers:
            worker.stop()


def test_redetect_after_calibration_change_preserves_tracks_and_confirmed(conn, settings):
    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])
    PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader).run_once()
    before_tracks = tracks.list_tracks(conn, g["id"])
    before_events = events.list_events(conn, g["id"])

    # shift calibration to the NBA standard (clears calibration) then restore via manual calibration and redetect
    games.update_game(conn, g["id"], court_standard="NBA")
    assert games.get_game(conn, g["id"])["calibration"] is None
    _manual_calibration(conn, g["id"])
    assert state.schedule_redetect(conn, settings, g["id"]) is True
    worker = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    assert worker.run_once() is True
    assert state.get_processing(conn, g["id"])["status"] == "done"
    assert [t["id"] for t in tracks.list_tracks(conn, g["id"])] == [t["id"] for t in before_tracks]
    after_events = events.list_events(conn, g["id"])
    assert [(e["type"], e["status"], e["start_s"]) for e in after_events] == [
        (e["type"], e["status"], e["start_s"]) for e in before_events
    ]
    assert games.get_game(conn, g["id"])["status"] == "ready"


def test_redetect_parity_between_v1_and_v2_artifacts(conn, settings):
    from hoopstats.pipeline import runner

    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])
    assert PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader).run_once() is True
    artifact = tracking.load_artifact(settings, g["id"])
    assert artifact is not None and artifact.tracks

    def snapshot():
        rows = conn.execute(
            "SELECT type, status, source, confidence, team_id, start_s, payload_json, track_id "
            "FROM events WHERE game_id = ? ORDER BY id",
            (g["id"],),
        ).fetchall()
        return [dict(row) for row in rows], games.get_game(conn, g["id"])["capabilities"]

    runner.run_redetect(conn, settings, g["id"])
    v2_snapshot = snapshot()
    assert tracking.load_artifact(settings, g["id"]) == artifact

    legacy = {
        "version": 1,
        "fps": artifact.fps,
        "width": artifact.width,
        "height": artifact.height,
        "frames": artifact.frames,
        "tracks": [
            {
                "db_track_id": t.db_track_id,
                "kind": t.kind,
                "team_id": t.team_id,
                "boxes": [list(box) for box in t.boxes],
            }
            for t in artifact.tracks
        ],
    }
    path = state.tracking_artifact_path(settings, g["id"])
    path.write_text(json.dumps(legacy))
    for sidecar in state.tracking_artifact_sidecar_paths(settings, g["id"]):
        sidecar.unlink()
    assert tracking.load_artifact(settings, g["id"]) == artifact
    runner.run_redetect(conn, settings, g["id"])
    assert snapshot() == v2_snapshot


def test_restart_clears_auto_results_and_keeps_manual_event(conn, settings):
    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    manual = events.create_manual_event(conn, g["id"], "rebound", 1.0, {}, player_id=ana["id"])
    state.start_analysis(conn, g["id"])
    PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader).run_once()
    assert len(events.list_events(conn, g["id"], type="shot")) == 1

    state.restart_analysis(conn, g["id"])
    assert events.list_events(conn, g["id"], type="shot") == []
    assert [e["id"] for e in events.list_events(conn, g["id"])] == [manual["id"]]
    assert tracks.list_tracks(conn, g["id"]) == []
    # preset/manual calibration survives restart; auto-calibration would be cleared (covered in state tests)
    assert games.get_game(conn, g["id"])["calibration"] is not None
    assert PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader).run_once() is True
    assert state.get_processing(conn, g["id"])["status"] == "done"
    assert len(events.list_events(conn, g["id"], type="shot")) == 1


def test_worker_thread_processes_notified_job(conn, settings):
    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])
    worker = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    worker.notify()
    try:
        deadline = time.time() + 10
        while time.time() < deadline:
            if state.get_processing(conn, g["id"])["status"] == "done":
                break
            time.sleep(0.05)
        assert state.get_processing(conn, g["id"])["status"] == "done"
    finally:
        worker.stop()


def test_build_capabilities_gates(settings):
    from hoopstats.pipeline import runner
    from hoopstats.pipeline.tracking import ArtifactTrack

    no_tracks = runner.build_capabilities(
        calibration=None, camera_moved=False, width=W, height=H, court_standard="FIBA", tracks=[], jersey_ocr=False
    )
    assert no_tracks["detectors"] == {"shot": False, "assist": False, "rebound": False}
    assert no_tracks["hoop_visible"] is False

    pts = [
        {"u": OX, "v": OY, "x": 0, "y": 0},
        {"u": OX + 28 * SCALE, "v": OY, "x": 28, "y": 0},
        {"u": OX + 28 * SCALE, "v": OY + 15 * SCALE, "x": 28, "y": 15},
        {"u": OX, "v": OY + 15 * SCALE, "x": 0, "y": 15},
    ]
    cal = {"source": "manual", "points": pts, "homography": calibration.compute_homography(pts), "preset_id": None}
    tracks_ = [
        ArtifactTrack(db_track_id=1, kind="player", team_id=1, boxes=[(0.0, 0, 0, 20, 30)]),
        ArtifactTrack(db_track_id=2, kind="ball", team_id=None, boxes=[(0.0, 0, 0, 5, 5)]),
    ]
    ok = runner.build_capabilities(
        calibration=cal, camera_moved=False, width=W, height=H, court_standard="FIBA", tracks=tracks_, jersey_ocr=True
    )
    assert ok["detectors"]["shot"] is True and ok["hoop_visible"] is True
    assert ok["tracking"]["far_players_small"] is True  # 30px median height < 40
    moved = runner.build_capabilities(
        calibration=cal, camera_moved=True, width=W, height=H, court_standard="FIBA", tracks=tracks_, jersey_ocr=True
    )
    assert moved["detectors"]["shot"] is False
    hidden = runner.build_capabilities(
        calibration=cal,
        camera_moved=False,
        width=100,
        height=100,
        court_standard="FIBA",
        tracks=tracks_,
        jersey_ocr=True,
    )
    assert hidden["hoop_visible"] is False and hidden["detectors"]["shot"] is False


def test_retry_failed_partial_analysis_clears_and_does_not_duplicate(conn, settings):
    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])

    def broken_reader():
        raise RuntimeError("boom")

    worker = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=broken_reader)
    assert worker.run_once() is True
    assert state.get_processing(conn, g["id"])["status"] == "failed"
    artifact = state.tracking_artifact_path(settings, g["id"])
    assert not artifact.exists()  # tracking artifact is written once after identity completes
    partial_tracks = tracks.list_tracks(conn, g["id"])
    assert partial_tracks
    player_track = next(t for t in partial_tracks if t["kind"] == "player")
    # Seed additional leftovers that a partial failure could leave behind.
    with conn:
        conn.execute(
            "INSERT INTO jersey_reads (track_id, number, confidence, at_s) VALUES (?, '23', 0.95, 1.0)",
            (player_track["id"],),
        )
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            events.CandidateEvent(
                type="shot",
                start_s=1.5,
                confidence=0.2,
                detector="d",
                detector_version="1",
                payload={"made": True, "points": 2},
                track_id=player_track["id"],
                team_id=h["id"],
            )
        ],
        {"shot": 0.85},
        confirm=True,
    )
    games.set_capabilities(conn, g["id"], {"stale": True})

    started = state.start_analysis(conn, g["id"], settings)
    assert started["status"] == "queued" and started["error"] is None
    assert events.list_events(conn, g["id"]) == []
    assert tracks.list_tracks(conn, g["id"]) == []
    assert conn.execute("SELECT COUNT(*) AS n FROM jersey_reads").fetchone()["n"] == 0
    assert not artifact.exists()
    assert games.get_game(conn, g["id"])["capabilities"] == {}

    worker2 = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    assert worker2.run_once() is True
    assert state.get_processing(conn, g["id"])["status"] == "done"
    assert artifact.exists()
    assert len(tracks.list_tracks(conn, g["id"])) == 3
    shots = events.list_events(conn, g["id"], type="shot")
    assert len(shots) == 1 and shots[0]["status"] == "pending"
    box = stats.game_stats(conn, g["id"])
    assert box["teams"]["home"]["pts"] == 0 and box["teams"]["away"]["pts"] == 0


def test_worker_records_whitespace_error(conn, settings):
    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])

    def broken_detector():
        raise RuntimeError("   ")

    worker = PipelineWorker(settings, detector_factory=broken_detector, jersey_reader_factory=identity.NullJerseyReader)
    assert worker.run_once() is True
    proc = state.get_processing(conn, g["id"])
    assert proc["status"] == "failed" and proc["error"] == "RuntimeError"


def test_worker_survives_failure_while_recording_failure(conn, settings, monkeypatch):
    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])

    def broken_detector():
        raise RuntimeError("detector broke")

    def broken_fail_job(*args, **kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(state, "fail_job", broken_fail_job)
    worker = PipelineWorker(settings, detector_factory=broken_detector, jersey_reader_factory=identity.NullJerseyReader)
    assert worker.run_once() is True


def test_worker_loop_survives_run_once_exception(settings):
    worker = PipelineWorker(settings)
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return False

    worker.run_once = flaky
    worker.start()
    try:
        deadline = time.time() + 5
        while len(calls) < 2 and time.time() < deadline:
            time.sleep(0.02)
        assert len(calls) >= 2
    finally:
        worker.stop()
    worker.stop()  # idempotent


def test_worker_start_processes_already_queued_job_without_notify(conn, settings):
    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])
    worker = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=ColorReader)
    worker.start()
    try:
        deadline = time.time() + 10
        while time.time() < deadline:
            if state.get_processing(conn, g["id"])["status"] == "done":
                break
            time.sleep(0.05)
        assert state.get_processing(conn, g["id"])["status"] == "done"
    finally:
        worker.stop()
    worker.stop()


def test_track_team_api_correction_survives_redetect(conn, settings):
    from fastapi.testclient import TestClient

    from hoopstats.api.app import create_app
    from hoopstats.config import Settings

    class IdleWorker:
        def notify(self):
            pass

    g, h, a, ana, bea = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])
    strict = Settings(
        data_dir=settings.data_dir,
        thresholds={"shot": 0.99, "assist": 0.99, "rebound": 0.99},
    )
    worker = PipelineWorker(strict, detector_factory=E2EDetector, jersey_reader_factory=identity.NullJerseyReader)
    assert worker.run_once() is True
    assert state.get_processing(conn, g["id"])["status"] == "done"
    shot = events.list_events(conn, g["id"], type="shot")[0]
    assert shot["status"] == "pending"
    original_team = shot["team_id"]
    corrected_team = a["id"] if original_team == h["id"] else h["id"]
    player_track = next(t for t in tracks.list_tracks(conn, g["id"]) if t["id"] == shot["track_id"])

    with TestClient(create_app(settings, worker=IdleWorker())) as client:
        r = client.put(f"/api/tracks/{player_track['id']}", json={"team_id": corrected_team})
    assert r.status_code == 200 and r.json()["team_id"] == corrected_team
    assert events.get_event(conn, shot["id"])["team_id"] == corrected_team
    artifact = tracking.load_artifact(settings, g["id"])
    assert artifact is not None
    reconciled = tracking.reconcile_artifact_teams(conn, g["id"], artifact)
    assert [t.team_id for t in reconciled.tracks if t.db_track_id == player_track["id"]] == [corrected_team]

    assert state.schedule_redetect(conn, settings, g["id"]) is True
    worker2 = PipelineWorker(strict, detector_factory=E2EDetector, jersey_reader_factory=identity.NullJerseyReader)
    assert worker2.run_once() is True
    assert state.get_processing(conn, g["id"])["status"] == "done"
    new_shots = events.list_events(conn, g["id"], type="shot")
    assert len(new_shots) == 1 and new_shots[0]["team_id"] == corrected_team
    raw_team = conn.execute("SELECT team_id FROM events WHERE type = 'shot'").fetchone()["team_id"]
    assert raw_team == corrected_team


def test_worker_detector_cache_is_bounded_lru(monkeypatch, settings):
    import hoopstats.pipeline.worker as worker_module

    created = []

    def fake_factory(device=None, model_name=None, imgsz=None, ball_conf=None, tensorrt=None, engine_dir=None):
        detector = object()
        created.append(detector)
        return detector

    monkeypatch.setattr(detect, "default_detector_factory", fake_factory)
    monkeypatch.setattr(worker_module, "_DETECTOR_CACHE_MAX_ENTRIES", 2)
    worker = PipelineWorker(settings, detector_factory=fake_factory, jersey_reader_factory=identity.NullJerseyReader)
    factory = worker._get_detector_factory()
    first = factory(device="cpu", ball_conf=0.1)
    second = factory(device="cpu", ball_conf=0.2)
    assert factory(device="cpu", ball_conf=0.1) is first
    third = factory(device="cpu", ball_conf=0.3)
    assert len(worker._detectors) == 2
    assert second not in worker._detectors.values()
    assert factory(device="cpu", ball_conf=0.1) is first
    assert factory(device="cpu", ball_conf=0.3) is third
    assert len(created) == 3


def test_worker_detector_cache_sees_model_weight_changes(monkeypatch, settings, tmp_path):
    monkeypatch.chdir(tmp_path)
    weights = tmp_path / "yolo11n.pt"
    weights.write_bytes(b"v1")
    created = []

    def fake_factory(device=None, model_name=None, imgsz=None, ball_conf=None, tensorrt=None, engine_dir=None):
        detector = object()
        created.append(detector)
        return detector

    monkeypatch.setattr(detect, "default_detector_factory", fake_factory)
    worker = PipelineWorker(settings, detector_factory=fake_factory, jersey_reader_factory=identity.NullJerseyReader)
    factory = worker._get_detector_factory()
    first = factory(device="cpu")
    assert factory(device="cpu") is first
    weights.write_bytes(b"v2 longer weights")
    second = factory(device="cpu")
    assert second is not first
    stat = weights.stat()
    os.utime(weights, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    third = factory(device="cpu")
    assert third is not second
    assert len(created) == 3


def test_worker_reuses_jersey_reader_across_games(conn, settings):
    first, *_ = _fixture_game(conn, settings)
    second, *_ = _fixture_game(conn, settings)
    _manual_calibration(conn, first["id"])
    _manual_calibration(conn, second["id"])
    state.start_analysis(conn, first["id"])
    state.start_analysis(conn, second["id"])
    readers = []

    class CountingReader(ColorReader):
        def __init__(self):
            self.calls = 0

        def read(self, crop):
            self.calls += 1
            return super().read(crop)

    def factory():
        reader = CountingReader()
        readers.append(reader)
        return reader

    worker = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=factory)
    try:
        assert worker.run_once() is True
        assert worker.run_once() is True
    finally:
        worker.stop()
    assert len(readers) == 1 and readers[0].calls > 0
    reads = []
    for game in (first, second):
        assert state.get_processing(conn, game["id"])["status"] == "done"
        assert games.get_game(conn, game["id"])["capabilities"]["jersey_ocr"] is True
        reads.append(
            sorted((r["number"], r["confidence"], r["at_s"]) for r in identity.list_jersey_reads(conn, game["id"]))
        )
    assert reads[0] and reads[0] == reads[1]


def test_worker_closes_reused_reader_and_recreates_after_restart(conn, settings):
    first, *_ = _fixture_game(conn, settings)
    second, *_ = _fixture_game(conn, settings)
    _manual_calibration(conn, first["id"])
    _manual_calibration(conn, second["id"])
    state.start_analysis(conn, first["id"])
    state.start_analysis(conn, second["id"])
    closed = []

    class CloseableReader(ColorReader):
        def close(self):
            closed.append(self)

    readers = []

    def factory():
        reader = CloseableReader()
        readers.append(reader)
        return reader

    worker = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=factory)
    assert worker.run_once() is True
    assert len(readers) == 1 and closed == []
    worker.stop()
    assert closed == [readers[0]]
    worker.stop()
    assert closed == [readers[0]]
    assert worker.run_once() is True
    assert len(readers) == 2 and closed == [readers[0]]
    worker.stop()
    assert closed == readers


def test_worker_respects_tesseract_env_changes(settings, tmp_path, monkeypatch):
    monkeypatch.setenv("HOOPSTATS_TESSERACT_BIN", "/nonexistent/tesseract")
    worker = PipelineWorker(settings)
    assert isinstance(worker._get_jersey_reader(), identity.NullJerseyReader)
    binary = tmp_path / "tesseract"
    binary.write_text("#!/bin/sh\nexit 1\n")
    binary.chmod(0o755)
    monkeypatch.setenv("HOOPSTATS_TESSERACT_BIN", str(binary))
    other = PipelineWorker(settings)
    assert isinstance(other._get_jersey_reader(), identity.TesseractJerseyReader)
    other.stop()
    monkeypatch.setenv("HOOPSTATS_TESSERACT_BIN", "/nonexistent/tesseract")
    assert isinstance(other._get_jersey_reader(), identity.NullJerseyReader)
    worker.stop()
    other.stop()


def test_worker_retries_failed_factory_then_reuses_null_reader(conn, settings):
    first, *_ = _fixture_game(conn, settings)
    second, *_ = _fixture_game(conn, settings)
    _manual_calibration(conn, first["id"])
    _manual_calibration(conn, second["id"])
    state.start_analysis(conn, first["id"])
    attempts = []

    def factory():
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("reader unavailable")
        return identity.NullJerseyReader()

    worker = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=factory)
    assert worker.run_once() is True
    assert state.get_processing(conn, first["id"])["status"] == "failed"
    assert attempts == [1]

    state.start_analysis(conn, first["id"])
    assert worker.run_once() is True
    assert state.get_processing(conn, first["id"])["status"] == "done"
    assert games.get_game(conn, first["id"])["capabilities"]["jersey_ocr"] is False
    assert attempts == [1, 1]

    state.start_analysis(conn, second["id"])
    assert worker.run_once() is True
    assert state.get_processing(conn, second["id"])["status"] == "done"
    assert attempts == [1, 1]
    worker.stop()


def test_worker_logs_reader_close_failure(conn, settings, caplog):
    g, *_ = _fixture_game(conn, settings)
    _manual_calibration(conn, g["id"])
    state.start_analysis(conn, g["id"])

    class CloseFailureReader(ColorReader):
        def close(self):
            raise RuntimeError("close broke")

    worker = PipelineWorker(settings, detector_factory=E2EDetector, jersey_reader_factory=CloseFailureReader)
    assert worker.run_once() is True
    worker.stop()
    assert "could not close jersey reader" in caplog.text


def test_build_capabilities_handles_non_invertible_homography(settings):
    from hoopstats.pipeline import runner
    from hoopstats.pipeline.tracking import ArtifactTrack

    cal = {
        "source": "manual",
        "points": [],
        "homography": [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]],
        "preset_id": None,
    }
    tracks_ = [
        ArtifactTrack(db_track_id=1, kind="player", team_id=1, boxes=[(0.0, 0, 0, 20, 30)]),
        ArtifactTrack(db_track_id=2, kind="ball", team_id=None, boxes=[(0.0, 0, 0, 5, 5)]),
    ]
    caps = runner.build_capabilities(
        calibration=cal, camera_moved=False, width=W, height=H, court_standard="FIBA", tracks=tracks_, jersey_ocr=False
    )
    assert caps["hoop_visible"] is False
    assert caps["detectors"] == {"shot": False, "assist": False, "rebound": False}


def test_worker_logs_job_failure_and_clears_wake_before_run_once(settings):
    worker = PipelineWorker(settings)
    worker._wake.set()
    seen = []

    def run_once():
        seen.append(worker._wake.is_set())
        worker._stop.set()
        return False

    worker.run_once = run_once
    worker.start()
    try:
        deadline = time.time() + 5
        while not seen and time.time() < deadline:
            time.sleep(0.02)
    finally:
        worker.stop()
    assert seen == [False]
