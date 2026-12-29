from fastapi import Depends, Request
from pydantic import BaseModel, Field, field_validator

from hoopstats import calibration
from hoopstats.api import schemas
from hoopstats.api.deps import get_conn, get_settings, get_worker
from hoopstats.api.responses import JSONAPIRouter
from hoopstats.errors import Conflict
from hoopstats.pipeline import geometry, state

router = JSONAPIRouter(prefix="/api")


class CalibPointIn(BaseModel):
    u: float
    v: float
    x: float
    y: float

    @field_validator("u", "v", "x", "y", mode="before")
    @classmethod
    def _reject_booleans(cls, value):
        if isinstance(value, bool):
            raise ValueError("must not be a boolean")
        return value


class PresetIn(BaseModel):
    name: str
    court_standard: str
    points: list[CalibPointIn]


class PresetPatch(BaseModel):
    name: str


class CalibrationIn(BaseModel):
    points: list[CalibPointIn] | None = None
    preset_id: int | None = None


class PreviewIn(BaseModel):
    court_standard: str
    width: int = Field(gt=0, strict=True)
    height: int = Field(gt=0, strict=True)
    points: list[CalibPointIn]


@router.post("/calibration/preview", responses={200: {"model": schemas.CalibrationPreviewOut}})
def preview_calibration(body: PreviewIn):
    points = [point.model_dump() for point in body.points]
    homography = calibration.compute_homography(points)
    hoops = [
        {"side": hoop.side, "u": hoop.u, "v": hoop.v, "radius_px": hoop.radius_px}
        for hoop in geometry.project_hoops(homography, body.court_standard, body.width, body.height)
    ]
    guides = geometry.project_guides(homography, body.court_standard, body.width, body.height)
    return {"homography": homography, "hoops": hoops, "guides": guides}


@router.post("/presets", status_code=201, responses={201: {"model": schemas.PresetOut}})
def create_preset(body: PresetIn, conn=Depends(get_conn)):
    return calibration.create_preset(
        conn, body.name, body.court_standard, [point.model_dump() for point in body.points]
    )


@router.get("/presets", responses={200: {"model": list[schemas.PresetOut]}})
def list_presets(conn=Depends(get_conn)):
    return calibration.list_presets(conn)


@router.patch("/presets/{preset_id}", responses={200: {"model": schemas.PresetOut}})
def update_preset(preset_id: int, body: PresetPatch, conn=Depends(get_conn)):
    return calibration.update_preset(conn, preset_id, body.name)


@router.delete("/presets/{preset_id}", status_code=204)
def delete_preset(preset_id: int, conn=Depends(get_conn)):
    calibration.delete_preset(conn, preset_id)


@router.put("/games/{game_id}/calibration", responses={200: {"model": schemas.GameOut}})
def set_game_calibration(
    game_id: int,
    body: CalibrationIn,
    request: Request,
    conn=Depends(get_conn),
    settings=Depends(get_settings),
):
    if state.get_processing(conn, game_id)["status"] in state.ACTIVE_STATUSES:
        raise Conflict("analysis already in progress")
    points = None if body.points is None else [point.model_dump() for point in body.points]
    result = calibration.set_game_calibration(conn, game_id, points=points, preset_id=body.preset_id)
    if state.schedule_redetect(conn, settings, game_id):
        get_worker(request).notify()
    return result
