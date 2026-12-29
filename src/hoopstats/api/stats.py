from fastapi import Depends
from fastapi.responses import JSONResponse, Response

from hoopstats import games, stats
from hoopstats.api import schemas
from hoopstats.api.deps import get_conn
from hoopstats.api.responses import JSONAPIRouter

router = JSONAPIRouter(prefix="/api")


@router.get("/games/{game_id}/pending", responses={200: {"model": schemas.PendingCountOut}})
def game_pending(game_id: int, conn=Depends(get_conn)):
    return stats.game_pending_count(conn, game_id)


@router.get("/games/{game_id}/stats", responses={200: {"model": schemas.GameStatsOut}})
def game_stats(game_id: int, conn=Depends(get_conn)):
    return stats.game_stats(conn, game_id)


@router.get("/games/{game_id}/review-state", responses={200: {"model": schemas.ReviewStateOut}})
def game_review_state(game_id: int, conn=Depends(get_conn)):
    return stats.game_review_state(conn, game_id)


@router.get("/games/{game_id}/export.csv")
def export_game_csv(game_id: int, conn=Depends(get_conn)):
    game = games.get_game(conn, game_id)
    filename = stats.export_filename(game, "csv")
    return Response(
        content=stats.game_export_csv(conn, game_id),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/games/{game_id}/export.json", responses={200: {"model": schemas.GameExportOut}})
def export_game_json(game_id: int, conn=Depends(get_conn)):
    game = games.get_game(conn, game_id)
    filename = stats.export_filename(game, "json")
    return JSONResponse(
        content=stats.game_export_json(conn, game_id),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
