from fastapi import APIRouter, Depends
from pydantic import BaseModel

from hoopstats import tracks
from hoopstats.api.deps import get_conn, get_settings
from hoopstats.pipeline import identity, tracking

router = APIRouter(prefix="/api")


class SegmentPut(BaseModel):
    player_id: int


class SplitIn(BaseModel):
    at_s: float


class TrackPut(BaseModel):
    team_id: int | None


class TrackPlayerPut(BaseModel):
    player_id: int


@router.get("/games/{game_id}/tracks")
def list_tracks(game_id: int, conn=Depends(get_conn)):
    return tracks.list_tracks(conn, game_id)


@router.put("/segments/{segment_id}")
def assign_segment(segment_id: int, body: SegmentPut, conn=Depends(get_conn)):
    return tracks.assign_segment_player(conn, segment_id, body.player_id)


@router.post("/segments/{segment_id}/split")
def split_segment(segment_id: int, body: SplitIn, conn=Depends(get_conn)):
    return {"segments": tracks.split_segment(conn, segment_id, body.at_s)}


@router.put("/tracks/{track_id}")
def put_track(track_id: int, body: TrackPut, conn=Depends(get_conn), settings=Depends(get_settings)):
    updated = tracks.set_track_team(conn, track_id, body.team_id)
    artifact = tracking.load_artifact(settings, updated["game_id"])
    if artifact is not None:
        tracking.update_artifact_teams(settings, conn, updated["game_id"], artifact)
    return updated


@router.put("/tracks/{track_id}/player")
def put_track_player(track_id: int, body: TrackPlayerPut, conn=Depends(get_conn)):
    return tracks.assign_track_player(conn, track_id, body.player_id)


@router.get("/games/{game_id}/jersey-reads")
def list_jersey_reads(game_id: int, conn=Depends(get_conn)):
    return identity.list_jersey_reads(conn, game_id)
