import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from hoopstats.errors import Invalid

DEFAULT_THRESHOLDS = {"shot": 0.85, "free_throw": 0.85, "assist": 0.8, "rebound": 0.8}
DEFAULT_THRESHOLD = 0.85
DEFAULT_TRACK_FPS = 10.0
DEFAULT_TRACK_BATCH_SIZE = 8
DEFAULT_TRACK_CHECKPOINT_INTERVAL_S = 30.0
DEFAULT_TRACK_MODEL = "yolo11n.pt"
DEFAULT_TRACK_IMGSZ = 640
DEFAULT_TRACK_BALL_CONF = 0.10
DEFAULT_BALL_MAX_CENTER_DIST: float | None = None
DEFAULT_BALL_MAX_MISSES = 3
DEFAULT_MAX_UPLOAD_BYTES = 10 * 1024 * 1024 * 1024
MIN_TRACK_IMGSZ = 32
MAX_TRACK_IMGSZ = 4096
YOLO_MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}\.pt")


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise Invalid(f"{name} must be a number") from exc
    if not math.isfinite(value) or value <= 0:
        raise Invalid(f"{name} must be a finite positive number")
    return value


def _env_positive_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise Invalid(f"{name} must be an integer") from exc
    if value < 1:
        raise Invalid(f"{name} must be a positive integer")
    return value


def _env_model(name: str, default: str) -> str:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip()
    if not YOLO_MODEL_RE.fullmatch(value):
        raise Invalid(f"{name} must be a YOLO .pt filename such as yolo11s.pt")
    return value


def _env_optional_float(name: str) -> float | None:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return None
    return _env_float(name, 0)


def _env_imgsz(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise Invalid(f"{name} must be an integer") from exc
    if not MIN_TRACK_IMGSZ <= value <= MAX_TRACK_IMGSZ:
        raise Invalid(f"{name} must be an integer in [{MIN_TRACK_IMGSZ}, {MAX_TRACK_IMGSZ}]")
    return value


def _env_ball_conf(name: str, default: float) -> float:
    value = _env_float(name, default)
    if value > 1:
        raise Invalid(f"{name} must be in (0, 1]")
    return value


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise Invalid(f"{name} must be a boolean (true/false)")


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    thresholds: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_THRESHOLDS))
    track_fps: float = DEFAULT_TRACK_FPS
    track_batch_size: int = DEFAULT_TRACK_BATCH_SIZE
    track_checkpoint_interval_s: float = DEFAULT_TRACK_CHECKPOINT_INTERVAL_S
    track_model: str = DEFAULT_TRACK_MODEL
    track_imgsz: int = DEFAULT_TRACK_IMGSZ
    track_ball_conf: float = DEFAULT_TRACK_BALL_CONF
    ball_max_center_dist: float | None = DEFAULT_BALL_MAX_CENTER_DIST
    ball_max_misses: int = DEFAULT_BALL_MAX_MISSES
    motion_ball: bool = True
    track_tensorrt: bool = True
    sqlite_wal_normal: bool = False
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES

    def __post_init__(self) -> None:
        if isinstance(self.max_upload_bytes, bool) or self.max_upload_bytes < 1:
            raise Invalid("max_upload_bytes must be a positive integer")

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            data_dir=Path(os.environ.get("HOOPSTATS_DATA_DIR", "data")),
            track_fps=_env_float("HOOPSTATS_TRACK_FPS", DEFAULT_TRACK_FPS),
            track_batch_size=_env_positive_int("HOOPSTATS_TRACK_BATCH_SIZE", DEFAULT_TRACK_BATCH_SIZE),
            track_checkpoint_interval_s=_env_float(
                "HOOPSTATS_TRACK_CHECKPOINT_INTERVAL_S", DEFAULT_TRACK_CHECKPOINT_INTERVAL_S
            ),
            track_model=_env_model("HOOPSTATS_TRACK_MODEL", DEFAULT_TRACK_MODEL),
            track_imgsz=_env_imgsz("HOOPSTATS_TRACK_IMGSZ", DEFAULT_TRACK_IMGSZ),
            track_ball_conf=_env_ball_conf("HOOPSTATS_TRACK_BALL_CONF", DEFAULT_TRACK_BALL_CONF),
            ball_max_center_dist=_env_optional_float("HOOPSTATS_BALL_MAX_DIST"),
            ball_max_misses=_env_positive_int("HOOPSTATS_BALL_MAX_MISSES", DEFAULT_BALL_MAX_MISSES),
            motion_ball=_env_bool("HOOPSTATS_MOTION_BALL", True),
            track_tensorrt=_env_bool("HOOPSTATS_TRACK_TENSORRT", True),
            sqlite_wal_normal=_env_bool("HOOPSTATS_SQLITE_WAL_NORMAL", False),
            max_upload_bytes=_env_positive_int("HOOPSTATS_MAX_UPLOAD_BYTES", DEFAULT_MAX_UPLOAD_BYTES),
        )
