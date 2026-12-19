from fastapi import APIRouter, Depends

from hoopstats import stats
from hoopstats.api.deps import get_conn

router = APIRouter(prefix="/api")


@router.get("/games/{game_id}/stats")
def game_stats(game_id: int, conn=Depends(get_conn)):
    return stats.game_stats(conn, game_id)
