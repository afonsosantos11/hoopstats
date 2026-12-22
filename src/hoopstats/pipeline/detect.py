import logging
import math
import os
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from hoopstats.config import (
    DEFAULT_TRACK_BALL_CONF,
    DEFAULT_TRACK_IMGSZ,
    DEFAULT_TRACK_MODEL,
    MAX_TRACK_IMGSZ,
    MIN_TRACK_IMGSZ,
)
from hoopstats.errors import Invalid

logger = logging.getLogger(__name__)

_YOLO_LABELS = {"person": "player", "sports ball": "ball"}
DEFAULT_DEVICE = "auto"
DEFAULT_PERSON_CONF = 0.25


@dataclass(frozen=True)
class Detection:
    label: str
    bbox: tuple[float, float, float, float]
    confidence: float


class Detector(Protocol):
    def detect(self, frame_bgr: np.ndarray) -> list[Detection]: ...


def detect_batch(detector: Detector, frames: Sequence[np.ndarray]) -> list[list[Detection]]:
    """Run a batch through the detector, using detect_batch() when the detector provides it."""
    if not frames:
        return []
    batch = getattr(detector, "detect_batch", None)
    if callable(batch):
        return batch(frames)
    return [detector.detect(frame) for frame in frames]


def resolve_device(preference: str | None = None) -> str:
    """Pick the inference device: explicit value, else HOOPSTATS_DEVICE, else CUDA -> MPS -> CPU."""
    raw = preference if preference is not None else os.environ.get("HOOPSTATS_DEVICE", DEFAULT_DEVICE)
    choice = raw.strip().lower()
    if choice and choice != "auto":
        return choice
    try:
        import torch
    except Exception as exc:  # pragma: no cover - depends on the machine's torch install
        logger.info("PyTorch not available for device selection (%s); using CPU", exc)
        return "cpu"
    try:
        if torch.cuda.is_available() and torch.cuda.device_count() > 0:
            return "cuda:0"
        mps = getattr(torch.backends, "mps", None)
        if mps is not None and mps.is_available():
            return "mps"
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Could not query CUDA/MPS (%s); using CPU", exc)
    return "cpu"


class YoloDetector:
    def __init__(
        self,
        model_name: str = DEFAULT_TRACK_MODEL,
        device: str | None = None,
        *,
        imgsz: int = DEFAULT_TRACK_IMGSZ,
        person_conf: float = DEFAULT_PERSON_CONF,
        ball_conf: float = DEFAULT_TRACK_BALL_CONF,
    ) -> None:
        if isinstance(imgsz, bool) or not isinstance(imgsz, int) or not MIN_TRACK_IMGSZ <= imgsz <= MAX_TRACK_IMGSZ:
            raise Invalid(f"imgsz must be an integer in [{MIN_TRACK_IMGSZ}, {MAX_TRACK_IMGSZ}]")
        for name, value in (("person_conf", person_conf), ("ball_conf", ball_conf)):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not 0 < value <= 1
            ):
                raise Invalid(f"{name} must be a finite number in (0, 1]")
        try:
            from ultralytics import YOLO
        except ImportError as exc:
            raise Invalid("ultralytics is not installed; run `uv sync --extra cv`") from exc
        self.model_name = model_name
        self.imgsz = imgsz
        self.person_conf = float(person_conf)
        self.ball_conf = float(ball_conf)
        self._model = YOLO(model_name)
        self.device = resolve_device(device)
        logger.info(
            "YOLO detector %s on %s (imgsz=%s, ball_conf=%.2f)",
            model_name,
            self.device,
            imgsz,
            self.ball_conf,
        )

    def _to_detections(self, result) -> list[Detection]:
        names = result.names
        out = []
        for box in result.boxes:
            cls = int(box.cls[0])
            name = names.get(cls) if isinstance(names, dict) else names[cls]
            label = _YOLO_LABELS.get(name) if isinstance(name, str) else None
            if label is None:
                continue
            confidence = float(box.conf[0])
            if label == "player" and confidence < self.person_conf:
                continue
            if label == "ball" and confidence < self.ball_conf:
                continue
            x0, y0, x1, y1 = (float(v) for v in box.xyxy[0])
            out.append(Detection(label=label, bbox=(x0, y0, x1, y1), confidence=confidence))
        return out

    def _predict(self, frames):
        # YOLO keeps only boxes above conf, so use the lower threshold and filter per class above.
        kwargs = {
            "verbose": False,
            "conf": min(self.person_conf, self.ball_conf),
            "imgsz": self.imgsz,
            "device": self.device,
        }
        return self._model.predict(frames, **kwargs)

    def detect(self, frame_bgr: np.ndarray) -> list[Detection]:
        result = self._predict(frame_bgr)[0]
        return self._to_detections(result)

    def detect_batch(self, frames: Sequence[np.ndarray]) -> list[list[Detection]]:
        if not frames:
            return []
        results = self._predict(list(frames))
        return [self._to_detections(result) for result in results]


def default_detector_factory(
    device: str | None = None,
    model_name: str | None = None,
    imgsz: int | None = None,
    ball_conf: float | None = None,
) -> Detector:
    if model_name is None and imgsz is None and ball_conf is None:
        return YoloDetector(device=device)
    return YoloDetector(
        model_name=DEFAULT_TRACK_MODEL if model_name is None else model_name,
        device=device,
        imgsz=DEFAULT_TRACK_IMGSZ if imgsz is None else imgsz,
        ball_conf=DEFAULT_TRACK_BALL_CONF if ball_conf is None else ball_conf,
    )
