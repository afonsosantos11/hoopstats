from fastapi import Request

from hoopstats.config import Settings
from hoopstats.db import open_db


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_worker(request: Request):
    return request.app.state.worker


def get_conn(request: Request):
    conn = open_db(request.app.state.settings.data_dir, initialize=False)
    try:
        yield conn
    finally:
        conn.close()
