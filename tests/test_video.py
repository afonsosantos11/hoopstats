import shutil
import subprocess
import threading
import time

import numpy as np
import pytest

from hoopstats.errors import Invalid
from hoopstats.pipeline import video

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg required"
)


def _make_video(path, *, frames=30, fps=10, width=160, height=120):
    import cv2

    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (width, height))
    assert writer.isOpened()
    for i in range(frames):
        frame = np.zeros((height, width, 3), np.uint8)
        frame[:, :] = (i * 8 % 256, 80, 160)
        writer.write(frame)
    writer.release()
    return path


@pytest.fixture
def clip(tmp_path):
    return _make_video(tmp_path / "clip.avi")


def test_probe_video(clip):
    info = video.probe_video(clip)
    assert info.width == 160 and info.height == 120
    assert info.fps == pytest.approx(10.0, abs=1e-3)
    assert info.duration_s == pytest.approx(3.0, abs=0.15)


def test_probe_rejects_bad_inputs(clip, tmp_path):
    with pytest.raises(Invalid):
        video.probe_video(tmp_path / "missing.avi")
    junk = tmp_path / "junk.avi"
    junk.write_bytes(b"not a video")
    with pytest.raises(Invalid):
        video.probe_video(junk)


def test_extract_frame(clip):
    frame = video.extract_frame(clip, 0.0, 160, 120)
    assert frame.shape == (120, 160, 3) and frame.dtype == np.uint8
    assert int(frame[60, 80, 2]) > int(frame[60, 80, 0])
    later = video.extract_frame(clip, 1.5, 160, 120)
    assert abs(int(later[:, :, 0].mean()) - int(frame[:, :, 0].mean())) > 15
    with pytest.raises(Invalid):
        video.extract_frame(clip, 50.0, 160, 120)


def test_iter_frames_sampling_and_limit(clip):
    got = list(video.iter_frames(clip, 5.0, 160, 120))
    assert [i for i, _, _ in got] == list(range(15))
    assert got[1][1] == pytest.approx(0.2) and got[-1][1] == pytest.approx(2.8)
    assert got[0][2].shape == (120, 160, 3)
    assert len(list(video.iter_frames(clip, 5.0, 160, 120, max_frames=3))) == 3


def test_iter_frames_yields_writable_independent_frames(clip):
    got = list(video.iter_frames(clip, 5.0, 160, 120, max_frames=2))
    first, second = got[0][2], got[1][2]
    assert first.flags.writeable and second.flags.writeable
    first[:, :] = 0
    assert second.sum() > 0


def test_iter_frames_prefetch_matches_sequential_and_supports_limits(clip):
    expected = [(idx, t, frame.copy()) for idx, t, frame in video.iter_frames(clip, 5.0, 160, 120)]
    got = []
    for idx, t, frame in video.iter_frames(clip, 5.0, 160, 120, prefetch=3, buffer_pool=6):
        got.append((idx, t, frame.copy()))
    assert [i for i, _, _ in got] == [i for i, _, _ in expected]
    assert [t for _, t, _ in got] == pytest.approx([t for _, t, _ in expected])
    for (_, _, actual), (_, _, want) in zip(got, expected, strict=True):
        assert np.array_equal(actual, want)

    limited = []
    for idx, t, frame in video.iter_frames(clip, 5.0, 160, 120, max_frames=4, prefetch=2):
        limited.append((idx, t, frame.copy()))
    assert [i for i, _, _ in limited] == [0, 1, 2, 3]
    assert list(video.iter_frames(clip, 5.0, 160, 120, max_frames=0, prefetch=2)) == []

    for start, max_frames in ((6, 100), (13, None), (len(expected) + 5, None)):
        expected_tail = [(idx, t, frame.copy()) for idx, t, frame in expected[start:]]
        if max_frames is not None:
            expected_tail = expected_tail[:max_frames]
        got_tail = []
        for idx, t, frame in video.iter_frames(
            clip, 5.0, 160, 120, start_frame=start, max_frames=max_frames, prefetch=2, buffer_pool=3
        ):
            got_tail.append((idx, t, frame.copy()))
        assert [i for i, _, _ in got_tail] == [i for i, _, _ in expected_tail]
        assert [t for _, t, _ in got_tail] == pytest.approx([t for _, t, _ in expected_tail])
        for (_, _, actual), (_, _, want) in zip(got_tail, expected_tail, strict=True):
            assert np.array_equal(actual, want)

    with pytest.raises(Invalid):
        next(video.iter_frames(clip, 5.0, 160, 120, prefetch=-1))
    for bad in (True, 1.5, "2"):
        with pytest.raises(Invalid):
            next(video.iter_frames(clip, 5.0, 160, 120, prefetch=bad))


def test_iter_frames_prefetch_early_close_does_not_wait_for_ffmpeg(clip):
    started = time.monotonic()
    frames = video.iter_frames(clip, 5.0, 160, 120, prefetch=4)
    next(frames)
    frames.close()
    assert time.monotonic() - started < 5.0


def test_iter_frames_early_close_does_not_wait_for_ffmpeg(clip):
    started = time.monotonic()
    frames = video.iter_frames(clip, 5.0, 160, 120)
    next(frames)
    frames.close()
    assert time.monotonic() - started < 5.0


class _EOFStream:
    def readinto(self, view):
        return 0

    def close(self):
        pass


class _FakeProc:
    def __init__(self, stream, returncode):
        self.stdout = stream
        self.returncode = returncode

    def wait(self, timeout=None):
        return self.returncode

    def poll(self):
        return self.returncode

    def terminate(self):
        pass

    def kill(self):
        pass


def test_iter_prefetched_frames_raises_on_nonzero_exit():
    proc = _FakeProc(_EOFStream(), returncode=1)
    with pytest.raises(Invalid, match="video command failed"):
        list(
            video._iter_prefetched_frames(
                proc,
                fps=10.0,
                width=8,
                height=6,
                frame_size=8 * 6 * 3,
                max_frames=None,
                start_frame=0,
                buffer_pool=4,
                prefetch=2,
            )
        )


class _ExplodingStream:
    def readinto(self, view):
        raise RuntimeError("stream failed")

    def close(self):
        raise OSError("already closed")


class _StubbornProc:
    def __init__(self, stream):
        self.stdout = stream
        self.returncode = None

    def wait(self, timeout=None):
        if self.returncode is None:
            raise subprocess.TimeoutExpired("ffmpeg", timeout)
        return self.returncode

    def poll(self):
        return self.returncode

    def terminate(self):
        pass

    def kill(self):
        self.returncode = -9


def test_iter_prefetched_frames_propagates_producer_errors_and_cleans_up():
    proc = _StubbornProc(_ExplodingStream())
    with pytest.raises(RuntimeError, match="stream failed"):
        list(
            video._iter_prefetched_frames(
                proc,
                fps=10.0,
                width=8,
                height=6,
                frame_size=8 * 6 * 3,
                max_frames=None,
                start_frame=0,
                buffer_pool=4,
                prefetch=2,
            )
        )
    assert proc.returncode == -9


class _FrameStream:
    def __init__(self, frames):
        self._frames = frames
        self._index = 0

    def readinto(self, view):
        if self._index >= len(self._frames):
            return 0
        data = self._frames[self._index]
        self._index += 1
        view[: len(data)] = data
        return len(data)

    def close(self):
        pass


class _DoneProc:
    def __init__(self, stream):
        self.stdout = stream
        self.returncode = 0

    def wait(self, timeout=None):
        return self.returncode

    def poll(self):
        return self.returncode

    def terminate(self):
        pass

    def kill(self):
        pass


@pytest.mark.parametrize(("buffer_pool", "prefetch", "later"), [(6, 3, 2), (8, 2, 5)])
def test_iter_prefetched_frames_retains_frames_for_documented_prefetch_window(buffer_pool, prefetch, later):
    frame_size = 8 * 6 * 3
    data = [bytes([index]) * frame_size for index in range(10)]
    proc = _DoneProc(_FrameStream(data))
    frames = video._iter_prefetched_frames(
        proc,
        fps=10.0,
        width=8,
        height=6,
        frame_size=frame_size,
        max_frames=None,
        start_frame=0,
        buffer_pool=buffer_pool,
        prefetch=prefetch,
    )
    first_idx, _, first = next(frames)
    expected = first.copy()
    seen = [next(frames)[0] for _ in range(later)]
    assert first_idx == 0 and seen == list(range(1, later + 1))
    assert np.array_equal(first, expected)
    frames.close()


class _BlockingStream:
    def __init__(self, first_frame):
        self._first = first_frame
        self._first_pending = True
        self.blocked = threading.Event()
        self.release = threading.Event()
        self.terminated = threading.Event()

    def readinto(self, view):
        if self._first_pending:
            self._first_pending = False
            view[: len(self._first)] = self._first
            return len(self._first)
        self.blocked.set()
        self.release.wait(timeout=5)
        return 0

    def close(self):
        assert self.terminated.is_set(), "stream closed before process termination"


class _BlockingProc:
    def __init__(self, stream):
        self.stdout = stream
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.returncode is None:
            raise subprocess.TimeoutExpired("ffmpeg", timeout)
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.stdout.terminated.set()
        self.stdout.release.set()
        self.returncode = -15

    def kill(self):
        self.terminate()


def test_iter_prefetched_frames_terminates_process_before_closing_stream():
    frame_size = 8 * 6 * 3
    stream = _BlockingStream(bytes(frame_size))
    proc = _BlockingProc(stream)
    frames = video._iter_prefetched_frames(
        proc,
        fps=10.0,
        width=8,
        height=6,
        frame_size=frame_size,
        max_frames=None,
        start_frame=0,
        buffer_pool=4,
        prefetch=2,
    )
    first_idx, _, _ = next(frames)
    assert first_idx == 0
    assert stream.blocked.wait(timeout=2)
    frames.close()
    assert proc.terminated


class _TrackedStream:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class _RunningProc:
    def __init__(self, stream):
        self.stdout = stream
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def kill(self):
        self.terminate()


class _StartFailThread:
    def start(self):
        raise RuntimeError("cannot start producer")

    def is_alive(self):
        return False


def test_iter_prefetched_frames_setup_failure_cleans_up_process(monkeypatch):
    stream = _TrackedStream()
    proc = _RunningProc(stream)
    monkeypatch.setattr(video.threading, "Thread", lambda *args, **kwargs: _StartFailThread())
    with pytest.raises(RuntimeError, match="cannot start producer"):
        list(
            video._iter_prefetched_frames(
                proc,
                fps=10.0,
                width=8,
                height=6,
                frame_size=8 * 6 * 3,
                max_frames=None,
                start_frame=0,
                buffer_pool=4,
                prefetch=2,
            )
        )
    assert proc.terminated and stream.closed


def _make_rate_video(path, rate, duration, *, output_ts_offset=None):
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size=80x60:rate={rate}:duration={duration}",
        "-c:v",
        "mpeg4",
        "-q:v",
        "2",
    ]
    if output_ts_offset is not None:
        cmd += ["-output_ts_offset", str(output_ts_offset)]
    subprocess.run([*cmd, str(path)], check=True)
    return path


@pytest.mark.parametrize(("rate", "duration"), [("30", "4"), ("30000/1001", "2.5")])
def test_iter_frames_start_frame_matches_sequential(tmp_path, rate, duration):
    clip = _make_rate_video(tmp_path / "rate.avi", rate, duration)
    full = list(video.iter_frames(clip, 10.0, 80, 60))
    assert len(full) > 10
    starts = [0, 1, 2, 5, len(full) // 2, len(full) - 1, len(full)]
    for start in starts:
        got = list(video.iter_frames(clip, 10.0, 80, 60, start_frame=start))
        expected = full[start:]
        assert [idx for idx, _, _ in got] == list(range(start, len(full)))
        assert [t for _, t, _ in got] == pytest.approx([idx / 10.0 for idx in range(start, len(full))])
        for (_, _, frame), (_, _, expected_frame) in zip(got, expected, strict=True):
            assert np.array_equal(frame, expected_frame)
    limited = list(video.iter_frames(clip, 10.0, 80, 60, start_frame=7, max_frames=3))
    assert [idx for idx, _, _ in limited] == [7, 8, 9]
    for (_, _, frame), (_, _, expected_frame) in zip(limited, full[7:10], strict=True):
        assert np.array_equal(frame, expected_frame)
    assert list(video.iter_frames(clip, 10.0, 80, 60, start_frame=7, max_frames=0)) == []
    assert list(video.iter_frames(clip, 10.0, 80, 60, start_frame=len(full) + 50)) == []


def test_iter_frames_low_source_fps_preroll_covers_boundary(tmp_path):
    clip = _make_rate_video(tmp_path / "slow.avi", "1/3", "20")
    full = list(video.iter_frames(clip, 10.0, 80, 60))
    assert len(full) > 205
    # These target offsets follow low-fps source frames by more than the old fixed 1s preroll.
    for start in (25, 55, 85, 115, 145, 175, 205):
        idx, t, frame = next(video.iter_frames(clip, 10.0, 80, 60, start_frame=start))
        assert idx == start and t == pytest.approx(start / 10.0)
        assert np.array_equal(frame, full[start][2])


@pytest.mark.parametrize("target_fps", [29.97])
def test_iter_frames_fractional_target_fps_matches_sequential(tmp_path, target_fps):
    clip = _make_rate_video(tmp_path / "fractional.avi", "30", "4")
    full = list(video.iter_frames(clip, target_fps, 80, 60))
    assert len(full) > 10
    for start in (0, 1, 5, len(full) // 2, len(full) - 1):
        got = list(video.iter_frames(clip, target_fps, 80, 60, start_frame=start))
        assert [idx for idx, _, _ in got] == list(range(start, len(full)))
        assert [t for _, t, _ in got] == pytest.approx([idx / target_fps for idx in range(start, len(full))])
        for (_, _, frame), (_, _, expected_frame) in zip(got, full[start:], strict=True):
            assert np.array_equal(frame, expected_frame)


def test_iter_frames_start_frame_handles_nonzero_start_time(tmp_path):
    clip = _make_rate_video(tmp_path / "shifted.mp4", "30", "4", output_ts_offset=10)
    full = list(video.iter_frames(clip, 10.0, 80, 60))
    assert len(full) > 10
    for start in (0, 1, 5, len(full) // 2, len(full) - 1):
        got = list(video.iter_frames(clip, 10.0, 80, 60, start_frame=start))
        assert [idx for idx, _, _ in got] == list(range(start, len(full)))
        for (_, _, frame), (_, _, expected_frame) in zip(got, full[start:], strict=True):
            assert np.array_equal(frame, expected_frame)


def test_iter_frames_rejects_bad_start_frame(clip):
    for bad in (-1, True, False, 1.5, "2"):
        with pytest.raises(Invalid):
            next(video.iter_frames(clip, 5.0, 160, 120, start_frame=bad))
    for bad_fps in (0, -1, float("nan"), float("inf"), True, "10"):
        with pytest.raises(Invalid):
            next(video.iter_frames(clip, 5.0, 160, 120, start_frame=1, source_fps=bad_fps))


def test_iter_frames_offset_early_close_does_not_wait_for_ffmpeg(clip):
    started = time.monotonic()
    frames = video.iter_frames(clip, 5.0, 160, 120, start_frame=10)
    idx, t, _ = next(frames)
    assert idx == 10 and t == pytest.approx(2.0)
    frames.close()
    assert time.monotonic() - started < 5.0


def test_missing_binary(monkeypatch, clip):
    monkeypatch.setenv("PATH", "")
    with pytest.raises(Invalid):
        video.probe_video(clip)
    with pytest.raises(Invalid):
        video.extract_frame(clip, 0.0, 160, 120)
    with pytest.raises(Invalid):
        video.extract_frames(clip, [0.0], 160, 120)
    with pytest.raises(Invalid):
        next(video.iter_frames(clip, 5.0, 160, 120))


def test_extract_frames_matches_single_frame_extraction(clip):
    frames = video.extract_frames(clip, [0.0, 1.5], 160, 120)
    assert len(frames) == 2
    for frame, t in zip(frames, [0.0, 1.5], strict=True):
        assert (frame == video.extract_frame(clip, t, 160, 120)).all()
    assert video.extract_frames(clip, [], 160, 120) == []
    with pytest.raises(Invalid):
        video.extract_frames(clip, [-1.0], 160, 120)
