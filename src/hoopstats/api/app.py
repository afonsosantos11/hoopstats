from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from hoopstats.api import calibration, events, games, identity, pipeline, rosters, stats
from hoopstats.config import Settings
from hoopstats.errors import Conflict, Invalid, NotFound
from hoopstats.pipeline.worker import PipelineWorker


def create_app(settings: Settings | None = None, *, worker: PipelineWorker | None = None) -> FastAPI:
    resolved_settings = settings or Settings.from_env()
    resolved_worker = worker or PipelineWorker(resolved_settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        getattr(resolved_worker, "stop", lambda: None)()

    app = FastAPI(lifespan=lifespan)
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

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    app.include_router(rosters.router)
    app.include_router(games.router)
    app.include_router(calibration.router)
    app.include_router(identity.router)
    app.include_router(events.router)
    app.include_router(stats.router)
    app.include_router(pipeline.router)

    return app


app = create_app()
