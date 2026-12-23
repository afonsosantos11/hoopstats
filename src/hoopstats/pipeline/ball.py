"""Motion + colour basketball candidates that augment a base detector."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from hoopstats.pipeline.detect import Detection

_REFERENCE_AREA = 1920.0 * 1080.0
# Orange/brown basketball in OpenCV HSV (hue 0..179). Wood, skin and clothing
# may also match; the temporal filter rejects them unless they move.
_HSV_LOWER = np.array([5, 80, 55], dtype=np.uint8)
_HSV_UPPER = np.array([25, 255, 255], dtype=np.uint8)
_MIN_AREA = 12.0
_MAX_AREA = 6000.0
_MIN_ASPECT = 0.4
_MAX_ASPECT = 2.5
_MIN_FILL = 0.3
_MIN_HITS = 2
_MAX_MISSES = 2
_BASE_GATE = 60.0
_MIN_DISPLACEMENT = 3.0
_IOU_MATCH = 0.1
_CONF_BASE = 0.35
_CONF_STEP = 0.1
_CONF_MAX = 0.8


@dataclass
class _Candidate:
    center: tuple[float, float]
    bbox: tuple[float, float, float, float]


@dataclass
class _Track:
    center: tuple[float, float]
    origin: tuple[float, float]
    bbox: tuple[float, float, float, float]
    velocity: tuple[float, float] = (0.0, 0.0)
    hits: int = 1
    misses: int = 0
    max_displacement: float = 0.0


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
        self._base = base
        self._tracks: list[_Track] = []
        self._frame_shape: tuple[int, ...] | None = None

    def __getattr__(self, name: str):
        return getattr(self._base, name)

    def detect(self, frame_bgr: np.ndarray) -> list[Detection]:
        base_detections = list(self._base.detect(frame_bgr))
        return self._merge(base_detections, self._motion_detections(frame_bgr))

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
            self._merge(list(base), self._motion_detections(frame))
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

    def _motion_detections(self, frame_bgr: np.ndarray) -> list[Detection]:
        if frame_bgr is None or frame_bgr.size == 0:
            return []
        shape = tuple(frame_bgr.shape)
        if self._frame_shape is not None and shape != self._frame_shape:
            self._tracks.clear()
        self._frame_shape = shape
        scale = math.sqrt((shape[0] * shape[1]) / _REFERENCE_AREA)
        candidates = self._extract_candidates(frame_bgr, scale)
        return self._update_tracks(candidates, scale)

    @staticmethod
    def _extract_candidates(frame_bgr: np.ndarray, scale: float) -> list[_Candidate]:
        if frame_bgr.ndim != 3 or frame_bgr.shape[2] < 3:
            return []
        hsv = cv2.cvtColor(frame_bgr[:, :, :3], cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, _HSV_LOWER, _HSV_UPPER)
        kernel = np.ones((3, 3), dtype=np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
        min_area = max(4.0, _MIN_AREA * scale * scale)
        max_area = max(min_area * 4.0, _MAX_AREA * scale * scale)
        count, _labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
        out: list[_Candidate] = []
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
            aspect = w / h
            if not _MIN_ASPECT <= aspect <= _MAX_ASPECT:
                continue
            if area / (w * h) < _MIN_FILL:
                continue
            cx, cy = float(centroids[index][0]), float(centroids[index][1])
            out.append(_Candidate(center=(cx, cy), bbox=(float(x), float(y), float(x + w), float(y + h))))
        return out

    def _update_tracks(self, candidates: list[_Candidate], scale: float) -> list[Detection]:
        min_disp = max(2.5, _MIN_DISPLACEMENT * scale)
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
                dx = cand.center[0] - track.center[0]
                dy = cand.center[1] - track.center[1]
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
                if track.hits >= _MIN_HITS and track.max_displacement >= min_disp:
                    confidence = min(_CONF_MAX, _CONF_BASE + _CONF_STEP * (track.hits - _MIN_HITS))
                    detections.append(Detection(label="ball", bbox=cand.bbox, confidence=confidence))
            if track.misses <= _MAX_MISSES:
                surviving.append(track)

        for ci, cand in enumerate(candidates):
            if ci not in matched_candidates:
                surviving.append(_Track(center=cand.center, origin=cand.center, bbox=cand.bbox))
        self._tracks = surviving
        return detections
