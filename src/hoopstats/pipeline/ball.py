"""Motion + colour basketball candidates that augment a base detector."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from hoopstats.pipeline.detect import Detection

MOTION_DETECTOR_VERSION = "2"
_REFERENCE_AREA = 1920.0 * 1080.0
# Oversubscribing OpenCV's thread pool hurts these small-mask operations on many-core hosts.
_OPENCV_MAX_THREADS = 4


def _limit_opencv_threads() -> None:
    if cv2.getNumThreads() > _OPENCV_MAX_THREADS:
        cv2.setNumThreads(_OPENCV_MAX_THREADS)


# Orange/brown basketball in OpenCV HSV (hue 0..179). Wood, skin and clothing
# may also match; the temporal filter rejects them unless they move.
_HSV_LOWER = np.array([5, 70, 50], dtype=np.uint8)
_HSV_UPPER = np.array([36, 255, 255], dtype=np.uint8)
_MIN_AREA = 20.0
_MAX_AREA = 800.0
_MAX_DIM = 40.0
_MIN_ASPECT = 0.55
_MAX_ASPECT = 1.9
_MIN_FILL = 0.4
_MIN_CIRCULARITY = 0.4
_MOTION_DIFF = 15
_MIN_MOTION_FRACTION = 0.3
_MIN_MEAN_DIFF = 10.0
# Shots stay above the foreground benches; scanning the lower frame only adds noise.
_SCAN_FRACTION = 0.55
# The far-side ball is tiny and desaturated, so also track small dark blobs there.
_DARK_MIN_V = 10
_DARK_MAX_V = 125
_DARK_ORANGE_SAT = 130
_DARK_ORANGE_MAX_HUE = 25
_DARK_MIN_AREA = 5.0
_DARK_MAX_AREA = 300.0
_DARK_MAX_DIM = 18.0
_DARK_MIN_FILL = 0.45
_DARK_MIN_CIRCULARITY = 0.5
_DARK_MIN_MOTION_FRACTION = 0.25
_DARK_MIN_MEAN_DIFF = 8.0
_DARK_ROI_X0 = 0.42
_DARK_ROI_Y1 = 0.38
_MIN_HITS = 2
_MAX_MISSES = 2
_BASE_GATE = 60.0
_MIN_STEP = 5.0
_MIN_SPEED = 6.0
_MIN_DISPLACEMENT = 6.0
_DARK_MIN_STEP = 4.0
_DARK_MIN_SPEED = 7.0
_DARK_MIN_DISPLACEMENT = 10.0
_IOU_MATCH = 0.1
_CONF_BASE = 0.35
_CONF_STEP = 0.1
_CONF_MAX = 0.8
_KERNEL = np.ones((3, 3), dtype=np.uint8)


@dataclass
class _Candidate:
    center: tuple[float, float]
    bbox: tuple[float, float, float, float]
    source: str = "orange"


@dataclass
class _Track:
    center: tuple[float, float]
    origin: tuple[float, float]
    bbox: tuple[float, float, float, float]
    velocity: tuple[float, float] = (0.0, 0.0)
    hits: int = 1
    misses: int = 0
    max_displacement: float = 0.0
    last_step: float = 0.0
    source: str = "orange"


def _iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    x0 = max(a[0], b[0])
    y0 = max(a[1], b[1])
    x1 = min(a[2], b[2])
    y1 = min(a[3], b[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0.0 else 0.0


class MotionBallDetector:
    """Wrap a base Detector and add moving orange-ball candidates.

    State persists across sequential ``detect``/``detect_batch`` calls so a
    candidate must be seen for at least two frames and move before it is
    emitted. All other base detections pass through unchanged.
    """

    def __init__(self, base) -> None:
        _limit_opencv_threads()
        self._base = base
        self._tracks: list[_Track] = []
        self._frame_shape: tuple[int, ...] | None = None
        self._prev_gray: np.ndarray | None = None

    def __getattr__(self, name: str):
        return getattr(self._base, name)

    def detect(self, frame_bgr: np.ndarray) -> list[Detection]:
        base_detections = list(self._base.detect(frame_bgr))
        return self._merge(base_detections, self._motion_detections(frame_bgr, base_detections))

    def detect_batch(self, frames: Sequence[np.ndarray]) -> list[list[Detection]]:
        if not frames:
            return []
        batch = getattr(self._base, "detect_batch", None)
        if callable(batch):
            base_batch = list(batch(frames))
            if len(base_batch) != len(frames):
                base_batch = [list(self._base.detect(frame)) for frame in frames]
        else:
            base_batch = [list(self._base.detect(frame)) for frame in frames]
        return [
            self._merge(list(base), self._motion_detections(frame, base))
            for base, frame in zip(base_batch, frames, strict=True)
        ]

    def _merge(self, base: list[Detection], motion: list[Detection]) -> list[Detection]:
        base_balls = [d for d in base if d.label == "ball"]
        merged = list(base)
        for candidate in motion:
            if any(self._overlaps_ball(candidate.bbox, ball.bbox) for ball in base_balls):
                continue
            merged.append(candidate)
        return merged

    @staticmethod
    def _overlaps_ball(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
        if _iou(a, b) >= _IOU_MATCH:
            return True
        ac = ((a[0] + a[2]) / 2.0, (a[1] + a[3]) / 2.0)
        bc = ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)
        dist = math.hypot(ac[0] - bc[0], ac[1] - bc[1])
        radius = max(a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1]) / 2.0
        return dist <= max(1.0, radius)

    def _motion_detections(self, frame_bgr: np.ndarray, base_detections: Sequence[Detection] = ()) -> list[Detection]:
        if frame_bgr is None or frame_bgr.size == 0 or frame_bgr.ndim != 3 or frame_bgr.shape[2] < 3:
            self._prev_gray = None
            self._tracks.clear()
            return []
        shape = tuple(frame_bgr.shape)
        if self._frame_shape is not None and shape != self._frame_shape:
            self._tracks.clear()
            self._prev_gray = None
        self._frame_shape = shape
        scan_y = max(1, int(shape[0] * _SCAN_FRACTION))
        gray = cv2.cvtColor(frame_bgr[:scan_y, :, :3], cv2.COLOR_BGR2GRAY)
        scale = math.sqrt((shape[0] * shape[1]) / _REFERENCE_AREA)
        persons = tuple(d.bbox for d in base_detections if d.label == "player")
        if self._prev_gray is None:
            # Seed tracks with colour candidates; the next frame must show motion.
            self._prev_gray = gray
            candidates = self._extract_candidates(frame_bgr, None, scale, persons)
            self._update_tracks(candidates, scale)
            return []
        diff = cv2.absdiff(self._prev_gray, gray)
        self._prev_gray = gray
        if diff.size == 0 or int(diff.max()) < _MOTION_DIFF:
            candidates = []
        else:
            candidates = self._extract_candidates(frame_bgr, diff, scale, persons)
        return self._update_tracks(candidates, scale)

    @staticmethod
    def _inside_person(center: tuple[float, float], persons: Sequence[tuple[float, float, float, float]]) -> bool:
        cx, cy = center
        for x0, y0, x1, y1 in persons:
            if x0 <= cx <= x1 and y0 <= cy <= y1:
                return True
        return False

    @staticmethod
    def _extract_candidates(
        frame_bgr: np.ndarray,
        diff: np.ndarray | None,
        scale: float,
        person_boxes: Sequence[tuple[float, float, float, float]] = (),
    ) -> list[_Candidate]:
        height, width = frame_bgr.shape[:2]
        scan_y = max(1, int(height * _SCAN_FRACTION))
        hsv = cv2.cvtColor(frame_bgr[:scan_y, :, :3], cv2.COLOR_BGR2HSV)
        out: list[_Candidate] = []

        def collect(
            mask: np.ndarray,
            source: str,
            *,
            min_area: float,
            max_area: float,
            max_dim: float,
            min_fill: float,
            min_circularity: float,
            motion_fraction: float,
            mean_diff: float,
            x_offset: int = 0,
            y_offset: int = 0,
        ) -> None:
            count, labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
            for index in range(1, count):
                area = float(stats[index, cv2.CC_STAT_AREA])
                if area < min_area or area > max_area:
                    continue
                x = int(stats[index, cv2.CC_STAT_LEFT])
                y = int(stats[index, cv2.CC_STAT_TOP])
                w = int(stats[index, cv2.CC_STAT_WIDTH])
                h = int(stats[index, cv2.CC_STAT_HEIGHT])
                if w <= 0 or h <= 0:
                    continue
                if max(w, h) > max(6.0, max_dim):
                    continue
                aspect = w / h
                if not _MIN_ASPECT <= aspect <= _MAX_ASPECT:
                    continue
                if area / (w * h) < min_fill:
                    continue
                sub = labels[y : y + h, x : x + w] == index
                if diff is not None:
                    diff_crop = diff[y + y_offset : y + y_offset + h, x + x_offset : x + x_offset + w]
                    moving = np.count_nonzero(sub & (diff_crop >= _MOTION_DIFF))
                    if moving / area < motion_fraction:
                        continue
                    if float(diff_crop[sub].mean()) < mean_diff:
                        continue
                cx = float(centroids[index][0] + x_offset)
                cy = float(centroids[index][1] + y_offset)
                if MotionBallDetector._inside_person((cx, cy), person_boxes):
                    continue
                contours, _ = cv2.findContours(sub.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                perimeter = sum(cv2.arcLength(contour, True) for contour in contours)
                if perimeter <= 0.0:
                    continue
                circularity = 4.0 * math.pi * area / (perimeter * perimeter)
                if circularity < min_circularity:
                    continue
                out.append(
                    _Candidate(
                        center=(cx, cy),
                        bbox=(
                            float(x + x_offset),
                            float(y + y_offset),
                            float(x + x_offset + w),
                            float(y + y_offset + h),
                        ),
                        source=source,
                    )
                )

        orange_mask = cv2.inRange(hsv, _HSV_LOWER, _HSV_UPPER)
        orange_mask = cv2.morphologyEx(orange_mask, cv2.MORPH_OPEN, _KERNEL)
        orange_mask = cv2.morphologyEx(orange_mask, cv2.MORPH_CLOSE, _KERNEL)
        orange_min = max(6.0, _MIN_AREA * scale * scale)
        collect(
            orange_mask,
            "orange",
            min_area=orange_min,
            max_area=max(orange_min * 4.0, _MAX_AREA * scale * scale),
            max_dim=_MAX_DIM * scale,
            min_fill=_MIN_FILL,
            min_circularity=_MIN_CIRCULARITY,
            motion_fraction=_MIN_MOTION_FRACTION,
            mean_diff=_MIN_MEAN_DIFF,
        )

        dark_y = max(1, int(height * _DARK_ROI_Y1))
        dark_x = max(0, int(width * _DARK_ROI_X0))
        dark_hsv = hsv[:dark_y, dark_x:, :]
        value_mask = cv2.inRange(dark_hsv, (0, 0, _DARK_MIN_V), (179, 255, _DARK_MAX_V))
        excluded = cv2.inRange(dark_hsv, (0, _DARK_ORANGE_SAT, 0), (_DARK_ORANGE_MAX_HUE, 255, 255))
        dark_mask = cv2.bitwise_and(value_mask, cv2.bitwise_not(excluded))
        dark_mask = cv2.morphologyEx(dark_mask, cv2.MORPH_OPEN, _KERNEL)
        before_dark = len(out)
        dark_min = max(4.0, _DARK_MIN_AREA * scale * scale)
        collect(
            dark_mask,
            "dark",
            min_area=dark_min,
            max_area=max(dark_min * 4.0, _DARK_MAX_AREA * scale * scale),
            max_dim=_DARK_MAX_DIM * scale,
            min_fill=_DARK_MIN_FILL,
            min_circularity=_DARK_MIN_CIRCULARITY,
            motion_fraction=_DARK_MIN_MOTION_FRACTION,
            mean_diff=_DARK_MIN_MEAN_DIFF,
            x_offset=dark_x,
        )
        orange_boxes = [candidate.bbox for candidate in out[:before_dark]]
        if orange_boxes:
            out[before_dark:] = [
                candidate
                for candidate in out[before_dark:]
                if not any(MotionBallDetector._overlaps_ball(candidate.bbox, box) for box in orange_boxes)
            ]
        return out

    def _update_tracks(self, candidates: list[_Candidate], scale: float) -> list[Detection]:
        min_disp = max(3.0, _MIN_DISPLACEMENT * scale)
        min_step = max(3.0, _MIN_STEP * scale)
        min_speed = max(3.0, _MIN_SPEED * scale)
        dark_min_disp = max(3.0, _DARK_MIN_DISPLACEMENT * scale)
        dark_min_step = max(3.0, _DARK_MIN_STEP * scale)
        dark_min_speed = max(3.0, _DARK_MIN_SPEED * scale)
        gate_base = max(15.0, _BASE_GATE * scale)
        predicted = []
        for track in self._tracks:
            speed = math.hypot(track.velocity[0], track.velocity[1])
            # A new track has no velocity yet, so allow a wider jump for its second hit.
            gate = gate_base * (2.0 if track.hits == 1 else 1.0) + 0.35 * speed
            predicted.append(
                (
                    track.center[0] + track.velocity[0],
                    track.center[1] + track.velocity[1],
                    gate,
                )
            )
        pairs = []
        for ci, cand in enumerate(candidates):
            for ti, (px, py, gate) in enumerate(predicted):
                if self._tracks[ti].source != cand.source:
                    continue
                dist = math.hypot(cand.center[0] - px, cand.center[1] - py)
                if dist <= gate:
                    pairs.append((dist, ci, ti))
        pairs.sort()
        matched_candidates: dict[int, int] = {}
        matched_tracks: dict[int, int] = {}
        for _dist, ci, ti in pairs:
            if ci in matched_candidates or ti in matched_tracks:
                continue
            matched_candidates[ci] = ti
            matched_tracks[ti] = ci

        surviving: list[_Track] = []
        detections: list[Detection] = []
        for ti, track in enumerate(self._tracks):
            matched_ci = matched_tracks.get(ti)
            if matched_ci is None:
                track.misses += 1
            else:
                cand = candidates[matched_ci]
                elapsed = track.misses + 1
                dx = (cand.center[0] - track.center[0]) / elapsed
                dy = (cand.center[1] - track.center[1]) / elapsed
                track.last_step = math.hypot(dx, dy)
                if track.hits == 1:
                    track.velocity = (dx, dy)
                else:
                    track.velocity = (
                        0.5 * track.velocity[0] + 0.5 * dx,
                        0.5 * track.velocity[1] + 0.5 * dy,
                    )
                track.center = cand.center
                track.bbox = cand.bbox
                track.misses = 0
                track.hits += 1
                disp = math.hypot(cand.center[0] - track.origin[0], cand.center[1] - track.origin[1])
                track.max_displacement = max(track.max_displacement, disp)
                speed = math.hypot(track.velocity[0], track.velocity[1])
                want_disp, want_step, want_speed = (
                    (dark_min_disp, dark_min_step, dark_min_speed)
                    if track.source == "dark"
                    else (min_disp, min_step, min_speed)
                )
                ready = (
                    track.hits >= _MIN_HITS
                    and track.max_displacement >= want_disp
                    and track.last_step >= want_step
                    and speed >= want_speed
                )
                if ready:
                    confidence = min(_CONF_MAX, _CONF_BASE + _CONF_STEP * (track.hits - _MIN_HITS))
                    detections.append(Detection(label="ball", bbox=cand.bbox, confidence=confidence))
            if track.misses <= _MAX_MISSES:
                surviving.append(track)

        for ci, cand in enumerate(candidates):
            if ci not in matched_candidates:
                surviving.append(_Track(center=cand.center, origin=cand.center, bbox=cand.bbox, source=cand.source))
        self._tracks = surviving
        return detections
