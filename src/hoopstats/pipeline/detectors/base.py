from dataclasses import dataclass

from hoopstats.pipeline.tracking import ArtifactTrack


@dataclass(frozen=True)
class DetectedEvent:
    type: str
    start_s: float
    payload: dict
    confidence: float
    detector: str
    detector_version: str
    end_s: float | None = None
    track_id: int | None = None
    team_id: int | None = None
    related: "DetectedEvent | None" = None
    hoop_x: float | None = None
    hoop_y: float | None = None


@dataclass(frozen=True)
class DetectorContext:
    game_id: int
    duration_s: float
    court_standard: str
    calibration: dict | None
    width: int
    height: int
    tracks: list[ArtifactTrack]
