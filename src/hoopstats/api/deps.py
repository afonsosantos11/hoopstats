import queue
import threading

from fastapi import Request

from hoopstats.config import Settings
from hoopstats.db import open_db


class ConnectionPool:
    """Exclusive checkout pool of reusable SQLite connections, closed on app shutdown."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._available: queue.LifoQueue = queue.LifoQueue()
        self._lock = threading.Lock()
        self._connections: list = []
        self._closed = False

    def checkout(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("database pool is closed")
            try:
                return self._available.get_nowait()
            except queue.Empty:
                pass
        conn = open_db(self.settings.data_dir, initialize=False, wal_normal=self.settings.sqlite_wal_normal)
        with self._lock:
            if self._closed:
                conn.close()
                raise RuntimeError("database pool is closed")
            self._connections.append(conn)
        return conn

    def release(self, conn) -> None:
        with self._lock:
            if self._closed:
                closed = True
            else:
                self._available.put(conn)
                closed = False
        if closed:
            try:
                conn.close()
            except Exception:
                pass

    def close_all(self) -> None:
        with self._lock:
            self._closed = True
            connections = self._connections
            self._connections = []
            while True:
                try:
                    self._available.get_nowait()
                except queue.Empty:
                    break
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
    conn = pool.checkout()
    try:
        yield conn
    finally:
        try:
            if conn.in_transaction:
                conn.rollback()
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            raise
        pool.release(conn)
