from fastapi import Depends, Request

from hoopstats.api import schemas
from hoopstats.api.deps import get_conn, get_settings, get_worker
from hoopstats.api.responses import JSONAPIRouter
from hoopstats.pipeline import state

router = JSONAPIRouter(prefix="/api")


@router.post("/games/{game_id}/analysis", status_code=202, responses={202: {"model": schemas.ProcessingOut}})
def start_analysis(game_id: int, request: Request, conn=Depends(get_conn), settings=Depends(get_settings)):
    result = state.start_analysis(conn, game_id, settings)
    get_worker(request).notify()
    return result


@router.post("/games/{game_id}/analysis/restart", status_code=202, responses={202: {"model": schemas.ProcessingOut}})
def restart_analysis(game_id: int, request: Request, conn=Depends(get_conn), settings=Depends(get_settings)):
    result = state.restart_analysis(conn, game_id, settings)
    get_worker(request).notify()
    return result


@router.get("/games/{game_id}/analysis", responses={200: {"model": schemas.ProcessingOut}})
def get_analysis(game_id: int, conn=Depends(get_conn)):
    return state.get_processing(conn, game_id)
