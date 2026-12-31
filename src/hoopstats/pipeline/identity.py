import ctypes
import ctypes.util
import glob
import math
import os
import re
import shutil
import sqlite3
import subprocess
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Protocol

import cv2
import numpy as np

from hoopstats import games
from hoopstats.errors import Invalid, NotFound
from hoopstats.pipeline.tracking import TrackingResult

JERSEY_MIN_CONFIDENCE = 0.9
JERSEY_MIN_READ_CONFIDENCE = 0.85
JERSEY_MIN_SHARE = 0.6
JERSEY_MIN_READS = 2
JERSEY_CONFLICT_CONFIDENCE = 0.5
SUGGESTION_MIN_READS = 2
SUGGESTION_MIN_SHARE = 0.6
SUGGESTION_MIN_CONFIDENCE = 0.6
SUGGESTION_MIN_READ_CONFIDENCE = 0.5
SUGGESTION_CONFLICT_CONFIDENCE = 0.5
MIN_OCR_CROP_PX = 12
OCR_UPSCALE = 3.0
OCR_MIN_DIM_PX = 64
OCR_BORDER_PX = 10

NUMBER_RE = re.compile(r"[0-9]{1,2}")
DEFAULT_JERSEY_WORKERS = max(1, min(8, os.cpu_count() or 1))


@dataclass(frozen=True)
class JerseyReading:
    number: str
    confidence: float


@dataclass(frozen=True)
class IdentitySuggestion:
    player_id: int
    number: str
    confidence: float


class JerseyReader(Protocol):
    available: bool

    def read(self, crop_bgr: np.ndarray) -> JerseyReading | None: ...


class NullJerseyReader:
    available = False

    def read(self, crop_bgr: np.ndarray) -> None:
        return None


def _parse_tsv(output: str) -> JerseyReading | None:
    best: str | None = None
    best_conf = -1.0
    for line in output.splitlines()[1:]:
        cols = line.split("\t")
        if len(cols) != 12 or cols[0] != "5":
            continue
        try:
            conf = float(cols[10])
        except ValueError:
            continue
        text = cols[11]
        if not math.isfinite(conf) or conf < 0:
            continue
        if NUMBER_RE.fullmatch(text) is None:
            continue
        if conf > best_conf:
            best_conf = conf
            best = text
    if best is None:
        return None
    return JerseyReading(best, min(1.0, best_conf / 100.0))


_TESS_LIB_RE = re.compile(r"^libtesseract\.so(?:\.\d+)*$")
_TESS_LIB_NAMES = ("libtesseract.so.5", "libtesseract.so.4", "libtesseract.so")
_TESSDATA_DIRS = (
    "share/tessdata",
    "share/tesseract-ocr/tessdata",
    "share/tesseract-ocr/5/tessdata",
    "share/tesseract-ocr/4.00/tessdata",
    "share/tesseract/tessdata",
)


class _TessUnavailable(Exception):
    pass


def _resolve_binary(binary: str) -> str | None:
    if os.path.sep in binary or (os.altsep is not None and os.altsep in binary):
        return binary if os.path.exists(binary) else None
    return shutil.which(binary)


def _is_elf(path: str) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(4) == b"\x7fELF"
    except OSError:
        return False


def _ldd_libtesseract(binary: str) -> list[str]:
    if not _is_elf(binary):
        return []
    try:
        proc = subprocess.run(["ldd", binary], capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return []
    found = []
    for line in proc.stdout.splitlines():
        match = re.search(r"libtesseract\.so\S*\s*=>\s*(\S+)", line)
        if match and os.path.isfile(match.group(1)):
            found.append(match.group(1))
    return found


def _library_candidates(binary: str) -> Iterator[str]:
    resolved = _resolve_binary(binary)
    if resolved is None:
        return
    seen: set[str] = set()

    def fresh(path: str) -> bool:
        if path in seen:
            return False
        seen.add(path)
        return True

    paths = {os.path.abspath(resolved), os.path.realpath(resolved)}
    for path in paths:
        root = os.path.dirname(os.path.dirname(path))
        for lib_dir in (os.path.join(root, "lib"), os.path.join(root, "lib64")):
            for lib_path in glob.glob(os.path.join(lib_dir, "libtesseract.so*")):
                if _TESS_LIB_RE.fullmatch(os.path.basename(lib_path)) and os.path.isfile(lib_path):
                    if fresh(lib_path):
                        yield lib_path
    for lib_path in _ldd_libtesseract(os.path.abspath(resolved)):
        if fresh(lib_path):
            yield lib_path
    found_lib = ctypes.util.find_library("tesseract")
    if found_lib and fresh(found_lib):
        yield found_lib
    for name in _TESS_LIB_NAMES:
        if fresh(name):
            yield name


def _discover_tessdata(binary: str) -> str | None:
    env = os.environ.get("TESSDATA_PREFIX", "").strip()
    if env:
        if os.path.isfile(os.path.join(env, "eng.traineddata")):
            return env
        nested = os.path.join(env, "tessdata")
        if os.path.isfile(os.path.join(nested, "eng.traineddata")):
            return nested
    resolved = _resolve_binary(binary)
    if resolved is None:
        return None
    candidates: list[str] = []
    for path in {os.path.abspath(resolved), os.path.realpath(resolved)}:
        root = os.path.dirname(os.path.dirname(path))
        candidates.extend(os.path.join(root, rel) for rel in _TESSDATA_DIRS)
    candidates.extend(
        (
            "/usr/share/tesseract-ocr/5/tessdata",
            "/usr/share/tesseract-ocr/4.00/tessdata",
            "/usr/share/tesseract-ocr/tessdata",
            "/usr/share/tessdata",
            "/usr/local/share/tessdata",
        )
    )
    for candidate in candidates:
        if os.path.isfile(os.path.join(candidate, "eng.traineddata")):
            return candidate
    return None


class _TessLibrary:
    _REQUIRED = (
        "TessBaseAPICreate",
        "TessBaseAPIDelete",
        "TessBaseAPIEnd",
        "TessBaseAPIInit3",
        "TessBaseAPISetPageSegMode",
        "TessBaseAPISetVariable",
        "TessBaseAPISetImage",
        "TessBaseAPIRecognize",
        "TessBaseAPIGetTsvText",
        "TessDeleteText",
        "TessBaseAPIClear",
    )

    def __init__(self, path: str):
        lib = ctypes.CDLL(path)
        if any(not hasattr(lib, name) for name in self._REQUIRED):
            raise OSError(f"{path} does not expose the Tesseract C API")
        lib.TessBaseAPICreate.restype = ctypes.c_void_p
        lib.TessBaseAPIDelete.argtypes = [ctypes.c_void_p]
        lib.TessBaseAPIDelete.restype = None
        lib.TessBaseAPIEnd.argtypes = [ctypes.c_void_p]
        lib.TessBaseAPIEnd.restype = None
        lib.TessBaseAPIInit3.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
        lib.TessBaseAPIInit3.restype = ctypes.c_int
        lib.TessBaseAPISetPageSegMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.TessBaseAPISetPageSegMode.restype = None
        lib.TessBaseAPISetVariable.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
        lib.TessBaseAPISetVariable.restype = ctypes.c_int
        lib.TessBaseAPISetImage.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
        ]
        lib.TessBaseAPISetImage.restype = None
        lib.TessBaseAPIRecognize.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.TessBaseAPIRecognize.restype = ctypes.c_int
        lib.TessBaseAPIGetTsvText.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.TessBaseAPIGetTsvText.restype = ctypes.c_void_p
        lib.TessDeleteText.argtypes = [ctypes.c_void_p]
        lib.TessDeleteText.restype = None
        lib.TessBaseAPIClear.argtypes = [ctypes.c_void_p]
        lib.TessBaseAPIClear.restype = None
        self._lib = lib

    def create(self) -> int | None:
        handle = self._lib.TessBaseAPICreate()
        return int(handle) if handle else None

    def init(self, handle: int, datapath: str | None) -> int:
        data = os.fsencode(datapath) if datapath else None
        return int(self._lib.TessBaseAPIInit3(handle, data, b"eng"))

    def set_page_seg_mode(self, handle: int, mode: int) -> None:
        self._lib.TessBaseAPISetPageSegMode(handle, mode)

    def set_variable(self, handle: int, name: str, value: str) -> bool:
        return bool(self._lib.TessBaseAPISetVariable(handle, name.encode(), value.encode()))

    def set_image(self, handle: int, image: np.ndarray) -> None:
        height, width = image.shape[:2]
        self._lib.TessBaseAPISetImage(
            handle,
            image.ctypes.data_as(ctypes.c_void_p),
            int(width),
            int(height),
            1,
            int(width),
        )

    def recognize(self, handle: int) -> int:
        return int(self._lib.TessBaseAPIRecognize(handle, None))

    def tsv_text(self, handle: int) -> str | None:
        ptr = self._lib.TessBaseAPIGetTsvText(handle, 0)
        if not ptr:
            return None
        try:
            return ctypes.string_at(ptr).decode("utf-8", errors="replace")
        finally:
            self._lib.TessDeleteText(ptr)

    def clear(self, handle: int) -> None:
        self._lib.TessBaseAPIClear(handle)

    def end(self, handle: int) -> None:
        self._lib.TessBaseAPIEnd(handle)

    def delete(self, handle: int) -> None:
        self._lib.TessBaseAPIDelete(handle)


def _load_tess_library(binary: str) -> _TessLibrary | None:
    for candidate in _library_candidates(binary):
        try:
            return _TessLibrary(candidate)
        except Exception:
            continue
    return None


class _TessPool:
    def __init__(self, lib: _TessLibrary, datapath: str | None):
        self._lib = lib
        self._datapath = datapath
        self._lock = threading.Lock()
        self._init_lock = threading.Lock()
        self._idle: list[int] = []
        self._all: set[int] = set()
        self._closed = False
        self._failed = False

    def _delete_handle(self, handle: int) -> None:
        try:
            self._lib.delete(handle)
        except Exception:
            pass

    def _destroy_handle(self, handle: int) -> None:
        try:
            self._lib.end(handle)
        except Exception:
            pass
        self._delete_handle(handle)

    def _create_handle(self) -> int:
        with self._init_lock:
            with self._lock:
                if self._closed or self._failed:
                    raise _TessUnavailable
            handle: int | None = None
            initialized = False
            try:
                handle = self._lib.create()
                if handle is None:
                    raise _TessUnavailable
                if self._lib.init(handle, self._datapath) != 0:
                    raise _TessUnavailable
                initialized = True
                self._lib.set_page_seg_mode(handle, 7)
                if not self._lib.set_variable(handle, "tessedit_char_whitelist", "0123456789"):
                    raise _TessUnavailable
                self._lib.set_variable(handle, "debug_file", os.devnull)
            except Exception:
                if handle is not None:
                    if initialized:
                        self._destroy_handle(handle)
                    else:
                        self._delete_handle(handle)
                with self._lock:
                    self._failed = True
                raise _TessUnavailable from None
            with self._lock:
                if self._closed or self._failed:
                    discard = True
                else:
                    discard = False
                    self._all.add(handle)
            if discard:
                self._destroy_handle(handle)
                raise _TessUnavailable
            return handle

    def read(self, image: np.ndarray) -> JerseyReading | None:
        image = np.ascontiguousarray(image)
        with self._lock:
            if self._closed or self._failed:
                raise _TessUnavailable
            handle = self._idle.pop() if self._idle else None
        if handle is None:
            handle = self._create_handle()
        try:
            self._lib.set_image(handle, image)
            if self._lib.recognize(handle) != 0:
                raise _TessUnavailable
            raw = self._lib.tsv_text(handle)
            if raw is None:
                raise _TessUnavailable
            return _parse_tsv(raw)
        finally:
            try:
                self._lib.clear(handle)
            except Exception:
                pass
            with self._lock:
                discard = self._closed
                if discard:
                    self._all.discard(handle)
                else:
                    self._idle.append(handle)
            if discard:
                self._destroy_handle(handle)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            idle = self._idle
            self._idle = []
            for handle in idle:
                self._all.discard(handle)
        for handle in idle:
            self._destroy_handle(handle)

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass


def _preprocess_crop(crop_bgr: np.ndarray) -> np.ndarray | None:
    if (
        crop_bgr is None
        or crop_bgr.size == 0
        or crop_bgr.ndim not in (2, 3)
        or crop_bgr.shape[0] < MIN_OCR_CROP_PX
        or crop_bgr.shape[1] < MIN_OCR_CROP_PX
    ):
        return None
    if crop_bgr.ndim == 3:
        channels = crop_bgr.shape[2]
        if channels == 1:
            crop_bgr = crop_bgr[:, :, 0]
        elif channels == 4:
            crop_bgr = cv2.cvtColor(crop_bgr, cv2.COLOR_BGRA2BGR)
        elif channels != 3:
            return None
    scale = max(OCR_UPSCALE, OCR_MIN_DIM_PX / min(crop_bgr.shape[:2]))
    resized = cv2.resize(crop_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY) if resized.ndim == 3 else resized
    if min(gray.shape[:2]) >= 8:
        gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    blurred = cv2.GaussianBlur(gray, (0, 0), 1.0)
    sharpened = cv2.addWeighted(gray, 1.5, blurred, -0.5, 0)
    _, binary = cv2.threshold(sharpened, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if binary.mean() < 127:
        binary = cv2.bitwise_not(binary)
    return cv2.copyMakeBorder(
        binary, OCR_BORDER_PX, OCR_BORDER_PX, OCR_BORDER_PX, OCR_BORDER_PX, cv2.BORDER_CONSTANT, value=255
    )


class TesseractJerseyReader:
    available = True

    def __init__(self, binary: str = "tesseract"):
        self._binary = binary
        self.available = os.path.isfile(binary) and os.access(binary, os.X_OK)
        # Parallel workers each spawn Tesseract; keep each subprocess single-threaded.
        self._env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
        self._pool: _TessPool | None = None
        self._pool_checked = False
        self._api_failed = False
        self._pool_lock = threading.Lock()

    def _get_pool(self) -> _TessPool | None:
        if self._api_failed:
            return None
        pool = self._pool
        if pool is not None:
            return pool
        with self._pool_lock:
            if self._api_failed:
                return None
            if not self._pool_checked:
                self._pool_checked = True
                try:
                    lib = _load_tess_library(self._binary)
                    if lib is not None:
                        self._pool = _TessPool(lib, _discover_tessdata(self._binary))
                except Exception:
                    self._pool = None
                    self._api_failed = True
            return self._pool

    def _disable_pool(self) -> None:
        with self._pool_lock:
            pool = self._pool
            self._pool = None
            self._pool_checked = True
            self._api_failed = True
        if pool is not None:
            try:
                pool.close()
            except Exception:
                pass

    def close(self) -> None:
        self._disable_pool()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def read(self, crop_bgr: np.ndarray) -> JerseyReading | None:
        binary = _preprocess_crop(crop_bgr)
        if binary is None:
            return None
        pool = self._get_pool()
        if pool is not None:
            try:
                return pool.read(binary)
            except Exception:
                self._disable_pool()
        ok, encoded = cv2.imencode(".png", binary)
        if not ok:
            return None
        try:
            proc = subprocess.run(
                [
                    self._binary,
                    "stdin",
                    "stdout",
                    "--psm",
                    "7",
                    "-c",
                    "tessedit_char_whitelist=0123456789",
                    "tsv",
                ],
                input=encoded.tobytes(),
                capture_output=True,
                env=self._env,
                timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if proc.returncode != 0:
            return None
        return _parse_tsv(proc.stdout.decode("utf-8", errors="replace"))


def default_jersey_reader() -> JerseyReader:
    configured = os.environ.get("HOOPSTATS_TESSERACT_BIN", "").strip()
    binary = configured or "tesseract"
    if os.path.sep in binary:
        found = binary if os.access(binary, os.X_OK) else None
    else:
        found = shutil.which(binary)
    if found:
        return TesseractJerseyReader(found)
    return NullJerseyReader()


def _valid_number(number) -> bool:
    return isinstance(number, str) and NUMBER_RE.fullmatch(number) is not None


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def suggest_identity(
    reads: list[dict], players_by_number: dict[str, list], team_id: int | None
) -> IdentitySuggestion | None:
    if len(reads) < SUGGESTION_MIN_READS:
        return None
    stats: dict[str, list] = {}
    for read in reads:
        number = read["number"]
        confidence = read["confidence"]
        if not _valid_number(number) or not _finite(confidence):
            continue
        entry = stats.setdefault(number, [0, 0.0])
        entry[0] += 1
        entry[1] += float(confidence)
    total = sum(entry[0] for entry in stats.values())
    if total < SUGGESTION_MIN_READS:
        return None
    top_number, (count, conf_sum) = max(stats.items(), key=lambda kv: (kv[1][0], kv[1][1] / kv[1][0]))
    if (
        count / total < SUGGESTION_MIN_SHARE
        or conf_sum / count < SUGGESTION_MIN_CONFIDENCE
        or any(read["number"] == top_number and read["confidence"] < SUGGESTION_MIN_READ_CONFIDENCE for read in reads)
        or any(read["number"] != top_number and read["confidence"] >= SUGGESTION_CONFLICT_CONFIDENCE for read in reads)
    ):
        return None
    matches = players_by_number.get(top_number, [])
    if len(matches) > 1 and team_id is not None:
        matches = [match for match in matches if match["team_id"] == team_id]
    if len(matches) != 1:
        return None
    return IdentitySuggestion(int(matches[0]["id"]), top_number, min(1.0, conf_sum / count))


def _variable_limit(conn) -> int:
    try:
        return conn.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER)
    except (AttributeError, sqlite3.Error):
        return 999


def store_jersey_reads(conn, game_id: int, reads: list[dict]) -> int:
    variable_limit = _variable_limit(conn)
    track_ids = {
        track_id
        for read in reads
        if isinstance(read, dict)
        and isinstance((track_id := read.get("track_id")), int)
        and not isinstance(track_id, bool)
    }
    track_games: dict[int, int] = {}
    if track_ids:
        chunk_size = max(1, min(500, variable_limit))
        ids = sorted(track_ids)
        for start in range(0, len(ids), chunk_size):
            chunk = ids[start : start + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(f"SELECT id, game_id FROM tracks WHERE id IN ({placeholders})", chunk)  # nosec B608
            for row in rows:
                track_games[row["id"]] = row["game_id"]
    clean = []
    for read in reads:
        if not isinstance(read, dict):
            raise Invalid("jersey read must be an object")
        try:
            track_id = read["track_id"]
            number = read["number"]
            confidence = read["confidence"]
            at_s = read["at_s"]
        except KeyError as exc:
            raise Invalid("jersey read needs track_id, number, confidence and at_s") from exc
        if isinstance(track_id, bool) or not isinstance(track_id, int):
            raise Invalid("track_id must be an integer")
        if track_id not in track_games:
            raise Invalid(f"track {track_id} not found")
        if track_games[track_id] != game_id:
            raise Invalid(f"track {track_id} does not belong to game {game_id}")
        if not _valid_number(number):
            raise Invalid("jersey number must be 1 or 2 digits")
        if not _finite(confidence) or not 0 <= confidence <= 1:
            raise Invalid("confidence must be in [0, 1]")
        if not _finite(at_s) or at_s < 0:
            raise Invalid("at_s must be >= 0")
        clean.append((track_id, number, float(confidence), float(at_s)))
    chunk_rows = max(1, min(500, variable_limit // 4))
    if clean:
        with conn:
            for start in range(0, len(clean), chunk_rows):
                rows_chunk = clean[start : start + chunk_rows]
                placeholders = ",".join("(?, ?, ?, ?)" for _ in rows_chunk)
                params = [value for row in rows_chunk for value in row]
                conn.execute(
                    f"INSERT INTO jersey_reads (track_id, number, confidence, at_s) VALUES {placeholders}",  # nosec B608
                    params,
                )
    return len(clean)


def record_reads_from_tracks(
    conn,
    game_id: int,
    result: TrackingResult,
    reader: JerseyReader,
    *,
    max_workers: int | None = None,
    progress: Callable[[int, int], None] | None = None,
    track_ids: set[int] | None = None,
) -> int:
    workers = DEFAULT_JERSEY_WORKERS if max_workers is None else max_workers
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise Invalid("max_workers must be a positive integer")
    if not getattr(reader, "available", True):
        return 0
    items: list[tuple[int, float, np.ndarray]] = []
    for track in result.tracks:
        if track.kind != "player" or track.db_track_id is None:
            continue
        if track_ids is not None and track.db_track_id not in track_ids:
            continue
        for at_s, crop in track.crops:
            items.append((track.db_track_id, float(at_s), crop))
    total = len(items)

    def collect(track_id: int, at_s: float, reading: JerseyReading | None) -> dict | None:
        if reading is None:
            return None
        if not _valid_number(reading.number) or not _finite(reading.confidence):
            return None
        if not 0 <= reading.confidence <= 1 or not _finite(at_s) or at_s < 0:
            return None
        return {
            "track_id": track_id,
            "number": reading.number,
            "confidence": float(reading.confidence),
            "at_s": at_s,
        }

    reads: list[dict] = []
    done = 0
    if workers == 1 or total <= 1:
        for track_id, at_s, crop in items:
            row = collect(track_id, at_s, reader.read(crop))
            if row is not None:
                reads.append(row)
            done += 1
            if progress is not None:
                progress(done, total)
    else:
        with ThreadPoolExecutor(max_workers=min(workers, total)) as pool:
            futures = {pool.submit(reader.read, crop): (track_id, at_s) for track_id, at_s, crop in items}
            for future in as_completed(futures):
                track_id, at_s = futures[future]
                row = collect(track_id, at_s, future.result())
                if row is not None:
                    reads.append(row)
                done += 1
                if progress is not None:
                    progress(done, total)
    return store_jersey_reads(conn, game_id, reads)


def auto_assign_identities(conn, game_id: int) -> dict:
    variable_limit = _variable_limit(conn)
    chunk_ids = max(1, min(500, variable_limit - 1))
    game = games.get_game(conn, game_id)
    team_ids = games.game_team_ids(game)
    unassigned_by_track: dict[int, list[int]] = {}
    track_team_by_id: dict[int, int | None] = {}
    for segment in conn.execute(
        """
        SELECT ts.id, ts.track_id, t.team_id
        FROM track_segments ts
        JOIN tracks t ON t.id = ts.track_id
        WHERE t.game_id = ? AND t.kind = 'player' AND ts.player_id IS NULL
        ORDER BY ts.track_id, ts.start_s, ts.id
        """,
        (game_id,),
    ):
        track_id = segment["track_id"]
        unassigned_by_track.setdefault(track_id, []).append(segment["id"])
        track_team_by_id[track_id] = segment["team_id"]
    if not unassigned_by_track:
        return {"assigned": 0, "unresolved": 0}
    reads_by_track: dict[int, list] = {}
    candidate_tracks = list(unassigned_by_track)
    for start in range(0, len(candidate_tracks), chunk_ids):
        chunk = candidate_tracks[start : start + chunk_ids]
        placeholders = ",".join("?" for _ in chunk)
        for read in conn.execute(
            f"""
            SELECT r.track_id, r.number, r.confidence
            FROM jersey_reads r
            WHERE r.track_id IN ({placeholders})
            ORDER BY r.track_id, r.id
            """,  # nosec B608
            chunk,
        ):
            reads_by_track.setdefault(read["track_id"], []).append(read)
    players_by_number: dict[str, list] = {}
    for player in conn.execute("SELECT id, team_id, number FROM players WHERE team_id IN (?, ?) ORDER BY id", team_ids):
        players_by_number.setdefault(player["number"], []).append(player)
    track_updates: dict[int, list[int]] = {}
    segment_updates: dict[int, list[int]] = {}
    assigned = 0
    unresolved = 0
    for track_id, unassigned_ids in unassigned_by_track.items():
        reads = reads_by_track.get(track_id, [])
        if len(reads) < JERSEY_MIN_READS:
            unresolved += 1
            continue
        stats: dict[str, list] = {}
        for read in reads:
            entry = stats.setdefault(read["number"], [0, 0.0])
            entry[0] += 1
            entry[1] += read["confidence"]
        top_number, (count, conf_sum) = max(stats.items(), key=lambda kv: (kv[1][0], kv[1][1] / kv[1][0]))
        if (
            count / len(reads) < JERSEY_MIN_SHARE
            or conf_sum / count < JERSEY_MIN_CONFIDENCE
            or any(read["number"] == top_number and read["confidence"] < JERSEY_MIN_READ_CONFIDENCE for read in reads)
        ):
            unresolved += 1
            continue
        # Do not auto-assign when another jersey number also has substantial confidence.
        if any(read["number"] != top_number and read["confidence"] >= JERSEY_CONFLICT_CONFIDENCE for read in reads):
            unresolved += 1
            continue
        matches = players_by_number.get(top_number, [])
        if len(matches) > 1:
            matches = [m for m in matches if m["team_id"] == track_team_by_id[track_id]]
        if len(matches) != 1:
            unresolved += 1
            continue
        player = matches[0]
        track_updates.setdefault(player["team_id"], []).append(track_id)
        segment_updates.setdefault(player["id"], []).extend(unassigned_ids)
        assigned += 1
    with conn:
        for team_id, track_ids in track_updates.items():
            for start in range(0, len(track_ids), chunk_ids):
                chunk = track_ids[start : start + chunk_ids]
                placeholders = ",".join("?" for _ in chunk)
                conn.execute(f"UPDATE tracks SET team_id = ? WHERE id IN ({placeholders})", (team_id, *chunk))  # nosec B608
        for player_id, segment_ids in segment_updates.items():
            for start in range(0, len(segment_ids), chunk_ids):
                chunk = segment_ids[start : start + chunk_ids]
                placeholders = ",".join("?" for _ in chunk)
                conn.execute(
                    f"UPDATE track_segments SET player_id = ? WHERE id IN ({placeholders})",  # nosec B608
                    (player_id, *chunk),
                )
    return {"assigned": assigned, "unresolved": unresolved}


def list_jersey_reads(conn, game_id: int) -> list[dict]:
    if conn.execute("SELECT 1 FROM games WHERE id = ?", (game_id,)).fetchone() is None:
        raise NotFound(f"game {game_id} not found")
    rows = conn.execute(
        "SELECT r.id, r.track_id, r.number, r.confidence, r.at_s FROM jersey_reads r "
        "JOIN tracks t ON t.id = r.track_id WHERE t.game_id = ? ORDER BY r.track_id, r.at_s, r.id",
        (game_id,),
    ).fetchall()
    return [
        {
            "id": row["id"],
            "track_id": row["track_id"],
            "number": row["number"],
            "confidence": row["confidence"],
            "at_s": row["at_s"],
        }
        for row in rows
    ]
