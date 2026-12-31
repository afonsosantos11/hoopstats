import queue
import threading

from fastapi import Request

from hoopstats.config import Settings
from hoopstats.db import open_db

_DEFAULT_MAX_CONNECTIONS = 8


class ConnectionPool:
    """Exclusive checkout pool of reusable SQLite connections, closed on app shutdown."""

    def __init__(self, settings: Settings, *, max_connections: int = _DEFAULT_MAX_CONNECTIONS) -> None:
        if max_connections < 1:
            raise ValueError("max_connections must be positive")
        self.settings = settings
        self.max_connections = max_connections
        self._available: queue.LifoQueue = queue.LifoQueue()
        self._cond = threading.Condition()
        self._connections: list = []
        self._closed = False

    @staticmethod
    def _close_quietly(conn) -> None:
        try:
            conn.close()
        except Exception:
            pass

    def checkout(self):
        with self._cond:
            while True:
                if self._closed:
                    raise RuntimeError("database pool is closed")
                try:
                    return self._available.get_nowait()
                except queue.Empty:
                    pass
                if len(self._connections) < self.max_connections:
                    conn = open_db(
                        self.settings.data_dir,
                        initialize=False,
                        wal_normal=self.settings.sqlite_wal_normal,
                    )
                    if self._closed:
                        conn.close()
                        raise RuntimeError("database pool is closed")
                    self._connections.append(conn)
                    return conn
                self._cond.wait()

    def release(self, conn) -> None:
        close = False
        with self._cond:
            if self._closed:
                close = True
                try:
                    self._connections.remove(conn)
                except ValueError:
                    pass
            else:
                self._available.put(conn)
            self._cond.notify()
        if close:
            self._close_quietly(conn)

    def discard(self, conn) -> None:
        with self._cond:
            try:
                self._connections.remove(conn)
            except ValueError:
                pass
            self._cond.notify()
        self._close_quietly(conn)

    def close_all(self) -> None:
        with self._cond:
            self._closed = True
            connections = self._connections
            self._connections = []
            while True:
                try:
                    self._available.get_nowait()
                except queue.Empty:
                    break
            self._cond.notify_all()
        for conn in connections:
            self._close_quietly(conn)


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
            pool.discard(conn)
            raise
        pool.release(conn)
