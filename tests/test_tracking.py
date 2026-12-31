import json
import os
import sys
import types
from pathlib import Path

import cv2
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


class BatchDetector:
    def __init__(self):
        self.batch_sizes = []

    def detect(self, frame):
        raise AssertionError("detect() should not be called when detect_batch() exists")

    def detect_batch(self, frames):
        self.batch_sizes.append(len(frames))
        return [[] for _ in frames]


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
        boxes = [
            FakeBox([1, 2, 30, 60], 0.9, 0),
            FakeBox([5, 6, 10, 12], 0.8, 32),
            FakeBox([0, 0, 5, 5], 0.7, 2),
            FakeBox([7, 7, 20, 30], 0.2, 0),
            FakeBox([8, 8, 12, 12], 0.05, 32),
        ]

    class FakeYOLO:
        def __init__(self, name):
            calls["model"] = name
            calls["predicts"] = []

        def predict(self, source, **kwargs):
            calls["predicts"].append((type(source).__name__, kwargs))
            count = len(source) if isinstance(source, list) else 1
            return [FakeResult() for _ in range(count)]

    mod = types.ModuleType("ultralytics")
    mod.YOLO = FakeYOLO
    monkeypatch.setitem(sys.modules, "ultralytics", mod)
    det = detect.YoloDetector("yolo11n.pt", device="cpu")
    frame = np.zeros((10, 10, 3), np.uint8)
    got = det.detect(frame)
    assert calls["model"] == "yolo11n.pt" and det.device == "cpu"
    assert calls["predicts"][-1] == (
        "ndarray",
        {"verbose": False, "conf": 0.10, "imgsz": 640, "device": "cpu", "classes": [0, 32]},
    )
    assert [(d.label, d.bbox, d.confidence) for d in got] == [
        ("player", (1.0, 2.0, 30.0, 60.0), 0.9),
        ("ball", (5.0, 6.0, 10.0, 12.0), 0.8),
    ]
    batch = det.detect_batch([frame, frame])
    assert calls["predicts"][-1] == (
        "list",
        {"verbose": False, "conf": 0.10, "imgsz": 640, "device": "cpu", "classes": [0, 32]},
    )
    assert len(batch) == 2 and all(len(dets) == 2 for dets in batch)
    assert det.detect_batch([]) == []


def test_yolo_adapter_reads_result_arrays_in_one_pass(monkeypatch):
    calls = {}

    class Tensor:
        def __init__(self, array):
            self.array = np.asarray(array)

        def detach(self):
            return self

        def cpu(self):
            return self

        def numpy(self):
            return self.array

    class FakeBoxes:
        xyxy = Tensor([[1, 2, 30, 60], [5, 6, 10, 12], [0, 0, 5, 5], [7, 7, 20, 30]])
        conf = Tensor([0.9, 0.08, 0.7, 0.2])
        cls = Tensor([0, 32, 2, 0])

    class FakeResult:
        names = {0: "person", 2: "car", 32: "sports ball"}
        boxes = FakeBoxes()

    class FakeYOLO:
        names = {0: "person", 2: "car", 32: "sports ball"}

        def __init__(self, name):
            calls["model"] = name

        def predict(self, source, **kwargs):
            calls["kwargs"] = kwargs
            return [FakeResult()]

    mod = types.ModuleType("ultralytics")
    mod.YOLO = FakeYOLO
    monkeypatch.setitem(sys.modules, "ultralytics", mod)
    det = detect.YoloDetector("yolo11n.pt", device="cpu", ball_conf=0.05)
    got = det.detect(np.zeros((10, 10, 3), np.uint8))
    assert calls["kwargs"]["classes"] == [0, 32]
    assert [(d.label, d.bbox, d.confidence) for d in got] == [
        ("player", (1.0, 2.0, 30.0, 60.0), 0.9),
        ("ball", (5.0, 6.0, 10.0, 12.0), 0.08),
    ]


def test_yolo_tensorrt_engine_built_cached_and_reused(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "yolo11n.pt"
    source.write_bytes(b"weights")
    engine_dir = tmp_path / "models"
    calls = {"init": [], "export": [], "predict": []}

    class FakeResult:
        names = {0: "person", 32: "sports ball"}

        class boxes:
            xyxy = np.zeros((0, 4))
            conf = np.zeros((0,))
            cls = np.zeros((0,))

    class FakeYOLO:
        def __init__(self, name):
            calls["init"].append(name)
            self.name = name
            self.ckpt_path = str(source) if name.endswith(".pt") else None
            self.names = {0: "person", 32: "sports ball"}

        def export(self, **kwargs):
            calls["export"].append(kwargs)
            out = tmp_path / "exported.engine"
            out.write_bytes(b"trt-engine")
            return str(out)

        def predict(self, source_frames, **kwargs):
            calls["predict"].append((self.name, kwargs))
            count = len(source_frames) if isinstance(source_frames, list) else 1
            return [FakeResult() for _ in range(count)]

    module = types.ModuleType("ultralytics")
    module.YOLO = FakeYOLO
    cfg_module = types.ModuleType("ultralytics.cfg")
    cfg_module.DEFAULT_CFG_DICT = {"quantize": None}
    module.cfg = cfg_module
    monkeypatch.setitem(sys.modules, "ultralytics", module)
    monkeypatch.setitem(sys.modules, "ultralytics.cfg", cfg_module)
    monkeypatch.setitem(sys.modules, "tensorrt", types.ModuleType("tensorrt"))

    frame = np.zeros((10, 10, 3), np.uint8)
    det = detect.YoloDetector("yolo11n.pt", device="cuda:0", imgsz=640, tensorrt=True, engine_dir=engine_dir)
    engine_path = engine_dir / "yolo11n-640-cuda-0-fp16.engine"
    assert det.backend == "tensorrt"
    assert engine_path.is_file()
    assert (engine_dir / "yolo11n-640-cuda-0-fp16.engine.json").is_file()
    assert calls["export"] == [
        {"format": "engine", "imgsz": 640, "device": "cuda:0", "dynamic": True, "batch": 16, "quantize": 16}
    ]
    assert calls["init"] == ["yolo11n.pt", str(engine_path)]
    det.detect(frame)
    assert calls["predict"][-1][0] == str(engine_path)
    assert "half" not in calls["predict"][-1][1]
    meta = json.loads((engine_dir / "yolo11n-640-cuda-0-fp16.engine.json").read_text())
    assert meta["validated"] is False

    stat = source.stat()
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    reused = detect.YoloDetector("yolo11n.pt", device="cuda:0", imgsz=640, tensorrt=True, engine_dir=engine_dir)
    assert reused.backend == "tensorrt"
    assert calls["init"][-1] == str(engine_path)
    assert len(calls["export"]) == 1
    assert len(calls["init"]) == 3

    source.write_bytes(b"changed weights")
    rebuilt = detect.YoloDetector("yolo11n.pt", device="cuda:0", imgsz=640, tensorrt=True, engine_dir=engine_dir)
    assert rebuilt.backend == "tensorrt"
    assert len(calls["export"]) == 2


def test_yolo_tensorrt_export_failure_and_disable_fall_back_to_pytorch(monkeypatch, tmp_path):
    source = tmp_path / "yolo11n.pt"
    source.write_bytes(b"weights")
    calls = {"init": [], "export": []}

    class FakeResult:
        names = {0: "person", 32: "sports ball"}

        class boxes:
            xyxy = np.zeros((0, 4))
            conf = np.zeros((0,))
            cls = np.zeros((0,))

    class FakeYOLO:
        def __init__(self, name):
            calls["init"].append(name)
            self.ckpt_path = str(source) if name.endswith(".pt") else None
            self.names = {0: "person", 32: "sports ball"}

        def export(self, **kwargs):
            calls["export"].append(kwargs)
            raise RuntimeError("tensorrt build failed")

        def predict(self, source_frames, **kwargs):
            count = len(source_frames) if isinstance(source_frames, list) else 1
            return [FakeResult() for _ in range(count)]

    module = types.ModuleType("ultralytics")
    module.YOLO = FakeYOLO
    monkeypatch.setitem(sys.modules, "ultralytics", module)
    monkeypatch.setitem(sys.modules, "tensorrt", types.ModuleType("tensorrt"))

    det = detect.YoloDetector("yolo11n.pt", device="cuda:0", imgsz=640, tensorrt=True, engine_dir=tmp_path / "models")
    assert det.backend == "pytorch"
    assert len(calls["export"]) == 1
    assert calls["init"][-1] == "yolo11n.pt"

    calls["export"].clear()
    monkeypatch.setattr(detect, "_tensorrt_available", lambda: False)
    disabled = detect.YoloDetector(
        "yolo11n.pt", device="cuda:0", imgsz=640, tensorrt=True, engine_dir=tmp_path / "models2"
    )
    assert disabled.backend == "pytorch" and calls["export"] == []
    off = detect.YoloDetector("yolo11n.pt", device="cuda:0", imgsz=640, tensorrt=False, engine_dir=tmp_path / "models3")
    assert off.backend == "pytorch" and calls["export"] == []


def test_tensorrt_parity_check_requires_conclusive_evidence():
    box = (0.0, 0.0, 10.0, 10.0)
    player = detect.Detection("player", box, 0.9)
    assert detect._parity_check([[]], [[]])[0] is None
    assert detect._parity_check([[player]], [[player]])[0] is None
    assert detect._parity_check([[player]], [[]])[0] is False
    assert detect._parity_check([[]], [[player]])[0] is False
    assert detect._parity_check([[player, player]], [[player, player]])[0] is True


@pytest.mark.parametrize("frame_count", [2, 4])
def test_yolo_tensorrt_parity_failure_falls_back_to_pytorch(monkeypatch, tmp_path, frame_count):
    source = tmp_path / "yolo11n.pt"
    source.write_bytes(b"weights")
    engine_dir = tmp_path / "models"

    def empty_result():
        return types.SimpleNamespace(
            names={0: "person", 32: "sports ball"},
            boxes=types.SimpleNamespace(xyxy=np.zeros((0, 4)), conf=np.zeros((0,)), cls=np.zeros((0,))),
        )

    def mismatched_result():
        return types.SimpleNamespace(
            names={0: "person", 32: "sports ball"},
            boxes=types.SimpleNamespace(
                xyxy=np.array(
                    [[10.0, 10.0, 30.0, 50.0], [40.0, 10.0, 60.0, 50.0], [70.0, 10.0, 90.0, 50.0]], dtype=float
                ),
                conf=np.array([0.9, 0.9, 0.9]),
                cls=np.zeros(3),
            ),
        )

    class FakeYOLO:
        def __init__(self, name):
            self.name = name
            self.ckpt_path = str(source) if name.endswith(".pt") else None
            self.names = {0: "person", 32: "sports ball"}

        def export(self, **kwargs):
            out = tmp_path / "exported.engine"
            out.write_bytes(b"trt-engine")
            return str(out)

        def predict(self, source_frames, **kwargs):
            count = len(source_frames) if isinstance(source_frames, list) else 1
            result = mismatched_result() if self.name.endswith(".engine") else empty_result()
            return [result for _ in range(count)]

    module = types.ModuleType("ultralytics")
    module.YOLO = FakeYOLO
    cfg_module = types.ModuleType("ultralytics.cfg")
    cfg_module.DEFAULT_CFG_DICT = {"quantize": None}
    module.cfg = cfg_module
    monkeypatch.setitem(sys.modules, "ultralytics", module)
    monkeypatch.setitem(sys.modules, "ultralytics.cfg", cfg_module)
    monkeypatch.setitem(sys.modules, "tensorrt", types.ModuleType("tensorrt"))

    det = detect.YoloDetector("yolo11n.pt", device="cuda:0", imgsz=640, tensorrt=True, engine_dir=engine_dir)
    assert det.backend == "tensorrt"
    assert det.detect_batch([np.zeros((10, 10, 3), np.uint8)] * frame_count) == [[] for _ in range(frame_count)]
    assert det.backend == "pytorch"
    meta = json.loads((engine_dir / "yolo11n-640-cuda-0-fp16.engine.json").read_text())
    assert meta["validated"] is False


def test_yolo_adapter_configurable_model_imgsz_and_ball_conf(monkeypatch):
    calls = {}

    class FakeBox:
        def __init__(self, xyxy, conf, cls):
            self.xyxy = [np.array(xyxy, dtype=float)]
            self.conf = [conf]
            self.cls = [cls]

    class FakeResult:
        names = {0: "person", 32: "sports ball"}
        boxes = [
            FakeBox([1, 2, 30, 60], 0.3, 0),
            FakeBox([2, 2, 20, 30], 0.2, 0),
            FakeBox([5, 6, 10, 12], 0.06, 32),
            FakeBox([6, 6, 10, 12], 0.04, 32),
        ]

    class FakeYOLO:
        def __init__(self, name):
            calls["model"] = name

        def predict(self, source, **kwargs):
            calls["kwargs"] = kwargs
            return [FakeResult()]

    mod = types.ModuleType("ultralytics")
    mod.YOLO = FakeYOLO
    monkeypatch.setitem(sys.modules, "ultralytics", mod)
    det = detect.YoloDetector("yolo11s.pt", device="cpu", imgsz=1280, ball_conf=0.05)
    got = det.detect(np.zeros((10, 10, 3), np.uint8))
    assert calls["model"] == "yolo11s.pt"
    assert calls["kwargs"] == {"verbose": False, "conf": 0.05, "imgsz": 1280, "device": "cpu", "classes": [0, 32]}
    assert [(d.label, d.confidence) for d in got] == [("player", 0.3), ("ball", 0.06)]
    for kwargs in ({"imgsz": 31}, {"imgsz": True}, {"ball_conf": 0}, {"ball_conf": 1.1}, {"person_conf": float("nan")}):
        with pytest.raises(Invalid):
            detect.YoloDetector("yolo11n.pt", device="cpu", **kwargs)


def test_default_detector_factory_passes_device(monkeypatch):
    seen = {}

    class FakeDetector:
        def __init__(self, device=None, model_name=None, imgsz=None, ball_conf=None):
            seen.update(device=device, model_name=model_name, imgsz=imgsz, ball_conf=ball_conf)

    monkeypatch.setattr(detect, "YoloDetector", FakeDetector)
    assert isinstance(detect.default_detector_factory("cuda:1"), FakeDetector)
    assert seen == {"device": "cuda:1", "model_name": None, "imgsz": None, "ball_conf": None}
    detect.default_detector_factory()
    assert seen["device"] is None
    detect.default_detector_factory("cuda:1", model_name="yolo11m.pt", imgsz=1920, ball_conf=0.07)
    assert seen == {"device": "cuda:1", "model_name": "yolo11m.pt", "imgsz": 1920, "ball_conf": 0.07}


def test_resolve_device_preference_and_auto(monkeypatch):
    monkeypatch.delenv("HOOPSTATS_DEVICE", raising=False)
    monkeypatch.setitem(sys.modules, "torch", None)
    assert detect.resolve_device() == "cpu"
    assert detect.resolve_device("cuda:1") == "cuda:1"
    monkeypatch.setenv("HOOPSTATS_DEVICE", "mps")
    assert detect.resolve_device() == "mps"
    monkeypatch.delenv("HOOPSTATS_DEVICE")

    class FakeCuda:
        @staticmethod
        def is_available():
            return True

        @staticmethod
        def device_count():
            return 1

    class FakeMps:
        @staticmethod
        def is_available():
            return True

    class FakeTorch:
        cuda = FakeCuda
        backends = types.SimpleNamespace(mps=FakeMps())

    monkeypatch.setitem(sys.modules, "torch", FakeTorch())
    assert detect.resolve_device() == "cuda:0"
    FakeCuda.is_available = staticmethod(lambda: False)
    assert detect.resolve_device() == "mps"
    FakeMps.is_available = staticmethod(lambda: False)
    assert detect.resolve_device() == "cpu"


def test_track_video_batches_frames_and_reports_progress():
    det = BatchDetector()
    progress = []
    res = tracking.track_video(
        _frames(n=10), det, fps=10.0, width=320, height=240, batch_size=4, progress=progress.append
    )
    assert det.batch_sizes == [4, 4, 2]
    assert progress == [4, 8, 10]
    assert res.frames == 10 and res.fps == 10.0


def test_track_video_falls_back_without_detect_batch():
    det = FakeDetector([])
    res = tracking.track_video(_frames(n=7), det, fps=10.0, width=320, height=240, batch_size=3)
    assert res.frames == 7 and det.i == 7
    with pytest.raises(Invalid):
        tracking.track_video([], FakeDetector([]), fps=10.0, width=320, height=240, batch_size=0)
    with pytest.raises(Invalid):
        tracking.track_video([], FakeDetector([]), fps=10.0, width=320, height=240, batch_size=True)


class ScriptDetector:
    def __init__(self, script, *, start=0, fail_at=None):
        self.script = script
        self.i = start
        self.fail_at = fail_at
        self.calls = 0

    def detect(self, frame):
        if self.fail_at is not None and self.i == self.fail_at:
            self.i += 1
            raise RuntimeError("interrupted")
        out = self.script[self.i] if self.i < len(self.script) else []
        self.i += 1
        self.calls += 1
        return out


def _script(n=16):
    D = detect.Detection
    script = []
    for i in range(n):
        dets = [D("player", _player_box(100 + 2 * i), 0.9)]
        if 4 <= i < 8:
            dets.append(D("ball", (200 + i, 100, 210 + i, 110), 0.8))
        script.append(dets)
    return script


def _track_summary(result):
    return [
        (
            t.kind,
            t.boxes,
            [float(t_seconds) for t_seconds, _crop in t.crops],
            len(t.color_samples),
        )
        for t in result.tracks
    ]


def test_track_video_resumes_from_checkpoint(tmp_path):
    script = _script(16)
    signature = {"video": "game.avi", "fps": 10.0}
    checkpoint = tmp_path / "tracking.partial.json"
    reference = tracking.track_video(_frames(16), ScriptDetector(script), fps=10.0, width=320, height=240, batch_size=4)

    interrupted = ScriptDetector(script, fail_at=10)
    with pytest.raises(RuntimeError, match="interrupted"):
        tracking.track_video(
            _frames(16),
            interrupted,
            fps=10.0,
            width=320,
            height=240,
            batch_size=4,
            checkpoint_path=checkpoint,
            checkpoint_signature=signature,
            checkpoint_interval_s=0,
        )
    assert checkpoint.is_file()
    progress = []
    resumed_detector = ScriptDetector(script, start=8)
    resumed = tracking.track_video(
        _frames(16),
        resumed_detector,
        fps=10.0,
        width=320,
        height=240,
        batch_size=4,
        progress=progress.append,
        checkpoint_path=checkpoint,
        checkpoint_signature=signature,
        checkpoint_interval_s=0,
    )
    assert resumed_detector.calls == 8
    assert progress == [8, 12, 16]
    assert resumed.frames == 16
    assert _track_summary(resumed) == _track_summary(reference)
    assert not checkpoint.exists()
    assert not list(tmp_path.glob("*.closed.*.npz"))
    assert not list(tmp_path.glob("*.open.*.log"))


def test_track_video_resume_calls_frame_source_with_checkpoint_offset(tmp_path):
    script = _script(16)
    signature = {"video": "game.avi"}
    checkpoint = tmp_path / "tracking.partial.json"
    reference = tracking.track_video(_frames(16), ScriptDetector(script), fps=10.0, width=320, height=240, batch_size=4)
    with pytest.raises(RuntimeError, match="interrupted"):
        tracking.track_video(
            _frames(16),
            ScriptDetector(script, fail_at=10),
            fps=10.0,
            width=320,
            height=240,
            batch_size=4,
            checkpoint_path=checkpoint,
            checkpoint_signature=signature,
            checkpoint_interval_s=0,
        )
    seen = []

    def frame_source(start_frame):
        seen.append(start_frame)
        return iter(_frames(16)[start_frame:])

    resumed_detector = ScriptDetector(script, start=8)
    progress = []
    resumed = tracking.track_video(
        frame_source,
        resumed_detector,
        fps=10.0,
        width=320,
        height=240,
        batch_size=4,
        progress=progress.append,
        checkpoint_path=checkpoint,
        checkpoint_signature=signature,
        checkpoint_interval_s=0,
    )
    assert seen == [8] and resumed_detector.calls == 8
    assert progress == [8, 12, 16]
    assert _track_summary(resumed) == _track_summary(reference)

    fresh = []
    tracking.track_video(
        lambda start_frame: fresh.append(start_frame) or iter(_frames(4)),
        ScriptDetector(script),
        fps=10.0,
        width=320,
        height=240,
        batch_size=4,
    )
    assert fresh == [0]


def test_checkpoint_appends_only_newly_closed_tracks(tmp_path):
    checkpoint = tmp_path / "tracking.partial.json"
    state = {
        "kind": "player",
        "boxes": [(0.0, 0, 0, 10, 10)] * 5,
        "misses": 1,
        "last_color_t": None,
        "last_crop_t": None,
        "color_samples": [],
        "crops": [],
    }
    payload = {
        "signature": {"video": "game.avi"},
        "fps": 10.0,
        "width": 320,
        "height": 240,
        "batch_size": 4,
        "frames_done": 8,
        "frames_count": 8,
        "open_states": {"player": [], "ball": []},
        "closed": [state, state],
    }

    def loaded_closed_count():
        loaded = tracking._load_checkpoint(checkpoint, signature=payload["signature"], fps=10.0, width=320, height=240)
        assert loaded is not None
        return len(loaded["closed"])

    shards, persisted = tracking._save_checkpoint(checkpoint, payload, closed_shards=[], persisted_closed=0)
    assert loaded_closed_count() == 2
    payload["closed"] = [*payload["closed"], state]
    shards, persisted = tracking._save_checkpoint(checkpoint, payload, closed_shards=shards, persisted_closed=persisted)
    assert loaded_closed_count() == 3
    shards, persisted = tracking._save_checkpoint(checkpoint, payload, closed_shards=shards, persisted_closed=persisted)
    assert loaded_closed_count() == 3
    assert list(tmp_path.glob("*.open.*.log"))
    tracking._remove_checkpoint(checkpoint)
    assert not checkpoint.exists() and not list(tmp_path.iterdir())


def _checkpoint_state(
    *,
    kind="player",
    boxes=None,
    colors=None,
    crops=None,
    misses=0,
    last_color_t=None,
    last_crop_t=None,
):
    return {
        "kind": kind,
        "boxes": boxes if boxes is not None else [(0.0, 1.0, 2.0, 10.0, 20.0)],
        "misses": misses,
        "last_color_t": last_color_t,
        "last_crop_t": last_crop_t,
        "color_samples": colors if colors is not None else [np.array([1.0, 2.0, 3.0])],
        "crops": crops if crops is not None else [],
    }


def _assert_checkpoint_state(got, expected):
    assert got["kind"] == expected["kind"]
    assert got["boxes"] == expected["boxes"]
    assert got["misses"] == expected["misses"]
    assert got["last_color_t"] == expected["last_color_t"]
    assert got["last_crop_t"] == expected["last_crop_t"]
    assert len(got["color_samples"]) == len(expected["color_samples"])
    for sample, wanted in zip(got["color_samples"], expected["color_samples"], strict=True):
        assert np.array_equal(sample, wanted)
    assert len(got["crops"]) == len(expected["crops"])
    for (got_t, got_crop), (want_t, want_crop) in zip(got["crops"], expected["crops"], strict=True):
        assert got_t == want_t
        assert got_crop.dtype == want_crop.dtype and got_crop.shape == want_crop.shape
        assert np.array_equal(got_crop, want_crop)
        assert got_crop.flags.owndata


def _copy_checkpoint_state(st):
    return {
        "kind": st["kind"],
        "boxes": list(st["boxes"]),
        "misses": st["misses"],
        "last_color_t": st["last_color_t"],
        "last_crop_t": st["last_crop_t"],
        "color_samples": [np.array(sample, copy=True) for sample in st["color_samples"]],
        "crops": [(t, np.array(crop, copy=True)) for t, crop in st["crops"]],
    }


def _assert_checkpoint_payload(loaded, expected_open, expected_closed):
    assert loaded is not None
    expected_keys = {"kind", "boxes", "misses", "last_color_t", "last_crop_t", "color_samples", "crops"}
    for kind in ("player", "ball"):
        got_states = loaded["open_states"][kind]
        want_states = expected_open[kind]
        assert len(got_states) == len(want_states)
        for got, expected in zip(got_states, want_states, strict=True):
            assert set(got) == expected_keys
            _assert_checkpoint_state(got, expected)
    assert len(loaded["closed"]) == len(expected_closed)
    for got, expected in zip(loaded["closed"], expected_closed, strict=True):
        _assert_checkpoint_state(got, expected)


def _open_log_files(path):
    return sorted(path.parent.glob(f"{path.stem}.open.*.log"))


def _checkpoint_payload(closed, *, signature=None):
    return {
        "signature": signature if signature is not None else {"video": "game.avi"},
        "fps": 10.0,
        "width": 320,
        "height": 240,
        "batch_size": 4,
        "frames_done": 8,
        "frames_count": 8,
        "open_states": {"player": [], "ball": []},
        "closed": closed,
    }


def test_v5_checkpoint_flat_roundtrip_and_layout(tmp_path):
    player = _checkpoint_state(
        boxes=[(0.0, 1.0, 2.0, 10.0, 20.0), (0.1, 1.5, 2.5, 10.5, 20.5)],
        colors=[np.array([10.0, 20.0, 30.0]), np.array([11.5, 21.5, 31.5])],
        crops=[
            (0.0, np.arange(18, dtype=np.uint8).reshape(2, 3, 3)),
            (2.0, np.linspace(0, 1, 24, dtype=np.float32).reshape(2, 4, 3)),
        ],
        misses=2,
        last_color_t=0.1,
        last_crop_t=2.0,
    )
    ball = _checkpoint_state(kind="ball", boxes=[(0.2, 5.0, 6.0, 7.0, 8.0)], colors=[], crops=[])
    bare = _checkpoint_state(boxes=[(0.3, 2.0, 3.0, 4.0, 5.0)], colors=[], crops=[], misses=1)
    closed_a = _checkpoint_state(boxes=[(1.0, 10.0, 10.0, 20.0, 30.0)], colors=[np.array([0.0, 1.0, 2.0])])
    closed_b = _checkpoint_state(kind="ball", boxes=[(1.5, 1.0, 1.0, 2.0, 2.0)], colors=[], crops=[])
    path = tmp_path / "tracking.partial.json"
    signature = {"video": "game.avi"}
    payload = {
        "signature": signature,
        "fps": 10.0,
        "width": 320,
        "height": 240,
        "batch_size": 4,
        "frames_done": 8,
        "frames_count": 8,
        "open_states": {"player": [player, bare], "ball": [ball]},
        "closed": [closed_a],
    }
    shards, persisted = tracking._save_checkpoint(
        path, payload, closed_shards=[], persisted_closed=0, version=tracking.FLAT_CHECKPOINT_VERSION
    )
    payload["closed"] = [closed_a, closed_b]
    shards, persisted = tracking._save_checkpoint(
        path,
        payload,
        closed_shards=shards,
        persisted_closed=persisted,
        version=tracking.FLAT_CHECKPOINT_VERSION,
    )
    assert [(shard["index"], shard["count"], shard["level"]) for shard in shards] == [(1, 2, 1)]
    assert persisted == 2
    saved = json.loads(path.read_text())
    assert saved["version"] == 5 and saved["closed_count"] == 2

    loaded = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    assert loaded is not None and loaded["version"] == 5
    for kind, expected_states in (("player", [player, bare]), ("ball", [ball])):
        assert len(loaded["open_states"][kind]) == len(expected_states)
        for got, expected in zip(loaded["open_states"][kind], expected_states, strict=True):
            _assert_checkpoint_state(got, expected)
    for got, expected in zip(loaded["closed"], [closed_a, closed_b], strict=True):
        _assert_checkpoint_state(got, expected)

    sidecar_keys = {"boxes", "colors", "crop_data", "crop_offsets", "crop_shapes"}
    shard_paths = sorted(tmp_path.glob("*.closed.*.npz"))
    assert len(shard_paths) == 1
    for npz_path, expected_keys in (
        (path.with_suffix(".npz"), sidecar_keys),
        *((p, sidecar_keys | {"meta"}) for p in shard_paths),
    ):
        with np.load(npz_path, allow_pickle=False) as npz:
            assert set(npz.files) == expected_keys
            assert npz["boxes"].dtype == np.float64 and npz["boxes"].ndim == 2 and npz["boxes"].shape[1] == 5
            assert npz["colors"].dtype == np.float64 and npz["colors"].ndim == 2 and npz["colors"].shape[1] == 3
            assert npz["crop_data"].dtype == np.uint8 and npz["crop_data"].ndim == 1

    tracking._remove_checkpoint(path)
    assert not path.exists() and not path.with_suffix(".npz").exists()
    assert not list(tmp_path.glob("*.closed.*.npz"))


def test_v4_checkpoint_still_loads_and_saves_in_legacy_format(tmp_path):
    path = tmp_path / "tracking.partial.json"
    signature = {"video": "game.avi"}
    open_state = _checkpoint_state(
        boxes=[(0.0, 1.0, 2.0, 10.0, 20.0)],
        colors=[np.array([1.0, 2.0, 3.0])],
        crops=[(0.0, np.arange(18, dtype=np.uint8).reshape(2, 3, 3))],
        last_color_t=0.0,
        last_crop_t=0.0,
    )
    closed_state = _checkpoint_state(kind="ball", boxes=[(1.0, 3.0, 4.0, 5.0, 6.0)], colors=[], crops=[])
    payload = {
        "signature": signature,
        "fps": 10.0,
        "width": 320,
        "height": 240,
        "batch_size": 4,
        "frames_done": 8,
        "frames_count": 8,
        "open_states": {"player": [open_state], "ball": []},
        "closed": [closed_state],
    }
    shards, persisted = tracking._save_checkpoint(path, payload, closed_shards=[], persisted_closed=0, version=4)
    assert json.loads(path.read_text())["version"] == 4 and len(shards) == 1 and persisted == 1
    loaded = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    assert loaded is not None and loaded["version"] == 4
    _assert_checkpoint_state(loaded["open_states"]["player"][0], open_state)
    _assert_checkpoint_state(loaded["closed"][0], closed_state)

    new_closed = _checkpoint_state(boxes=[(2.0, 1.0, 1.0, 2.0, 2.0)], colors=[], crops=[])
    payload["closed"] = [closed_state, new_closed]
    tracking._save_checkpoint(path, payload, closed_shards=shards, persisted_closed=persisted, version=4)
    assert json.loads(path.read_text())["version"] == 4
    reloaded = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    assert reloaded is not None and reloaded["version"] == 4
    for got, expected in zip(reloaded["closed"], [closed_state, new_closed], strict=True):
        _assert_checkpoint_state(got, expected)


@pytest.mark.parametrize(
    "version",
    [tracking.CHECKPOINT_VERSION, tracking.FLAT_CHECKPOINT_VERSION, tracking.LEGACY_CHECKPOINT_VERSION],
)
def test_checkpoint_compacts_closed_shards(tmp_path, version):
    path = tmp_path / "tracking.partial.json"
    signature = {"video": "game.avi"}
    states = [
        _checkpoint_state(
            boxes=[(1.0, 10.0, 10.0, 20.0, 30.0)],
            colors=[np.array([0.0, 1.0, 2.0])],
            crops=[(0.0, np.arange(18, dtype=np.uint8).reshape(2, 3, 3))],
            last_color_t=0.0,
            last_crop_t=0.0,
        ),
        _checkpoint_state(kind="ball", boxes=[(1.5, 1.0, 1.0, 2.0, 2.0)], colors=[], crops=[]),
        _checkpoint_state(boxes=[(2.0, 2.0, 2.0, 4.0, 5.0)], colors=[np.array([3.0, 4.0, 5.0])]),
        _checkpoint_state(kind="ball", boxes=[(2.5, 6.0, 7.0, 8.0, 9.0)], colors=[], crops=[]),
    ]
    payload = _checkpoint_payload([], signature=signature)
    shards = []
    persisted = 0
    for state in states[:2]:
        payload["closed"].append(state)
        shards, persisted = tracking._save_checkpoint(
            path, payload, closed_shards=shards, persisted_closed=persisted, version=version
        )
    # Equal-level shards merge pairwise; two single-track shards collapse into one level-1 shard.
    assert [(shard["index"], shard["count"], shard["level"]) for shard in shards] == [(1, 2, 1)]
    assert tracking._checkpoint_shard_path(path, 1).is_file()
    assert not tracking._checkpoint_shard_path(path, 0).exists()

    payload["closed"].append(states[2])
    shards, persisted = tracking._save_checkpoint(
        path, payload, closed_shards=shards, persisted_closed=persisted, version=version
    )
    assert [(shard["index"], shard["count"], shard["level"]) for shard in shards] == [(1, 2, 1), (2, 1, 0)]
    assert persisted == 3
    saved = json.loads(path.read_text())
    assert saved["version"] == version and saved["closed_shards"] == shards and saved["closed_count"] == 3
    loaded = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    assert loaded is not None
    for got, expected in zip(loaded["closed"], states[:3], strict=True):
        _assert_checkpoint_state(got, expected)

    payload["closed"].append(states[3])
    shards, persisted = tracking._save_checkpoint(
        path, payload, closed_shards=shards, persisted_closed=persisted, version=version
    )
    assert [(shard["index"], shard["count"], shard["level"]) for shard in shards] == [(3, 4, 2)]
    assert persisted == 4
    loaded = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    assert loaded is not None
    for got, expected in zip(loaded["closed"], states, strict=True):
        _assert_checkpoint_state(got, expected)
    tracking._remove_checkpoint(path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("failure", ["shard_write", "before_manifest", "after_manifest"])
def test_checkpoint_compaction_crash_safety(tmp_path, monkeypatch, failure):
    path = tmp_path / "tracking.partial.json"
    signature = {"video": "game.avi"}
    states = [
        _checkpoint_state(boxes=[(0.0, 1.0, 2.0, 10.0, 20.0)]),
        _checkpoint_state(kind="ball", boxes=[(1.0, 3.0, 4.0, 5.0, 6.0)], colors=[], crops=[]),
    ]
    payload = _checkpoint_payload([states[0]], signature=signature)
    shards, persisted = tracking._save_checkpoint(path, payload, closed_shards=[], persisted_closed=0)
    assert [shard["index"] for shard in shards] == [0]
    payload["closed"].append(states[1])
    open_state = _checkpoint_state(boxes=[(0.5, 2.0, 3.0, 4.0, 5.0)])
    payload["open_states"]["player"].append(open_state)
    with monkeypatch.context() as context:
        if failure == "shard_write":

            def fail_write(*args, **kwargs):
                raise RuntimeError("crash")

            context.setattr(tracking, "_write_shard_file", fail_write)
        else:
            original_replace = Path.replace

            def fail_replace(self, target):
                if self.name == f".{path.name}.tmp":
                    if failure == "after_manifest":
                        original_replace(self, target)
                    raise RuntimeError("crash")
                return original_replace(self, target)

            context.setattr(Path, "replace", fail_replace)
        with pytest.raises(RuntimeError, match="crash"):
            tracking._save_checkpoint(path, payload, closed_shards=shards, persisted_closed=persisted)
    expected = states if failure == "after_manifest" else [states[0]]
    loaded = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    assert loaded is not None and len(loaded["closed"]) == len(expected)
    expected_open = [open_state] if failure == "after_manifest" else []
    assert len(loaded["open_states"]["player"]) == len(expected_open)
    for got, wanted in zip(loaded["closed"], expected, strict=True):
        _assert_checkpoint_state(got, wanted)
    if failure == "shard_write":
        assert not tracking._checkpoint_shard_path(path, 1).exists()
    else:
        assert tracking._checkpoint_shard_path(path, 0).is_file()

    shards, persisted = tracking._save_checkpoint(
        path, payload, closed_shards=loaded["closed_shards"], persisted_closed=len(loaded["closed"])
    )
    assert [(shard["index"], shard["count"], shard["level"]) for shard in shards] == [(1, 2, 1)]
    assert persisted == 2
    assert [shard.name for shard in tmp_path.glob("*.closed.*.npz")] == [tracking._checkpoint_shard_path(path, 1).name]
    reloaded = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    assert reloaded is not None and len(reloaded["open_states"]["player"]) == 1
    for got, wanted in zip(reloaded["closed"], states, strict=True):
        _assert_checkpoint_state(got, wanted)
    tracking._remove_checkpoint(path)
    assert not list(tmp_path.iterdir())


def test_checkpoint_ignores_orphans_and_cleans_stale_files(tmp_path):
    path = tmp_path / "tracking.partial.json"
    signature = {"video": "game.avi"}
    states = [
        _checkpoint_state(kind="ball", boxes=[(1.0, 3.0, 4.0, 5.0, 6.0)], colors=[], crops=[]),
        _checkpoint_state(boxes=[(2.0, 1.0, 1.0, 2.0, 2.0)], colors=[], crops=[]),
    ]
    payload = _checkpoint_payload([states[0]], signature=signature)
    shards, persisted = tracking._save_checkpoint(path, payload, closed_shards=[], persisted_closed=0)
    orphan = tracking._checkpoint_shard_path(path, 99)
    orphan.write_bytes(b"truncated orphan shard")
    arrays_path = path.with_suffix(".npz")
    temps = [
        path.with_name(f".{path.name}.tmp"),
        arrays_path.with_name(f".{arrays_path.name}.tmp"),
        path.with_name(f".{tracking._checkpoint_shard_path(path, 3).name}.tmp"),
    ]
    for temp in temps:
        temp.write_bytes(b"truncated temp")
    loaded = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    assert loaded is not None and len(loaded["closed"]) == 1
    _assert_checkpoint_state(loaded["closed"][0], states[0])

    payload["closed"].append(states[1])
    shards, persisted = tracking._save_checkpoint(path, payload, closed_shards=shards, persisted_closed=persisted)
    assert not orphan.exists() and all(not temp.exists() for temp in temps)
    loaded = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    assert loaded is not None and len(loaded["closed"]) == 2
    orphan.write_bytes(b"truncated orphan shard")
    temps[0].write_text("{truncated")
    tracking._remove_checkpoint(path)
    assert not list(tmp_path.iterdir())


def test_track_video_resumes_v4_checkpoint_in_legacy_format(tmp_path):
    script = _script(16)
    signature = {"video": "game.avi"}
    reference = tracking.track_video(_frames(16), ScriptDetector(script), fps=10.0, width=320, height=240, batch_size=4)
    v5_path = tmp_path / "v5.partial.json"
    with pytest.raises(RuntimeError, match="interrupted"):
        tracking.track_video(
            _frames(16),
            ScriptDetector(script, fail_at=10),
            fps=10.0,
            width=320,
            height=240,
            batch_size=4,
            checkpoint_path=v5_path,
            checkpoint_signature=signature,
            checkpoint_interval_s=0,
        )
    payload = tracking._load_checkpoint(v5_path, signature=signature, fps=10.0, width=320, height=240)
    assert payload is not None
    v4_path = tmp_path / "v4.partial.json"
    tracking._save_checkpoint(v4_path, payload, closed_shards=[], persisted_closed=0, version=4)
    with pytest.raises(RuntimeError, match="interrupted"):
        tracking.track_video(
            _frames(16),
            ScriptDetector(script, start=8, fail_at=12),
            fps=10.0,
            width=320,
            height=240,
            batch_size=4,
            checkpoint_path=v4_path,
            checkpoint_signature=signature,
            checkpoint_interval_s=0,
        )
    assert json.loads(v4_path.read_text())["version"] == 4
    resumed = tracking.track_video(
        _frames(16),
        ScriptDetector(script, start=12),
        fps=10.0,
        width=320,
        height=240,
        batch_size=4,
        checkpoint_path=v4_path,
        checkpoint_signature=signature,
        checkpoint_interval_s=0,
    )
    assert _track_summary(resumed) == _track_summary(reference)
    assert not v4_path.exists() and not v4_path.with_suffix(".npz").exists()
    assert not list(tmp_path.glob("v4.partial.closed.*.npz"))
    assert not list(tmp_path.glob("v4.partial.open.*.log"))
    tracking._remove_checkpoint(v5_path)
    assert not list(tmp_path.iterdir())


def test_v5_checkpoint_rejects_corrupt_flat_arrays(tmp_path):
    signature = {"video": "game.avi"}
    state = _checkpoint_state(
        boxes=[(0.0, 1.0, 2.0, 10.0, 20.0), (0.1, 1.5, 2.5, 10.5, 20.5)],
        colors=[np.array([1.0, 2.0, 3.0]), np.array([4.0, 5.0, 6.0])],
        crops=[(0.0, np.arange(18, dtype=np.uint8).reshape(2, 3, 3))],
        last_color_t=0.1,
        last_crop_t=0.0,
    )

    def write_valid(name):
        path = tmp_path / f"{name}.partial.json"
        payload = {
            "signature": signature,
            "fps": 10.0,
            "width": 320,
            "height": 240,
            "batch_size": 4,
            "frames_done": 4,
            "frames_count": 4,
            "open_states": {"player": [state], "ball": []},
            "closed": [state],
        }
        tracking._save_checkpoint(
            path, payload, closed_shards=[], persisted_closed=0, version=tracking.FLAT_CHECKPOINT_VERSION
        )
        return path

    def load(path):
        return tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)

    def arrays_of(path):
        with np.load(path, allow_pickle=False) as npz:
            return {key: npz[key] for key in npz.files}

    def rewrite(path, arrays):
        with path.open("wb") as fh:
            np.savez(fh, **arrays)

    for key, value in (("version", 99), ("frames_done", -1), ("closed_count", 99)):
        path = write_valid(f"main_{key}")
        raw = json.loads(path.read_text())
        raw[key] = value
        path.write_text(json.dumps(raw))
        assert load(path) is None

    path = write_valid("duplicate_shard")
    raw = json.loads(path.read_text())
    raw["closed_shards"].append(raw["closed_shards"][0])
    path.write_text(json.dumps(raw))
    assert load(path) is None

    path = write_valid("missing_sidecar")
    path.with_suffix(".npz").unlink()
    assert load(path) is None

    path = write_valid("truncated_sidecar")
    sidecar = path.with_suffix(".npz")
    sidecar.write_bytes(sidecar.read_bytes()[:200])
    assert load(path) is None

    path = write_valid("missing_shard")
    next(tmp_path.glob("missing_shard.partial.closed.*.npz")).unlink()
    assert load(path) is None

    path = write_valid("truncated_shard")
    shard = next(tmp_path.glob("truncated_shard.partial.closed.*.npz"))
    shard.write_bytes(shard.read_bytes()[:100])
    assert load(path) is None

    path = write_valid("huge_count")
    raw = json.loads(path.read_text())
    raw["open_states"]["player"][0]["box_count"] = 10**12
    path.write_text(json.dumps(raw))
    assert load(path) is None

    corruptions = {
        "missing_array": lambda arrays: arrays.pop("boxes"),
        "boxes_shape": lambda arrays: arrays.__setitem__("boxes", arrays["boxes"][:, :4]),
        "colors_shape": lambda arrays: arrays.__setitem__("colors", arrays["colors"][:, :2]),
        "crop_shape": lambda arrays: arrays["crop_shapes"].__setitem__((0, 2), 4),
        "bad_offset": lambda arrays: arrays["crop_offsets"].__setitem__(-1, arrays["crop_offsets"][-1] + 1),
        "nan_box": lambda arrays: arrays["boxes"].__setitem__((0, 0), np.nan),
        "nan_color": lambda arrays: arrays["colors"].__setitem__((0, 0), np.nan),
    }
    for name, mutate in corruptions.items():
        path = write_valid(name)
        sidecar = path.with_suffix(".npz")
        arrays = arrays_of(sidecar)
        mutate(arrays)
        rewrite(sidecar, arrays)
        assert load(path) is None, name

    path = write_valid("shard_missing_array")
    shard = next(tmp_path.glob("shard_missing_array.partial.closed.*.npz"))
    arrays = arrays_of(shard)
    arrays.pop("crop_data")
    rewrite(shard, arrays)
    assert load(path) is None


def test_v6_checkpoint_incremental_roundtrip_and_layout(tmp_path):
    path = tmp_path / "tracking.partial.json"
    signature = {"video": "game.avi"}
    player_a = _checkpoint_state(
        boxes=[(0.0, 1.0, 2.0, 10.0, 20.0), (0.1, 1.5, 2.5, 10.5, 20.5)],
        colors=[np.array([10.0, 20.0, 30.0]), np.array([11.5, 21.5, 31.5])],
        crops=[
            (0.0, np.arange(18, dtype=np.uint8).reshape(2, 3, 3)),
            (2.0, np.linspace(0, 1, 24, dtype=np.float32).reshape(2, 4, 3)),
        ],
        misses=2,
        last_color_t=0.1,
        last_crop_t=2.0,
    )
    player_b = _checkpoint_state(boxes=[(0.2, 2.0, 3.0, 4.0, 5.0)], colors=[], crops=[], misses=1)
    ball = _checkpoint_state(kind="ball", boxes=[(0.3, 5.0, 6.0, 7.0, 8.0)], colors=[], crops=[])
    closed_a = _checkpoint_state(boxes=[(1.0, 10.0, 10.0, 20.0, 30.0)], colors=[np.array([0.0, 1.0, 2.0])])
    payload = _checkpoint_payload([closed_a], signature=signature)
    payload["open_states"] = {"player": [player_a, player_b], "ball": [ball]}
    shards, persisted = tracking._save_checkpoint(path, payload, closed_shards=[], persisted_closed=0)

    raw = json.loads(path.read_text())
    assert raw["version"] == tracking.CHECKPOINT_VERSION == 6
    assert set(raw["open_log"]) == {"generation", "length", "records", "next_id"}
    assert raw["open_log"]["records"] == 1
    assert not path.with_suffix(".npz").exists()
    logs = _open_log_files(path)
    assert len(logs) == 1
    log_path = tracking._checkpoint_open_log_path(path, raw["open_log"]["generation"])
    assert logs == [log_path] and log_path.stat().st_size == raw["open_log"]["length"]
    first_log_size = log_path.stat().st_size
    loaded = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    _assert_checkpoint_payload(
        loaded,
        {"player": [player_a, player_b], "ball": [ball]},
        [closed_a],
    )
    for kind in ("player", "ball"):
        ids = [meta["id"] for meta in raw["open_states"][kind]]
        assert len(ids) == len(set(ids))

    player_a["boxes"].append((4.0, 2.0, 3.0, 12.0, 22.0))
    player_a["color_samples"].append(np.array([12.0, 22.0, 32.0]))
    player_a["crops"].append((4.0, np.arange(30, dtype=np.int16).reshape(2, 5, 3)))
    player_a["misses"] = 5
    player_a["last_color_t"] = 4.0
    player_a["last_crop_t"] = 4.0
    ball["boxes"].append((4.0, 6.0, 7.0, 8.0, 9.0))
    ball["misses"] = 2
    player_c = _checkpoint_state(
        boxes=[(4.0, 20.0, 30.0, 40.0, 50.0)],
        colors=[np.array([1.0, 2.0, 3.0])],
        crops=[(4.0, np.arange(12, dtype=np.uint8).reshape(2, 2, 3))],
        last_color_t=4.0,
        last_crop_t=4.0,
    )
    closed_b = _checkpoint_state(kind="ball", boxes=[(1.5, 1.0, 1.0, 2.0, 2.0)], colors=[], crops=[])
    payload["open_states"] = {"player": [player_a, player_c], "ball": [ball]}
    payload["closed"] = [closed_a, player_b, closed_b]
    payload["frames_done"] = payload["frames_count"] = 16
    shards, persisted = tracking._save_checkpoint(path, payload, closed_shards=shards, persisted_closed=persisted)
    raw = json.loads(path.read_text())
    assert raw["version"] == 6 and raw["open_log"]["records"] == 2
    assert log_path == tracking._checkpoint_open_log_path(path, raw["open_log"]["generation"])
    assert _open_log_files(path) == [log_path]
    assert log_path.stat().st_size > first_log_size
    loaded = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    _assert_checkpoint_payload(
        loaded,
        {"player": [player_a, player_c], "ball": [ball]},
        [closed_a, player_b, closed_b],
    )

    player_c["misses"] = 3
    payload["frames_done"] = payload["frames_count"] = 20
    shards, persisted = tracking._save_checkpoint(path, payload, closed_shards=shards, persisted_closed=persisted)
    metadata_raw = json.loads(path.read_text())
    assert metadata_raw["open_log"]["records"] == 2
    assert metadata_raw["open_log"]["length"] == raw["open_log"]["length"]
    player_c["color_samples"].append(np.array([2.0, 3.0, 4.0]))
    player_c["crops"].append((8.0, np.linspace(0, 1, 24, dtype=np.float32).reshape(2, 4, 3)))
    player_c["last_color_t"] = 8.0
    player_c["last_crop_t"] = 8.0
    payload["frames_done"] = payload["frames_count"] = 24
    tracking._save_checkpoint(path, payload, closed_shards=shards, persisted_closed=persisted)
    loaded = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    _assert_checkpoint_payload(
        loaded,
        {"player": [player_a, player_c], "ball": [ball]},
        [closed_a, player_b, closed_b],
    )


def test_v6_checkpoint_chained_deltas_and_state_ordering(tmp_path):
    path = tmp_path / "tracking.partial.json"
    signature = {"video": "game.avi"}
    player_a = _checkpoint_state(
        boxes=[(0.0, 1.0, 2.0, 10.0, 20.0)],
        colors=[np.array([1.0, 2.0, 3.0])],
        crops=[(0.0, np.arange(18, dtype=np.uint8).reshape(2, 3, 3))],
        last_color_t=0.0,
        last_crop_t=0.0,
    )
    player_b = _checkpoint_state(boxes=[(0.0, 5.0, 6.0, 7.0, 8.0)], colors=[], crops=[], misses=1)
    ball = _checkpoint_state(kind="ball", boxes=[(0.0, 30.0, 30.0, 35.0, 35.0)], colors=[], crops=[])
    payload = _checkpoint_payload([], signature=signature)
    payload["open_states"] = {"player": [player_a, player_b], "ball": [ball]}
    shards, persisted = [], 0
    t = 1.0
    player_c = None
    ball_b = None
    for step in range(15):
        open_players = payload["open_states"]["player"]
        for st in [*open_players, *payload["open_states"]["ball"]]:
            for j in range(3):
                st["boxes"].append((t, 1.0 + j, 2.0, 10.0, 20.0))
                t += 0.01
            st["color_samples"].append(np.array([float(step), 2.0, 3.0]))
            st["last_color_t"] = t
            st["misses"] = (step + len(st["boxes"])) % 4
            if step % 3 == 0 and len(st["crops"]) < 3:
                dtype = np.float32 if step % 2 else np.uint8
                st["crops"].append((t, np.arange(24, dtype=dtype).reshape(2, 4, 3)))
                st["last_crop_t"] = t
        if step == 4:
            player_c = _checkpoint_state(
                boxes=[(t, 50.0, 60.0, 70.0, 80.0)],
                colors=[np.array([4.0, 5.0, 6.0])],
                crops=[],
                last_color_t=t,
            )
            payload["open_states"]["player"].append(player_c)
        if step == 9:
            assert player_c is not None
            payload["open_states"]["player"] = [player_a, player_c]
            payload["closed"].append(player_b)
        if step == 11:
            ball_b = _checkpoint_state(
                kind="ball",
                boxes=[(t, 40.0, 40.0, 45.0, 45.0)],
                colors=[np.array([7.0, 8.0, 9.0])],
                crops=[],
                last_color_t=t,
            )
            payload["open_states"]["ball"].append(ball_b)
        payload["frames_done"] = payload["frames_count"] = (step + 1) * 4
        shards, persisted = tracking._save_checkpoint(path, payload, closed_shards=shards, persisted_closed=persisted)
        if step in (0, 4, 9, 14):
            expected_open = {
                kind: [_copy_checkpoint_state(st) for st in payload["open_states"][kind]] for kind in ("player", "ball")
            }
            loaded = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
            _assert_checkpoint_payload(loaded, expected_open, payload["closed"])
    assert player_c is not None and ball_b is not None
    final_raw = json.loads(path.read_text())
    assert final_raw["open_log"]["records"] == 15
    assert len(_open_log_files(path)) == 1


def test_v6_checkpoint_resume_and_failed_save_recovery(tmp_path, monkeypatch):
    path = tmp_path / "tracking.partial.json"
    signature = {"video": "game.avi"}
    player_a = _checkpoint_state(
        boxes=[(0.0, 1.0, 2.0, 10.0, 20.0)],
        colors=[np.array([1.0, 2.0, 3.0])],
        crops=[(0.0, np.arange(18, dtype=np.uint8).reshape(2, 3, 3))],
        last_color_t=0.0,
        last_crop_t=0.0,
    )
    payload = _checkpoint_payload([], signature=signature)
    payload["open_states"] = {"player": [player_a], "ball": []}
    shards, persisted = tracking._save_checkpoint(path, payload, closed_shards=[], persisted_closed=0)
    old_state = _copy_checkpoint_state(player_a)

    player_a["boxes"].append((1.0, 2.0, 3.0, 11.0, 21.0))
    player_a["color_samples"].append(np.array([4.0, 5.0, 6.0]))
    player_a["crops"].append((1.0, np.arange(24, dtype=np.float32).reshape(2, 4, 3)))
    player_a["misses"] = 2
    player_a["last_color_t"] = 1.0
    player_a["last_crop_t"] = 1.0
    player_b = _checkpoint_state(boxes=[(1.0, 30.0, 30.0, 40.0, 40.0)], colors=[], crops=[])
    payload["open_states"]["player"].append(player_b)

    def fail_append(*args, **kwargs):
        raise RuntimeError("disk full")

    with monkeypatch.context() as context:
        context.setattr(tracking, "_append_open_log", fail_append)
        with pytest.raises(RuntimeError, match="disk full"):
            tracking._save_checkpoint(path, payload, closed_shards=shards, persisted_closed=persisted)
    loaded_old = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    _assert_checkpoint_payload(loaded_old, {"player": [old_state], "ball": []}, [])

    raw = json.loads(path.read_text())
    log_path = tracking._checkpoint_open_log_path(path, raw["open_log"]["generation"])
    with log_path.open("ab") as fh:
        fh.write(b"uncommitted crash tail")
    shards, persisted = tracking._save_checkpoint(path, payload, closed_shards=shards, persisted_closed=persisted)
    raw = json.loads(path.read_text())
    assert log_path.stat().st_size == raw["open_log"]["length"]
    loaded = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    _assert_checkpoint_payload(
        loaded,
        {"player": [player_a, player_b], "ball": []},
        [],
    )

    resumed = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    assert resumed is not None
    resumed_player_a = resumed["open_states"]["player"][0]
    resumed_player_b = resumed["open_states"]["player"][1]
    resumed_player_a["boxes"].append((2.0, 3.0, 4.0, 12.0, 22.0))
    resumed_player_a["color_samples"].append(np.array([7.0, 8.0, 9.0]))
    resumed_player_b["boxes"].append((2.0, 31.0, 31.0, 41.0, 41.0))
    resumed["closed"].append(resumed_player_b)
    resumed["open_states"]["player"] = [resumed_player_a]
    resumed_ball = _checkpoint_state(
        kind="ball",
        boxes=[(2.0, 5.0, 5.0, 10.0, 10.0)],
        colors=[np.array([9.0, 9.0, 9.0])],
        crops=[],
        last_color_t=2.0,
    )
    resumed["open_states"]["ball"].append(resumed_ball)
    resumed["frames_done"] = resumed["frames_count"] = 24
    tracking._save_checkpoint(
        path,
        resumed,
        closed_shards=resumed["closed_shards"],
        persisted_closed=len(resumed["closed"]) - 1,
    )
    final = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    _assert_checkpoint_payload(
        final,
        {"player": [resumed_player_a], "ball": [resumed_ball]},
        [resumed_player_b],
    )


def test_v6_checkpoint_base_rebuild_failure_keeps_old_manifest(tmp_path, monkeypatch):
    path = tmp_path / "tracking.partial.json"
    signature_a = {"video": "a.avi"}
    signature_b = {"video": "b.avi"}
    state_a = _checkpoint_state(boxes=[(0.0, 1.0, 2.0, 3.0, 4.0)], colors=[np.array([1.0, 2.0, 3.0])])
    payload_a = _checkpoint_payload([], signature=signature_a)
    payload_a["open_states"] = {"player": [state_a], "ball": []}
    tracking._save_checkpoint(path, payload_a, closed_shards=[], persisted_closed=0)
    old_raw = json.loads(path.read_text())
    old_log = tracking._checkpoint_open_log_path(path, old_raw["open_log"]["generation"])

    state_b = _checkpoint_state(boxes=[(0.0, 5.0, 6.0, 7.0, 8.0)], colors=[np.array([4.0, 5.0, 6.0])])
    payload_b = _checkpoint_payload([], signature=signature_b)
    payload_b["open_states"] = {"player": [state_b], "ball": []}

    original_replace = Path.replace

    def fail_manifest_replace(self, target):
        if self.name == f".{path.name}.tmp":
            raise RuntimeError("crash before manifest")
        return original_replace(self, target)

    with monkeypatch.context() as context:
        context.setattr(Path, "replace", fail_manifest_replace)
        with pytest.raises(RuntimeError, match="crash before manifest"):
            tracking._save_checkpoint(path, payload_b, closed_shards=[], persisted_closed=0)
    assert _open_log_files(path) == [old_log] and not list(tmp_path.glob(".*.tmp"))
    loaded_a = tracking._load_checkpoint(path, signature=signature_a, fps=10.0, width=320, height=240)
    _assert_checkpoint_payload(loaded_a, {"player": [state_a], "ball": []}, [])
    assert tracking._load_checkpoint(path, signature=signature_b, fps=10.0, width=320, height=240) is None

    tracking._save_checkpoint(path, payload_b, closed_shards=[], persisted_closed=0)
    new_raw = json.loads(path.read_text())
    new_log = tracking._checkpoint_open_log_path(path, new_raw["open_log"]["generation"])
    assert new_log != old_log and _open_log_files(path) == [new_log]
    loaded_b = tracking._load_checkpoint(path, signature=signature_b, fps=10.0, width=320, height=240)
    _assert_checkpoint_payload(loaded_b, {"player": [state_b], "ball": []}, [])


def test_v6_checkpoint_rejects_corrupt_or_missing_log_and_manifest(tmp_path):
    signature = {"video": "game.avi"}
    state = _checkpoint_state(
        boxes=[(0.0, 1.0, 2.0, 10.0, 20.0), (0.1, 1.5, 2.5, 10.5, 20.5)],
        colors=[np.array([1.0, 2.0, 3.0]), np.array([4.0, 5.0, 6.0])],
        crops=[(0.0, np.arange(18, dtype=np.uint8).reshape(2, 3, 3))],
        last_color_t=0.1,
        last_crop_t=0.0,
    )
    state_ball = _checkpoint_state(kind="ball", boxes=[(0.2, 5.0, 6.0, 7.0, 8.0)], colors=[], crops=[])

    def write_valid(name):
        path = tmp_path / f"{name}.partial.json"
        payload = _checkpoint_payload([state], signature=signature)
        payload["open_states"] = {"player": [state], "ball": [state_ball]}
        tracking._save_checkpoint(path, payload, closed_shards=[], persisted_closed=0)
        return path

    def load(path):
        return tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)

    def manifest_and_log(path):
        raw = json.loads(path.read_text())
        log_path = tracking._checkpoint_open_log_path(path, raw["open_log"]["generation"])
        return raw, log_path

    path = write_valid("valid")
    assert load(path) is not None
    manifest, log = manifest_and_log(path)
    assert manifest["open_log"]["records"] == 1

    def corrupt_payload(path):
        log_path = manifest_and_log(path)[1]
        data = bytearray(log_path.read_bytes())
        data[-22:] = b"\x00" * 22
        log_path.write_bytes(data)

    for name, mutate in {
        "missing_log": lambda p: manifest_and_log(p)[1].unlink(),
        "truncated_log": lambda p: manifest_and_log(p)[1].write_bytes(manifest_and_log(p)[1].read_bytes()[:100]),
        "empty_log": lambda p: manifest_and_log(p)[1].write_bytes(b""),
        "corrupt_magic": lambda p: manifest_and_log(p)[1].write_bytes(
            b"BADMAGIC" + manifest_and_log(p)[1].read_bytes()[8:]
        ),
        "corrupt_payload": corrupt_payload,
    }.items():
        path = write_valid(name)
        mutate(path)
        assert load(path) is None, name

    manifests = {
        "version": lambda raw: raw.__setitem__("version", 99),
        "missing_open_log": lambda raw: raw.pop("open_log"),
        "bad_generation": lambda raw: raw["open_log"].__setitem__("generation", "../bad"),
        "wrong_length": lambda raw: raw["open_log"].__setitem__("length", raw["open_log"]["length"] + 1),
        "wrong_records": lambda raw: raw["open_log"].__setitem__("records", raw["open_log"]["records"] + 1),
        "zero_length_with_record": lambda raw: raw["open_log"].__setitem__("length", 0),
        "bad_next_id": lambda raw: raw["open_log"].__setitem__("next_id", raw["open_states"]["player"][0]["id"]),
        "bad_box_count": lambda raw: raw["open_states"]["player"][0].__setitem__(
            "box_count", raw["open_states"]["player"][0]["box_count"] + 1
        ),
        "bad_crop_time": lambda raw: raw["open_states"]["player"][0]["crop_times"].__setitem__(0, 0.5),
        "unknown_id": lambda raw: (
            raw["open_states"]["player"][0].__setitem__("id", raw["open_log"]["next_id"] + 1),
            raw["open_log"].__setitem__("next_id", raw["open_log"]["next_id"] + 2),
        ),
        "duplicate_id": lambda raw: raw["open_states"]["ball"][0].__setitem__(
            "id", raw["open_states"]["player"][0]["id"]
        ),
    }
    for name, mutate in manifests.items():
        path = write_valid(name)
        raw, _log_path = manifest_and_log(path)
        mutate(raw)
        path.write_text(json.dumps(raw))
        assert load(path) is None, name


@pytest.mark.parametrize("corruption", ["log_magic", "manifest_records", "manifest_shorter_length"])
def test_corrupt_v6_checkpoint_is_rebuilt_instead_of_poisoning_future_saves(tmp_path, corruption):
    script = _script(16)
    signature = {"video": "game.avi"}
    reference = tracking.track_video(_frames(16), ScriptDetector(script), fps=10.0, width=320, height=240, batch_size=4)
    checkpoint = tmp_path / "tracking.partial.json"
    with pytest.raises(RuntimeError, match="interrupted"):
        tracking.track_video(
            _frames(16),
            ScriptDetector(script, fail_at=9),
            fps=10.0,
            width=320,
            height=240,
            batch_size=4,
            checkpoint_path=checkpoint,
            checkpoint_signature=signature,
            checkpoint_interval_s=0,
        )
    assert tracking._load_checkpoint(checkpoint, signature=signature, fps=10.0, width=320, height=240) is not None
    raw = json.loads(checkpoint.read_text())
    old_log = tracking._checkpoint_open_log_path(checkpoint, raw["open_log"]["generation"])
    if corruption == "log_magic":
        old_log.write_bytes(b"BADMAGIC" + old_log.read_bytes()[8:])
    elif corruption == "manifest_records":
        raw["open_log"]["records"] += 1
        checkpoint.write_text(json.dumps(raw))
    else:
        assert raw["open_log"]["length"] > 16
        raw["open_log"]["length"] -= 1
        checkpoint.write_text(json.dumps(raw))
    assert tracking._load_checkpoint(checkpoint, signature=signature, fps=10.0, width=320, height=240) is None

    with pytest.raises(RuntimeError, match="interrupted"):
        tracking.track_video(
            _frames(16),
            ScriptDetector(script, fail_at=5),
            fps=10.0,
            width=320,
            height=240,
            batch_size=4,
            checkpoint_path=checkpoint,
            checkpoint_signature=signature,
            checkpoint_interval_s=0,
        )
    recovered = tracking._load_checkpoint(checkpoint, signature=signature, fps=10.0, width=320, height=240)
    assert recovered is not None
    new_raw = json.loads(checkpoint.read_text())
    new_log = tracking._checkpoint_open_log_path(checkpoint, new_raw["open_log"]["generation"])
    assert new_log != old_log and _open_log_files(checkpoint) == [new_log]
    assert not old_log.exists()
    resumed = tracking.track_video(
        _frames(16),
        ScriptDetector(script, start=4),
        fps=10.0,
        width=320,
        height=240,
        batch_size=4,
        checkpoint_path=checkpoint,
        checkpoint_signature=signature,
        checkpoint_interval_s=0,
    )
    assert _track_summary(resumed) == _track_summary(reference)
    assert not checkpoint.exists() and not _open_log_files(checkpoint)


def test_v6_checkpoint_cleans_orphans_temps_and_legacy_files(tmp_path):
    path = tmp_path / "tracking.partial.json"
    signature = {"video": "game.avi"}
    state = _checkpoint_state(boxes=[(0.0, 1.0, 2.0, 3.0, 4.0)], colors=[np.array([1.0, 2.0, 3.0])])
    payload = _checkpoint_payload([], signature=signature)
    payload["open_states"] = {"player": [state], "ball": []}
    shards, persisted = tracking._save_checkpoint(path, payload, closed_shards=[], persisted_closed=0)
    raw = json.loads(path.read_text())
    referenced_log = tracking._checkpoint_open_log_path(path, raw["open_log"]["generation"])
    orphan_log = tracking._checkpoint_open_log_path(path, "deadbeefdeadbeef")
    orphan_log.write_bytes(b"orphan")
    arrays_path = path.with_suffix(".npz")
    arrays_path.write_bytes(b"legacy sidecar")
    temps = [
        path.with_name(f".{path.name}.tmp"),
        referenced_log.with_name(f".{referenced_log.name}.tmp"),
        orphan_log.with_name(f".{orphan_log.name}.tmp"),
        arrays_path.with_name(f".{arrays_path.name}.tmp"),
    ]
    for tmp in temps:
        tmp.write_bytes(b"temp")
    loaded = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    _assert_checkpoint_payload(loaded, {"player": [state], "ball": []}, [])
    state["boxes"].append((1.0, 2.0, 3.0, 4.0, 5.0))
    state["color_samples"].append(np.array([2.0, 3.0, 4.0]))
    tracking._save_checkpoint(path, payload, closed_shards=shards, persisted_closed=persisted)
    assert _open_log_files(path) == [referenced_log]
    assert referenced_log.is_file()
    assert not orphan_log.exists() and not arrays_path.exists()
    assert all(not tmp.exists() for tmp in temps)
    loaded = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    _assert_checkpoint_payload(loaded, {"player": [state], "ball": []}, [])

    orphan_log.write_bytes(b"orphan")
    temps[0].write_text("{truncated")
    cache_key = tracking._checkpoint_cache_key(path)
    assert cache_key in tracking._CHECKPOINT_CACHE and cache_key in tracking._CHECKPOINT_VALIDATED
    tracking._remove_checkpoint(path)
    assert cache_key not in tracking._CHECKPOINT_CACHE and cache_key not in tracking._CHECKPOINT_VALIDATED
    assert not list(tmp_path.iterdir())


def test_v6_checkpoint_paths_are_isolated(tmp_path):
    signature = {"video": "game.avi"}
    path_a = tmp_path / "game_a.partial.json"
    path_b = tmp_path / "game_b.partial.json"
    state_a = _checkpoint_state(boxes=[(0.0, 1.0, 2.0, 3.0, 4.0)], colors=[np.array([1.0, 2.0, 3.0])])
    state_b = _checkpoint_state(boxes=[(0.0, 5.0, 6.0, 7.0, 8.0)], colors=[np.array([4.0, 5.0, 6.0])])
    payload_a = _checkpoint_payload([], signature=signature)
    payload_a["open_states"] = {"player": [state_a], "ball": []}
    payload_b = _checkpoint_payload([], signature=signature)
    payload_b["open_states"] = {"player": [state_b], "ball": []}
    tracking._save_checkpoint(path_a, payload_a, closed_shards=[], persisted_closed=0)
    tracking._save_checkpoint(path_b, payload_b, closed_shards=[], persisted_closed=0)
    logs_a = _open_log_files(path_a)
    logs_b = _open_log_files(path_b)
    assert len(logs_a) == 1 and len(logs_b) == 1 and logs_a[0] != logs_b[0]

    state_a["boxes"].append((1.0, 2.0, 3.0, 4.0, 5.0))
    tracking._save_checkpoint(path_a, payload_a, closed_shards=[], persisted_closed=0)
    loaded_b = tracking._load_checkpoint(path_b, signature=signature, fps=10.0, width=320, height=240)
    _assert_checkpoint_payload(loaded_b, {"player": [state_b], "ball": []}, [])
    tracking._remove_checkpoint(path_a)
    assert logs_b[0].is_file()
    loaded_b = tracking._load_checkpoint(path_b, signature=signature, fps=10.0, width=320, height=240)
    _assert_checkpoint_payload(loaded_b, {"player": [state_b], "ball": []}, [])
    tracking._remove_checkpoint(path_b)
    assert not list(tmp_path.iterdir())

    dir_a = tmp_path / "dir_a"
    dir_b = tmp_path / "dir_b"
    dir_a.mkdir()
    dir_b.mkdir()
    nested_a = dir_a / "tracking.partial.json"
    nested_b = dir_b / "tracking.partial.json"
    tracking._save_checkpoint(nested_a, payload_a, closed_shards=[], persisted_closed=0)
    tracking._save_checkpoint(nested_b, payload_b, closed_shards=[], persisted_closed=0)
    tracking._remove_checkpoint(nested_a)
    assert not list(dir_a.iterdir())
    assert len(_open_log_files(nested_b)) == 1
    loaded_b = tracking._load_checkpoint(nested_b, signature=signature, fps=10.0, width=320, height=240)
    _assert_checkpoint_payload(loaded_b, {"player": [state_b], "ball": []}, [])
    tracking._remove_checkpoint(nested_b)
    assert not list(dir_b.iterdir())


def test_v6_checkpoint_open_log_grows_with_new_data_only(tmp_path):
    path = tmp_path / "tracking.partial.json"
    signature = {"video": "game.avi"}
    states = [_checkpoint_state(boxes=[(0.0, 1.0, 2.0, 3.0, 4.0)], colors=[], crops=[]) for _ in range(4)]
    payload = _checkpoint_payload([], signature=signature)
    payload["open_states"] = {"player": states, "ball": []}
    shards, persisted = [], 0
    sizes = []
    for step in range(20):
        for st in states:
            for j in range(10):
                st["boxes"].append((step + j * 0.01, 1.0, 2.0, 3.0, 4.0))
            st["color_samples"].append(np.array([float(step), 1.0, 2.0]))
        payload["frames_done"] = payload["frames_count"] = (step + 1) * 4
        shards, persisted = tracking._save_checkpoint(path, payload, closed_shards=shards, persisted_closed=persisted)
        raw = json.loads(path.read_text())
        log_path = tracking._checkpoint_open_log_path(path, raw["open_log"]["generation"])
        assert log_path.stat().st_size == raw["open_log"]["length"]
        sizes.append(log_path.stat().st_size)
    assert sizes == sorted(sizes)
    final_boxes = sum(len(st["boxes"]) for st in states)
    assert sizes[-1] < final_boxes * 40 * 2 + 50000
    loaded = tracking._load_checkpoint(path, signature=signature, fps=10.0, width=320, height=240)
    _assert_checkpoint_payload(loaded, {"player": states, "ball": []}, [])


def test_track_video_resumes_v5_checkpoint_in_legacy_format(tmp_path):
    script = _script(16)
    signature = {"video": "game.avi"}
    reference = tracking.track_video(_frames(16), ScriptDetector(script), fps=10.0, width=320, height=240, batch_size=4)
    v6_path = tmp_path / "v6.partial.json"
    with pytest.raises(RuntimeError, match="interrupted"):
        tracking.track_video(
            _frames(16),
            ScriptDetector(script, fail_at=10),
            fps=10.0,
            width=320,
            height=240,
            batch_size=4,
            checkpoint_path=v6_path,
            checkpoint_signature=signature,
            checkpoint_interval_s=0,
        )
    payload = tracking._load_checkpoint(v6_path, signature=signature, fps=10.0, width=320, height=240)
    assert payload is not None
    v5_path = tmp_path / "v5.partial.json"
    tracking._save_checkpoint(
        v5_path,
        payload,
        closed_shards=[],
        persisted_closed=0,
        version=tracking.FLAT_CHECKPOINT_VERSION,
    )
    assert json.loads(v5_path.read_text())["version"] == 5 and v5_path.with_suffix(".npz").is_file()
    with pytest.raises(RuntimeError, match="interrupted"):
        tracking.track_video(
            _frames(16),
            ScriptDetector(script, start=8, fail_at=12),
            fps=10.0,
            width=320,
            height=240,
            batch_size=4,
            checkpoint_path=v5_path,
            checkpoint_signature=signature,
            checkpoint_interval_s=0,
        )
    assert json.loads(v5_path.read_text())["version"] == 5
    assert v5_path.with_suffix(".npz").is_file() and not _open_log_files(v5_path)
    resumed = tracking.track_video(
        _frames(16),
        ScriptDetector(script, start=12),
        fps=10.0,
        width=320,
        height=240,
        batch_size=4,
        checkpoint_path=v5_path,
        checkpoint_signature=signature,
        checkpoint_interval_s=0,
    )
    assert _track_summary(resumed) == _track_summary(reference)
    assert not v5_path.exists() and not v5_path.with_suffix(".npz").exists()
    assert not _open_log_files(v5_path)
    tracking._remove_checkpoint(v6_path)
    assert not list(tmp_path.iterdir())


def test_resume_with_closed_tracks_from_shards(tmp_path):
    D = detect.Detection
    script = []
    for i in range(40):
        dets = [D("player", (200, 100, 230, 160), 0.9)]
        if i < 5:
            dets.append(D("player", (50 + i, 20, 70 + i, 50), 0.9))
        script.append(dets)
    reference = tracking.track_video(_frames(40), ScriptDetector(script), fps=10.0, width=320, height=240, batch_size=4)
    checkpoint = tmp_path / "tracking.partial.json"
    signature = {"video": "game.avi"}
    with pytest.raises(RuntimeError, match="interrupted"):
        tracking.track_video(
            _frames(40),
            ScriptDetector(script, fail_at=24),
            fps=10.0,
            width=320,
            height=240,
            batch_size=4,
            checkpoint_path=checkpoint,
            checkpoint_signature=signature,
            checkpoint_interval_s=0,
        )
    resumed = tracking.track_video(
        _frames(40),
        ScriptDetector(script, start=24),
        fps=10.0,
        width=320,
        height=240,
        batch_size=4,
        checkpoint_path=checkpoint,
        checkpoint_signature=signature,
        checkpoint_interval_s=0,
    )
    assert _track_summary(resumed) == _track_summary(reference)
    assert not checkpoint.exists()
    assert not list(tmp_path.glob("*.closed.*.npz"))
    assert not list(tmp_path.glob("*.open.*.log"))


def test_track_video_ignores_corrupt_or_mismatched_checkpoint(tmp_path):
    script = _script(12)
    checkpoint = tmp_path / "tracking.partial.json"

    checkpoint.write_text("{not json")
    full = ScriptDetector(script)
    result = tracking.track_video(
        _frames(12),
        full,
        fps=10.0,
        width=320,
        height=240,
        batch_size=4,
        checkpoint_path=checkpoint,
        checkpoint_signature={"video": "a"},
        checkpoint_interval_s=0,
    )
    assert full.calls == 12 and result.frames == 12 and not checkpoint.exists()

    with pytest.raises(RuntimeError):
        tracking.track_video(
            _frames(12),
            ScriptDetector(script, fail_at=9),
            fps=10.0,
            width=320,
            height=240,
            batch_size=4,
            checkpoint_path=checkpoint,
            checkpoint_signature={"video": "a"},
            checkpoint_interval_s=0,
        )
    assert checkpoint.is_file() and list(tmp_path.glob("*.open.*.log"))

    mismatched = ScriptDetector(script)
    result = tracking.track_video(
        _frames(12),
        mismatched,
        fps=10.0,
        width=320,
        height=240,
        batch_size=4,
        checkpoint_path=checkpoint,
        checkpoint_signature={"video": "b"},
        checkpoint_interval_s=0,
    )
    assert mismatched.calls == 12 and result.frames == 12 and not checkpoint.exists()

    with pytest.raises(RuntimeError):
        tracking.track_video(
            _frames(12),
            ScriptDetector(script, fail_at=9),
            fps=10.0,
            width=320,
            height=240,
            batch_size=4,
            checkpoint_path=checkpoint,
            checkpoint_signature={"video": "a"},
            checkpoint_interval_s=0,
        )
    wrong_size = ScriptDetector(script)
    result = tracking.track_video(
        _frames(12),
        wrong_size,
        fps=10.0,
        width=321,
        height=240,
        batch_size=4,
        checkpoint_path=checkpoint,
        checkpoint_signature={"video": "a"},
        checkpoint_interval_s=0,
    )
    assert wrong_size.calls == 12 and result.frames == 12 and not checkpoint.exists()


def test_track_video_ball_tuning_controls_distance_and_misses():
    D = detect.Detection

    def ball(cx):
        return D("ball", (cx - 5, 100, cx + 5, 110), 0.8)

    jumps = [[ball(100)]] * 3 + [[ball(130)]] * 3
    merged = tracking.track_video(_frames(6), FakeDetector(jumps), fps=10.0, width=320, height=240)
    assert [len(t.boxes) for t in merged.tracks if t.kind == "ball"] == [6]
    # The default distance scales with frame width: 60 px at 640 px wide is 30 px at 320 px wide.
    mid_jump = [[ball(100)]] * 3 + [[ball(140)]] * 3
    small = tracking.track_video(_frames(6), FakeDetector(mid_jump), fps=10.0, width=320, height=240)
    assert [len(t.boxes) for t in small.tracks if t.kind == "ball"] == [3, 3]
    scaled = tracking.track_video(_frames(6), FakeDetector(mid_jump), fps=10.0, width=640, height=480)
    assert [len(t.boxes) for t in scaled.tracks if t.kind == "ball"] == [6]
    split = tracking.track_video(
        _frames(6), FakeDetector(jumps), fps=10.0, width=320, height=240, ball_max_center_dist=10.0
    )
    balls = [t for t in split.tracks if t.kind == "ball"]
    assert [len(t.boxes) for t in balls] == [3, 3]
    assert balls[0].boxes[0][1] < balls[1].boxes[0][1]

    gaps = [[ball(100)]] * 3 + [[]] * 2 + [[ball(100)]] * 3
    survives = tracking.track_video(_frames(8), FakeDetector(gaps), fps=10.0, width=320, height=240)
    assert [len(t.boxes) for t in survives.tracks if t.kind == "ball"] == [6]
    splits = tracking.track_video(_frames(8), FakeDetector(gaps), fps=10.0, width=320, height=240, ball_max_misses=1)
    assert [len(t.boxes) for t in splits.tracks if t.kind == "ball"] == [3, 3]
    for kwargs in (
        {"ball_max_center_dist": 0},
        {"ball_max_center_dist": float("inf")},
        {"ball_max_center_dist": True},
        {"ball_max_misses": 0},
        {"ball_max_misses": True},
        {"ball_max_misses": 1.5},
    ):
        with pytest.raises(Invalid):
            tracking.track_video([], FakeDetector([]), fps=10.0, width=320, height=240, **kwargs)


def test_checkpoint_signature_includes_detector_and_ball_tuning(tmp_path):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"x")
    plain = tracking.checkpoint_signature(video, fps=10.0, width=320, height=240)
    assert not (
        {"model", "imgsz", "ball_conf", "ball_max_center_dist", "ball_max_misses", "motion_ball", "ball_motion_version"}
        & plain.keys()
    )
    motion = tracking.checkpoint_signature(
        video, fps=10.0, width=320, height=240, motion_ball=True, ball_motion_version="2"
    )
    assert motion["motion_ball"] is True and motion["ball_motion_version"] == "2"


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
    for i in range(45):
        if 5 <= i < 40:
            script.append([])  # 35 frames missing > MAX_PLAYER_MISSES and stitch gap
        else:
            script.append([D("player", _player_box(100 + (i % 2)), 0.9)])
    result = tracking.track_video(_frames(45), FakeDetector(script), fps=10.0, width=320, height=240)
    players = [t for t in result.tracks if t.kind == "player"]
    assert len(players) == 2
    assert players[0].boxes[-1][0] < players[1].boxes[0][0]


def test_player_tracks_are_stitched_across_short_gaps():
    D = detect.Detection
    script = []
    for i in range(26):
        if i <= 4:
            script.append([D("player", _player_box(100), 0.9)])
        elif i >= 21:
            script.append([D("player", _player_box(110), 0.9)])
        else:
            script.append([])
    result = tracking.track_video(_frames(26), FakeDetector(script), fps=10.0, width=320, height=240)
    players = [t for t in result.tracks if t.kind == "player"]
    assert len(players) == 1
    assert [round(b[0], 1) for b in players[0].boxes] == [0.0, 0.1, 0.2, 0.3, 0.4, 2.1, 2.2, 2.3, 2.4, 2.5]


def test_player_stitching_rejects_discontinuous_same_color_jump():
    D = detect.Detection
    script = []
    for i in range(26):
        if i <= 4:
            script.append([D("player", _player_box(100), 0.9)])
        elif i >= 21:
            script.append([D("player", _player_box(200), 0.9)])
        else:
            script.append([])
    result = tracking.track_video(_frames(26), FakeDetector(script), fps=10.0, width=640, height=240)
    players = [t for t in result.tracks if t.kind == "player"]
    assert len(players) == 2


def test_player_stitching_requires_matching_jersey_colour():
    D = detect.Detection
    script = []
    for i in range(26):
        if i <= 4:
            script.append([D("player", _player_box(100), 0.9)])
        elif i >= 21:
            script.append([D("player", _player_box(110), 0.9)])
        else:
            script.append([])
    frames = []
    for i in range(26):
        frame = np.zeros((240, 320, 3), np.uint8)
        frame[:, :] = (120, 120, 120) if i <= 4 else (30, 30, 220)
        frames.append((i, i / 10.0, frame))
    result = tracking.track_video(frames, FakeDetector(script), fps=10.0, width=320, height=240)
    players = [t for t in result.tracks if t.kind == "player"]
    assert len(players) == 2


def test_player_stitching_keeps_simultaneous_tracks_apart():
    D = detect.Detection
    script = [[D("player", _player_box(80), 0.9), D("player", _player_box(240), 0.9)] for _ in range(6)]
    result = tracking.track_video(_frames(6), FakeDetector(script), fps=10.0, width=320, height=240)
    players = [t for t in result.tracks if t.kind == "player"]
    assert len(players) == 2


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


def _lab_mean_reference(crop: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(crop, cv2.COLOR_BGR2LAB).reshape(-1, 3).mean(axis=0)


def test_lab_mean_matches_numpy_reference_bit_exact():
    rng = np.random.default_rng(20261226)
    sizes = [
        (1, 1),
        (1, 7),
        (4, 4),
        (7, 11),
        (15, 15),
        (16, 16),
        (20, 30),
        (31, 47),
        (40, 50),
        (50, 40),
        (50, 60),
        (64, 48),
        (80, 100),
        (100, 80),
        (123, 177),
        (240, 320),
    ]
    for height, width in sizes:
        for _ in range(5):
            crop = rng.integers(0, 256, (height, width, 3), dtype=np.uint8)
            got = tracking._lab_mean(crop)
            assert got.shape == (3,) and got.dtype == np.float64
            assert np.array_equal(got, _lab_mean_reference(crop))
            f32 = rng.random((height, width, 3), dtype=np.float32) * 255.0
            got_f32 = tracking._lab_mean(f32)
            assert got_f32.shape == (3,) and got_f32.dtype == np.float32
            assert np.array_equal(got_f32, _lab_mean_reference(f32))

    base = rng.integers(0, 256, (90, 130, 3), dtype=np.uint8)
    views = [
        base[::2, ::2],
        base[1::3, 5::2],
        base[:, 20:110],
        base[:, :, ::-1],
        base.transpose(1, 0, 2),
        (base.astype(np.float32) * 0.5)[::2, 3::2],
    ]
    for view in views:
        assert not view.flags["C_CONTIGUOUS"]
        expected = _lab_mean_reference(view)
        got = tracking._lab_mean(view)
        assert got.dtype == expected.dtype
        assert np.array_equal(got, expected)

    for shape in ((0, 0, 3), (0, 5, 3), (5, 0, 3)):
        with pytest.raises(cv2.error):
            tracking._lab_mean(np.zeros(shape, dtype=np.uint8))


def test_lab_mean_float32_preserves_dtype_and_exact_values():
    rng = np.random.default_rng(7)
    crop = rng.random((10, 12, 3), dtype=np.float32) * 255.0
    expected = _lab_mean_reference(crop)
    got = tracking._lab_mean(crop)
    assert expected.dtype == np.float32
    assert got.dtype == np.float32
    assert got.shape == (3,)
    assert np.array_equal(got, expected)


def test_tracking_color_samples_match_numpy_reference():
    rng = np.random.default_rng(2026)
    width, height = 160, 120
    frames = []
    for i in range(16):
        frame = rng.integers(0, 256, (height, width, 3), dtype=np.uint8)
        frames.append((i, i / 10.0, frame))
    bbox = (60.0, 40.0, 110.0, 100.0)
    script = [[detect.Detection("player", bbox, 0.9)] for _ in range(16)]
    result = tracking.track_video(frames, FakeDetector(script), fps=10.0, width=width, height=height)
    track = result.tracks[0]
    expected = []
    for _idx, _t, frame in frames[::5]:
        crop = tracking._torso_crop(frame, bbox)
        assert crop is not None
        expected.append(_lab_mean_reference(crop))
    assert len(track.color_samples) == len(expected) == 4
    for got, want in zip(track.color_samples, expected, strict=True):
        assert got.shape == (3,) and got.dtype == np.float64
        assert np.array_equal(got, want)


def test_classify_teams_vectorized_matches_large_field():
    rng = np.random.default_rng(7)

    def track(feature):
        return tracking.TrackedTrack(
            kind="player", boxes=[(0.0, 0, 0, 1, 1)], color_samples=[np.asarray(feature, dtype=float)], crops=[]
        )

    home = [track([120 + rng.normal(0, 2), 140 + rng.normal(0, 2), 220 + rng.normal(0, 2)]) for _ in range(1500)]
    away = [track([120 + rng.normal(0, 2), 200 + rng.normal(0, 2), 160 + rng.normal(0, 2)]) for _ in range(1500)]
    refs = [track([120, 128, 128]) for _ in range(3)]
    result = tracking.TrackingResult(fps=10.0, width=1920, height=1080, frames=1, tracks=[*home, *away, *refs])
    tracking.classify_teams(result, home_team_id=7, away_team_id=8)
    home_teams = {t.team_id for t in home}
    away_teams = {t.team_id for t in away}
    assert len(home_teams) == 1 and len(away_teams) == 1 and home_teams != away_teams
    assert home_teams <= {7, 8} and away_teams <= {7, 8}
    assert all(t.kind == "referee" and t.team_id is None for t in refs)

    # Identical colours still produce a valid farthest pair and one team.
    identical = [track([100, 100, 100]) for _ in range(4)]
    result = tracking.TrackingResult(fps=10.0, width=320, height=240, frames=1, tracks=identical)
    tracking.classify_teams(result, home_team_id=7, away_team_id=8)
    assert all(t.kind == "player" and t.team_id == 7 for t in identical)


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


def test_team_features_grouped_median_matches_per_track_median():
    rng = np.random.default_rng(11)
    players = []
    for length in [1, 2, 3, 5, 7, 2, 1, 4]:
        samples = [rng.normal(size=3) for _ in range(length)]
        if length == 3:
            samples[1][1] = np.nan
        players.append(
            tracking.TrackedTrack(
                kind="player",
                boxes=[(0.0, 0, 0, 1, 1)],
                color_samples=samples,
                crops=[],
            )
        )
    expected = np.stack([np.median(np.stack(t.color_samples), axis=0) for t in players]).astype(float)
    got = tracking._team_features(players)
    assert np.array_equal(got, expected, equal_nan=True)


def _brute_farthest_pair(features):
    n = len(features)
    best_dist = -1.0
    best = (0, 1)
    for i in range(n - 1):
        diff = features[i + 1 :] - features[i]
        d2 = np.einsum("ij,ij->i", diff, diff)
        k = int(np.argmax(d2))
        dist = float(d2[k])
        if dist > best_dist:
            best_dist = dist
            best = (i, i + 1 + k)
    if best_dist <= 0.0:
        return (0, 1)
    return best


def test_farthest_pair_matches_brute_force_across_inputs():
    rng = np.random.default_rng(23)
    cases = []
    for n in (2, 3, 191, 192, 193, 384, 385):
        cases.append((f"uniform_{n}", rng.uniform(0, 255, (n, 3))))
    cases.extend(
        [
            ("uniform_600", rng.uniform(0, 255, (600, 3))),
            (
                "clustered_750",
                np.concatenate(
                    [
                        np.array([120.0, 140.0, 220.0]) + rng.normal(0, 3.0, (375, 3)),
                        np.array([120.0, 200.0, 160.0]) + rng.normal(0, 3.0, (375, 3)),
                    ]
                ),
            ),
            (
                "tri_cluster_600",
                np.concatenate(
                    [
                        np.array([20.0, 30.0, 40.0]) + rng.normal(0, 2.0, (200, 3)),
                        np.array([90.0, 30.0, 40.0]) + rng.normal(0, 2.0, (200, 3)),
                        np.array([20.0, 130.0, 40.0]) + rng.normal(0, 2.0, (200, 3)),
                    ]
                ),
            ),
            ("tiny_scale_300", rng.normal(0, 1e-6, (300, 3))),
            (
                "shifted_tiny_scale_300",
                np.array([120.0, 128.0, 128.0]) + rng.normal(0, 1e-4, (300, 3)),
            ),
        ]
    )
    for name, features in cases:
        expected = _brute_farthest_pair(features)
        got = tuple(sorted(tracking._farthest_pair(features)))
        assert got == expected, name


def test_farthest_pair_duplicate_colors_is_deterministic():
    rng = np.random.default_rng(29)
    zeros = np.zeros((300, 3))
    first = tracking._farthest_pair(zeros)
    assert tuple(sorted(first)) == (0, 1)
    assert tracking._farthest_pair(zeros) == first

    two_colors = np.where(
        rng.random((400, 1)) < 0.5,
        np.array([10.0, 20.0, 30.0]),
        np.array([200.0, 210.0, 220.0]),
    )
    pair = tracking._farthest_pair(two_colors)
    assert tuple(sorted(pair)) == tuple(sorted(tracking._farthest_pair(two_colors)))
    diff = two_colors[pair[0]] - two_colors[pair[1]]
    assert float(diff @ diff) == pytest.approx(3 * 190.0**2)


def _reference_classify_teams(result, *, home_team_id, away_team_id):
    players = [t for t in result.tracks if t.kind == "player" and t.color_samples]
    if len(players) < 2:
        return
    feats = [np.median(np.stack(t.color_samples), axis=0).astype(float) for t in players]
    best_dist = -1.0
    best_i, best_j = 0, 1
    for i in range(len(feats) - 1):
        for j in range(i + 1, len(feats)):
            d = float(np.sum((feats[i] - feats[j]) ** 2))
            if d > best_dist:
                best_dist = d
                best_i, best_j = i, j
    if best_dist <= 0.0:
        best_i, best_j = 0, 1
    c0 = feats[best_i].copy()
    c1 = feats[best_j].copy()
    for _ in range(20):
        sides = [float(np.sum((f - c1) ** 2)) < float(np.sum((f - c0) ** 2)) for f in feats]
        if all(sides) or not any(sides):
            break
        c0 = np.mean([f for f, side in zip(feats, sides, strict=True) if not side], axis=0)
        c1 = np.mean([f for f, side in zip(feats, sides, strict=True) if side], axis=0)
    if tuple(c1) < tuple(c0):
        c0, c1 = c1, c0
    for track, feat in zip(players, feats, strict=True):
        d_home = float(np.linalg.norm(feat - c0))
        d_away = float(np.linalg.norm(feat - c1))
        if min(d_home, d_away) > tracking.REFEREE_MIN_DISTANCE:
            track.kind = "referee"
            track.team_id = None
        else:
            track.team_id = home_team_id if d_home <= d_away else away_team_id


def _classify_parity(tracks):
    def build():
        return tracking.TrackingResult(
            fps=10.0,
            width=320,
            height=240,
            frames=1,
            tracks=[
                tracking.TrackedTrack(
                    kind=t.kind,
                    boxes=list(t.boxes),
                    color_samples=[np.array(sample, dtype=float) for sample in t.color_samples],
                    crops=[],
                    team_id=t.team_id,
                )
                for t in tracks
            ],
        )

    actual = build()
    expected = build()
    tracking.classify_teams(actual, home_team_id=7, away_team_id=8)
    _reference_classify_teams(expected, home_team_id=7, away_team_id=8)
    assert [(t.kind, t.team_id) for t in actual.tracks] == [(t.kind, t.team_id) for t in expected.tracks]


def _player(samples):
    return tracking.TrackedTrack(
        kind="player",
        boxes=[(0.0, 0, 0, 1, 1)],
        color_samples=samples,
        crops=[],
    )


def test_classify_teams_matches_reference_across_inputs():
    rng = np.random.default_rng(31)
    centers = [
        np.array([120.0, 140.0, 220.0]),
        np.array([120.0, 200.0, 160.0]),
        np.array([120.0, 128.0, 128.0]),
    ]
    lengths = [1, 3, 2, 5, 1, 7, 4]
    varied = []
    for i in range(320):
        center = centers[i % 3]
        length = lengths[i % len(lengths)]
        varied.append(_player([center + rng.normal(0, 2.0, 3) for _ in range(length)]))
    varied.append(_player([]))
    varied.append(tracking.TrackedTrack(kind="ball", boxes=[(0.0, 0, 0, 1, 1)], color_samples=[], crops=[]))
    _classify_parity(varied)

    for n in (0, 2, 3):
        small = [_player([centers[i % 2] + rng.normal(0, 0.5, 3)]) for i in range(n)]
        _classify_parity(small)

    for n in (2, 4, 240):
        identical = [_player([np.array([100.0, 100.0, 100.0])]) for _ in range(n)]
        _classify_parity(identical)

    zero_and_near_zero = [_player([np.zeros(3)]) for _ in range(4)] + [
        _player([np.array([1e-6, 2e-6, 3e-6])]) for _ in range(4)
    ]
    _classify_parity(zero_and_near_zero)

    near_equal = []
    for i in range(240):
        center = np.array([100.0, 100.0, 100.0]) + (0.02 if i % 2 else 0.0)
        near_equal.append(_player([center + rng.normal(0, 0.003, 3) for _ in range(3)]))
    _classify_parity(near_equal)

    with_nan = [_player([centers[i % 2] + rng.normal(0, 1.0, 3)]) for i in range(240)]
    with_nan[5] = _player([np.array([np.nan, 128.0, 128.0])])
    with_nan[17] = _player([np.array([120.0, 140.0, 220.0]), np.array([np.nan, 140.0, 220.0])])
    _classify_parity(with_nan)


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


def test_store_tracks_is_atomic(conn):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    g = games.create_game(conn, "G", h["id"], a["id"])
    result = tracking.TrackingResult(
        fps=10.0,
        width=320,
        height=240,
        frames=2,
        tracks=[
            tracking.TrackedTrack(
                kind="player", boxes=[(0.0, 10, 20, 30, 60)], color_samples=[], crops=[], team_id=h["id"]
            ),
            tracking.TrackedTrack(
                kind="ball", boxes=[(0.0, 10, 20, 30, 60)], color_samples=[], crops=[], team_id=a["id"] + 999
            ),
        ],
    )
    with pytest.raises(Invalid):
        tracking.store_tracks(conn, g["id"], result)
    assert tracks.list_tracks(conn, g["id"]) == []
    assert result.tracks[0].db_track_id is None


def test_store_tracks_batches_across_chunks_preserves_order(conn):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    g = games.create_game(conn, "G", h["id"], a["id"])
    kinds = ("player", "ball", "referee", "other")
    expected = []
    result_tracks = []
    for i in range(200):
        start_s = i * 0.1
        end_s = start_s + 0.5
        kind = kinds[i % len(kinds)]
        team_id = h["id"] if i % 5 == 0 else None
        expected.append((kind, team_id, start_s, end_s))
        result_tracks.append(
            tracking.TrackedTrack(
                kind=kind,
                boxes=[(start_s, 10, 20, 30, 60), (end_s - 1.0 / 10.0, 11, 20, 31, 60)],
                color_samples=[],
                crops=[],
                team_id=team_id,
            )
        )
    result = tracking.TrackingResult(fps=10.0, width=320, height=240, frames=3, tracks=result_tracks)
    tracking.store_tracks(conn, g["id"], result)
    listed = tracks.list_tracks(conn, g["id"])
    assert len(listed) == 200
    for track, row, (kind, team_id, start_s, end_s) in zip(result.tracks, listed, expected, strict=True):
        assert track.db_track_id == row["id"]
        assert (row["kind"], row["team_id"]) == (kind, team_id)
        assert len(row["segments"]) == 1
        segment = row["segments"][0]
        assert (segment["start_s"], segment["end_s"]) == (start_s, end_s)


def test_store_tracks_insert_count_is_chunked_not_linear(conn):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    g = games.create_game(conn, "G", h["id"], a["id"])
    result = tracking.TrackingResult(
        fps=10.0,
        width=320,
        height=240,
        frames=1,
        tracks=[
            tracking.TrackedTrack(kind="ball", boxes=[(0.0, 10, 20, 30, 60)], color_samples=[], crops=[])
            for _ in range(200)
        ],
    )
    statements = []
    conn.set_trace_callback(statements.append)
    tracking.store_tracks(conn, g["id"], result)
    conn.set_trace_callback(None)
    track_inserts = [sql for sql in statements if sql.startswith("INSERT INTO tracks")]
    segment_inserts = [sql for sql in statements if sql.startswith("INSERT INTO track_segments")]
    assert 1 <= len(track_inserts) < 10
    assert 1 <= len(segment_inserts) < 10

    empty = tracking.TrackingResult(fps=10.0, width=320, height=240, frames=1, tracks=[])
    statements.clear()
    conn.set_trace_callback(statements.append)
    tracking.store_tracks(conn, g["id"], empty)
    conn.set_trace_callback(None)
    assert not any(sql.startswith("INSERT") for sql in statements)


def _ball_det(cx, cy=100):
    return detect.Detection("ball", (cx - 5, cy - 5, cx + 5, cy + 5), 0.8)


def test_ball_tracking_uses_velocity_to_reject_nearby_distractor():
    script = [
        [_ball_det(100)],
        [_ball_det(120)],
        [_ball_det(140)],
        [_ball_det(160), _ball_det(143)],
        [_ball_det(180)],
    ]
    result = tracking.track_video(_frames(5), FakeDetector(script), fps=10.0, width=320, height=240)
    balls = [t for t in result.tracks if t.kind == "ball"]
    assert len(balls) == 1
    assert [round((b[1] + b[3]) / 2) for b in balls[0].boxes] == [100, 120, 140, 160, 180]


def test_ball_tracking_bridges_short_occlusion_with_velocity_prediction():
    script = [
        [_ball_det(100)],
        [_ball_det(120)],
        [_ball_det(140)],
        [],
        [_ball_det(180)],
        [_ball_det(200)],
    ]
    result = tracking.track_video(
        _frames(6), FakeDetector(script), fps=10.0, width=320, height=240, ball_max_center_dist=25.0
    )
    balls = [t for t in result.tracks if t.kind == "ball"]
    assert len(balls) == 1
    assert [round((b[1] + b[3]) / 2) for b in balls[0].boxes] == [100, 120, 140, 180, 200]


def test_ball_tracks_are_stitched_across_short_gap_using_velocity_prediction():
    script = [
        [_ball_det(100)],
        [_ball_det(130)],
        [_ball_det(160)],
        [],
        [],
        [],
        [],
        [_ball_det(310)],
        [_ball_det(340)],
        [_ball_det(370)],
    ]
    result = tracking.track_video(_frames(10), FakeDetector(script), fps=10.0, width=640, height=240)
    balls = [t for t in result.tracks if t.kind == "ball"]
    assert len(balls) == 1
    assert [round((b[1] + b[3]) / 2) for b in balls[0].boxes] == [100, 130, 160, 310, 340, 370]


def test_ball_stitching_skips_overlapping_and_distractor_tracks():
    def ball_track(points):
        return tracking.TrackedTrack(
            kind="ball",
            boxes=[(float(t), cx - 5, cy - 5, cx + 5, cy + 5) for t, cx, cy in points],
            color_samples=[],
            crops=[],
        )

    overlapping = [
        ball_track([(0.0, 100, 100), (0.1, 130, 100), (0.2, 160, 100), (0.3, 190, 100)]),
        ball_track([(0.2, 155, 100), (0.3, 185, 100), (0.4, 215, 100)]),
    ]
    assert len(tracking._stitch_ball_tracks(overlapping, fps=10.0, width=640)) == 2

    moving = ball_track([(0.0, 100, 100), (0.1, 130, 100), (0.2, 160, 100)])
    continuation = ball_track([(0.7, 310, 100), (0.8, 340, 100), (0.9, 370, 100)])
    stitched = tracking._stitch_ball_tracks([moving, continuation], fps=10.0, width=640)
    assert len(stitched) == 1 and len(stitched[0].boxes) == 6
    near_last = ball_track([(0.7, 100, 100), (0.8, 100, 100), (0.9, 100, 100)])
    unrelated = ball_track([(0.7, 500, 200), (0.8, 500, 200), (0.9, 500, 200)])
    assert len(tracking._stitch_ball_tracks([moving, near_last, unrelated], fps=10.0, width=640)) == 3


def test_player_match_prefers_same_jersey_color_over_slightly_higher_iou():
    state = {
        "boxes": [(0.0, 100.0, 100.0, 160.0, 180.0)],
        "color_samples": [np.array([80.0, 200.0, 180.0])],
    }
    last = state["boxes"][-1][1:]
    same_color_box = (110.0, 100.0, 170.0, 180.0)
    wrong_color_box = (95.0, 100.0, 155.0, 180.0)
    assert tracking._iou(last, same_color_box) < tracking._iou(last, wrong_color_box)
    same = tracking._player_score(state, last, same_color_box, np.array([82.0, 198.0, 182.0]))
    wrong = tracking._player_score(state, last, wrong_color_box, np.array([150.0, 150.0, 220.0]))
    assert same is not None and wrong is not None and same > wrong
    plain = tracking._player_score(state, last, wrong_color_box, None)
    assert plain is not None and plain < wrong


def test_player_tracking_keeps_fast_small_player_without_iou_overlap():
    D = detect.Detection
    script = [[D("player", _player_box(30 + 35 * i), 0.9)] for i in range(8)]
    for prev, cur in zip(script, script[1:], strict=False):
        assert tracking._iou(prev[0].bbox, cur[0].bbox) == 0.0
    result = tracking.track_video(_frames(8), FakeDetector(script), fps=10.0, width=320, height=240)
    players = [t for t in result.tracks if t.kind == "player"]
    assert len(players) == 1 and len(players[0].boxes) == 8


def test_player_tracking_splits_on_far_jump_even_with_same_color():
    D = detect.Detection
    script = [[D("player", _player_box(50), 0.9)] for _ in range(6)]
    script += [[D("player", _player_box(260), 0.9)] for _ in range(6)]
    result = tracking.track_video(_frames(12), FakeDetector(script), fps=10.0, width=320, height=240)
    players = [t for t in result.tracks if t.kind == "player"]
    assert len(players) == 2
    assert [len(t.boxes) for t in players] == [6, 6]


def test_player_score_rejects_far_same_color_detection():
    state = {
        "boxes": [(0.0, 100.0, 100.0, 160.0, 180.0)],
        "color_samples": [np.array([80.0, 200.0, 180.0])],
    }
    far_box = (350.0, 100.0, 410.0, 180.0)
    assert (
        tracking._player_score(state, (100.0, 100.0, 160.0, 180.0), far_box, np.array([81.0, 199.0, 181.0]), 0.1)
        is None
    )


def test_player_tracking_bridges_short_occlusion_using_smoothed_velocity():
    def _pdet(x0):
        return detect.Detection("player", (float(x0), 100.0, float(x0 + 60), 220.0), 0.9)

    script = [
        [_pdet(100)],
        [_pdet(125)],
        [_pdet(150)],
        [],
        [],
        [_pdet(225)],
        [_pdet(250)],
    ]
    result = tracking.track_video(
        _frames(7, width=400, height=300), FakeDetector(script), fps=10.0, width=400, height=300
    )
    players = [t for t in result.tracks if t.kind == "player"]
    assert len(players) == 1
    assert [round(b[1]) for b in players[0].boxes] == [100, 125, 150, 225, 250]


def test_predicted_box_clamps_each_axis_and_respects_gap_cutoff():
    boxes = [(0.0, 100.0, 0.0, 140.0, 120.0), (0.1, 160.0, 200.0, 200.0, 320.0)]
    assert tracking._predicted_box(boxes, 0.2) == pytest.approx((200.0, 320.0, 240.0, 440.0))
    assert tracking._predicted_box(boxes, 0.6) is not None
    assert tracking._predicted_box(boxes, 0.61) is None
