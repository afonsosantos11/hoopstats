import math
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Protocol

import cv2
import numpy as np

from hoopstats import games
from hoopstats.errors import Invalid, NotFound
from hoopstats.pipeline.tracking import TrackingResult

JERSEY_MIN_CONFIDENCE = 0.8
JERSEY_MIN_SHARE = 0.6

NUMBER_RE = re.compile(r"[0-9]{1,2}")
DEFAULT_JERSEY_WORKERS = max(1, min(8, os.cpu_count() or 1))


@dataclass(frozen=True)
class JerseyReading:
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


class TesseractJerseyReader:
    available = True

    def __init__(self, binary: str = "tesseract"):
        self._binary = binary
        # Parallel workers each spawn Tesseract; keep each subprocess single-threaded.
        self._env = {**os.environ, "OMP_THREAD_LIMIT": "1"}

    def read(self, crop_bgr: np.ndarray) -> JerseyReading | None:
        crop = cv2.resize(crop_bgr, None, fx=3.0, fy=3.0, interpolation=cv2.INTER_CUBIC)
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
        _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        if binary.mean() < 127:
            binary = cv2.bitwise_not(binary)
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


def store_jersey_reads(conn, game_id: int, reads: list[dict]) -> int:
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
        track = conn.execute("SELECT game_id FROM tracks WHERE id = ?", (track_id,)).fetchone()
        if track is None:
            raise Invalid(f"track {track_id} not found")
        if track["game_id"] != game_id:
            raise Invalid(f"track {track_id} does not belong to game {game_id}")
        if not _valid_number(number):
            raise Invalid("jersey number must be 1 or 2 digits")
        if not _finite(confidence) or not 0 <= confidence <= 1:
            raise Invalid("confidence must be in [0, 1]")
        if not _finite(at_s) or at_s < 0:
            raise Invalid("at_s must be >= 0")
        clean.append((track_id, number, float(confidence), float(at_s)))
    with conn:
        conn.executemany(
            "INSERT INTO jersey_reads (track_id, number, confidence, at_s) VALUES (?, ?, ?, ?)",
            clean,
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
    game = games.get_game(conn, game_id)
    team_ids = games.game_team_ids(game)
    rows = conn.execute("SELECT * FROM tracks WHERE game_id = ? AND kind = 'player' ORDER BY id", (game_id,)).fetchall()
    segments_by_track: dict[int, list] = {}
    for segment in conn.execute(
        """
        SELECT ts.id, ts.track_id, ts.player_id
        FROM track_segments ts
        JOIN tracks t ON t.id = ts.track_id
        WHERE t.game_id = ? AND t.kind = 'player'
        ORDER BY ts.track_id, ts.start_s, ts.id
        """,
        (game_id,),
    ):
        segments_by_track.setdefault(segment["track_id"], []).append(segment)
    reads_by_track: dict[int, list] = {}
    for read in conn.execute(
        """
        SELECT r.track_id, r.number, r.confidence
        FROM jersey_reads r
        JOIN tracks t ON t.id = r.track_id
        WHERE t.game_id = ? AND t.kind = 'player'
        ORDER BY r.track_id, r.id
        """,
        (game_id,),
    ):
        reads_by_track.setdefault(read["track_id"], []).append(read)
    players_by_number: dict[str, list] = {}
    for player in conn.execute("SELECT id, team_id, number FROM players WHERE team_id IN (?, ?) ORDER BY id", team_ids):
        players_by_number.setdefault(player["number"], []).append(player)
    track_updates: list[tuple[int, int]] = []
    segment_updates: list[tuple[int, int]] = []
    assigned = 0
    unresolved = 0
    for track in rows:
        unassigned = [s for s in segments_by_track.get(track["id"], ()) if s["player_id"] is None]
        if not unassigned:
            continue
        reads = reads_by_track.get(track["id"], [])
        if not reads:
            unresolved += 1
            continue
        stats: dict[str, list] = {}
        for read in reads:
            entry = stats.setdefault(read["number"], [0, 0.0])
            entry[0] += 1
            entry[1] += read["confidence"]
        top_number, (count, conf_sum) = max(stats.items(), key=lambda kv: (kv[1][0], kv[1][1] / kv[1][0]))
        if count / len(reads) < JERSEY_MIN_SHARE or conf_sum / count < JERSEY_MIN_CONFIDENCE:
            unresolved += 1
            continue
        matches = players_by_number.get(top_number, [])
        if len(matches) > 1:
            matches = [m for m in matches if m["team_id"] == track["team_id"]]
        if len(matches) != 1:
            unresolved += 1
            continue
        player = matches[0]
        track_updates.append((player["team_id"], track["id"]))
        segment_updates.extend((player["id"], segment["id"]) for segment in unassigned)
        assigned += 1
    with conn:
        if track_updates:
            conn.executemany("UPDATE tracks SET team_id = ? WHERE id = ?", track_updates)
        if segment_updates:
            conn.executemany("UPDATE track_segments SET player_id = ? WHERE id = ?", segment_updates)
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
