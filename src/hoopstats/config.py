import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_THRESHOLDS = {"shot": 0.85, "assist": 0.8, "rebound": 0.8}
DEFAULT_THRESHOLD = 0.85


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    thresholds: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_THRESHOLDS))

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(data_dir=Path(os.environ.get("HOOPSTATS_DATA_DIR", "data")))
