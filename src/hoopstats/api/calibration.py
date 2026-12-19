from fastapi import APIRouter, Depends
from pydantic import BaseModel

from hoopstats import calibration
from hoopstats.api.deps import get_conn

router = APIRouter(prefix="/api")


class CalibPointIn(BaseModel):
    u: float
    v: float
    x: float
    y: float


class PresetIn(BaseModel):
    name: str
    court_standard: str
    points: list[CalibPointIn]


class CalibrationIn(BaseModel):
    points: list[CalibPointIn] | None = None
    preset_id: int | None = None


@router.post("/presets", status_code=201)
def create_preset(body: PresetIn, conn=Depends(get_conn)):
    return calibration.create_preset(
        conn, body.name, body.court_standard, [point.model_dump() for point in body.points]
    )


@router.get("/presets")
def list_presets(conn=Depends(get_conn)):
    return calibration.list_presets(conn)


@router.put("/games/{game_id}/calibration")
def set_game_calibration(game_id: int, body: CalibrationIn, conn=Depends(get_conn)):
    points = None if body.points is None else [point.model_dump() for point in body.points]
    return calibration.set_game_calibration(conn, game_id, points=points, preset_id=body.preset_id)
