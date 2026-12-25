import shutil
import subprocess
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
    early = video.extract_frame(clip, 0.0, 160, 120)
    later = video.extract_frame(clip, 1.5, 160, 120)
    assert abs(int(later[:, :, 0].mean()) - int(early[:, :, 0].mean())) > 15
    with pytest.raises(Invalid):
        video.extract_frame(clip, 50.0, 160, 120)


def test_iter_frames_sampling_and_limit(clip):
    got = list(video.iter_frames(clip, 5.0, 160, 120))
    assert [i for i, _, _ in got] == list(range(15))
    assert got[1][1] == pytest.approx(0.2) and got[-1][1] == pytest.approx(2.8)
    again = video.iter_frames(clip, 5.0, 160, 120)
    assert len(list(again)) == 15
    assert len(list(video.iter_frames(clip, 5.0, 160, 120, max_frames=3))) == 3
    first = [f for _, _, f in video.iter_frames(clip, 5.0, 160, 120, max_frames=1)][0]
    assert first.shape == (120, 160, 3)


def test_iter_frames_yields_writable_independent_frames(clip):
    got = list(video.iter_frames(clip, 5.0, 160, 120, max_frames=2))
    first, second = got[0][2], got[1][2]
    assert first.flags.writeable and second.flags.writeable
    first[:, :] = 0
    assert second.sum() > 0


def test_iter_frames_early_close_does_not_wait_for_ffmpeg(clip):
    started = time.monotonic()
    frames = video.iter_frames(clip, 5.0, 160, 120)
    next(frames)
    frames.close()
    assert time.monotonic() - started < 1.0


@pytest.mark.parametrize(("rate", "duration"), [("30", "4"), ("60000/1001", "2.5")])
def test_iter_frames_start_frame_matches_sequential(tmp_path, rate, duration):
    clip = tmp_path / "rate.avi"
    subprocess.run(
        [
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
            str(clip),
        ],
        check=True,
    )
    full = list(video.iter_frames(clip, 10.0, 80, 60))
    assert len(full) > 10
    starts = [0, 1, 2, 5, len(full) // 2, len(full) - 1, len(full)]
    for start in starts:
        got = list(video.iter_frames(clip, 10.0, 80, 60, start_frame=start))
        expected = full[start:]
        assert [idx for idx, _, _ in got] == list(range(start, len(full)))
        assert [t for _, t, _ in got] == pytest.approx([idx / 10.0 for idx in range(start, len(full))])
        assert len(got) == len(expected)
        for (_, _, frame), (_, _, expected_frame) in zip(got, expected, strict=True):
            assert np.array_equal(frame, expected_frame)
    limited = list(video.iter_frames(clip, 10.0, 80, 60, start_frame=7, max_frames=3))
    assert [idx for idx, _, _ in limited] == [7, 8, 9]
    for (_, _, frame), (_, _, expected_frame) in zip(limited, full[7:10], strict=True):
        assert np.array_equal(frame, expected_frame)
    assert list(video.iter_frames(clip, 10.0, 80, 60, start_frame=7, max_frames=0)) == []
    assert list(video.iter_frames(clip, 10.0, 80, 60, start_frame=len(full) + 50)) == []


def test_iter_frames_rejects_bad_start_frame(clip):
    for bad in (-1, True, False, 1.5, "2"):
        with pytest.raises(Invalid):
            next(video.iter_frames(clip, 5.0, 160, 120, start_frame=bad))


def test_iter_frames_offset_early_close_does_not_wait_for_ffmpeg(clip):
    started = time.monotonic()
    frames = video.iter_frames(clip, 5.0, 160, 120, start_frame=10)
    idx, t, _ = next(frames)
    assert idx == 10 and t == pytest.approx(2.0)
    frames.close()
    assert time.monotonic() - started < 1.0


def test_missing_binary(monkeypatch, clip):
    monkeypatch.setenv("PATH", "")
    with pytest.raises(Invalid):
        video.probe_video(clip)
    with pytest.raises(Invalid):
        video.extract_frame(clip, 0.0, 160, 120)


def test_extract_frames_matches_single_frame_extraction(clip):
    frames = video.extract_frames(clip, [0.0, 1.5], 160, 120)
    assert len(frames) == 2
    for frame, t in zip(frames, [0.0, 1.5], strict=True):
        assert (frame == video.extract_frame(clip, t, 160, 120)).all()
    assert video.extract_frames(clip, [], 160, 120) == []
    with pytest.raises(Invalid):
        video.extract_frames(clip, [-1.0], 160, 120)
