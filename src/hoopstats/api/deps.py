import threading

from fastapi import Request

from hoopstats.config import Settings
from hoopstats.db import open_db


class ConnectionPool:
    """One reusable SQLite connection per request-worker thread, closed on app shutdown."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._local = threading.local()
        self._lock = threading.Lock()
        self._connections: list = []

    def get(self):
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = open_db(self.settings.data_dir, initialize=False, wal_normal=self.settings.sqlite_wal_normal)
            self._local.conn = conn
            with self._lock:
                self._connections.append(conn)
        return conn

    def close_all(self) -> None:
        with self._lock:
            connections = self._connections
            self._connections = []
        for conn in connections:
            try:
                conn.close()
            except Exception:
                pass


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_worker(request: Request):
    return request.app.state.worker


def get_conn(request: Request):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        settings = request.app.state.settings
        conn = open_db(settings.data_dir, initialize=False, wal_normal=settings.sqlite_wal_normal)
        try:
            yield conn
        finally:
            conn.close()
        return
    conn = pool.get()
    try:
        yield conn
    finally:
        if conn.in_transaction:
            conn.rollback()
