import json
import logging
import math
import re
import shutil
import sqlite3
import tempfile
from bisect import bisect_right
from pathlib import Path
from typing import BinaryIO

from hoopstats.config import (
    MAX_TRACK_IMGSZ,
    MIN_TRACK_IMGSZ,
    YOLO_MODEL_RE,
    Settings,
)
from hoopstats.errors import Conflict, Invalid, NotFound, PayloadTooLarge

logger = logging.getLogger(__name__)

COURT_STANDARDS = {"FIBA": (28.0, 15.0), "NBA": (28.65, 15.24)}
GAME_STATUSES = ("created", "uploaded", "processing", "ready", "failed")
MAX_TRACK_FPS = 120.0
TRACK_DEVICES = {"auto", "cpu", "cuda", "mps"}
TRACK_DEVICE_RE = re.compile(r"cuda:[0-9]+")
VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"}
VIDEO_CONTENT_TYPES = {
    ".mp4": {"video/mp4"},
    ".mov": {"video/quicktime"},
    ".m4v": {"video/x-m4v", "video/mp4"},
    ".mkv": {"video/x-matroska"},
    ".webm": {"video/webm"},
    ".avi": {"video/x-msvideo", "video/avi", "video/msvideo"},
}
_GENERIC_CONTENT_TYPES = {None, "", "application/octet-stream"}
_CLEAR_TOKENS = {"", "auto", "default"}
_DEVICE_CLEAR_TOKENS = {"", "default"}


def _clean_tracking_fps(value) -> float | None:
    if isinstance(value, str):
        raw = value.strip().lower()
        if raw in _CLEAR_TOKENS:
            return None
        try:
            value = float(raw)
        except ValueError as exc:
            raise Invalid("tracking_fps must be a number") from exc
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not 0 < value <= MAX_TRACK_FPS
    ):
        raise Invalid(f"tracking_fps must be a finite number in (0, {MAX_TRACK_FPS:g}]")
    return float(value)


def _clean_tracking_batch_size(value) -> int | None:
    if isinstance(value, str):
        raw = value.strip().lower()
        if raw in _CLEAR_TOKENS:
            return None
        try:
            value = int(raw)
        except ValueError as exc:
            raise Invalid("tracking_batch_size must be a positive integer") from exc
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise Invalid("tracking_batch_size must be a positive integer")
    return value


def _clean_tracking_device(value) -> str | None:
    if isinstance(value, str):
        raw = value.strip().lower()
        if raw in _DEVICE_CLEAR_TOKENS:
            return None
        if raw in TRACK_DEVICES or TRACK_DEVICE_RE.fullmatch(raw):
            return raw
    raise Invalid("tracking_device must be auto, cpu, cuda, cuda:<n> or mps")


def _clean_tracking_model(value) -> str | None:
    if not isinstance(value, str):
        raise Invalid("tracking_model must be a YOLO .pt filename such as yolo11s.pt")
    raw = value.strip()
    if raw.lower() in _CLEAR_TOKENS:
        return None
    if not YOLO_MODEL_RE.fullmatch(raw):
        raise Invalid("tracking_model must be a YOLO .pt filename such as yolo11s.pt")
    return raw


def _clean_tracking_imgsz(value) -> int | None:
    if isinstance(value, str):
        raw = value.strip().lower()
        if raw in _CLEAR_TOKENS:
            return None
        try:
            value = int(raw)
        except ValueError as exc:
            raise Invalid(f"tracking_imgsz must be an integer in [{MIN_TRACK_IMGSZ}, {MAX_TRACK_IMGSZ}]") from exc
    if isinstance(value, bool) or not isinstance(value, int) or not MIN_TRACK_IMGSZ <= value <= MAX_TRACK_IMGSZ:
        raise Invalid(f"tracking_imgsz must be an integer in [{MIN_TRACK_IMGSZ}, {MAX_TRACK_IMGSZ}]")
    return value


def _clean_tracking_ball_conf(value) -> float | None:
    if isinstance(value, str):
        raw = value.strip().lower()
        if raw in _CLEAR_TOKENS:
            return None
        try:
            value = float(raw)
        except ValueError as exc:
            raise Invalid("tracking_ball_conf must be a finite number in (0, 1]") from exc
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < value <= 1:
        raise Invalid("tracking_ball_conf must be a finite number in (0, 1]")
    return float(value)


def _clean_title(title: str) -> str:
    if not isinstance(title, str) or not title.strip():
        raise Invalid("title must not be empty")
    return title.strip()


def _game_dict(row: sqlite3.Row) -> dict:
    data = dict(row)
    return {
        "id": row["id"],
        "title": row["title"],
        "home_team_id": row["home_team_id"],
        "away_team_id": row["away_team_id"],
        "court_standard": row["court_standard"],
        "video_path": row["video_path"],
        "duration_s": row["duration_s"],
        "fps": row["fps"],
        "tracking_fps": data.get("tracking_fps"),
        "tracking_batch_size": data.get("tracking_batch_size"),
        "tracking_device": data.get("tracking_device"),
        "tracking_model": data.get("tracking_model"),
        "tracking_imgsz": data.get("tracking_imgsz"),
        "tracking_ball_conf": data.get("tracking_ball_conf"),
        "swap_teams": bool(data.get("swap_teams")),
        "status": row["status"],
        "capabilities": json.loads(row["capabilities_json"]),
        "periods": json.loads(row["periods_json"]),
        "calibration": json.loads(row["calibration_json"]) if row["calibration_json"] is not None else None,
        "camera_preset_id": row["camera_preset_id"],
        "created_at": row["created_at"],
    }


def create_game(
    conn: sqlite3.Connection,
    title: str,
    home_team_id: int,
    away_team_id: int,
    court_standard: str = "FIBA",
) -> dict:
    title = _clean_title(title)
    if home_team_id == away_team_id:
        raise Invalid("home and away teams must differ")
    for team_id in (home_team_id, away_team_id):
        if conn.execute("SELECT 1 FROM teams WHERE id = ?", (team_id,)).fetchone() is None:
            raise Invalid(f"team {team_id} not found")
    if court_standard not in COURT_STANDARDS:
        raise Invalid(f"unknown court standard {court_standard!r}")
    with conn:
        cur = conn.execute(
            "INSERT INTO games (title, home_team_id, away_team_id, court_standard) VALUES (?, ?, ?, ?)",
            (title, home_team_id, away_team_id, court_standard),
        )
    assert cur.lastrowid is not None
    return get_game(conn, cur.lastrowid)


def game_team_ids(game: dict) -> tuple[int, int]:
    return (game["home_team_id"], game["away_team_id"])


def get_game(conn: sqlite3.Connection, game_id: int) -> dict:
    row = conn.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone()
    if row is None:
        raise NotFound(f"game {game_id} not found")
    return _game_dict(row)


def list_games(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT * FROM games ORDER BY id").fetchall()
    return [_game_dict(row) for row in rows]


def list_games_overview(conn: sqlite3.Connection) -> dict:
    listed = list_games(conn)
    pending = {
        row["game_id"]: row["count"]
        for row in conn.execute(
            "SELECT game_id, COUNT(*) AS count FROM events WHERE status = 'pending' GROUP BY game_id"
        )
    }
    processing = {
        row["game_id"]: row
        for row in conn.execute("SELECT game_id, status, stage, progress, eta_s, kind, error FROM processing")
    }
    summaries = {}
    for game in listed:
        row = processing.get(game["id"])
        summaries[game["id"]] = {
            "pending": pending.get(game["id"], 0),
            "status": row["status"] if row is not None else "idle",
            "stage": row["stage"] if row is not None else None,
            "progress": row["progress"] if row is not None else 0,
            "eta_s": row["eta_s"] if row is not None else None,
            "kind": row["kind"] if row is not None else None,
            "error": row["error"] if row is not None else None,
        }
    return {"games": listed, "summaries": summaries}


def update_game(
    conn: sqlite3.Connection,
    game_id: int,
    *,
    title: str | None = None,
    court_standard: str | None = None,
    tracking_fps: float | str | None = None,
    tracking_batch_size: int | str | None = None,
    tracking_device: str | None = None,
    tracking_model: str | None = None,
    tracking_imgsz: int | str | None = None,
    tracking_ball_conf: float | str | None = None,
) -> dict:
    game = get_game(conn, game_id)
    if title is not None:
        title = _clean_title(title)
    if court_standard is not None and court_standard not in COURT_STANDARDS:
        raise Invalid(f"unknown court standard {court_standard!r}")
    fields = (
        title,
        court_standard,
        tracking_fps,
        tracking_batch_size,
        tracking_device,
        tracking_model,
        tracking_imgsz,
        tracking_ball_conf,
    )
    if all(v is None for v in fields):
        return game
    fps = game["tracking_fps"] if tracking_fps is None else _clean_tracking_fps(tracking_fps)
    batch_size = (
        game["tracking_batch_size"] if tracking_batch_size is None else _clean_tracking_batch_size(tracking_batch_size)
    )
    device = game["tracking_device"] if tracking_device is None else _clean_tracking_device(tracking_device)
    model = game["tracking_model"] if tracking_model is None else _clean_tracking_model(tracking_model)
    imgsz = game["tracking_imgsz"] if tracking_imgsz is None else _clean_tracking_imgsz(tracking_imgsz)
    ball_conf = (
        game["tracking_ball_conf"] if tracking_ball_conf is None else _clean_tracking_ball_conf(tracking_ball_conf)
    )
    clear_calibration = court_standard is not None and court_standard != game["court_standard"]
    with conn:
        conn.execute(
            """
            UPDATE games
            SET title = ?, court_standard = ?,
                calibration_json = CASE WHEN ? THEN NULL ELSE calibration_json END,
                camera_preset_id = CASE WHEN ? THEN NULL ELSE camera_preset_id END,
                tracking_fps = ?, tracking_batch_size = ?, tracking_device = ?,
                tracking_model = ?, tracking_imgsz = ?, tracking_ball_conf = ?
            WHERE id = ?
            """,
            (
                game["title"] if title is None else title,
                game["court_standard"] if court_standard is None else court_standard,
                clear_calibration,
                clear_calibration,
                fps,
                batch_size,
                device,
                model,
                imgsz,
                ball_conf,
                game_id,
            ),
        )
    return get_game(conn, game_id)


def swap_team_labels(conn: sqlite3.Connection, game_id: int, swapped: bool) -> dict:
    game = get_game(conn, game_id)
    if game["swap_teams"] == bool(swapped):
        return game
    home, away = game["home_team_id"], game["away_team_id"]
    with conn:
        conn.execute("UPDATE games SET swap_teams = ? WHERE id = ?", (int(bool(swapped)), game_id))
        conn.execute(
            """
            UPDATE tracks
            SET team_id = CASE team_id WHEN ? THEN ? WHEN ? THEN ? ELSE team_id END
            WHERE game_id = ?
            """,
            (home, away, away, home, game_id),
        )
        conn.execute(
            """
            UPDATE events
            SET team_id = CASE team_id WHEN ? THEN ? WHEN ? THEN ? ELSE team_id END
            WHERE game_id = ?
            """,
            (home, away, away, home, game_id),
        )
    return get_game(conn, game_id)


def set_video_meta(conn: sqlite3.Connection, game_id: int, *, duration_s: float, fps: float) -> dict:
    get_game(conn, game_id)
    for name, value in (("duration_s", duration_s), ("fps", fps)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise Invalid(f"{name} must be a finite positive number")
    with conn:
        conn.execute(
            "UPDATE games SET duration_s = ?, fps = ? WHERE id = ?",
            (float(duration_s), float(fps), game_id),
        )
    return get_game(conn, game_id)


def set_periods(conn: sqlite3.Connection, game_id: int, periods: list[dict]) -> dict:
    get_game(conn, game_id)
    clean = []
    prev_end = None
    for period in periods:
        try:
            raw_label = period["label"]
            raw_start = period["start_s"]
            raw_end = period["end_s"]
        except (KeyError, TypeError) as exc:
            raise Invalid("period needs label, start_s and end_s") from exc
        if isinstance(raw_start, bool) or isinstance(raw_end, bool):
            raise Invalid("period times must be numbers")
        try:
            start = float(raw_start)
            end = float(raw_end)
        except (TypeError, ValueError) as exc:
            raise Invalid("period needs label, start_s and end_s") from exc
        if not isinstance(raw_label, str) or not raw_label.strip():
            raise Invalid("period label must not be empty")
        if not math.isfinite(start) or not math.isfinite(end):
            raise Invalid("period times must be finite")
        if start < 0:
            raise Invalid("period start_s must be >= 0")
        if end <= start:
            raise Invalid("period end_s must be greater than start_s")
        if prev_end is not None and start < prev_end:
            raise Invalid("periods must be sorted by start_s and not overlap")
        clean.append({"label": raw_label.strip(), "start_s": start, "end_s": end})
        prev_end = end
    with conn:
        conn.execute("UPDATE games SET periods_json = ? WHERE id = ?", (json.dumps(clean), game_id))
    return get_game(conn, game_id)


def period_at(periods: list[dict], t: float) -> str | None:
    """Return the label of the period containing t; periods must be sorted by start_s and non-overlapping."""
    position = bisect_right(periods, t, key=lambda period: period["start_s"]) - 1
    if position >= 0:
        period = periods[position]
        if period["start_s"] <= t < period["end_s"]:
            return period["label"]
    return None


def game_dir(settings: Settings, game_id: int) -> Path:
    return settings.data_dir / "games" / str(game_id)


def _video_suffix(filename: str, content_type: str | None) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix not in VIDEO_SUFFIXES:
        raise Invalid(f"unsupported video file extension {Path(filename).suffix!r}")
    mime = content_type.split(";", 1)[0].strip().lower() if content_type is not None else None
    if mime not in _GENERIC_CONTENT_TYPES and mime not in VIDEO_CONTENT_TYPES[suffix]:
        raise Invalid(f"unsupported content type {mime!r} for {suffix} video")
    return suffix


def save_video(
    conn: sqlite3.Connection,
    settings: Settings,
    game_id: int,
    filename: str,
    stream: BinaryIO,
    content_type: str | None = None,
) -> dict:
    from hoopstats.pipeline import state

    game = get_game(conn, game_id)
    processing = conn.execute("SELECT status FROM processing WHERE game_id = ?", (game_id,)).fetchone()
    if processing is not None and processing["status"] in state.ACTIVE_STATUSES:
        raise Conflict("analysis already in progress")
    suffix = _video_suffix(filename, content_type)
    video_path = f"games/{game_id}/source{suffix}"
    target = game_dir(settings, game_id) / f"source{suffix}"
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp: Path | None = None
    copied = 0
    try:
        with tempfile.NamedTemporaryFile(
            dir=target.parent, prefix=f".{target.name}.", suffix=".upload", delete=False
        ) as tf:
            tmp = Path(tf.name)
            while chunk := stream.read(1024 * 1024):
                if copied + len(chunk) > settings.max_upload_bytes:
                    raise PayloadTooLarge(
                        f"video file exceeds maximum upload size of {settings.max_upload_bytes} bytes"
                    )
                tf.write(chunk)
                copied += len(chunk)
        if copied == 0:
            raise Invalid("video file is empty")
        tmp.replace(target)
    except BaseException:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        raise
    with conn:
        conn.execute(
            """
            UPDATE games
            SET video_path = ?, status = 'uploaded', duration_s = NULL, fps = NULL,
                periods_json = '[]', calibration_json = NULL, camera_preset_id = NULL,
                capabilities_json = '{}'
            WHERE id = ?
            """,
            (video_path, game_id),
        )
        conn.execute("DELETE FROM events WHERE game_id = ?", (game_id,))
        conn.execute("DELETE FROM tracks WHERE game_id = ?", (game_id,))
        conn.execute("DELETE FROM processing WHERE game_id = ?", (game_id,))
    old_path = game["video_path"]
    if old_path is not None and old_path != video_path:
        (settings.data_dir / old_path).unlink(missing_ok=True)
    state.delete_tracking_artifacts(settings, game_id)
    state.delete_tracking_checkpoint(settings, game_id)
    return get_game(conn, game_id)


def set_status(conn: sqlite3.Connection, game_id: int, status: str) -> dict:
    get_game(conn, game_id)
    if status not in GAME_STATUSES:
        raise Invalid(f"unknown game status {status!r}")
    with conn:
        conn.execute("UPDATE games SET status = ? WHERE id = ?", (status, game_id))
    return get_game(conn, game_id)


def set_capabilities(conn: sqlite3.Connection, game_id: int, capabilities: dict) -> dict:
    get_game(conn, game_id)
    with conn:
        conn.execute(
            "UPDATE games SET capabilities_json = ? WHERE id = ?",
            (json.dumps(capabilities), game_id),
        )
    return get_game(conn, game_id)


def delete_game(conn: sqlite3.Connection, settings: Settings, game_id: int) -> None:
    get_game(conn, game_id)
    with conn:
        conn.execute("DELETE FROM games WHERE id = ?", (game_id,))
    try:
        shutil.rmtree(game_dir(settings, game_id))
    except FileNotFoundError:
        pass
    except OSError:
        logger.warning("could not remove files for deleted game %s", game_id, exc_info=True)
