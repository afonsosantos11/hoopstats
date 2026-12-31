import json
import math
import queue
import subprocess
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from hoopstats.errors import Invalid


@dataclass(frozen=True)
class VideoInfo:
    duration_s: float
    fps: float
    width: int
    height: int


def _run(cmd: list[str], *, text: bool = False):
    try:
        result = subprocess.run(cmd, capture_output=True, text=text)
    except FileNotFoundError:
        raise Invalid("ffmpeg/ffprobe not found on PATH") from None
    if result.returncode != 0:
        stderr = result.stderr if text else result.stderr.decode(errors="replace")
        raise Invalid(f"video command failed: {stderr.strip()[:300]}")
    return result.stdout


def probe_video(path: Path) -> VideoInfo:
    path = Path(path)
    if not path.is_file():
        raise Invalid("video file not found")
    output = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,avg_frame_rate,duration:stream_side_data=rotation:format=duration",
            "-of",
            "json",
            str(path),
        ],
        text=True,
    )
    try:
        meta = json.loads(output)
        stream = meta["streams"][0]
        width = int(stream["width"])
        height = int(stream["height"])
        rotation = 0.0
        for side_data in stream.get("side_data_list") or ():
            if isinstance(side_data, dict) and side_data.get("rotation") is not None:
                rotation = float(side_data["rotation"])
        if round(abs(rotation)) % 180 == 90:
            width, height = height, width
        num, den = (int(part) for part in str(stream["avg_frame_rate"]).split("/"))
        if den == 0:
            raise ValueError("zero frame rate denominator")
        fps = num / den
        duration_raw = (meta.get("format") or {}).get("duration")
        if duration_raw in (None, "N/A"):
            duration_raw = stream.get("duration")
        duration_s = float(duration_raw)
    except (json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError, ZeroDivisionError):
        raise Invalid("could not read video metadata") from None
    if not (
        width > 0 and height > 0 and math.isfinite(fps) and fps > 0 and math.isfinite(duration_s) and duration_s > 0
    ):
        raise Invalid("could not read video metadata")
    return VideoInfo(duration_s=duration_s, fps=fps, width=width, height=height)


def extract_frame(path: Path, at_s: float, width: int, height: int) -> np.ndarray:
    if not math.isfinite(at_s) or at_s < 0:
        raise Invalid("frame time must be a finite non-negative number")
    output = _run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            str(float(at_s)),
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-",
        ]
    )
    frame_size = width * height * 3
    if len(output) != frame_size:
        raise Invalid("could not extract frame")
    return np.frombuffer(output, np.uint8).reshape(height, width, 3).copy()


def extract_frames(path: Path, times: list[float], width: int, height: int) -> list[np.ndarray]:
    for at_s in times:
        if not math.isfinite(at_s) or at_s < 0:
            raise Invalid("frame time must be a finite non-negative number")
    if not times:
        return []
    inputs: list[str] = []
    labels: list[str] = []
    for index, at_s in enumerate(times):
        inputs.extend(["-ss", str(float(at_s)), "-i", str(path)])
        labels.append(f"[{index}:v]trim=end_frame=1,setpts=PTS-STARTPTS[v{index}]")
    graph = ";".join(labels) + ";" + "".join(f"[v{i}]" for i in range(len(times)))
    graph += f"concat=n={len(times)}:v=1:a=0,format=bgr24[out]"
    output = _run(
        [
            "ffmpeg",
            "-v",
            "error",
            *inputs,
            "-filter_complex",
            graph,
            "-map",
            "[out]",
            "-frames:v",
            str(len(times)),
            "-fps_mode",
            "passthrough",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-",
        ]
    )
    frame_size = width * height * 3
    if len(output) != frame_size * len(times):
        raise Invalid("could not extract frames")
    return [
        np.frombuffer(output[i * frame_size : (i + 1) * frame_size], np.uint8).reshape(height, width, 3).copy()
        for i in range(len(times))
    ]


def _read_frame(stream, buf: bytearray) -> bool:
    view = memoryview(buf)
    pos = 0
    while pos < len(buf):
        read = stream.readinto(view[pos:])
        if not read:
            return False
        pos += read
    return True


_SEEK_PREROLL_S = 1.0
_SEEK_PREROLL_FRAMES = 2.0


def _iter_prefetched_frames(
    proc: subprocess.Popen,
    *,
    fps: float,
    width: int,
    height: int,
    frame_size: int,
    max_frames: int | None,
    start_frame: int,
    buffer_pool: int,
    prefetch: int,
) -> Iterator[tuple[int, float, np.ndarray]]:
    assert proc.stdout is not None
    stream = proc.stdout
    stop = threading.Event()
    thread: threading.Thread | None = None
    try:
        # Two batches of buffers: one held by the consumer while the producer fills the next.
        ring_size = max(buffer_pool, prefetch * 2)
        buffers = [bytearray(frame_size) for _ in range(ring_size)]
        slots = threading.Semaphore(prefetch)
        items: queue.Queue = queue.Queue(maxsize=prefetch)

        def put(item) -> bool:
            while not stop.is_set():
                try:
                    items.put(item, timeout=0.1)
                    return True
                except queue.Full:
                    continue
            return False

        def producer() -> None:
            idx = start_frame
            produced = 0
            write_pos = 0
            acquired = False
            try:
                while not stop.is_set():
                    if max_frames is not None and produced >= max_frames:
                        put(("limit",))
                        return
                    if not slots.acquire(timeout=0.1):
                        continue
                    acquired = True
                    if stop.is_set():
                        slots.release()
                        acquired = False
                        return
                    buf = buffers[write_pos]
                    if not _read_frame(stream, buf):
                        slots.release()
                        acquired = False
                        put(("eof",))
                        return
                    frame = np.frombuffer(buf, np.uint8).reshape(height, width, 3)
                    if not put(("frame", idx, idx / fps, frame)):
                        slots.release()
                        acquired = False
                        return
                    acquired = False
                    write_pos = (write_pos + 1) % ring_size
                    idx += 1
                    produced += 1
            except BaseException as exc:
                if acquired:
                    slots.release()
                if not stop.is_set():
                    put(("error", exc))

        thread = threading.Thread(target=producer, name="hoopstats-video-prefetch", daemon=True)
        thread.start()
        while True:
            kind, *rest = items.get()
            if kind == "frame":
                slots.release()
                yield rest[0], rest[1], rest[2]
            elif kind == "eof":
                proc.wait()
                if proc.returncode != 0:
                    raise Invalid("video command failed")
                break
            elif kind == "limit":
                break
            else:
                raise rest[0]
    finally:
        stop.set()
        if thread is not None and thread.is_alive():
            if proc.poll() is None:
                proc.terminate()
            thread.join(timeout=2)
            if thread.is_alive():
                if proc.poll() is None:
                    proc.kill()
                thread.join(timeout=1)
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        try:
            stream.close()
        except OSError:
            pass


def iter_frames(
    path: Path,
    fps: float,
    width: int,
    height: int,
    *,
    max_frames: int | None = None,
    start_frame: int = 0,
    source_fps: float | None = None,
    buffer_pool: int = 0,
    prefetch: int = 0,
) -> Iterator[tuple[int, float, np.ndarray]]:
    """Yield sampled BGR frames.

    With ``buffer_pool > 0`` or ``prefetch > 0`` yielded frames are views into
    reused bytearrays. Without prefetch, callers must consume each frame before
    requesting more than ``buffer_pool`` later frames (or copy it). With
    prefetch, the producer can be up to ``prefetch`` frames ahead in a
    ``max(buffer_pool, 2 * prefetch)`` ring, so a frame may be overwritten once
    ``max(buffer_pool, 2 * prefetch) - prefetch`` later frames are requested
    (for a ``2 * prefetch`` ring, after ``prefetch`` later frames); copy any
    frame retained across batches.
    """
    if not math.isfinite(fps) or fps <= 0:
        raise Invalid("fps must be a finite positive number")
    if isinstance(start_frame, bool) or not isinstance(start_frame, int) or start_frame < 0:
        raise Invalid("start_frame must be a non-negative integer")
    if isinstance(buffer_pool, bool) or not isinstance(buffer_pool, int) or buffer_pool < 0:
        raise Invalid("buffer_pool must be a non-negative integer")
    if isinstance(prefetch, bool) or not isinstance(prefetch, int) or prefetch < 0:
        raise Invalid("prefetch must be a non-negative integer")
    if source_fps is not None and (
        isinstance(source_fps, bool)
        or not isinstance(source_fps, (int, float))
        or not math.isfinite(source_fps)
        or source_fps <= 0
    ):
        raise Invalid("source_fps must be a finite positive number")
    cmd = ["ffmpeg", "-v", "error"]
    if start_frame:
        if source_fps is None:
            source_fps = probe_video(path).fps
        # The fps filter can pick a source frame up to one source interval before the target grid;
        # two source intervals of preroll include it for arbitrarily low source frame rates.
        preroll_s = max(_SEEK_PREROLL_S, _SEEK_PREROLL_FRAMES / source_fps)
        seek_s = max(0.0, start_frame / fps - preroll_s)
        if seek_s > 0:
            # Keep absolute timestamps so the fps sampling grid matches a full decode from frame 0.
            cmd += ["-ss", f"{seek_s:.6f}", "-copyts", "-start_at_zero"]
        # Quarter-frame threshold avoids timebase rounding dropping or keeping the boundary frame.
        trim_start = (start_frame - 0.25) / fps
        video_filter = f"fps={fps},trim=start={trim_start:.9f},setpts=PTS-STARTPTS"
    else:
        video_filter = f"fps={fps}"
    cmd += [
        "-i",
        str(path),
        "-vf",
        video_filter,
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-",
    ]
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        raise Invalid("ffmpeg/ffprobe not found on PATH") from None
    assert proc.stdout is not None
    frame_size = width * height * 3
    if prefetch:
        yield from _iter_prefetched_frames(
            proc,
            fps=fps,
            width=width,
            height=height,
            frame_size=frame_size,
            max_frames=max_frames,
            start_frame=start_frame,
            buffer_pool=buffer_pool,
            prefetch=prefetch,
        )
        return
    buffers = [bytearray(frame_size) for _ in range(buffer_pool)] if buffer_pool else None
    idx = start_frame
    yielded = 0
    reached_limit = False
    try:
        while max_frames is None or yielded < max_frames:
            buf = buffers[yielded % buffer_pool] if buffers is not None else bytearray(frame_size)
            if not _read_frame(proc.stdout, buf):
                break
            frame = np.frombuffer(buf, np.uint8).reshape(height, width, 3)
            yield idx, idx / fps, frame
            idx += 1
            yielded += 1
        else:
            reached_limit = True
        if not reached_limit:
            proc.wait()
            if proc.returncode != 0:
                raise Invalid("video command failed")
    finally:
        if proc.poll() is None:
            # Unblock ffmpeg if it is still writing frames into the pipe, then stop it promptly.
            proc.stdout.close()
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        proc.stdout.close()
