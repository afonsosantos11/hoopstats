import math
import os
from dataclasses import dataclass, field
from pathlib import Path

from hoopstats.errors import Invalid

DEFAULT_THRESHOLDS = {"shot": 0.85, "assist": 0.8, "rebound": 0.8}
DEFAULT_THRESHOLD = 0.85
DEFAULT_TRACK_FPS = 10.0
DEFAULT_TRACK_BATCH_SIZE = 8
DEFAULT_TRACK_CHECKPOINT_INTERVAL_S = 5.0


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


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    thresholds: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_THRESHOLDS))
    track_fps: float = DEFAULT_TRACK_FPS
    track_batch_size: int = DEFAULT_TRACK_BATCH_SIZE
    track_checkpoint_interval_s: float = DEFAULT_TRACK_CHECKPOINT_INTERVAL_S

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            data_dir=Path(os.environ.get("HOOPSTATS_DATA_DIR", "data")),
            track_fps=_env_float("HOOPSTATS_TRACK_FPS", DEFAULT_TRACK_FPS),
            track_batch_size=_env_positive_int("HOOPSTATS_TRACK_BATCH_SIZE", DEFAULT_TRACK_BATCH_SIZE),
        )
