from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from hoopstats.config import Settings
from hoopstats.db import open_db
from hoopstats.errors import Conflict, Invalid, NotFound


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_conn(request: Request):
    conn = open_db(request.app.state.settings.data_dir)
    try:
        yield conn
    finally:
        conn.close()


def create_app(settings: Settings | None = None) -> FastAPI:
    from hoopstats.api import rosters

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

    return app


app = create_app()
