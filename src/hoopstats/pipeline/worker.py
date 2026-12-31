import logging
import sqlite3
import threading
from collections import OrderedDict

from hoopstats.config import Settings
from hoopstats.db import open_db
from hoopstats.pipeline import detect, identity, runner, state

logger = logging.getLogger(__name__)
_DETECTOR_CACHE_MAX_ENTRIES = 4


class PipelineWorker:
    def __init__(
        self,
        settings: Settings,
        *,
        detector_factory=detect.default_detector_factory,
        jersey_reader_factory=identity.default_jersey_reader,
    ) -> None:
        self.settings = settings
        self._jersey_reader_factory = jersey_reader_factory
        self._jersey_reader = None
        self._detector_factory = detector_factory
        self._detectors: OrderedDict[tuple, object] = OrderedDict()
        self._lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._conn: sqlite3.Connection | None = None

    def _get_jersey_reader(self):
        # Reuse one reader/pool per worker so Tesseract initializes once across games.
        if self._jersey_reader is None:
            self._jersey_reader = self._jersey_reader_factory()
        return self._jersey_reader

    def _get_detector_factory(self):
        # Reuse real YOLO models across games; custom/test factories keep per-job construction.
        if self._detector_factory is not detect.default_detector_factory:
            return self._detector_factory

        def cached(device=None, model_name=None, imgsz=None, ball_conf=None, tensorrt=None, engine_dir=None):
            source = detect._resolve_model_source(model_name or detect.DEFAULT_TRACK_MODEL)
            try:
                st = source.stat() if source is not None else None
            except OSError:
                st = None
            source_sig = (str(source), st.st_mtime_ns, st.st_size) if source is not None and st is not None else None
            key = (device, model_name, imgsz, ball_conf, tensorrt, engine_dir, source_sig)
            detector = self._detectors.get(key)
            if detector is None:
                detector = detect.default_detector_factory(
                    device=device,
                    model_name=model_name,
                    imgsz=imgsz,
                    ball_conf=ball_conf,
                    tensorrt=tensorrt,
                    engine_dir=engine_dir,
                )
                self._detectors[key] = detector
                if len(self._detectors) > _DETECTOR_CACHE_MAX_ENTRIES:
                    self._detectors.popitem(last=False)
            else:
                self._detectors.move_to_end(key)
            return detector

        return cached

    def run_once(self) -> bool:
        with self._run_lock:
            return self._run_once()

    def _run_once(self) -> bool:
        if self._conn is None:
            self._conn = open_db(self.settings.data_dir, wal_normal=self.settings.sqlite_wal_normal)
        conn = self._conn
        job = state.claim_next_job(conn)
        if job is None:
            return False
        game_id, kind = job
        try:
            if kind == "full":
                runner.run_analysis(
                    conn,
                    self.settings,
                    game_id,
                    detector_factory=self._get_detector_factory(),
                    jersey_reader_factory=self._get_jersey_reader,
                )
            else:
                runner.run_redetect(conn, self.settings, game_id)
        except Exception as exc:
            logger.exception("pipeline job failed for game %s", game_id)
            message = str(exc).strip() or exc.__class__.__name__
            try:
                state.fail_job(conn, game_id, message)
            except Exception:
                logger.exception("could not record failure for game %s", game_id)
                # the worker loop must survive a failed failure-record
        return True

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            try:
                idle = not self.run_once()
            except Exception:
                logger.exception("pipeline worker iteration failed")
                self._stop.wait(0.2)
                continue
            if idle:
                self._wake.wait(5.0)

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def notify(self) -> None:
        self.start()
        self._wake.set()

    def stop(self) -> None:
        with self._lock:
            self._stop.set()
            self._wake.set()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            # shortcut: shutdown waits 5s; long analyses may keep their daemon thread until process exit.
            thread.join(timeout=5)
        with self._lock:
            if self._thread is thread and not (thread is not None and thread.is_alive()):
                self._thread = None
                reader = self._jersey_reader
                self._jersey_reader = None
                if reader is not None:
                    close = getattr(reader, "close", None)
                    if callable(close):
                        try:
                            close()
                        except Exception:
                            logger.exception("could not close jersey reader")
                if self._conn is not None:
                    self._conn.close()
                    self._conn = None
