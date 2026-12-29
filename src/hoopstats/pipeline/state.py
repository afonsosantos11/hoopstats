import json
import math
import sqlite3
import sys
from pathlib import Path

from hoopstats.config import Settings
from hoopstats.errors import Conflict, Invalid, NotFound
from hoopstats.games import game_dir, get_game

PIPELINE_STAGES = ("probe", "calibrating", "tracking", "identity", "detecting", "done")
ACTIVE_STATUSES = ("queued", "running")
TRACKING_ARTIFACT_FILENAME = "tracking.json"
TRACKING_BOXES_PREFIX = "tracking.boxes."
TRACKING_BOXES_SUFFIX = ".npy"
TRACKING_CHECKPOINT_FILENAME = "tracking.partial.json"
TRACKING_CHECKPOINT_ARRAYS_FILENAME = "tracking.partial.npz"
LEGACY_TRACKING_CHECKPOINT_FILENAME = "tracking.partial.pkl"


def tracking_artifact_path(settings: Settings, game_id: int) -> Path:
    return game_dir(settings, game_id) / TRACKING_ARTIFACT_FILENAME


def tracking_artifact_sidecar_paths(settings: Settings, game_id: int) -> list[Path]:
    folder = game_dir(settings, game_id)
    return sorted(folder.glob(f"{TRACKING_BOXES_PREFIX}*{TRACKING_BOXES_SUFFIX}"))


def tracking_artifact_paths(settings: Settings, game_id: int) -> list[Path]:
    return [tracking_artifact_path(settings, game_id), *tracking_artifact_sidecar_paths(settings, game_id)]


def delete_tracking_artifacts(settings: Settings, game_id: int) -> None:
    folder = game_dir(settings, game_id)
    for path in tracking_artifact_paths(settings, game_id):
        path.unlink(missing_ok=True)
    for pattern in (
        f".{TRACKING_ARTIFACT_FILENAME}.tmp",
        f".{TRACKING_BOXES_PREFIX}*{TRACKING_BOXES_SUFFIX}.tmp",
    ):
        for path in folder.glob(pattern):
            path.unlink(missing_ok=True)


def tracking_checkpoint_path(settings: Settings, game_id: int) -> Path:
    return game_dir(settings, game_id) / TRACKING_CHECKPOINT_FILENAME


def delete_tracking_checkpoint(settings: Settings, game_id: int) -> None:
    folder = game_dir(settings, game_id)
    for name in (
        TRACKING_CHECKPOINT_FILENAME,
        TRACKING_CHECKPOINT_ARRAYS_FILENAME,
        LEGACY_TRACKING_CHECKPOINT_FILENAME,
    ):
        (folder / name).unlink(missing_ok=True)
    for pattern in (
        "tracking.partial.closed.*.npz",
        "tracking.partial.open.*.log",
        ".tracking.partial.json.tmp",
        ".tracking.partial.npz.tmp",
        ".tracking.partial.npz.bak",
        ".tracking.partial.closed.*.npz.tmp",
        ".tracking.partial.open.*.log.tmp",
    ):
        for path in folder.glob(pattern):
            path.unlink(missing_ok=True)
    tracking_module = sys.modules.get("hoopstats.pipeline.tracking")
    if tracking_module is not None:
        forget = getattr(tracking_module, "_forget_checkpoint", None)
        if callable(forget):
            forget(tracking_checkpoint_path(settings, game_id))


def _row_dict(row: sqlite3.Row) -> dict:
    data = dict(row)
    return {
        "game_id": data["game_id"],
        "kind": data["kind"],
        "stage": data["stage"],
        "status": data["status"],
        "progress": data["progress"],
        "eta_s": data["eta_s"],
        "error": data["error"],
        "updated_at": data["updated_at"],
    }


def _processing_row(conn: sqlite3.Connection, game_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM processing WHERE game_id = ?", (game_id,)).fetchone()


def _require_processing_row(conn: sqlite3.Connection, game_id: int) -> sqlite3.Row:
    row = _processing_row(conn, game_id)
    if row is None:
        raise NotFound(f"processing for game {game_id} not found")
    return row


def _require_video(game: dict) -> None:
    if game["video_path"] is None:
        raise Invalid("no video uploaded")


def get_processing(conn: sqlite3.Connection, game_id: int) -> dict:
    row = conn.execute(
        "SELECT p.* FROM games g LEFT JOIN processing p ON p.game_id = g.id WHERE g.id = ?",
        (game_id,),
    ).fetchone()
    if row is None:
        raise NotFound(f"game {game_id} not found")
    if row["status"] is not None:
        return _row_dict(row)
    return {
        "game_id": game_id,
        "kind": None,
        "stage": None,
        "status": "idle",
        "progress": 0.0,
        "eta_s": None,
        "error": None,
        "updated_at": None,
    }


def _begin_immediate(conn: sqlite3.Connection) -> None:
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")


def _queue_full_analysis(conn: sqlite3.Connection, game_id: int) -> None:
    conn.execute(
        """
        INSERT INTO processing (game_id, kind, stage, status, progress, error, updated_at)
        VALUES (?, 'full', NULL, 'queued', 0, NULL, datetime('now'))
        ON CONFLICT(game_id) DO UPDATE SET
            kind = 'full', stage = NULL, status = 'queued', progress = 0, eta_s = NULL,
            error = NULL, updated_at = datetime('now')
        """,
        (game_id,),
    )
    conn.execute("UPDATE games SET status = 'processing' WHERE id = ?", (game_id,))


def _reset_analysis_rows(conn: sqlite3.Connection, game: dict, game_id: int) -> None:
    calibration = game["calibration"]
    status = "uploaded" if game["video_path"] is not None else "created"
    conn.execute("DELETE FROM events WHERE game_id = ? AND source = 'auto'", (game_id,))
    conn.execute("DELETE FROM tracks WHERE game_id = ?", (game_id,))
    conn.execute("DELETE FROM processing WHERE game_id = ?", (game_id,))
    clear_auto = calibration is not None and calibration.get("source") == "auto"
    conn.execute(
        """
        UPDATE games
        SET capabilities_json = '{}', calibration_json = ?, camera_preset_id = ?,
            duration_s = NULL, fps = NULL, status = ?
        WHERE id = ?
        """,
        (
            None if clear_auto else (json.dumps(calibration) if calibration is not None else None),
            None if clear_auto else game["camera_preset_id"],
            status,
            game_id,
        ),
    )


def _remove_tracking_artifacts(settings: Settings | None, game_id: int, *, keep_checkpoint: bool) -> None:
    if settings is None:
        return
    delete_tracking_artifacts(settings, game_id)
    if not keep_checkpoint:
        delete_tracking_checkpoint(settings, game_id)


def start_analysis(conn: sqlite3.Connection, game_id: int, settings: Settings | None = None) -> dict:
    reset = False
    with conn:
        _begin_immediate(conn)
        game = get_game(conn, game_id)
        _require_video(game)
        row = _processing_row(conn, game_id)
        if row is not None and row["status"] in ACTIVE_STATUSES:
            raise Conflict("analysis already in progress")
        if row is not None and row["status"] == "done":
            raise Conflict("analysis already complete; restart it to run again")
        if row is not None and row["status"] == "failed":
            _reset_analysis_rows(conn, game, game_id)
            reset = True
        _queue_full_analysis(conn, game_id)
    if reset:
        _remove_tracking_artifacts(settings, game_id, keep_checkpoint=True)
    else:
        _remove_tracking_artifacts(settings, game_id, keep_checkpoint=False)
    return get_processing(conn, game_id)


def reset_analysis(conn: sqlite3.Connection, game_id: int, settings: Settings | None = None) -> dict:
    with conn:
        _begin_immediate(conn)
        game = get_game(conn, game_id)
        row = _processing_row(conn, game_id)
        if row is not None and row["status"] in ACTIVE_STATUSES:
            raise Conflict("analysis already in progress")
        _reset_analysis_rows(conn, game, game_id)
    _remove_tracking_artifacts(settings, game_id, keep_checkpoint=False)
    return get_game(conn, game_id)


def restart_analysis(conn: sqlite3.Connection, game_id: int, settings: Settings | None = None) -> dict:
    with conn:
        _begin_immediate(conn)
        game = get_game(conn, game_id)
        _require_video(game)
        row = _processing_row(conn, game_id)
        if row is not None and row["status"] in ACTIVE_STATUSES:
            raise Conflict("analysis already in progress")
        _reset_analysis_rows(conn, game, game_id)
        _queue_full_analysis(conn, game_id)
    _remove_tracking_artifacts(settings, game_id, keep_checkpoint=False)
    return get_processing(conn, game_id)


def schedule_redetect(conn: sqlite3.Connection, settings: Settings, game_id: int) -> bool:
    game = get_game(conn, game_id)
    if game["video_path"] is None or not tracking_artifact_path(settings, game_id).is_file():
        return False
    with conn:
        _begin_immediate(conn)
        row = _processing_row(conn, game_id)
        if row is not None and row["status"] in ACTIVE_STATUSES:
            return False
        conn.execute(
            """
            INSERT INTO processing (game_id, kind, stage, status, progress, error, updated_at)
            VALUES (?, 'redetect', 'detecting', 'queued', 0, NULL, datetime('now'))
            ON CONFLICT(game_id) DO UPDATE SET
                kind = 'redetect', stage = 'detecting', status = 'queued', progress = 0, eta_s = NULL,
                error = NULL, updated_at = datetime('now')
            """,
            (game_id,),
        )
        conn.execute("UPDATE games SET status = 'processing' WHERE id = ?", (game_id,))
    return True


def claim_next_job(conn: sqlite3.Connection) -> tuple[int, str] | None:
    query = "SELECT game_id, kind FROM processing WHERE status = 'queued' ORDER BY updated_at, game_id LIMIT 1"
    if conn.execute(query).fetchone() is None:
        return None
    with conn:
        _begin_immediate(conn)
        row = conn.execute(query).fetchone()
        if row is None:
            return None
        game_id, kind = row["game_id"], row["kind"]
        stage = "probe" if kind == "full" else "detecting"
        conn.execute(
            """
            UPDATE processing
            SET status = 'running', stage = ?, progress = 0, eta_s = NULL, error = NULL, updated_at = datetime('now')
            WHERE game_id = ?
            """,
            (stage, game_id),
        )
        conn.execute("UPDATE games SET status = 'processing' WHERE id = ?", (game_id,))
    return (game_id, kind)


def mark_stage(
    conn: sqlite3.Connection,
    game_id: int,
    stage: str,
    progress: float,
    *,
    eta_s: float | None = None,
) -> dict:
    if stage not in PIPELINE_STAGES:
        raise Invalid(f"unknown pipeline stage {stage!r}")
    if (
        isinstance(progress, bool)
        or not isinstance(progress, (int, float))
        or not math.isfinite(progress)
        or not 0 <= progress <= 1
    ):
        raise Invalid("progress must be a finite number between 0 and 1")
    if eta_s is not None and (
        isinstance(eta_s, bool) or not isinstance(eta_s, (int, float)) or not math.isfinite(eta_s) or eta_s < 0
    ):
        raise Invalid("eta_s must be a non-negative finite number or null")
    with conn:
        row = conn.execute(
            "UPDATE processing SET stage = ?, progress = ?, eta_s = ?, updated_at = datetime('now') "
            "WHERE game_id = ? RETURNING *",
            (stage, float(progress), None if eta_s is None else float(eta_s), game_id),
        ).fetchone()
        if row is None:
            raise NotFound(f"processing for game {game_id} not found")
    return _row_dict(row)


def finish_job(conn: sqlite3.Connection, game_id: int) -> dict:
    with conn:
        row = conn.execute(
            """
            UPDATE processing
            SET status = 'done', stage = 'done', progress = 1.0, eta_s = NULL, error = NULL, updated_at = datetime('now')
            WHERE game_id = ?
            RETURNING *
            """,
            (game_id,),
        ).fetchone()
        if row is None:
            raise NotFound(f"processing for game {game_id} not found")
        conn.execute("UPDATE games SET status = 'ready' WHERE id = ?", (game_id,))
    return _row_dict(row)


def fail_job(conn: sqlite3.Connection, game_id: int, error: str) -> dict:
    if not isinstance(error, str) or not error.strip():
        raise Invalid("error must not be empty")
    message = error.strip()[:1000]
    with conn:
        row = conn.execute(
            """
            UPDATE processing
            SET status = 'failed', eta_s = NULL, error = ?, updated_at = datetime('now')
            WHERE game_id = ?
            RETURNING *
            """,
            (message, game_id),
        ).fetchone()
        if row is None:
            raise NotFound(f"processing for game {game_id} not found")
        conn.execute("UPDATE games SET status = 'failed' WHERE id = ?", (game_id,))
    return _row_dict(row)


def recover_interrupted_jobs(conn: sqlite3.Connection) -> int:
    with conn:
        rows = conn.execute("SELECT game_id FROM processing WHERE status = 'running'").fetchall()
        game_ids = [row["game_id"] for row in rows]
        if game_ids:
            conn.execute(
                """
                UPDATE processing
                SET status = 'failed', eta_s = NULL, error = ?, updated_at = datetime('now')
                WHERE status = 'running'
                """,
                ("interrupted by server restart",),
            )
            conn.executemany("UPDATE games SET status = 'failed' WHERE id = ?", [(game_id,) for game_id in game_ids])
    return len(game_ids)
