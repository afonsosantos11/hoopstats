from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from hoopstats.api import calibration, events, games, identity, rosters, stats
from hoopstats.api.deps import get_conn, get_settings
from hoopstats.config import Settings
from hoopstats.errors import Conflict, Invalid, NotFound


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI()
    app.state.settings = settings or Settings.from_env()

    @app.exception_handler(NotFound)
    def not_found(request: Request, exc: NotFound):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(Invalid)
    def invalid(request: Request, exc: Invalid):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(Conflict)
    def conflict(request: Request, exc: Conflict):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    app.include_router(rosters.router)
    app.include_router(games.router)
    app.include_router(calibration.router)
    app.include_router(identity.router)
    app.include_router(events.router)
    app.include_router(stats.router)

    return app


app = create_app()
