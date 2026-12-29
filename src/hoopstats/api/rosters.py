from fastapi import Depends
from pydantic import BaseModel

from hoopstats import rosters
from hoopstats.api import schemas
from hoopstats.api.deps import get_conn
from hoopstats.api.responses import JSONAPIRouter
from hoopstats.errors import Invalid

router = JSONAPIRouter(prefix="/api")


class TeamIn(BaseModel):
    name: str


class PlayerIn(BaseModel):
    name: str
    number: str


class PlayerPatch(BaseModel):
    name: str | None = None
    number: str | None = None


@router.post("/teams", status_code=201, responses={201: {"model": schemas.TeamOut}})
def create_team(body: TeamIn, conn=Depends(get_conn)):
    return rosters.create_team(conn, body.name)


@router.get("/teams", responses={200: {"model": list[schemas.TeamOut]}})
def list_teams(conn=Depends(get_conn)):
    return rosters.list_teams(conn)


@router.patch("/teams/{team_id}", responses={200: {"model": schemas.TeamOut}})
def update_team(team_id: int, body: TeamIn, conn=Depends(get_conn)):
    return rosters.update_team(conn, team_id, body.name)


@router.post("/teams/{team_id}/players", status_code=201, responses={201: {"model": schemas.PlayerOut}})
def add_player(team_id: int, body: PlayerIn, conn=Depends(get_conn)):
    return rosters.add_player(conn, team_id, body.name, body.number)


@router.patch("/players/{player_id}", responses={200: {"model": schemas.PlayerOut}})
def update_player(player_id: int, body: PlayerPatch, conn=Depends(get_conn)):
    updates = {}
    for field in body.model_fields_set:
        value = getattr(body, field)
        if value is None:
            raise Invalid(f"{field} cannot be null")
        updates[field] = value
    return rosters.update_player(conn, player_id, **updates)


@router.delete("/teams/{team_id}", status_code=204)
def delete_team(team_id: int, conn=Depends(get_conn)):
    rosters.delete_team(conn, team_id)


@router.delete("/players/{player_id}", status_code=204)
def delete_player(player_id: int, conn=Depends(get_conn)):
    rosters.delete_player(conn, player_id)
