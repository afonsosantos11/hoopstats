import math
from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from hoopstats.calibration import compute_homography
from hoopstats.errors import Invalid
from hoopstats.games import COURT_STANDARDS

AUTO_CALIBRATION_MIN_QUALITY = 0.7
CAMERA_MOTION_MAX_SHIFT = 0.02
_MOTION_DOWNSAMPLE_WIDTH = 480
_MOTION_DOWNSAMPLE_MIN_WIDTH = 640
_MOTION_RESPONSE_MIN = 0.2
_MOTION_NEAR_SHIFT = 0.002
_MOTION_SAFE_RESPONSE = 0.85


@dataclass(frozen=True)
class CourtDetection:
    points: list[dict]
    homography: list[list[float]]
    quality: float


def _order_quad(contour: np.ndarray) -> np.ndarray:
    pts = contour.reshape(4, 2).astype(float)
    cx, cy = pts.mean(axis=0)
    order = np.argsort([math.atan2(v - cy, u - cx) for u, v in pts])
    pts = pts[order]
    start = min(range(4), key=lambda i: pts[i][0] + pts[i][1])
    pts = np.roll(pts, -start, axis=0)
    e0 = np.linalg.norm(pts[0] - pts[1]) + np.linalg.norm(pts[2] - pts[3])
    e1 = np.linalg.norm(pts[1] - pts[2]) + np.linalg.norm(pts[3] - pts[0])
    if e1 > e0:
        pts = np.roll(pts, -1, axis=0)
    return pts


def detect_court(frame_bgr: np.ndarray, court_standard: str = "FIBA") -> CourtDetection | None:
    if court_standard not in COURT_STANDARDS:
        raise Invalid(f"unknown court standard {court_standard!r}")
    length, width = COURT_STANDARDS[court_standard]
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 50, 150)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=2)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    h, w = gray.shape[:2]
    image_area = h * w
    for contour in sorted(contours, key=cv2.contourArea, reverse=True):
        area = cv2.contourArea(contour)
        if area < 0.05 * image_area or area > 0.98 * image_area:
            continue
        approx = cv2.approxPolyDP(contour, 0.02 * cv2.arcLength(contour, True), True)
        if len(approx) != 4 or not cv2.isContourConvex(approx):
            continue
        quality = min(1.0, max(0.0, area / max(cv2.contourArea(approx), 1.0)))
        pts = _order_quad(approx)
        corners = [(0.0, 0.0), (length, 0.0), (length, width), (0.0, width)]
        points = [
            {"u": float(u), "v": float(v), "x": float(x), "y": float(y)}
            for (u, v), (x, y) in zip(pts, corners, strict=True)
        ]
        return CourtDetection(points=points, homography=compute_homography(points), quality=float(quality))
    return None


def _should_downsample(frame: np.ndarray) -> bool:
    return (
        frame.ndim in (2, 3)
        and frame.shape[0] > 0
        and frame.shape[1] > _MOTION_DOWNSAMPLE_MIN_WIDTH
        and (frame.ndim == 2 or frame.shape[2] in (3, 4))
    )


def _motion_gray(frame: np.ndarray, *, downscale: bool) -> np.ndarray:
    if downscale and _should_downsample(frame):
        height = max(1, round(frame.shape[0] * _MOTION_DOWNSAMPLE_WIDTH / frame.shape[1]))
        frame = cv2.resize(frame, (_MOTION_DOWNSAMPLE_WIDTH, height), interpolation=cv2.INTER_AREA)
    gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return gray.astype(np.float32)


def _phase_shift(prev: np.ndarray, gray: np.ndarray) -> tuple[float, float]:
    shift, response = cv2.phaseCorrelate(prev, gray)
    return math.hypot(shift[0], shift[1]) / gray.shape[1], float(response)


def _needs_full_resolution_motion(frac: float, response: float) -> bool:
    # Smoothing noise can raise the downsampled response well above the 0.2 gate;
    # only trust the fast path when both shift and response are clearly safe.
    return abs(frac - CAMERA_MOTION_MAX_SHIFT) <= _MOTION_NEAR_SHIFT or response < _MOTION_SAFE_RESPONSE


def estimate_camera_motion(frames: Sequence[np.ndarray]) -> float:
    max_frac = 0.0
    state: tuple[np.ndarray, np.ndarray, bool] | None = None
    for frame in frames:
        downscaled = _should_downsample(frame)
        gray = _motion_gray(frame, downscale=True)
        if state is not None:
            prev_frame, prev_gray, prev_downscaled = state
            if prev_frame.shape == frame.shape:
                compare_prev, compare_gray = prev_gray, gray
                used_downscale = prev_downscaled or downscaled
            else:
                compare_prev = _motion_gray(prev_frame, downscale=False)
                compare_gray = _motion_gray(frame, downscale=False)
                used_downscale = False
            frac, response = _phase_shift(compare_prev, compare_gray)
            # Downsampling can move an estimate or response across its threshold; recompute those pairs exactly.
            if used_downscale and _needs_full_resolution_motion(frac, response):
                frac, response = _phase_shift(
                    _motion_gray(prev_frame, downscale=False),
                    _motion_gray(frame, downscale=False),
                )
            if response >= _MOTION_RESPONSE_MIN:
                max_frac = max(max_frac, frac)
        state = (frame, gray, downscaled)
    return float(max_frac)


def detect_camera_motion(frames: Sequence[np.ndarray]) -> bool:
    return estimate_camera_motion(frames) > CAMERA_MOTION_MAX_SHIFT
