import json
import math
import re
import shutil
import sqlite3
from pathlib import Path
from typing import BinaryIO

from hoopstats.config import Settings
from hoopstats.errors import Invalid, NotFound

COURT_STANDARDS = {"FIBA": (28.0, 15.0), "NBA": (28.65, 15.24)}
GAME_STATUSES = ("created", "uploaded", "processing", "ready", "failed")
SUFFIX_RE = re.compile(r"\.[a-z0-9]{1,5}")


def _clean_title(title: str) -> str:
    if not isinstance(title, str) or not title.strip():
        raise Invalid("title must not be empty")
    return title.strip()


def _game_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "home_team_id": row["home_team_id"],
        "away_team_id": row["away_team_id"],
        "court_standard": row["court_standard"],
        "video_path": row["video_path"],
        "duration_s": row["duration_s"],
        "fps": row["fps"],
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


def update_game(
    conn: sqlite3.Connection,
    game_id: int,
    *,
    title: str | None = None,
    court_standard: str | None = None,
) -> dict:
    game = get_game(conn, game_id)
    if title is not None:
        title = _clean_title(title)
    if court_standard is not None and court_standard not in COURT_STANDARDS:
        raise Invalid(f"unknown court standard {court_standard!r}")
    if title is None and court_standard is None:
        return game
    clear_calibration = court_standard is not None and court_standard != game["court_standard"]
    with conn:
        conn.execute(
            """
            UPDATE games
            SET title = ?, court_standard = ?,
                calibration_json = CASE WHEN ? THEN NULL ELSE calibration_json END,
                camera_preset_id = CASE WHEN ? THEN NULL ELSE camera_preset_id END
            WHERE id = ?
            """,
            (
                game["title"] if title is None else title,
                game["court_standard"] if court_standard is None else court_standard,
                clear_calibration,
                clear_calibration,
                game_id,
            ),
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
            start = float(period["start_s"])
            end = float(period["end_s"])
        except (KeyError, TypeError, ValueError) as exc:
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
    for period in periods:
        if period["start_s"] <= t < period["end_s"]:
            return period["label"]
    return None


def game_dir(settings: Settings, game_id: int) -> Path:
    return settings.data_dir / "games" / str(game_id)


def save_video(
    conn: sqlite3.Connection,
    settings: Settings,
    game_id: int,
    filename: str,
    stream: BinaryIO,
) -> dict:
    game = get_game(conn, game_id)
    suffix = Path(filename).suffix.lower()
    if not SUFFIX_RE.fullmatch(suffix):
        suffix = ".mp4"
    video_path = f"games/{game_id}/source{suffix}"
    target = game_dir(settings, game_id) / f"source{suffix}"
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.upload")
    copied = 0
    try:
        with tmp.open("wb") as out:
            while chunk := stream.read(1024 * 1024):
                out.write(chunk)
                copied += len(chunk)
        if copied == 0:
            raise Invalid("video file is empty")
        tmp.replace(target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    status = "uploaded" if game["status"] in ("created", "uploaded") else game["status"]
    with conn:
        conn.execute(
            "UPDATE games SET video_path = ?, status = ? WHERE id = ?",
            (video_path, status, game_id),
        )
    old_path = game["video_path"]
    if old_path is not None and old_path != video_path:
        (settings.data_dir / old_path).unlink(missing_ok=True)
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
    shutil.rmtree(game_dir(settings, game_id), ignore_errors=True)
