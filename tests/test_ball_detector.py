import numpy as np

from hoopstats.pipeline.ball import MotionBallDetector
from hoopstats.pipeline.detect import Detection

BLUE = (180, 90, 30)
ORANGE = (0, 140, 255)


_BASE_FRAMES = {}


def court_frame(width=1920, height=1080):
    base = _BASE_FRAMES.get((width, height))
    if base is None:
        base = _BASE_FRAMES[(width, height)] = np.full((height, width, 3), BLUE, dtype=np.uint8)
    return base.copy()


def with_ball(frame, x, y, radius):
    out = frame.copy()
    cv2_circle(out, x, y, radius, ORANGE)
    return out


def cv2_circle(frame, x, y, radius, color):
    import cv2

    cv2.circle(frame, (int(x), int(y)), int(radius), color, -1)
    return frame


class FakeBase:
    def __init__(self, per_frame=None, attrs=None):
        self.per_frame = per_frame or (lambda index: [])
        self.calls = 0
        self.device = "cpu"
        self.model_name = "fake.pt"
        self.imgsz = 640
        self.ball_conf = 0.1
        if attrs:
            for key, value in attrs.items():
                setattr(self, key, value)

    def detect(self, frame_bgr):
        result = self.per_frame(self.calls)
        self.calls += 1
        return result


class FakeBatchBase(FakeBase):
    def detect_batch(self, frames):
        results = []
        for _frame in frames:
            results.append(self.per_frame(self.calls))
            self.calls += 1
        return results


def test_moving_ball_detected_after_second_hit_and_not_first():
    detector = MotionBallDetector(FakeBase())
    frames = [with_ball(court_frame(), 300 + 45 * i, 400, 11) for i in range(5)]
    results = detector.detect_batch(frames)
    assert results[0] == []
    assert all(len(res) == 1 for res in results[1:])
    for res in results[1:]:
        det = res[0]
        assert det.label == "ball"
        assert 0.25 <= det.confidence <= 0.8


def test_detector_is_stateful_across_detect_batches_and_detect():
    detector = MotionBallDetector(FakeBase())
    first = detector.detect_batch([with_ball(court_frame(), 300, 400, 11)])
    assert first == [[]]
    second = detector.detect_batch([with_ball(court_frame(), 350, 400, 11)])
    assert len(second[0]) == 1
    third = detector.detect(with_ball(court_frame(), 400, 400, 11))
    assert len(third) == 1


def test_static_orange_object_never_emitted():
    detector = MotionBallDetector(FakeBase())
    frame = with_ball(court_frame(), 900, 700, 14)
    for _ in range(6):
        assert detector.detect(frame) == []


def test_jittering_static_object_is_not_emitted():
    detector = MotionBallDetector(FakeBase())
    results = [detector.detect(with_ball(court_frame(), 900 + (i % 2), 700, 12)) for i in range(5)]
    assert all(res == [] for res in results)


def test_fast_moving_ball_is_tracked():
    detector = MotionBallDetector(FakeBase())
    frames = [with_ball(court_frame(), 200 + 110 * i, 300, 12) for i in range(4)]
    results = detector.detect_batch(frames)
    assert results[0] == []
    assert all(len(res) == 1 for res in results[1:])


def test_smaller_resolution_ball_is_detected():
    detector = MotionBallDetector(FakeBase())
    width, height = 640, 360
    frames = [with_ball(court_frame(width, height), 100 + 25 * i, 150, 4) for i in range(4)]
    results = detector.detect_batch(frames)
    assert results[0] == []
    assert all(len(res) == 1 for res in results[1:])


def test_larger_resolution_ball_is_detected():
    detector = MotionBallDetector(FakeBase())
    width, height = 3840, 2160
    frames = [with_ball(court_frame(width, height), 900 + 90 * i, 800, 22) for i in range(4)]
    results = detector.detect_batch(frames)
    assert results[0] == []
    assert all(len(res) == 1 for res in results[1:])


def test_duplicate_overlapping_base_ball_keeps_only_base_ball():
    person = Detection(label="player", bbox=(100.0, 100.0, 200.0, 300.0), confidence=0.9)

    def base_ball_for(index):
        cx = 300 + 45 * index
        ball = Detection(label="ball", bbox=(cx - 20.0, 380.0, cx + 20.0, 420.0), confidence=0.6)
        return [person, ball]

    detector = MotionBallDetector(FakeBase(base_ball_for))
    frames = [with_ball(court_frame(), 300 + 45 * i, 400, 11) for i in range(3)]
    results = detector.detect_batch(frames)
    for index, res in enumerate(results):
        balls = [d for d in res if d.label == "ball"]
        players = [d for d in res if d.label == "player"]
        assert players == [person]
        assert balls == [base_ball_for(index)[1]]


def test_empty_frames_and_first_frame_have_no_motion_ball():
    person = Detection(label="player", bbox=(10.0, 20.0, 50.0, 90.0), confidence=0.8)
    detector = MotionBallDetector(FakeBase(lambda _index: [person]))
    assert detector.detect_batch([]) == []
    empty = np.zeros((0, 0, 3), dtype=np.uint8)
    assert detector.detect(empty) == [person]
    blank = detector.detect(court_frame())
    assert blank == [person]


def test_attributes_forward_to_base_detector():
    base = FakeBase(attrs={"device": "cuda:0", "model_name": "yolo11s.pt", "imgsz": 1920, "ball_conf": 0.08})
    detector = MotionBallDetector(base)
    assert detector.device == "cuda:0"
    assert detector.model_name == "yolo11s.pt"
    assert detector.imgsz == 1920
    assert detector.ball_conf == 0.08


def test_batch_base_is_used_and_preserves_other_detections():
    person = Detection(label="player", bbox=(500.0, 500.0, 560.0, 700.0), confidence=0.9)
    base = FakeBatchBase(lambda _index: [person])
    detector = MotionBallDetector(base)
    frames = [with_ball(court_frame(), 300 + 45 * i, 400, 11) for i in range(3)]
    results = detector.detect_batch(frames)
    assert results[0] == [person]
    assert all(person in res for res in results)
    assert all(any(d.label == "ball" for d in res) for res in results[1:])


def test_motion_scan_buffer_covers_only_upper_scan_region():
    detector = MotionBallDetector(FakeBase())
    width, height = 640, 360
    detector.detect(court_frame(width, height))
    # Moving pixels below the scan line cannot affect the diff or detections.
    for i in range(3):
        frame = court_frame(width, height)
        import cv2

        cv2.circle(frame, (100 + 20 * i, int(height * 0.8)), 8, ORANGE, -1)
        assert detector.detect(frame) == []


def test_scene_change_resets_tracks():
    detector = MotionBallDetector(FakeBase())
    small = [with_ball(court_frame(640, 360), 100 + 20 * i, 150, 4) for i in range(2)]
    assert detector.detect_batch(small)[1]
    # A different frame shape clears stale tracks, so the first new frame emits nothing.
    big = with_ball(court_frame(), 1000, 500, 12)
    assert detector.detect(big) == []


def test_slow_drifting_orange_object_is_rejected():
    detector = MotionBallDetector(FakeBase())
    # 2 px/frame at 1080p moves only 10 px total, below the per-frame motion gate.
    frames = [with_ball(court_frame(), 900 + 2 * i, 700, 12) for i in range(6)]
    assert detector.detect_batch(frames) == [[] for _ in frames]


def test_moving_elongated_or_large_orange_object_is_rejected():
    import cv2

    detector = MotionBallDetector(FakeBase())
    elongated = []
    large = []
    for i in range(4):
        bar_frame = court_frame()
        cv2.rectangle(bar_frame, (300 + 40 * i, 400), (340 + 40 * i, 412), ORANGE, -1)
        elongated.append(bar_frame)
        block_frame = court_frame()
        cv2.rectangle(block_frame, (300 + 40 * i, 400), (360 + 40 * i, 460), ORANGE, -1)
        large.append(block_frame)
    assert detector.detect_batch(elongated) == [[] for _ in elongated]
    detector2 = MotionBallDetector(FakeBase())
    assert detector2.detect_batch(large) == [[] for _ in large]


def test_static_orange_object_rejected_when_only_other_objects_move():
    import cv2

    detector = MotionBallDetector(FakeBase())
    results = []
    for i in range(4):
        frame = with_ball(court_frame(), 900, 700, 12)
        cv2.rectangle(frame, (1500 + 30 * i, 200), (1560 + 30 * i, 260), (255, 0, 0), -1)
        results.append(detector.detect(frame))
    assert results == [[] for _ in results]


def test_empty_frame_resets_previous_frame_and_tracks():
    detector = MotionBallDetector(FakeBase())
    assert detector.detect(with_ball(court_frame(), 300, 400, 11)) == []
    empty = np.zeros((0, 0, 3), dtype=np.uint8)
    assert detector.detect(empty) == []
    assert detector.detect(with_ball(court_frame(), 400, 400, 11)) == []


def test_small_dark_ball_in_far_roi_is_detected():
    import cv2

    def frame_at(x):
        frame = np.full((1080, 1920, 3), (200, 200, 200), dtype=np.uint8)
        cv2.circle(frame, (x, 110), 5, (60, 65, 70), -1)
        return frame

    detector = MotionBallDetector(FakeBase())
    frames = [frame_at(1200 + 25 * i) for i in range(4)]
    results = detector.detect_batch(frames)
    assert results[0] == []
    assert all(any(det.label == "ball" for det in res) for res in results[1:])


def test_ball_candidate_inside_player_box_is_ignored():
    person = Detection(label="player", bbox=(100.0, 300.0, 700.0, 650.0), confidence=0.9)
    detector = MotionBallDetector(FakeBase(lambda _index: [person]))
    frames = [with_ball(court_frame(), 200 + 35 * i, 400, 11) for i in range(5)]
    results = detector.detect_batch(frames)
    assert all(res == [person] for res in results)


def test_opencv_threads_are_capped_for_motion_detection(monkeypatch):
    import cv2

    import hoopstats.pipeline.ball as ball

    calls = []
    monkeypatch.setattr(ball.cv2, "getNumThreads", lambda: 16)
    monkeypatch.setattr(ball.cv2, "setNumThreads", calls.append)
    ball._limit_opencv_threads()
    assert calls == [4]
    calls.clear()
    monkeypatch.setattr(ball.cv2, "getNumThreads", lambda: 2)
    ball._limit_opencv_threads()
    assert calls == []
    monkeypatch.undo()
    assert cv2.getNumThreads() <= 4
