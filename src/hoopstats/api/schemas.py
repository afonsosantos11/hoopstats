"""Pydantic response schemas for the JSON API.

These models mirror the plain-dict payloads returned by the routers. They are
attached through FastAPI's ``responses={...}`` decorator argument so the
``JSONAPIRouter`` direct-JSON fast path stays enabled.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HealthOut(StrictModel):
    status: str


class ConfigOut(StrictModel):
    thresholds: dict[str, float]


class PlayerOut(StrictModel):
    id: int
    team_id: int
    name: str
    number: str


class TeamOut(StrictModel):
    id: int
    name: str
    players: list[PlayerOut]


class PeriodOut(StrictModel):
    label: str
    start_s: float
    end_s: float


class GameOut(StrictModel):
    id: int
    title: str
    home_team_id: int
    away_team_id: int
    court_standard: str
    video_path: str | None
    duration_s: float | None
    fps: float | None
    tracking_fps: float | None
    tracking_batch_size: int | None
    tracking_device: str | None
    tracking_model: str | None
    tracking_imgsz: int | None
    tracking_ball_conf: float | None
    swap_teams: bool
    status: str
    capabilities: dict[str, Any]
    periods: list[PeriodOut]
    calibration: dict[str, Any] | None
    camera_preset_id: int | None
    created_at: str


class ProcessingSummaryOut(StrictModel):
    pending: int
    status: str
    stage: str | None
    progress: float
    eta_s: float | None = None
    kind: str | None
    error: str | None


class GamesOverviewOut(StrictModel):
    games: list[GameOut]
    summaries: dict[str, ProcessingSummaryOut]


class CalibrationPointOut(StrictModel):
    u: float
    v: float
    x: float
    y: float


class HoopOut(StrictModel):
    side: str
    u: float
    v: float
    radius_px: float


class GuideOut(StrictModel):
    name: str
    points: list[list[float]]


class CalibrationPreviewOut(StrictModel):
    homography: list[list[float]]
    hoops: list[HoopOut]
    guides: list[GuideOut]


class PresetOut(StrictModel):
    id: int
    name: str
    court_standard: str
    points: list[CalibrationPointOut]
    homography: list[list[float]]


class SegmentOut(StrictModel):
    id: int
    track_id: int
    start_s: float
    end_s: float
    player_id: int | None


class SegmentSplitOut(StrictModel):
    segments: list[SegmentOut]


class TrackOut(StrictModel):
    id: int
    game_id: int
    kind: str
    team_id: int | None
    segments: list[SegmentOut]


class JerseyReadOut(StrictModel):
    id: int
    track_id: int
    number: str
    confidence: float
    at_s: float


class IdentityTrackOut(TrackOut):
    event_count: int
    duration_s: float
    on_court: bool | None = None
    on_court_ratio: float | None = None
    suggested_player_id: int | None = None
    suggested_number: str | None = None
    suggested_confidence: float | None = None


class IdentityPageOut(StrictModel):
    tracks: list[IdentityTrackOut]
    reads: list[JerseyReadOut]
    total: int
    offset: int
    limit: int


class EventOut(StrictModel):
    id: int
    game_id: int
    type: str
    status: str
    source: str
    confidence: float | None
    detector: str | None
    detector_version: str | None
    track_id: int | None
    player_id: int | None
    team_id: int | None
    start_s: float
    end_s: float | None
    payload: dict[str, Any]
    related_event_id: int | None
    period: str | None
    decided_at: str | None
    reopened_at: str | None


class StatFields(StrictModel):
    pts: int
    fgm: int
    fga: int
    tpm: int
    tpa: int
    ftm: int
    fta: int
    reb: int
    ast: int
    stl: int
    blk: int
    tov: int
    pf: int


class StatDelta(StrictModel):
    pts: int = 0
    fgm: int = 0
    fga: int = 0
    tpm: int = 0
    tpa: int = 0
    ftm: int = 0
    fta: int = 0
    reb: int = 0
    ast: int = 0
    stl: int = 0
    blk: int = 0
    tov: int = 0
    pf: int = 0


class PlayerStatOut(StatFields):
    player_id: int
    name: str
    number: str
    team_id: int
    minutes: float


class TeamStatsOut(StatFields):
    team_id: int
    name: str


class GameTeamStatsOut(StrictModel):
    home: TeamStatsOut
    away: TeamStatsOut


class ShotOut(StrictModel):
    event_id: int
    player_id: int | None
    team_id: int | None
    made: bool
    points: int
    x: float
    y: float
    start_s: float


class GameStatsOut(StrictModel):
    players: list[PlayerStatOut]
    teams: GameTeamStatsOut
    shots: list[ShotOut]
    pending_count: int


class PlayerStatDeltaOut(StatDelta):
    player_id: int


class TeamStatDeltasOut(StrictModel):
    home: StatDelta
    away: StatDelta


class ShotDeltasOut(StrictModel):
    remove: list[int]
    add: list[ShotOut]


class ReviewStatsDeltaOut(StrictModel):
    pending_count: int
    players: list[PlayerStatDeltaOut]
    teams: TeamStatDeltasOut
    shots: ShotDeltasOut


class ReviewDeltaOut(StrictModel):
    delta: int
    game_id: int
    event: EventOut | None
    events: list[EventOut]
    deleted: list[int]
    stats: ReviewStatsDeltaOut


class EventBatchFailureOut(StrictModel):
    id: int
    detail: str


class EventBatchDeltaOut(ReviewDeltaOut):
    updated_ids: list[int]
    failed: list[EventBatchFailureOut]


class EventBatchOut(StrictModel):
    events: list[EventOut]
    failed: list[EventBatchFailureOut]


EventMutationOut = EventOut | ReviewDeltaOut
EventBatchMutationOut = EventBatchOut | EventBatchDeltaOut


class ReviewStateOut(StrictModel):
    stats: GameStatsOut
    events: list[EventOut]


class PendingCountOut(StrictModel):
    pending_count: int


class ExportTeamsOut(StrictModel):
    home: TeamOut
    away: TeamOut


class GameExportOut(StrictModel):
    game: GameOut
    teams: ExportTeamsOut
    stats: GameStatsOut
    events: list[EventOut]
    periods: list[PeriodOut]


class ProcessingOut(StrictModel):
    game_id: int
    kind: str | None
    stage: str | None
    status: str
    progress: float
    eta_s: float | None = None
    error: str | None
    updated_at: str | None
