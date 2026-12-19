from dataclasses import dataclass
from typing import Protocol

import numpy as np

from hoopstats.errors import Invalid

_YOLO_LABELS = {"person": "player", "sports ball": "ball"}


@dataclass(frozen=True)
class Detection:
    label: str
    bbox: tuple[float, float, float, float]
    confidence: float


class Detector(Protocol):
    def detect(self, frame_bgr: np.ndarray) -> list[Detection]: ...


class YoloDetector:
    def __init__(self, model_name: str = "yolo11n.pt") -> None:
        try:
            from ultralytics import YOLO
        except ImportError as exc:
            raise Invalid("ultralytics is not installed; run `uv sync --extra cv`") from exc
        self._model = YOLO(model_name)

    def detect(self, frame_bgr: np.ndarray) -> list[Detection]:
        result = self._model.predict(frame_bgr, verbose=False, conf=0.25)[0]
        names = result.names
        out = []
        for box in result.boxes:
            cls = int(box.cls[0])
            name = names.get(cls) if isinstance(names, dict) else names[cls]
            label = _YOLO_LABELS.get(name)
            if label is None:
                continue
            bbox = tuple(float(v) for v in box.xyxy[0])
            out.append(Detection(label=label, bbox=bbox, confidence=float(box.conf[0])))
        return out


def default_detector_factory() -> Detector:
    return YoloDetector()
