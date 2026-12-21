import logging
import os
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from hoopstats.errors import Invalid

logger = logging.getLogger(__name__)

_YOLO_LABELS = {"person": "player", "sports ball": "ball"}
DEFAULT_DEVICE = "auto"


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
    def __init__(self, model_name: str = "yolo11n.pt", device: str | None = None) -> None:
        try:
            from ultralytics import YOLO
        except ImportError as exc:
            raise Invalid("ultralytics is not installed; run `uv sync --extra cv`") from exc
        self._model = YOLO(model_name)
        self.device = resolve_device(device)
        logger.info("YOLO detector %s on %s", model_name, self.device)

    @staticmethod
    def _to_detections(result) -> list[Detection]:
        names = result.names
        out = []
        for box in result.boxes:
            cls = int(box.cls[0])
            name = names.get(cls) if isinstance(names, dict) else names[cls]
            label = _YOLO_LABELS.get(name) if isinstance(name, str) else None
            if label is None:
                continue
            x0, y0, x1, y1 = (float(v) for v in box.xyxy[0])
            out.append(Detection(label=label, bbox=(x0, y0, x1, y1), confidence=float(box.conf[0])))
        return out

    def detect(self, frame_bgr: np.ndarray) -> list[Detection]:
        result = self._model.predict(frame_bgr, verbose=False, conf=0.25, device=self.device)[0]
        return self._to_detections(result)

    def detect_batch(self, frames: Sequence[np.ndarray]) -> list[list[Detection]]:
        if not frames:
            return []
        results = self._model.predict(list(frames), verbose=False, conf=0.25, device=self.device)
        return [self._to_detections(result) for result in results]


def default_detector_factory(device: str | None = None) -> Detector:
    return YoloDetector(device=device)
