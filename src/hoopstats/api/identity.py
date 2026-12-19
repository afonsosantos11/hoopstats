from fastapi import APIRouter, Depends
from pydantic import BaseModel

from hoopstats import tracks
from hoopstats.api.deps import get_conn

router = APIRouter(prefix="/api")


class SegmentPut(BaseModel):
    player_id: int


class SplitIn(BaseModel):
    at_s: float


@router.get("/games/{game_id}/tracks")
def list_tracks(game_id: int, conn=Depends(get_conn)):
    return tracks.list_tracks(conn, game_id)


@router.put("/segments/{segment_id}")
def assign_segment(segment_id: int, body: SegmentPut, conn=Depends(get_conn)):
    return tracks.assign_segment_player(conn, segment_id, body.player_id)


@router.post("/segments/{segment_id}/split")
def split_segment(segment_id: int, body: SplitIn, conn=Depends(get_conn)):
    return {"segments": tracks.split_segment(conn, segment_id, body.at_s)}
