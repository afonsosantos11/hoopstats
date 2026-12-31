import hashlib
import importlib.metadata
import json
import logging
import math
import os
import shutil
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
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
DEFAULT_CLASSES = [0, 32]  # COCO person and sports ball
DEFAULT_DEVICE = "auto"
DEFAULT_PERSON_CONF = 0.25
_TENSORRT_MAX_BATCH = 16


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


def _target_classes(names) -> list[int]:
    pairs = names.items() if isinstance(names, dict) else enumerate(names) if isinstance(names, (list, tuple)) else []
    found = sorted(int(index) for index, name in pairs if name in _YOLO_LABELS)
    return found if len(found) == len(_YOLO_LABELS) else list(DEFAULT_CLASSES)


def _as_numpy(value) -> np.ndarray:
    if hasattr(value, "detach"):
        value = value.detach()
    if hasattr(value, "cpu"):
        value = value.cpu()
    if hasattr(value, "numpy"):
        return value.numpy()
    return np.asarray(value)


def _tensorrt_available() -> bool:
    try:
        import tensorrt  # type: ignore[import-not-found]  # noqa: F401
    except Exception:
        return False
    return True


def _export_supports_quantize() -> bool:
    try:
        from ultralytics.cfg import DEFAULT_CFG_DICT
    except Exception:
        return False
    return "quantize" in DEFAULT_CFG_DICT


def _resolve_model_source(model_name: str, model=None) -> Path | None:
    ckpt_path = getattr(model, "ckpt_path", None)
    candidates = []
    if ckpt_path:
        candidates.append(Path(str(ckpt_path)))
    candidates.extend((Path(model_name), Path.cwd() / model_name))
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _source_meta(path: Path | None) -> dict | None:
    if path is None:
        return None
    try:
        st = path.stat()
        digest = _file_sha256(path)
    except OSError:
        return None
    return {"path": str(path), "mtime_ns": st.st_mtime_ns, "size": st.st_size, "sha256": digest}


def _iou_box(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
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


def _engine_environment(device: str) -> dict:
    def version(name: str) -> str | None:
        try:
            return importlib.metadata.version(name)
        except Exception:
            return None

    gpu_name = None
    if device.startswith("cuda"):
        try:
            import torch

            if torch.cuda.is_available():
                index = int(device.split(":", 1)[1]) if ":" in device else 0
                gpu_name = str(torch.cuda.get_device_name(index))
        except Exception:
            pass
    return {
        "tensorrt": version("tensorrt"),
        "ultralytics": version("ultralytics"),
        "gpu": gpu_name,
    }


def _parity_check(
    pt_batches: Sequence[Sequence[Detection]], trt_batches: Sequence[Sequence[Detection]]
) -> tuple[bool | None, str]:
    parts = []
    ok = True
    pt_all = trt_all = 0
    for label in ("player", "ball"):
        pt_total = trt_total = matched = 0
        min_iou = 1.0
        for pt_dets, trt_dets in zip(pt_batches, trt_batches, strict=True):
            pt_label = [det for det in pt_dets if det.label == label]
            trt_label = [det for det in trt_dets if det.label == label]
            pt_total += len(pt_label)
            trt_total += len(trt_label)
            used: set[int] = set()
            for pt_det in pt_label:
                best_iou = 0.0
                best_index = -1
                for index, trt_det in enumerate(trt_label):
                    if index in used:
                        continue
                    score = _iou_box(pt_det.bbox, trt_det.bbox)
                    if score > best_iou:
                        best_iou = score
                        best_index = index
                if best_index >= 0 and best_iou >= 0.5:
                    used.add(best_index)
                    matched += 1
                    min_iou = min(min_iou, best_iou)
        pt_all += pt_total
        trt_all += trt_total
        if pt_total == 0 and trt_total == 0:
            continue
        missing = pt_total - matched
        extra = trt_total - matched
        max_total = max(pt_total, trt_total)
        if pt_total == 0 or trt_total == 0:
            label_ok = False
        else:
            allowed_missing = 0 if pt_total <= 2 else max(1, math.ceil(0.1 * pt_total))
            allowed_extra = 0 if trt_total <= 2 else max(1, math.ceil(0.1 * trt_total))
            label_ok = missing <= allowed_missing and extra <= allowed_extra
            if max_total >= 5 and matched / max_total < 0.8:
                label_ok = False
        ok = ok and label_ok
        iou_text = "n/a" if matched == 0 else f"{min_iou:.3f}"
        parts.append(f"{label}: matched={matched}/{max_total} missing={missing} extra={extra} min_iou={iou_text}")
    report = "; ".join(parts) if parts else "no detections"
    if pt_all == 0 and trt_all == 0:
        return None, report
    if not ok:
        return False, report
    if pt_all < 2:
        return None, f"inconclusive ({report})"
    return True, report


class YoloDetector:
    def __init__(
        self,
        model_name: str = DEFAULT_TRACK_MODEL,
        device: str | None = None,
        *,
        imgsz: int = DEFAULT_TRACK_IMGSZ,
        person_conf: float = DEFAULT_PERSON_CONF,
        ball_conf: float = DEFAULT_TRACK_BALL_CONF,
        tensorrt: bool = True,
        engine_dir: Path | str | None = None,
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
        if not isinstance(tensorrt, bool):
            raise Invalid("tensorrt must be a boolean")
        try:
            from ultralytics import YOLO
        except ImportError as exc:
            raise Invalid("ultralytics is not installed; run `uv sync --extra cv`") from exc
        self.model_name = model_name
        self.imgsz = imgsz
        self.person_conf = float(person_conf)
        self.ball_conf = float(ball_conf)
        self._yolo_cls = YOLO
        self.device = resolve_device(device)
        self.tensorrt = tensorrt
        self.engine_dir = Path(engine_dir) if engine_dir is not None else None
        self.backend = "pytorch"
        self._model = None
        self._pt_model = None
        self._engine_needs_validation = False
        self._validation_frames: list[np.ndarray] = []
        can_tensorrt = self.tensorrt and self.device.startswith("cuda") and self.model_name.endswith(".pt")
        if can_tensorrt:
            engine_path = self._engine_path()
            if engine_path.is_file() and self._engine_meta_matches(engine_path):
                try:
                    self._model = YOLO(str(engine_path))
                    self.backend = "tensorrt"
                    meta = self._read_engine_meta(engine_path) or {}
                    self._engine_needs_validation = meta.get("validated") is not True
                    logger.info("Loaded TensorRT engine %s for %s on %s", engine_path, model_name, self.device)
                except Exception as exc:
                    logger.warning("Could not load TensorRT engine %s (%s); rebuilding/falling back", engine_path, exc)
                    self._model = None
        if self._model is None:
            self._model = YOLO(model_name)
            self._pt_model = self._model
            if can_tensorrt and _tensorrt_available():
                self._export_tensorrt(YOLO)
        self._classes = _target_classes(getattr(self._model, "names", None))
        self._torch = None
        self._torch_checked = False
        logger.info(
            "YOLO detector %s on %s (imgsz=%s, ball_conf=%.2f, backend=%s)",
            model_name,
            self.device,
            imgsz,
            self.ball_conf,
            self.backend,
        )

    def _engine_path(self) -> Path:
        directory = self.engine_dir if self.engine_dir is not None else Path.cwd()
        device = self.device.replace(":", "-")
        return directory / f"{Path(self.model_name).stem}-{self.imgsz}-{device}-fp16.engine"

    def _engine_meta_path(self, engine_path: Path) -> Path:
        return engine_path.with_suffix(".engine.json")

    def _read_engine_meta(self, engine_path: Path) -> dict | None:
        try:
            meta = json.loads(self._engine_meta_path(engine_path).read_text())
        except (OSError, ValueError):
            return None
        return meta if isinstance(meta, dict) else None

    def _engine_meta(self, model=None) -> dict:
        return {
            "version": 1,
            "model": self.model_name,
            "imgsz": self.imgsz,
            "device": self.device,
            "half": True,
            "dynamic": True,
            "environment": _engine_environment(self.device),
            "source": _source_meta(_resolve_model_source(self.model_name, model)),
        }

    def _engine_meta_matches(self, engine_path: Path) -> bool:
        meta_path = self._engine_meta_path(engine_path)
        try:
            meta = json.loads(meta_path.read_text())
        except (OSError, ValueError):
            return False
        if not isinstance(meta, dict) or meta.get("version") != 1:
            return False
        expected = self._engine_meta()
        for key in ("model", "imgsz", "device", "half", "dynamic", "environment"):
            if meta.get(key) != expected[key]:
                return False
        stored_source = meta.get("source")
        expected_source = expected.get("source")
        if stored_source is None:
            return expected_source is None
        if not isinstance(stored_source, dict) or not isinstance(stored_source.get("path"), str):
            return False
        expected_digest = expected_source.get("sha256") if isinstance(expected_source, dict) else None
        stored_digest = stored_source.get("sha256")
        source_path = Path(stored_source["path"])
        try:
            st = source_path.stat()
            digest = _file_sha256(source_path)
        except OSError:
            if isinstance(expected_digest, str) and isinstance(stored_digest, str):
                return expected_digest == stored_digest
            return expected_digest is None
        if isinstance(stored_digest, str):
            if stored_digest != digest:
                return False
        elif stored_source.get("mtime_ns") != st.st_mtime_ns or stored_source.get("size") != st.st_size:
            return False
        if isinstance(expected_digest, str) and expected_digest != digest:
            return False
        return True

    def _write_engine_meta(self, engine_path: Path, meta: dict) -> None:
        meta_path = self._engine_meta_path(engine_path)
        tmp: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                "w", dir=meta_path.parent, prefix=f".{meta_path.name}.", suffix=".tmp", delete=False
            ) as fh:
                tmp = Path(fh.name)
                fh.write(json.dumps(meta, allow_nan=False))
            tmp.replace(meta_path)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    def _export_tensorrt(self, YOLO) -> None:
        engine_path = self._engine_path()
        model = self._model
        if model is None:
            return
        try:
            engine_path.parent.mkdir(parents=True, exist_ok=True)
            export_kwargs = {
                "format": "engine",
                "imgsz": self.imgsz,
                "device": self.device,
                "dynamic": True,
                "batch": _TENSORRT_MAX_BATCH,
            }
            if _export_supports_quantize():
                export_kwargs["quantize"] = 16
            else:
                export_kwargs["half"] = True
            exported = model.export(**export_kwargs)
            exported_path = Path(str(exported))
            if not exported_path.is_file():
                raise RuntimeError(f"exported engine not found at {exported_path}")
            if exported_path.resolve() != engine_path.resolve():
                if engine_path.exists():
                    engine_path.unlink()
                shutil.move(str(exported_path), str(engine_path))
            meta = self._engine_meta(model)
            meta["validated"] = False
            loaded = YOLO(str(engine_path))
            self._pt_model = model
            self._model = loaded
            self.backend = "tensorrt"
            self._engine_needs_validation = True
            try:
                self._write_engine_meta(engine_path, meta)
            except Exception as exc:
                logger.warning("Could not persist TensorRT engine metadata for %s (%s)", engine_path, exc)
            logger.info("Built TensorRT FP16 engine %s for %s on %s", engine_path, self.model_name, self.device)
        except Exception as exc:
            logger.warning(
                "TensorRT export failed for %s (%s); falling back to PyTorch",
                self.model_name,
                exc,
            )
            try:
                self._model = YOLO(self.model_name)
            except Exception:
                logger.exception("Could not reload PyTorch model %s after TensorRT export failure", self.model_name)
            self.backend = "pytorch"

    @staticmethod
    def _label_for(names, cls: int) -> str | None:
        name = names.get(cls) if isinstance(names, dict) else names[cls]
        return _YOLO_LABELS.get(name) if isinstance(name, str) else None

    def _wanted(self, label: str, confidence: float) -> bool:
        if label == "player":
            return confidence >= self.person_conf
        return confidence >= self.ball_conf

    def _boxes_arrays(self, boxes):
        try:
            data = getattr(boxes, "data", None)
            if data is not None:
                array = _as_numpy(data)
                if array.ndim == 2 and array.shape[1] >= 6:
                    return array[:, :4], array[:, 4], array[:, 5]
            xyxy = _as_numpy(boxes.xyxy)
            conf = _as_numpy(boxes.conf)
            cls = _as_numpy(boxes.cls)
        except AttributeError:
            return None
        if xyxy.ndim != 2 or xyxy.shape[1] != 4 or conf.ndim != 1 or cls.ndim != 1:
            return None
        if len(xyxy) != len(conf) or len(conf) != len(cls):
            return None
        return xyxy, conf, cls

    def _to_detections(self, result) -> list[Detection]:
        names = result.names
        out = []
        arrays = self._boxes_arrays(result.boxes)
        if arrays is not None:
            xyxy, conf, classes = arrays
            for box, confidence, cls in zip(xyxy, conf, classes, strict=True):
                label = self._label_for(names, int(cls))
                confidence = float(confidence)
                if label is None or not self._wanted(label, confidence):
                    continue
                x0, y0, x1, y1 = (float(v) for v in box)
                out.append(Detection(label=label, bbox=(x0, y0, x1, y1), confidence=confidence))
            return out
        for box in result.boxes:
            label = self._label_for(names, int(box.cls[0]))
            if label is None:
                continue
            confidence = float(box.conf[0])
            if not self._wanted(label, confidence):
                continue
            x0, y0, x1, y1 = (float(v) for v in box.xyxy[0])
            out.append(Detection(label=label, bbox=(x0, y0, x1, y1), confidence=confidence))
        return out

    def _predict_with(self, model, frames, *, half_precision: bool):
        # YOLO keeps only boxes above conf, so use the lower threshold and filter per class above.
        kwargs = {
            "verbose": False,
            "conf": min(self.person_conf, self.ball_conf),
            "imgsz": self.imgsz,
            "device": self.device,
            "classes": self._classes,
        }
        if half_precision and self.device.startswith("cuda"):
            if _export_supports_quantize():
                kwargs["quantize"] = 16
            else:
                kwargs["half"] = True
        if not self._torch_checked:
            self._torch_checked = True
            try:
                import torch
            except Exception:  # pragma: no cover - depends on the machine's torch install
                self._torch = None
            else:
                self._torch = torch
        if self._torch is None:
            return model.predict(frames, **kwargs)
        with self._torch.inference_mode():
            return model.predict(frames, **kwargs)

    def _predict(self, frames):
        return self._predict_with(self._model, frames, half_precision=self.backend != "tensorrt")

    def _fallback_to_pytorch(self) -> None:
        model = self._pt_model
        if model is None:
            try:
                model = self._yolo_cls(self.model_name)
            except Exception:
                logger.exception("Could not load PyTorch model %s after TensorRT parity failure", self.model_name)
                self._engine_needs_validation = False
                return
        self._model = model
        self._pt_model = None
        self.backend = "pytorch"
        self._engine_needs_validation = False
        self._validation_frames = []

    def _validate_engine(self, frames: Sequence[np.ndarray], *, allow_partial: bool = False) -> None:
        if not self._engine_needs_validation or self.backend != "tensorrt":
            return
        for frame in frames:
            if len(self._validation_frames) >= 4:
                break
            self._validation_frames.append(frame.copy())
        if len(self._validation_frames) < 4 and not allow_partial:
            return
        sample = self._validation_frames
        if self._pt_model is None:
            try:
                self._pt_model = self._yolo_cls(self.model_name)
            except Exception as exc:
                logger.warning(
                    "Could not load PyTorch model %s to validate TensorRT engine (%s); keeping engine",
                    self.model_name,
                    exc,
                )
                self._engine_needs_validation = False
                self._validation_frames = []
                return
        try:
            pt_batches = [
                self._to_detections(result)
                for result in self._predict_with(self._pt_model, sample, half_precision=True)
            ]
            trt_batches = [
                self._to_detections(result) for result in self._predict_with(self._model, sample, half_precision=False)
            ]
        except Exception as exc:
            logger.warning("TensorRT parity validation failed to run (%s); falling back to PyTorch", exc)
            self._fallback_to_pytorch()
            return
        ok, report = _parity_check(pt_batches, trt_batches)
        if ok is None:
            if len(self._validation_frames) >= 4:
                self._validation_frames = []
            logger.info("TensorRT parity check inconclusive (%s); will retry", report)
            return
        self._validation_frames = []
        self._engine_needs_validation = False
        if not ok:
            logger.warning("TensorRT parity check failed (%s); falling back to PyTorch", report)
            self._fallback_to_pytorch()
            return
        try:
            engine_path = self._engine_path()
            meta = self._read_engine_meta(engine_path)
            if meta is not None:
                meta["validated"] = True
                self._write_engine_meta(engine_path, meta)
        except Exception as exc:
            logger.warning("Could not persist TensorRT validation metadata (%s)", exc)
        self._pt_model = None
        logger.info("TensorRT parity check passed (%s)", report)

    def detect(self, frame_bgr: np.ndarray) -> list[Detection]:
        self._validate_engine([frame_bgr], allow_partial=True)
        result = self._predict(frame_bgr)[0]
        return self._to_detections(result)

    def detect_batch(self, frames: Sequence[np.ndarray]) -> list[list[Detection]]:
        if not frames:
            return []
        batch = list(frames)
        self._validate_engine(batch, allow_partial=len(batch) < 4)
        if self.backend == "tensorrt" and len(batch) > _TENSORRT_MAX_BATCH:
            results = []
            for start in range(0, len(batch), _TENSORRT_MAX_BATCH):
                results.extend(self._predict(batch[start : start + _TENSORRT_MAX_BATCH]))
        else:
            results = self._predict(batch)
        return [self._to_detections(result) for result in results]


def default_detector_factory(
    device: str | None = None,
    model_name: str | None = None,
    imgsz: int | None = None,
    ball_conf: float | None = None,
    tensorrt: bool | None = None,
    engine_dir: Path | str | None = None,
) -> Detector:
    if model_name is None and imgsz is None and ball_conf is None and tensorrt is None and engine_dir is None:
        return YoloDetector(device=device)
    options: dict = {
        "model_name": DEFAULT_TRACK_MODEL if model_name is None else model_name,
        "device": device,
        "imgsz": DEFAULT_TRACK_IMGSZ if imgsz is None else imgsz,
        "ball_conf": DEFAULT_TRACK_BALL_CONF if ball_conf is None else ball_conf,
    }
    if tensorrt is not None:
        options["tensorrt"] = tensorrt
    if engine_dir is not None:
        options["engine_dir"] = engine_dir
    return YoloDetector(**options)
