from fastapi import Depends, Request, Response
from pydantic import BaseModel, Field, field_validator

from hoopstats import events, stats
from hoopstats.api import schemas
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


class EventBatchUpdate(BaseModel):
    id: int
    changes: EventPatch


_MAX_BATCH_UPDATES = 1000


class EventBatchIn(BaseModel):
    updates: list[EventBatchUpdate] = Field(max_length=_MAX_BATCH_UPDATES)


def _wants_delta(request: Request) -> bool:
    return request.headers.get("x-hoopstats-review-delta") == "1"


def _delta_response(
    conn, game_id: int, event: dict | None, before: list[dict], after: list[dict], deleted: list[int]
) -> dict:
    return {
        "delta": 1,
        "game_id": game_id,
        "event": event,
        "events": after,
        "deleted": deleted,
        "stats": stats.review_stats_delta(conn, game_id, before, after),
    }


@router.post("/games/{game_id}/events", status_code=201, responses={201: {"model": schemas.EventMutationOut}})
def create_event(game_id: int, body: ManualEventIn, request: Request, conn=Depends(get_conn)):
    created = events.create_manual_event(
        conn,
        game_id,
        body.type,
        body.start_s,
        body.payload,
        player_id=body.player_id,
        team_id=body.team_id,
        end_s=body.end_s,
    )
    if not _wants_delta(request):
        return created
    return _delta_response(conn, game_id, created, [], [created], [])


@router.get("/games/{game_id}/events", responses={200: {"model": list[schemas.EventOut]}})
def list_events(
    game_id: int,
    status: str | None = None,
    type: str | None = None,
    conn=Depends(get_conn),
):
    return events.list_events(conn, game_id, status=status, type=type)


@router.get("/games/{game_id}/review", responses={200: {"model": list[schemas.EventOut]}})
def review_queue(game_id: int, conn=Depends(get_conn)):
    return events.review_queue(conn, game_id)


@router.patch("/events/{event_id}", responses={200: {"model": schemas.EventMutationOut}})
def update_event(
    event_id: int,
    body: EventPatch,
    request: Request,
    conn=Depends(get_conn),
    settings=Depends(get_settings),
):
    changes = {k: getattr(body, k) for k in body.model_fields_set}
    if not _wants_delta(request):
        return events.update_event(conn, event_id, changes, thresholds=settings.thresholds)
    row = conn.execute("SELECT game_id FROM events WHERE id = ?", (event_id,)).fetchone()
    if row is None:
        return events.update_event(conn, event_id, changes, thresholds=settings.thresholds)
    game_id = row["game_id"]
    affected = events.affected_event_ids(conn, event_id)
    before = events.events_by_ids(conn, game_id, affected)
    updated = events.update_event(conn, event_id, changes, thresholds=settings.thresholds)
    after = events.events_by_ids(conn, game_id, affected)
    return _delta_response(conn, game_id, updated, before, after, [])


@router.patch("/games/{game_id}/events/batch", responses={200: {"model": schemas.EventBatchMutationOut}})
def update_events_batch(
    game_id: int,
    body: EventBatchIn,
    request: Request,
    conn=Depends(get_conn),
    settings=Depends(get_settings),
):
    updates = [
        {
            "id": item.id,
            "changes": {key: getattr(item.changes, key) for key in item.changes.model_fields_set},
        }
        for item in body.updates
    ]
    updated, failed, before, after = events.update_events_batch(conn, game_id, updates, thresholds=settings.thresholds)
    if not _wants_delta(request):
        return {"events": updated, "failed": failed}
    payload = _delta_response(conn, game_id, None, before, after, [])
    payload["updated_ids"] = [event["id"] for event in updated]
    payload["failed"] = failed
    return payload


@router.delete(
    "/events/{event_id}",
    responses={200: {"model": schemas.ReviewDeltaOut}, 204: {"description": "Event deleted"}},
)
def delete_event(event_id: int, request: Request, conn=Depends(get_conn)):
    if not _wants_delta(request):
        events.delete_manual_event(conn, event_id)
        return Response(status_code=204)
    row = conn.execute("SELECT game_id FROM events WHERE id = ?", (event_id,)).fetchone()
    if row is None:
        events.delete_manual_event(conn, event_id)
        raise AssertionError("unreachable")
    game_id = row["game_id"]
    affected = events.affected_event_ids(conn, event_id)
    before = events.events_by_ids(conn, game_id, affected)
    events.delete_manual_event(conn, event_id)
    remaining = [event_id_ for event_id_ in affected if event_id_ != event_id]
    after = events.events_by_ids(conn, game_id, remaining)
    return _delta_response(conn, game_id, None, before, after, [event_id])
