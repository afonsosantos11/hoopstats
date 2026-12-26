from fastapi import Depends, Request

from hoopstats.api.deps import get_conn, get_settings, get_worker
from hoopstats.api.responses import JSONAPIRouter
from hoopstats.pipeline import state

router = JSONAPIRouter(prefix="/api")


@router.post("/games/{game_id}/analysis", status_code=202)
def start_analysis(game_id: int, request: Request, conn=Depends(get_conn), settings=Depends(get_settings)):
    result = state.start_analysis(conn, game_id, settings)
    get_worker(request).notify()
    return result


@router.post("/games/{game_id}/analysis/restart", status_code=202)
def restart_analysis(game_id: int, request: Request, conn=Depends(get_conn), settings=Depends(get_settings)):
    result = state.restart_analysis(conn, game_id, settings)
    get_worker(request).notify()
    return result


@router.get("/games/{game_id}/analysis")
def get_analysis(game_id: int, conn=Depends(get_conn)):
    return state.get_processing(conn, game_id)
