import json
import math
import sqlite3
import threading
from collections import OrderedDict

from hoopstats.config import Settings
from hoopstats.errors import Invalid, NotFound
from hoopstats.games import COURT_STANDARDS, game_team_ids, get_game

TRACK_KINDS = ("player", "ball", "referee", "other")
IDENTITY_MAX_LIMIT = 200
ON_COURT_MIN_RATIO = 0.5


def _segment_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "track_id": row["track_id"],
        "start_s": row["start_s"],
        "end_s": row["end_s"],
        "player_id": row["player_id"],
    }


def _track_segments(conn: sqlite3.Connection, track_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM track_segments WHERE track_id = ? ORDER BY start_s, id",
        (track_id,),
    ).fetchall()
    return [_segment_dict(row) for row in rows]


def _track_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "game_id": row["game_id"],
        "kind": row["kind"],
        "team_id": row["team_id"],
        "segments": _track_segments(conn, row["id"]),
    }


def create_track(
    conn: sqlite3.Connection,
    game_id: int,
    kind: str,
    start_s: float,
    end_s: float,
    team_id: int | None = None,
) -> dict:
    game = get_game(conn, game_id)
    if kind not in TRACK_KINDS:
        raise Invalid(f"unknown track kind {kind!r}")
    if (
        isinstance(start_s, bool)
        or isinstance(end_s, bool)
        or not isinstance(start_s, (int, float))
        or not isinstance(end_s, (int, float))
        or not math.isfinite(start_s)
        or not math.isfinite(end_s)
    ):
        raise Invalid("track bounds must be finite numbers")
    if start_s < 0:
        raise Invalid("start_s must be >= 0")
    if end_s <= start_s:
        raise Invalid("end_s must be greater than start_s")
    if team_id is not None and team_id not in game_team_ids(game):
        raise Invalid(f"team {team_id} does not belong to game {game_id}")
    with conn:
        cur = conn.execute(
            "INSERT INTO tracks (game_id, kind, team_id) VALUES (?, ?, ?)",
            (game_id, kind, team_id),
        )
        conn.execute(
            "INSERT INTO track_segments (track_id, start_s, end_s) VALUES (?, ?, ?)",
            (cur.lastrowid, start_s, end_s),
        )
    row = conn.execute("SELECT * FROM tracks WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _track_dict(conn, row)


def list_tracks(conn: sqlite3.Connection, game_id: int) -> list[dict]:
    if conn.execute("SELECT 1 FROM games WHERE id = ?", (game_id,)).fetchone() is None:
        raise NotFound(f"game {game_id} not found")
    rows = conn.execute("SELECT * FROM tracks WHERE game_id = ? ORDER BY id", (game_id,)).fetchall()
    segment_rows = conn.execute(
        "SELECT ts.* FROM track_segments ts JOIN tracks t ON t.id = ts.track_id "
        "WHERE t.game_id = ? ORDER BY ts.track_id, ts.start_s, ts.id",
        (game_id,),
    ).fetchall()
    by_track: dict[int, list[dict]] = {}
    for segment in segment_rows:
        by_track.setdefault(segment["track_id"], []).append(_segment_dict(segment))
    return [
        {
            "id": row["id"],
            "game_id": row["game_id"],
            "kind": row["kind"],
            "team_id": row["team_id"],
            "segments": by_track.get(row["id"], []),
        }
        for row in rows
    ]


_RATIO_CACHE_MAX_ENTRIES = 4
_RATIO_CACHE: OrderedDict[tuple, dict[int, float]] = OrderedDict()
_RATIO_CACHE_LOCK = threading.Lock()


def on_court_ratios(game: dict, game_id: int, settings, track_ids: set[int] | list[int] | None = None):
    """Return per-track on-court ratios, cached by artifact + calibration signatures."""
    if settings is None:
        return None
    calibration_data = game.get("calibration")
    if not isinstance(calibration_data, dict):
        return None
    from hoopstats.pipeline import geometry, state, tracking

    artifact_path = tracking.artifact_path(settings, game_id)
    try:
        signature = []
        for path in (artifact_path, *state.tracking_artifact_sidecar_paths(settings, game_id)):
            st = path.stat()
            signature.append((path.name, st.st_ino, st.st_mtime_ns, st.st_size, st.st_dev))
        cache_key = (
            game_id,
            game["court_standard"],
            json.dumps(calibration_data, sort_keys=True, separators=(",", ":")),
            tuple(signature),
        )
    except (OSError, TypeError, ValueError):
        cache_key = None
    ratios: dict[int, float] | None = None
    if cache_key is not None:
        with _RATIO_CACHE_LOCK:
            cached = _RATIO_CACHE.get(cache_key)
            if cached is not None:
                _RATIO_CACHE.move_to_end(cache_key)
                ratios = cached
    if ratios is None:
        try:
            artifact = tracking.load_artifact(settings, game_id)
        except (Invalid, OSError, ValueError):
            return None
        if artifact is None:
            return None
        try:
            views = geometry.calibration_views(
                calibration_data, game["court_standard"], artifact.width, artifact.height
            )
        except Invalid:
            return None
        if not views:
            return None
        if COURT_STANDARDS.get(game["court_standard"]) is None:
            return None
        ratios = geometry.on_court_ratios(artifact.tracks, views, game["court_standard"])
        if cache_key is not None:
            with _RATIO_CACHE_LOCK:
                _RATIO_CACHE[cache_key] = ratios
                _RATIO_CACHE.move_to_end(cache_key)
                while len(_RATIO_CACHE) > _RATIO_CACHE_MAX_ENTRIES:
                    _RATIO_CACHE.popitem(last=False)
    if track_ids is None:
        return ratios
    wanted = set(track_ids)
    return {track_id: ratio for track_id, ratio in ratios.items() if track_id in wanted}


def _on_court_ratios(game: dict, game_id: int, settings, track_ids: list[int]) -> dict[int, float] | None:
    return on_court_ratios(game, game_id, settings, track_ids)


def list_identity_page(
    conn: sqlite3.Connection,
    game_id: int,
    offset: int = 0,
    limit: int = 50,
    *,
    called_only: bool = False,
    on_court_only: bool = False,
    settings: Settings | None = None,
) -> dict:
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise Invalid("offset must be a non-negative integer")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= IDENTITY_MAX_LIMIT:
        raise Invalid(f"limit must be between 1 and {IDENTITY_MAX_LIMIT}")
    if not isinstance(called_only, bool):
        raise Invalid("called_only must be a boolean")
    if not isinstance(on_court_only, bool):
        raise Invalid("on_court_only must be a boolean")
    game = get_game(conn, game_id)
    base_sql = """
        SELECT t.*, COALESCE(e.event_count, 0) AS event_count, COALESCE(s.duration_s, 0.0) AS duration_s
        FROM tracks t
        LEFT JOIN (
            SELECT track_id, COUNT(*) AS event_count
            FROM events
            WHERE game_id = ? AND track_id IS NOT NULL
            GROUP BY track_id
        ) e ON e.track_id = t.id
        LEFT JOIN (
            SELECT ts.track_id, SUM(ts.end_s - ts.start_s) AS duration_s
            FROM track_segments ts
            JOIN tracks pt ON pt.id = ts.track_id
            WHERE pt.game_id = ? AND pt.kind = 'player'
            GROUP BY ts.track_id
        ) s ON s.track_id = t.id
        WHERE t.game_id = ? AND t.kind = 'player'
          AND (NOT ? OR EXISTS (SELECT 1 FROM events e2 WHERE e2.track_id = t.id))
        ORDER BY event_count DESC, duration_s DESC, t.id
    """
    base_params = (game_id, game_id, game_id, int(called_only))
    ratios: dict[int, float] | None = None
    ratios_checked = False
    if on_court_only:
        rows = conn.execute(base_sql, base_params).fetchall()
        ratios = on_court_ratios(game, game_id, settings)
        ratios_checked = True
        if ratios is not None:
            rows = [row for row in rows if ratios.get(row["id"], 0.0) >= ON_COURT_MIN_RATIO]
        total = len(rows)
        rows = rows[offset : offset + limit]
    else:
        if called_only:
            total = conn.execute(
                "SELECT COUNT(*) FROM tracks t WHERE t.game_id = ? AND t.kind = 'player' "
                "AND EXISTS (SELECT 1 FROM events e WHERE e.track_id = t.id)",
                (game_id,),
            ).fetchone()[0]
        else:
            total = conn.execute(
                "SELECT COUNT(*) FROM tracks WHERE game_id = ? AND kind = 'player'", (game_id,)
            ).fetchone()[0]
        rows = conn.execute(base_sql + " LIMIT ? OFFSET ?", (*base_params, limit, offset)).fetchall()
    ids = [row["id"] for row in rows]
    if not ratios_checked and settings is not None and ids:
        ratios = on_court_ratios(game, game_id, settings, ids)
    players_by_number: dict[str, list] = {}
    segments_by_track: dict[int, list[dict]] = {}
    reads_by_track: dict[int, list[dict]] = {}
    reads: list[dict] = []
    if ids:
        for player in conn.execute(
            "SELECT id, team_id, number FROM players WHERE team_id IN (?, ?) ORDER BY id",
            game_team_ids(game),
        ):
            players_by_number.setdefault(player["number"], []).append(player)
        placeholders = ",".join("?" * len(ids))
        segment_rows = conn.execute(
            f"SELECT * FROM track_segments WHERE track_id IN ({placeholders}) ORDER BY track_id, start_s, id",  # nosec B608
            ids,
        ).fetchall()
        for segment in segment_rows:
            segments_by_track.setdefault(segment["track_id"], []).append(_segment_dict(segment))
        read_rows = conn.execute(
            "SELECT id, track_id, number, confidence, at_s FROM jersey_reads "
            f"WHERE track_id IN ({placeholders}) ORDER BY track_id, at_s, id",  # nosec B608
            ids,
        ).fetchall()
        for read in read_rows:
            reads_by_track.setdefault(read["track_id"], []).append(
                {
                    "id": read["id"],
                    "track_id": read["track_id"],
                    "number": read["number"],
                    "confidence": read["confidence"],
                    "at_s": read["at_s"],
                }
            )
        reads = [read for track_id in sorted(reads_by_track) for read in reads_by_track[track_id][:3]]
    from hoopstats.pipeline import identity as identity_pipeline

    tracks_out = []
    for row in rows:
        track_id = row["id"]
        segments = segments_by_track.get(track_id, [])
        assigned = any(segment["player_id"] is not None for segment in segments)
        suggestion = (
            None
            if assigned
            else identity_pipeline.suggest_identity(reads_by_track.get(track_id, []), players_by_number, row["team_id"])
        )
        ratio = None if ratios is None else ratios.get(track_id)
        tracks_out.append(
            {
                "id": track_id,
                "game_id": row["game_id"],
                "kind": row["kind"],
                "team_id": row["team_id"],
                "event_count": int(row["event_count"]),
                "duration_s": float(row["duration_s"]),
                "on_court": None if ratio is None else ratio >= ON_COURT_MIN_RATIO,
                "on_court_ratio": ratio,
                "suggested_player_id": None if suggestion is None else suggestion.player_id,
                "suggested_number": None if suggestion is None else suggestion.number,
                "suggested_confidence": None if suggestion is None else suggestion.confidence,
                "segments": segments,
            }
        )
    return {"tracks": tracks_out, "reads": reads, "total": total, "offset": offset, "limit": limit}


def get_track(conn: sqlite3.Connection, track_id: int) -> dict:
    row = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
    if row is None:
        raise NotFound(f"track {track_id} not found")
    return _track_dict(conn, row)


def get_segment(conn: sqlite3.Connection, segment_id: int) -> dict:
    row = conn.execute("SELECT * FROM track_segments WHERE id = ?", (segment_id,)).fetchone()
    if row is None:
        raise NotFound(f"segment {segment_id} not found")
    return _segment_dict(row)


def assign_segment_player(conn: sqlite3.Connection, segment_id: int, player_id: int) -> dict:
    row = conn.execute(
        """
        SELECT ts.*, t.kind AS track_kind, t.game_id AS track_game_id,
               g.id AS game_row_id, g.home_team_id, g.away_team_id,
               p.team_id AS player_team_id
        FROM track_segments ts
        JOIN tracks t ON t.id = ts.track_id
        LEFT JOIN games g ON g.id = t.game_id
        LEFT JOIN players p ON p.id = ?
        WHERE ts.id = ?
        """,
        (player_id, segment_id),
    ).fetchone()
    if row is None:
        raise NotFound(f"segment {segment_id} not found")
    if row["track_kind"] != "player":
        raise Invalid("only player tracks can be assigned a player")
    if row["player_team_id"] is None:
        raise NotFound(f"player {player_id} not found")
    if row["game_row_id"] is None:
        raise NotFound(f"game {row['track_game_id']} not found")
    if row["player_team_id"] not in (row["home_team_id"], row["away_team_id"]):
        raise Invalid(f"player {player_id} does not belong to either team in game {row['track_game_id']}")
    with conn:
        updated = conn.execute(
            "UPDATE track_segments SET player_id = ? WHERE id = ? RETURNING *",
            (player_id, segment_id),
        ).fetchone()
    assert updated is not None
    return _segment_dict(updated)


def split_segment(conn: sqlite3.Connection, segment_id: int, at_s: float) -> list[dict]:
    segment = get_segment(conn, segment_id)
    if isinstance(at_s, bool) or not isinstance(at_s, (int, float)) or not math.isfinite(at_s):
        raise Invalid("split time must be a finite number")
    if not segment["start_s"] < at_s < segment["end_s"]:
        raise Invalid("split time must be strictly inside the segment")
    with conn:
        updated = conn.execute(
            "UPDATE track_segments SET end_s = ? WHERE id = ? RETURNING *",
            (at_s, segment_id),
        ).fetchone()
        inserted = conn.execute(
            "INSERT INTO track_segments (track_id, start_s, end_s, player_id) VALUES (?, ?, ?, ?) RETURNING *",
            (segment["track_id"], at_s, segment["end_s"], segment["player_id"]),
        ).fetchone()
    assert updated is not None and inserted is not None
    return [_segment_dict(updated), _segment_dict(inserted)]


def assign_track_player(conn: sqlite3.Connection, track_id: int, player_id: int) -> dict:
    track = conn.execute(
        """
        SELECT t.*, g.id AS game_row_id, g.home_team_id, g.away_team_id,
               p.team_id AS player_team_id
        FROM tracks t
        LEFT JOIN games g ON g.id = t.game_id
        LEFT JOIN players p ON p.id = ?
        WHERE t.id = ?
        """,
        (player_id, track_id),
    ).fetchone()
    if track is None:
        raise NotFound(f"track {track_id} not found")
    if track["kind"] != "player":
        raise Invalid("only player tracks can be assigned a player")
    if track["player_team_id"] is None:
        raise NotFound(f"player {player_id} not found")
    if track["game_row_id"] is None:
        raise NotFound(f"game {track['game_id']} not found")
    if track["player_team_id"] not in (track["home_team_id"], track["away_team_id"]):
        raise Invalid(f"player {player_id} does not belong to either team in game {track['game_id']}")
    with conn:
        segments = conn.execute(
            "UPDATE track_segments SET player_id = ? WHERE track_id = ? RETURNING *",
            (player_id, track_id),
        ).fetchall()
        updated = conn.execute(
            "UPDATE tracks SET team_id = ? WHERE id = ? RETURNING *",
            (track["player_team_id"], track_id),
        ).fetchone()
    assert updated is not None
    ordered = sorted(
        (_segment_dict(segment) for segment in segments),
        key=lambda segment: (segment["start_s"], segment["id"]),
    )
    return {
        "id": updated["id"],
        "game_id": updated["game_id"],
        "kind": updated["kind"],
        "team_id": updated["team_id"],
        "segments": ordered,
    }


def resolve_segment_player(conn: sqlite3.Connection, track_id: int, t: float) -> int | None:
    row = conn.execute(
        "SELECT player_id FROM track_segments WHERE track_id = ? AND start_s <= ? AND ? < end_s LIMIT 1",
        (track_id, t, t),
    ).fetchone()
    return None if row is None else row["player_id"]


def set_track_team(conn: sqlite3.Connection, track_id: int, team_id: int | None) -> dict:
    row = conn.execute(
        """
        SELECT t.*, g.id AS game_row_id, g.home_team_id, g.away_team_id
        FROM tracks t
        LEFT JOIN games g ON g.id = t.game_id
        WHERE t.id = ?
        """,
        (track_id,),
    ).fetchone()
    if row is None:
        raise NotFound(f"track {track_id} not found")
    if team_id is not None:
        if row["game_row_id"] is None:
            raise NotFound(f"game {row['game_id']} not found")
        if team_id not in (row["home_team_id"], row["away_team_id"]):
            raise Invalid(f"team {team_id} does not belong to game {row['game_id']}")
    with conn:
        updated = conn.execute(
            "UPDATE tracks SET team_id = ? WHERE id = ? RETURNING *",
            (team_id, track_id),
        ).fetchone()
    assert updated is not None
    return _track_dict(conn, updated)
