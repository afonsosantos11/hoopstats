from fastapi import FastAPI, Request

from hoopstats.config import Settings
from hoopstats.db import open_db


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_conn(request: Request):
    conn = open_db(request.app.state.settings.data_dir)
    try:
        yield conn
    finally:
        conn.close()


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI()
    app.state.settings = settings or Settings.from_env()

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    return app


app = create_app()
