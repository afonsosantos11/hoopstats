from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from hoopstats.api import calibration, compression, events, games, identity, pipeline, rosters, schemas, stats
from hoopstats.config import Settings
from hoopstats.db import init_db, open_db
from hoopstats.errors import Conflict, Invalid, NotFound
from hoopstats.pipeline import state
from hoopstats.pipeline.worker import PipelineWorker

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


def create_app(settings: Settings | None = None, *, worker: PipelineWorker | None = None) -> FastAPI:
    resolved_settings = settings or Settings.from_env()
    resolved_worker = worker or PipelineWorker(resolved_settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        init_db(resolved_settings.data_dir)
        conn = open_db(
            resolved_settings.data_dir,
            initialize=False,
            wal_normal=resolved_settings.sqlite_wal_normal,
        )
        try:
            state.recover_interrupted_jobs(conn)
        finally:
            conn.close()
        getattr(resolved_worker, "start", lambda: None)()
        yield
        getattr(resolved_worker, "stop", lambda: None)()

    app = FastAPI(lifespan=lifespan)
    app.add_middleware(compression.ResponseCompressionMiddleware)
    app.state.settings = resolved_settings
    app.state.worker = resolved_worker

    @app.exception_handler(NotFound)
    def not_found(request: Request, exc: NotFound):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(Invalid)
    def invalid(request: Request, exc: Invalid):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(Conflict)
    def conflict(request: Request, exc: Conflict):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.get("/api/health", responses={200: {"model": schemas.HealthOut}})
    def health():
        return JSONResponse(content={"status": "ok"})

    @app.get("/api/config", responses={200: {"model": schemas.ConfigOut}})
    def config():
        return JSONResponse(content={"thresholds": dict(resolved_settings.thresholds)})

    app.include_router(rosters.router)
    app.include_router(games.router)
    app.include_router(calibration.router)
    app.include_router(identity.router)
    app.include_router(events.router)
    app.include_router(stats.router)
    app.include_router(pipeline.router)

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB_DIR / "index.html")

    app.mount("/ui", StaticFiles(directory=WEB_DIR), name="ui")

    return app


app = create_app()
