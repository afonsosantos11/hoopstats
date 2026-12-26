from fastapi import Depends
from pydantic import BaseModel, Field, field_validator

from hoopstats import events
from hoopstats.api.deps import get_conn, get_settings
from hoopstats.api.responses import JSONAPIRouter

router = JSONAPIRouter(prefix="/api")


def _reject_bool(value):
    if isinstance(value, bool):
        raise ValueError("must not be a boolean")
    return value


class ManualEventIn(BaseModel):
    type: str
    start_s: float
    end_s: float | None = None
    player_id: int | None = None
    team_id: int | None = None
    payload: dict = Field(default_factory=dict)

    @field_validator("start_s", "end_s", mode="before")
    @classmethod
    def _reject_booleans(cls, value):
        return _reject_bool(value)


class EventPatch(BaseModel):
    status: str | None = None
    payload: dict | None = None
    start_s: float | None = None
    end_s: float | None = None
    player_id: int | None = None
    team_id: int | None = None

    @field_validator("start_s", "end_s", mode="before")
    @classmethod
    def _reject_booleans(cls, value):
        return _reject_bool(value)


@router.post("/games/{game_id}/events", status_code=201)
def create_event(game_id: int, body: ManualEventIn, conn=Depends(get_conn)):
    return events.create_manual_event(
        conn,
        game_id,
        body.type,
        body.start_s,
        body.payload,
        player_id=body.player_id,
        team_id=body.team_id,
        end_s=body.end_s,
    )


@router.get("/games/{game_id}/events")
def list_events(
    game_id: int,
    status: str | None = None,
    type: str | None = None,
    conn=Depends(get_conn),
):
    return events.list_events(conn, game_id, status=status, type=type)


@router.get("/games/{game_id}/review")
def review_queue(game_id: int, conn=Depends(get_conn)):
    return events.review_queue(conn, game_id)


@router.patch("/events/{event_id}")
def update_event(event_id: int, body: EventPatch, conn=Depends(get_conn), settings=Depends(get_settings)):
    changes = {k: getattr(body, k) for k in body.model_fields_set}
    return events.update_event(conn, event_id, changes, thresholds=settings.thresholds)


@router.delete("/events/{event_id}", status_code=204)
def delete_event(event_id: int, conn=Depends(get_conn)):
    events.delete_manual_event(conn, event_id)
