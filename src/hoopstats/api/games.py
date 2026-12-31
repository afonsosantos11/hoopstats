import base64
import hashlib
import math
import mimetypes
import subprocess
import threading
from collections import OrderedDict
from contextlib import closing
from pathlib import Path

from fastapi import Depends, File, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, field_validator

from hoopstats import games
from hoopstats.api import schemas
from hoopstats.api.deps import get_conn, get_settings, get_worker
from hoopstats.api.responses import JSONAPIRouter
from hoopstats.db import open_db
from hoopstats.errors import Conflict, Invalid, NotFound
from hoopstats.pipeline import state

router = JSONAPIRouter(prefix="/api")

_POSTER_MAX_WIDTH = 960
_POSTER_TIMEOUT_S = 3.0
_POSTER_TIME_STEP_S = 0.05
_POSTER_MAX_ENTRIES = 512
_POSTER_MAX_BYTES = 64 * 1024 * 1024
_POSTER_SEMAPHORE = threading.BoundedSemaphore(2)
_POSTER_LOCK = threading.Lock()
_POSTER_CACHE: OrderedDict[tuple[str, int, int, str], bytes] = OrderedDict()
_POSTER_CACHE_BYTES = 0
# 16x16 dark JPEG returned when ffmpeg cannot produce a poster in time.
_POSTER_FALLBACK_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAgAAAQABAAD//gAQTGF2YzYyLjI4LjEwMwD/2wBDAAgQEBMQExYWFhYWFhoYGhsbGxoaGhobGxsdHR0iIiIdHR0bGx0dICAiIiUmJSMjIiMmJigoKDAwLi44ODpFRVP/xABLAAEBAAAAAAAAAAAAAAAAAAAABwEBAAAAAAAAAAAAAAAAAAAAABABAAAAAAAAAAAAAAAAAAAAABEBAAAAAAAAAAAAAAAAAAAAAP/AABEIABAAEAMBIgACEQADEQD/2gAMAwEAAhEDEQA/AIgAD//Z"
)


def _poster_cache_get(key: tuple[str, int, int, str]) -> bytes | None:
    with _POSTER_LOCK:
        data = _POSTER_CACHE.get(key)
        if data is not None:
            _POSTER_CACHE.move_to_end(key)
        return data


def _poster_cache_put(key: tuple[str, int, int, str], data: bytes) -> None:
    global _POSTER_CACHE_BYTES
    if len(data) > _POSTER_MAX_BYTES:
        return
    with _POSTER_LOCK:
        old = _POSTER_CACHE.pop(key, None)
        if old is not None:
            _POSTER_CACHE_BYTES -= len(old)
        _POSTER_CACHE[key] = data
        _POSTER_CACHE_BYTES += len(data)
        while len(_POSTER_CACHE) > _POSTER_MAX_ENTRIES or _POSTER_CACHE_BYTES > _POSTER_MAX_BYTES:
            _, evicted = _POSTER_CACHE.popitem(last=False)
            _POSTER_CACHE_BYTES -= len(evicted)


def _extract_poster_jpeg(path: Path, t: float) -> bytes | None:
    if not _POSTER_SEMAPHORE.acquire(blocking=False):
        return None
    try:
        try:
            result = subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-ss",
                    f"{t:.3f}",
                    "-i",
                    str(path),
                    "-frames:v",
                    "1",
                    "-vf",
                    f"scale='min({_POSTER_MAX_WIDTH},iw)':-2",
                    "-q:v",
                    "5",
                    "-f",
                    "image2pipe",
                    "-vcodec",
                    "mjpeg",
                    "-",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=_POSTER_TIMEOUT_S,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        data = result.stdout
        if result.returncode != 0 or not data or not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
            return None
        return data
    finally:
        _POSTER_SEMAPHORE.release()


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


@router.post("/games", status_code=201, responses={201: {"model": schemas.GameOut}})
def create_game(body: GameIn, conn=Depends(get_conn)):
    return games.create_game(conn, body.title, body.home_team_id, body.away_team_id, body.court_standard)


@router.get("/games", responses={200: {"model": list[schemas.GameOut]}})
def list_games(conn=Depends(get_conn)):
    return games.list_games(conn)


@router.get("/games/overview", responses={200: {"model": schemas.GamesOverviewOut}})
def games_overview(conn=Depends(get_conn)):
    return games.list_games_overview(conn)


@router.get("/games/{game_id}", responses={200: {"model": schemas.GameOut}})
def get_game(game_id: int, conn=Depends(get_conn)):
    return games.get_game(conn, game_id)


@router.patch("/games/{game_id}", responses={200: {"model": schemas.GameOut}})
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


@router.post("/games/{game_id}/swap-teams", responses={200: {"model": schemas.GameOut}})
def swap_teams(game_id: int, conn=Depends(get_conn)):
    game = games.get_game(conn, game_id)
    return games.swap_team_labels(conn, game_id, not game["swap_teams"])


@router.post("/games/{game_id}/video", responses={200: {"model": schemas.GameOut}})
def upload_video(
    game_id: int,
    file: UploadFile = File(...),
    conn=Depends(get_conn),
    settings=Depends(get_settings),
):
    return games.save_video(
        conn, settings, game_id, file.filename or "video.mp4", file.file, content_type=file.content_type
    )


@router.get("/games/{game_id}/video")
def get_video(game_id: int, settings=Depends(get_settings)):
    with closing(open_db(settings.data_dir, initialize=False, wal_normal=settings.sqlite_wal_normal)) as conn:
        game = games.get_game(conn, game_id)
    if not game["video_path"]:
        raise NotFound(f"game {game_id} has no video")
    path = settings.data_dir / game["video_path"]
    if not path.is_file():
        raise NotFound(f"video for game {game_id} is missing")
    media_type = mimetypes.guess_type(path.name)[0] or "video/mp4"
    return FileResponse(path, media_type=media_type, headers={"X-Content-Type-Options": "nosniff"})


@router.get("/games/{game_id}/frame.jpg")
def get_frame(
    game_id: int,
    request: Request,
    t: float = Query(...),
    conn=Depends(get_conn),
    settings=Depends(get_settings),
):
    if not math.isfinite(t) or t < 0:
        raise Invalid("t must be a finite non-negative number")
    if t == 0:
        t = 0.0
    game = games.get_game(conn, game_id)
    if not game["video_path"]:
        raise NotFound(f"game {game_id} has no video")
    path = settings.data_dir / game["video_path"]
    if not path.is_file():
        raise NotFound(f"video for game {game_id} is missing")
    try:
        st = path.stat()
    except OSError:
        raise NotFound(f"video for game {game_id} is missing") from None
    t_key = round(t / _POSTER_TIME_STEP_S) * _POSTER_TIME_STEP_S
    key = (str(path), st.st_mtime_ns, st.st_size, f"{t_key:.3f}")
    data = _poster_cache_get(key)
    if data is None:
        data = _extract_poster_jpeg(path, t_key)
        if data is None:
            return Response(
                content=_POSTER_FALLBACK_JPEG,
                media_type="image/jpeg",
                headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
            )
        _poster_cache_put(key, data)
    etag = '"' + hashlib.sha256(repr(key).encode()).hexdigest() + '"'
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=0, must-revalidate",
        "ETag": etag,
    }
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type="image/jpeg", headers=headers)


@router.delete("/games/{game_id}", status_code=204)
def delete_game(game_id: int, conn=Depends(get_conn), settings=Depends(get_settings)):
    games.delete_game(conn, settings, game_id)


@router.put("/games/{game_id}/periods", responses={200: {"model": schemas.GameOut}})
def set_periods(game_id: int, body: PeriodsIn, conn=Depends(get_conn)):
    return games.set_periods(conn, game_id, [period.model_dump() for period in body.periods])
