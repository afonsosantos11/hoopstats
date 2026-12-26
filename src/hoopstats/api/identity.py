from fastapi import Depends, Query
from pydantic import BaseModel, field_validator

from hoopstats import tracks
from hoopstats.api.deps import get_conn
from hoopstats.api.responses import JSONAPIRouter
from hoopstats.pipeline import identity

router = JSONAPIRouter(prefix="/api")


class SegmentPut(BaseModel):
    player_id: int


class SplitIn(BaseModel):
    at_s: float

    @field_validator("at_s", mode="before")
    @classmethod
    def _reject_booleans(cls, value):
        if isinstance(value, bool):
            raise ValueError("must not be a boolean")
        return value


class TrackPut(BaseModel):
    team_id: int | None


class TrackPlayerPut(BaseModel):
    player_id: int


@router.get("/games/{game_id}/tracks")
def list_tracks(game_id: int, conn=Depends(get_conn)):
    return tracks.list_tracks(conn, game_id)


@router.get("/games/{game_id}/identity")
def list_identity_page(
    game_id: int,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=tracks.IDENTITY_MAX_LIMIT),
    conn=Depends(get_conn),
):
    return tracks.list_identity_page(conn, game_id, offset, limit)


@router.get("/tracks/{track_id}")
def get_track(track_id: int, conn=Depends(get_conn)):
    return tracks.get_track(conn, track_id)


@router.put("/segments/{segment_id}")
def assign_segment(segment_id: int, body: SegmentPut, conn=Depends(get_conn)):
    return tracks.assign_segment_player(conn, segment_id, body.player_id)


@router.post("/segments/{segment_id}/split")
def split_segment(segment_id: int, body: SplitIn, conn=Depends(get_conn)):
    return {"segments": tracks.split_segment(conn, segment_id, body.at_s)}


@router.put("/tracks/{track_id}")
def put_track(track_id: int, body: TrackPut, conn=Depends(get_conn)):
    return tracks.set_track_team(conn, track_id, body.team_id)


@router.put("/tracks/{track_id}/player")
def put_track_player(track_id: int, body: TrackPlayerPut, conn=Depends(get_conn)):
    return tracks.assign_track_player(conn, track_id, body.player_id)


@router.get("/games/{game_id}/jersey-reads")
def list_jersey_reads(game_id: int, conn=Depends(get_conn)):
    return identity.list_jersey_reads(conn, game_id)
