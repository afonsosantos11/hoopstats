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
        fidelity = min(1.0, max(0.0, area / max(cv2.contourArea(approx), 1.0)))
        coverage = min(1.0, area / (0.15 * image_area))
        quality = fidelity * coverage
        if quality < AUTO_CALIBRATION_MIN_QUALITY:
            continue
        pts = _order_quad(approx)
        corners = [(0.0, 0.0), (length, 0.0), (length, width), (0.0, width)]
        points = [
            {"u": float(u), "v": float(v), "x": float(x), "y": float(y)}
            for (u, v), (x, y) in zip(pts, corners, strict=True)
        ]
        return CourtDetection(points=points, homography=compute_homography(points), quality=float(quality))
    return None


def estimate_camera_motion(frames: Sequence[np.ndarray]) -> float:
    max_frac = 0.0
    prev = None
    for frame in frames:
        gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gray = gray.astype(np.float32)
        if prev is not None:
            shift, response = cv2.phaseCorrelate(prev, gray)
            if response >= 0.2:
                frac = math.hypot(shift[0], shift[1]) / gray.shape[1]
                max_frac = max(max_frac, frac)
        prev = gray
    return float(max_frac)


def detect_camera_motion(frames: Sequence[np.ndarray]) -> bool:
    return estimate_camera_motion(frames) > CAMERA_MOTION_MAX_SHIFT
