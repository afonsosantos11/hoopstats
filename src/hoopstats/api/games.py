import mimetypes

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, field_validator

from hoopstats import games
from hoopstats.api.deps import get_conn, get_settings, get_worker
from hoopstats.errors import Conflict, Invalid, NotFound
from hoopstats.pipeline import state

router = APIRouter(prefix="/api")


class GameIn(BaseModel):
    title: str
    home_team_id: int
    away_team_id: int
    court_standard: str = "FIBA"


class GamePatch(BaseModel):
    title: str | None = None
    court_standard: str | None = None
    tracking_fps: float | str | None = None
    tracking_batch_size: int | str | None = None
    tracking_device: str | None = None
    tracking_model: str | None = None
    tracking_imgsz: int | str | None = None
    tracking_ball_conf: float | str | None = None

    @field_validator("tracking_fps", "tracking_batch_size", "tracking_imgsz", "tracking_ball_conf", mode="before")
    @classmethod
    def _reject_booleans(cls, value):
        if isinstance(value, bool):
            raise ValueError("must not be a boolean")
        return value


class PeriodIn(BaseModel):
    label: str
    start_s: float
    end_s: float

    @field_validator("start_s", "end_s", mode="before")
    @classmethod
    def _reject_booleans(cls, value):
        if isinstance(value, bool):
            raise ValueError("must not be a boolean")
        return value


class PeriodsIn(BaseModel):
    periods: list[PeriodIn]


@router.post("/games", status_code=201)
def create_game(body: GameIn, conn=Depends(get_conn)):
    return games.create_game(conn, body.title, body.home_team_id, body.away_team_id, body.court_standard)


@router.get("/games")
def list_games(conn=Depends(get_conn)):
    return games.list_games(conn)


@router.get("/games/overview")
def games_overview(conn=Depends(get_conn)):
    return games.list_games_overview(conn)


@router.get("/games/{game_id}")
def get_game(game_id: int, conn=Depends(get_conn)):
    return games.get_game(conn, game_id)


@router.patch("/games/{game_id}")
def update_game(
    game_id: int,
    body: GamePatch,
    request: Request,
    conn=Depends(get_conn),
    settings=Depends(get_settings),
):
    updates = {}
    for field in body.model_fields_set:
        value = getattr(body, field)
        if value is None:
            raise Invalid(f"{field} cannot be null")
        updates[field] = value
    standard_changed = (
        "court_standard" in updates and updates["court_standard"] != games.get_game(conn, game_id)["court_standard"]
    )
    if standard_changed and state.get_processing(conn, game_id)["status"] in state.ACTIVE_STATUSES:
        raise Conflict("analysis already in progress")
    result = games.update_game(conn, game_id, **updates)
    if standard_changed and state.schedule_redetect(conn, settings, game_id):
        get_worker(request).notify()
    return result


@router.post("/games/{game_id}/swap-teams")
def swap_teams(game_id: int, conn=Depends(get_conn)):
    game = games.get_game(conn, game_id)
    return games.swap_team_labels(conn, game_id, not game["swap_teams"])


@router.post("/games/{game_id}/video")
def upload_video(
    game_id: int,
    file: UploadFile = File(...),
    conn=Depends(get_conn),
    settings=Depends(get_settings),
):
    return games.save_video(conn, settings, game_id, file.filename or "video.mp4", file.file)


@router.get("/games/{game_id}/video")
def get_video(game_id: int, conn=Depends(get_conn), settings=Depends(get_settings)):
    game = games.get_game(conn, game_id)
    if not game["video_path"]:
        raise NotFound(f"game {game_id} has no video")
    path = settings.data_dir / game["video_path"]
    if not path.is_file():
        raise NotFound(f"video for game {game_id} is missing")
    media_type = mimetypes.guess_type(path.name)[0] or "video/mp4"
    return FileResponse(path, media_type=media_type, headers={"X-Content-Type-Options": "nosniff"})


@router.delete("/games/{game_id}", status_code=204)
def delete_game(game_id: int, conn=Depends(get_conn), settings=Depends(get_settings)):
    games.delete_game(conn, settings, game_id)


@router.put("/games/{game_id}/periods")
def set_periods(game_id: int, body: PeriodsIn, conn=Depends(get_conn)):
    return games.set_periods(conn, game_id, [period.model_dump() for period in body.periods])
