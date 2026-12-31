import json
import math
import sqlite3
from bisect import bisect_left, bisect_right
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, ValidationError

from hoopstats.config import DEFAULT_THRESHOLD, DEFAULT_THRESHOLDS
from hoopstats.errors import Invalid, NotFound
from hoopstats.games import game_team_ids, get_game, period_at
from hoopstats.tracks import resolve_segment_player

EVENT_TYPES = ("shot", "free_throw", "rebound", "assist", "steal", "block", "turnover", "foul")
RELATED_PARENT_TYPES = {"assist": ("shot",), "rebound": ("shot", "free_throw")}


def _valid_related_parent(child_type: str, parent_type: object) -> bool:
    return isinstance(parent_type, str) and parent_type in RELATED_PARENT_TYPES.get(child_type, ())


@dataclass
class CandidateEvent:
    type: str
    start_s: float
    confidence: float
    detector: str
    detector_version: str
    payload: dict
    end_s: float | None = None
    track_id: int | None = None
    team_id: int | None = None
    related_index: int | None = None
    related_event_id: int | None = None


class _ShotPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    made: bool
    points: Literal[2, 3]
    x: float | None = None
    y: float | None = None


class _FreeThrowPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    made: bool


class _EmptyPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


def _check_number(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise Invalid(f"{name} must be a number")
    return value


def _check_span(start_s: float, end_s: float | None) -> None:
    _check_number(start_s, "start_s")
    if start_s < 0:
        raise Invalid("start_s must be >= 0")
    if end_s is not None:
        _check_number(end_s, "end_s")
        if end_s <= start_s:
            raise Invalid("end_s must be greater than start_s")


def _time_index(by_start: dict[float, int]) -> tuple[list[float], list[int]]:
    ordered = sorted(by_start.items())
    return [start_s for start_s, _ in ordered], [event_id for _, event_id in ordered]


def _nearest_time_match(index: tuple[list[float], list[int]], start_s: float) -> tuple[float, int] | None:
    times, ids = index
    if not times or not math.isfinite(start_s):
        return None
    position = bisect_left(times, start_s)
    best: tuple[float, int] | None = None
    if position < len(times):
        best = (abs(start_s - times[position]), ids[position])
    if position:
        previous = (abs(start_s - times[position - 1]), ids[position - 1])
        if best is None or previous < best:
            best = previous
    if best is None or best[0] > 0.5:
        return None
    return best


def validate_payload(event_type: str, payload: dict) -> dict:
    if event_type not in EVENT_TYPES:
        raise Invalid(f"unknown event type {event_type!r}")
    if event_type not in ("shot", "free_throw") and type(payload) is dict and not payload:
        return {}
    model = cast(
        type[BaseModel],
        {
            "shot": _ShotPayload,
            "free_throw": _FreeThrowPayload,
        }.get(event_type, _EmptyPayload),
    )
    try:
        return model.model_validate(payload).model_dump()
    except ValidationError as exc:
        raise Invalid(f"invalid {event_type} payload: {exc}") from exc


def _event_context(conn: sqlite3.Connection, game_id: int) -> dict:
    game = get_game(conn, game_id)
    team_ids = game_team_ids(game)
    players = {
        row["id"]: row["team_id"]
        for row in conn.execute("SELECT id, team_id FROM players WHERE team_id IN (?, ?)", team_ids)
    }
    event_tracks = "SELECT track_id FROM events WHERE game_id = ? AND track_id IS NOT NULL"
    tracks = {
        row["id"]: row["team_id"]
        for row in conn.execute(
            f"SELECT id, team_id FROM tracks WHERE game_id = ? AND id IN ({event_tracks})",  # nosec B608
            (game_id, game_id),
        )
    }
    segments: dict[int, list[tuple[float, float, int | None]]] = {}
    rows = conn.execute(
        f"""
        SELECT ts.track_id, ts.start_s, ts.end_s, ts.player_id
        FROM track_segments ts
        JOIN tracks t ON t.id = ts.track_id
        WHERE t.game_id = ? AND ts.track_id IN ({event_tracks})
        ORDER BY ts.id
        """,  # nosec B608
        (game_id, game_id),
    ).fetchall()
    for row in rows:
        segments.setdefault(row["track_id"], []).append((row["start_s"], row["end_s"], row["player_id"]))
    return {"game": game, "players": players, "tracks": tracks, "segments": segments}


def _sorted_non_overlapping_segments(
    track_segments: list[tuple[float, float, int | None]],
) -> list[tuple[float, float, int | None]] | None:
    try:
        ordered = sorted(track_segments, key=lambda segment: segment[0])
        previous_end: float | None = None
        for start_s, end_s, _ in ordered:
            if not (math.isfinite(start_s) and math.isfinite(end_s)) or start_s >= end_s:
                return None
            if previous_end is not None and start_s < previous_end:
                return None
            previous_end = end_s
        return ordered
    except Exception:
        return None


def _build_segment_index(
    segments: dict[int, list[tuple[float, float, int | None]]],
) -> dict[int, tuple[list[float], list[tuple[float, float, int | None]]]]:
    index: dict[int, tuple[list[float], list[tuple[float, float, int | None]]]] = {}
    for track_id, track_segments in segments.items():
        if len(track_segments) < 8:
            continue
        previous_end: float | None = None
        for start_s, end_s, _ in track_segments:
            if not (math.isfinite(start_s) and math.isfinite(end_s)) or start_s >= end_s:
                break
            if previous_end is not None and start_s < previous_end:
                break
            previous_end = end_s
        else:
            index[track_id] = ([segment[0] for segment in track_segments], track_segments)
            continue
        ordered = _sorted_non_overlapping_segments(track_segments)
        if ordered is not None:
            index[track_id] = ([segment[0] for segment in ordered], ordered)
    return index


def _resolve_segment(context: dict, track_id: int, t: float) -> int | None:
    index = context.get("_segment_index")
    if index is not None:
        entry = index.get(track_id)
        if entry is not None:
            starts, segments = entry
            position = bisect_right(starts, t) - 1
            if position >= 0:
                start_s, end_s, player_id = segments[position]
                if start_s <= t < end_s:
                    return player_id
            return None
    for start_s, end_s, player_id in context["segments"].get(track_id, ()):
        if start_s <= t < end_s:
            return player_id
    return None


def _scoped_event_context(
    conn: sqlite3.Connection,
    game_id: int,
    rows: list[sqlite3.Row],
    *,
    game: dict | None = None,
) -> dict:
    if game is None:
        game = get_game(conn, game_id)
    team_ids = game_team_ids(game)
    player_ids: set[int] = set()
    unresolved: list[tuple[int, float, bool]] = []
    columns = rows[0].keys()
    player_col = columns.index("player_id")
    track_col = columns.index("track_id")
    source_col = columns.index("source")
    start_col = columns.index("start_s")
    override_col = columns.index("team_override")
    for row in rows:
        player_id = row[player_col]
        if player_id is not None:
            player_ids.add(player_id)
            continue
        track_id = row[track_col]
        if row[source_col] != "auto" or track_id is None:
            continue
        start_s = row[start_col]
        unresolved.append((track_id, start_s, bool(row[override_col])))
    segments: dict[int, list[tuple[float, float, int | None]]] = {}
    if unresolved:
        if len(unresolved) == 1:
            track_id, start_s, _ = unresolved[0]
            # First matching segment by id wins, matching _resolve_segment's linear scan.
            segment_rows = conn.execute(
                """
                SELECT ts.id, ts.track_id, ts.start_s, ts.end_s, ts.player_id
                FROM track_segments ts
                JOIN tracks t ON t.id = ts.track_id
                WHERE t.game_id = ? AND ts.track_id = ?
                  AND ts.start_s <= ? AND ? < ts.end_s
                ORDER BY ts.id
                LIMIT 1
                """,
                (game_id, track_id, start_s, start_s),
            ).fetchall()
        else:
            track_ids = sorted({track_id for track_id, _, _ in unresolved})
            segment_rows = []
            for offset in range(0, len(track_ids), 10000):
                chunk = track_ids[offset : offset + 10000]
                placeholders = ",".join("?" * len(chunk))
                segment_rows.extend(
                    conn.execute(
                        f"""
                        SELECT ts.id, ts.track_id, ts.start_s, ts.end_s, ts.player_id
                        FROM track_segments ts
                        JOIN tracks t ON t.id = ts.track_id
                        WHERE t.game_id = ? AND ts.track_id IN ({placeholders})
                        ORDER BY ts.id
                        """,  # nosec B608
                        (game_id, *chunk),
                    ).fetchall()
                )
            if len(track_ids) > 10000:
                segment_rows.sort(key=lambda row: row[0])
        for segment in segment_rows:
            segments.setdefault(segment[1], []).append((segment[2], segment[3], segment[4]))

    segment_context: dict[str, object] = {"segments": segments}
    segment_index = _build_segment_index(segments)
    if segment_index:
        segment_context["_segment_index"] = segment_index
    fallback_track_ids: set[int] = set()
    for track_id, start_s, overridden in unresolved:
        resolved = _resolve_segment(segment_context, track_id, start_s)
        if resolved is not None:
            player_ids.add(resolved)
        elif not overridden:
            fallback_track_ids.add(track_id)

    players: dict[int, int] = {}
    if player_ids:
        ordered_players = sorted(player_ids)
        placeholders = ",".join("?" * len(ordered_players))
        players = {
            row["id"]: row["team_id"]
            for row in conn.execute(
                f"SELECT id, team_id FROM players WHERE team_id IN (?, ?) AND id IN ({placeholders})",  # nosec B608
                (team_ids[0], team_ids[1], *ordered_players),
            )
        }
    tracks: dict[int, int | None] = {}
    if fallback_track_ids:
        ordered_tracks = sorted(fallback_track_ids)
        placeholders = ",".join("?" * len(ordered_tracks))
        tracks = {
            row["id"]: row["team_id"]
            for row in conn.execute(
                f"SELECT id, team_id FROM tracks WHERE game_id = ? AND id IN ({placeholders})",  # nosec B608
                (game_id, *ordered_tracks),
            )
        }
    return {"game": game, "players": players, "tracks": tracks, **segment_context}


def effective_event(conn: sqlite3.Connection, row: sqlite3.Row, context: dict | None = None) -> dict:
    data = dict(row)
    if context is None:
        context = _event_context(conn, data["game_id"])
    game = context["game"]
    player_id = data["player_id"]
    if player_id is None and data["source"] == "auto" and data["track_id"] is not None:
        player_id = _resolve_segment(context, data["track_id"], data["start_s"])
    if player_id is not None:
        team_id = context["players"][player_id] if player_id in context["players"] else data["team_id"]
    else:
        team_id = data["team_id"]
        if not data["team_override"] and data["source"] == "auto" and data["track_id"] is not None:
            track_team = context["tracks"].get(data["track_id"])
            if track_team is not None:
                team_id = track_team
    return {
        "id": data["id"],
        "game_id": data["game_id"],
        "type": data["type"],
        "status": data["status"],
        "source": data["source"],
        "confidence": data["confidence"],
        "detector": data["detector"],
        "detector_version": data["detector_version"],
        "track_id": data["track_id"],
        "player_id": player_id,
        "team_id": team_id,
        "start_s": data["start_s"],
        "end_s": data["end_s"],
        "payload": json.loads(data["payload_json"]),
        "related_event_id": data["related_event_id"],
        "period": period_at(game["periods"], data["start_s"]),
        "decided_at": data["decided_at"],
        "reopened_at": data["reopened_at"],
    }


def get_event(conn: sqlite3.Connection, event_id: int, *, game: dict | None = None) -> dict:
    row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
    if row is None:
        raise NotFound(f"event {event_id} not found")
    return effective_event(conn, row, _scoped_event_context(conn, row["game_id"], [row], game=game))


def affected_event_ids(conn: sqlite3.Connection, event_id: int) -> list[int]:
    ids = [event_id]
    for row in conn.execute("SELECT id FROM events WHERE related_event_id = ? ORDER BY id", (event_id,)):
        if row["id"] != event_id:
            ids.append(row["id"])
    return ids


def events_by_ids(conn: sqlite3.Connection, game_id: int, event_ids: list[int]) -> list[dict]:
    if not event_ids:
        return []
    ordered = sorted(set(event_ids))
    placeholders = ",".join("?" * len(ordered))
    rows = conn.execute(
        f"SELECT * FROM events WHERE game_id = ? AND id IN ({placeholders}) ORDER BY start_s, id",  # nosec B608
        (game_id, *ordered),
    ).fetchall()
    if not rows:
        return []
    context = _scoped_event_context(conn, game_id, rows)
    return [effective_event(conn, row, context) for row in rows]


def list_events(
    conn: sqlite3.Connection,
    game_id: int,
    *,
    status: str | None = None,
    type: str | None = None,
    game: dict | None = None,
) -> list[dict]:
    sql = "SELECT * FROM events WHERE game_id = ?"
    params: list[object] = [game_id]
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if type is not None:
        sql += " AND type = ?"
        params.append(type)
    sql += " ORDER BY start_s, id"
    rows = conn.execute(sql, params).fetchall()
    if not rows:
        if game is None:
            get_game(conn, game_id)
        return []
    context = _scoped_event_context(conn, game_id, rows, game=game)
    return [effective_event(conn, row, context) for row in rows]


def create_manual_event(
    conn: sqlite3.Connection,
    game_id: int,
    type: str,
    start_s: float,
    payload: dict,
    *,
    player_id: int | None = None,
    team_id: int | None = None,
    end_s: float | None = None,
) -> dict:
    game = get_game(conn, game_id)
    validated = validate_payload(type, payload)
    _check_span(start_s, end_s)
    if player_id is None and team_id is None:
        raise Invalid("player_id or team_id is required")
    game_teams = game_team_ids(game)
    if player_id is not None:
        player = conn.execute("SELECT team_id FROM players WHERE id = ?", (player_id,)).fetchone()
        if player is None or player["team_id"] not in game_teams:
            raise Invalid(f"player {player_id} does not belong to either team in game {game_id}")
        if team_id is not None and team_id != player["team_id"]:
            raise Invalid("player and team do not match")
        team_id = player["team_id"]
    elif team_id not in game_teams:
        raise Invalid(f"team {team_id} does not belong to game {game_id}")
    with conn:
        cur = conn.execute(
            """
            INSERT INTO events
                (game_id, type, status, source, player_id, team_id, start_s, end_s, payload_json, decided_at)
            VALUES (?, ?, 'confirmed', 'manual', ?, ?, ?, ?, ?, datetime('now'))
            """,
            (game_id, type, player_id, team_id, start_s, end_s, json.dumps(validated)),
        )
    assert cur.lastrowid is not None
    return get_event(conn, cur.lastrowid, game=game)


def _linked_auto_events(
    conn: sqlite3.Connection, event_id: int, condition: str, params: tuple = ()
) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id, type, confidence FROM events WHERE related_event_id = ? AND source = 'auto' AND " + condition,  # nosec B608
        (event_id, *params),
    ).fetchall()


def _set_linked_status(conn: sqlite3.Connection, event_ids: list[int], status: str) -> None:
    for child_id in event_ids:
        conn.execute(
            """
            UPDATE events
            SET status = ?,
                decided_at = CASE WHEN ? = 'pending' THEN NULL ELSE datetime('now') END,
                reopened_at = CASE WHEN ? = 'pending' THEN datetime('now')
                    WHEN ? = 'confirmed' THEN NULL ELSE reopened_at END
            WHERE id = ?
            """,
            (status, status, status, status, child_id),
        )


def update_event(
    conn: sqlite3.Connection,
    event_id: int,
    changes: dict,
    *,
    thresholds: dict[str, float] | None = None,
    commit: bool = True,
) -> dict:
    allowed = {"status", "payload", "start_s", "end_s", "player_id", "team_id"}
    unknown = set(changes) - allowed
    if unknown:
        raise Invalid(f"unknown field(s): {', '.join(sorted(unknown))}")
    row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
    if row is None:
        raise NotFound(f"event {event_id} not found")
    game = get_game(conn, row["game_id"])
    game_teams = game_team_ids(game)

    old_payload = json.loads(row["payload_json"])
    payload = old_payload
    if "payload" in changes:
        payload = validate_payload(row["type"], changes["payload"])
    became_made = (
        row["type"] in ("shot", "free_throw")
        and "payload" in changes
        and old_payload.get("made") is False
        and payload.get("made") is True
    )
    became_missed = (
        row["type"] in ("shot", "free_throw")
        and "payload" in changes
        and old_payload.get("made") is True
        and payload.get("made") is False
    )
    start_s = changes.get("start_s", row["start_s"])
    end_s = changes.get("end_s", row["end_s"])
    _check_span(start_s, end_s)

    player_id = row["player_id"]
    team_id = row["team_id"]
    changed_player_id = None
    changed_player_team = None
    if "player_id" in changes:
        player_id = changes["player_id"]
        if player_id is not None:
            player = conn.execute("SELECT team_id FROM players WHERE id = ?", (player_id,)).fetchone()
            if player is None or player["team_id"] not in game_teams:
                raise Invalid(f"player {player_id} does not belong to either team in game {game['id']}")
            team_id = player["team_id"]
            changed_player_id = player_id
            changed_player_team = player["team_id"]

    status = changes.get("status", row["status"])
    track_id = row["track_id"]
    team_change_needs_player = "team_id" in changes and changes["team_id"] is not None
    effective_player_id = player_id
    if (
        effective_player_id is None
        and row["source"] == "auto"
        and track_id is not None
        and (team_change_needs_player or status == "confirmed")
    ):
        effective_player_id = resolve_segment_player(conn, track_id, start_s)

    if "team_id" in changes:
        team_id = changes["team_id"]
        if team_id is not None:
            if team_id not in game_teams:
                raise Invalid(f"team {team_id} does not belong to game {game['id']}")
            if effective_player_id is not None:
                if effective_player_id == changed_player_id:
                    effective_player_team = changed_player_team
                else:
                    player = conn.execute("SELECT team_id FROM players WHERE id = ?", (effective_player_id,)).fetchone()
                    effective_player_team = player["team_id"] if player is not None else None
                if team_id != effective_player_team:
                    raise Invalid("team does not match player's team")

    team_changed = "team_id" in changes
    status_changed = "status" in changes and changes["status"] != row["status"]
    if "status" in changes:
        status = changes["status"]
        if status not in ("confirmed", "rejected", "pending"):
            raise Invalid(f"invalid status {status!r}")
        if status == "pending" and row["source"] != "auto":
            raise Invalid("only automatic candidates can return to pending")
    if status == "confirmed":
        effective_team_id = team_id
        if (
            effective_player_id is None
            and effective_team_id is None
            and row["source"] == "auto"
            and track_id is not None
        ):
            track = conn.execute("SELECT team_id FROM tracks WHERE id = ?", (track_id,)).fetchone()
            if track is not None and track["team_id"] is not None:
                effective_team_id = track["team_id"]
        if effective_player_id is None and effective_team_id is None:
            raise Invalid("assign a player or team before confirming")
    if status == "confirmed" and row["related_event_id"] is not None:
        linked = conn.execute("SELECT status FROM events WHERE id = ?", (row["related_event_id"],)).fetchone()
        if linked is None or linked["status"] != "confirmed":
            raise Invalid("cannot confirm a call linked to an unconfirmed event")
    pending_edit = (
        row["source"] == "auto"
        and status == "pending"
        and any(field in changes for field in ("payload", "start_s", "end_s", "player_id", "team_id"))
    )

    with conn if commit else nullcontext():
        conn.execute(
            """
            UPDATE events
            SET status = ?, player_id = ?, team_id = ?,
                team_override = CASE WHEN ? THEN 1 ELSE team_override END,
                start_s = ?, end_s = ?,
                payload_json = ?,
                decided_at = CASE WHEN ? THEN CASE WHEN ? = 'pending' THEN NULL ELSE datetime('now') END ELSE decided_at END,
                reopened_at = CASE WHEN ? THEN datetime('now')
                    WHEN ? THEN CASE WHEN ? = 'pending' THEN datetime('now') ELSE NULL END
                    ELSE reopened_at END
            WHERE id = ?
            """,
            (
                status,
                player_id,
                team_id,
                team_changed,
                start_s,
                end_s,
                json.dumps(payload),
                status_changed,
                status,
                pending_edit,
                status_changed,
                status,
                event_id,
            ),
        )
        if "payload" in changes and row["type"] == "shot" and payload.get("made") is False:
            conn.execute(
                """
                UPDATE events
                SET status = 'rejected', decided_at = datetime('now'), reopened_at = datetime('now')
                WHERE related_event_id = ? AND source = 'auto' AND type = 'assist'
                    AND status IN ('pending', 'confirmed')
                """,
                (event_id,),
            )
        elif became_made:
            conn.execute(
                """
                UPDATE events
                SET status = 'pending', decided_at = NULL, reopened_at = NULL
                WHERE related_event_id = ? AND source = 'auto' AND type = 'assist'
                    AND status = 'rejected' AND reopened_at IS NOT NULL
                """,
                (event_id,),
            )
        if became_made:
            conn.execute(
                """
                UPDATE events
                SET status = 'rejected', decided_at = datetime('now'), reopened_at = datetime('now')
                WHERE related_event_id = ? AND source = 'auto' AND type = 'rebound'
                    AND status IN ('pending', 'confirmed')
                """,
                (event_id,),
            )
        elif became_missed:
            conn.execute(
                """
                UPDATE events
                SET status = 'pending', decided_at = NULL, reopened_at = NULL
                WHERE related_event_id = ? AND source = 'auto' AND type = 'rebound'
                    AND status = 'rejected' AND reopened_at IS NOT NULL
                """,
                (event_id,),
            )
        if status_changed and row["type"] in ("shot", "free_throw"):
            if status == "pending" and row["status"] != "pending":
                rows = _linked_auto_events(conn, event_id, "status IN ('pending', ?)", (row["status"],))
                _set_linked_status(conn, [r["id"] for r in rows], "pending")
            elif status == "rejected":
                rows = _linked_auto_events(conn, event_id, "status IN ('pending', 'confirmed')")
                _set_linked_status(conn, [r["id"] for r in rows], "rejected")
            elif status == "confirmed":
                limits = thresholds if thresholds is not None else DEFAULT_THRESHOLDS
                rows = conn.execute(
                    "SELECT * FROM events WHERE related_event_id = ? AND source = 'auto' AND status = 'pending'",
                    (event_id,),
                ).fetchall()
                cleared = []
                if rows:
                    context = _scoped_event_context(conn, game["id"], rows, game=game)
                    for child in rows:
                        if child["confidence"] is None:
                            continue
                        if child["confidence"] < limits.get(child["type"], DEFAULT_THRESHOLD):
                            continue
                        resolved = effective_event(conn, child, context)
                        if resolved["player_id"] is not None or resolved["team_id"] is not None:
                            cleared.append(child["id"])
                _set_linked_status(conn, cleared, "confirmed")
    return get_event(conn, event_id, game=game)


def update_events_batch(
    conn: sqlite3.Connection,
    game_id: int,
    updates: list[dict],
    *,
    thresholds: dict[str, float] | None = None,
) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """Apply event updates in one transaction, skipping per-event validation failures."""
    get_game(conn, game_id)
    deduped: dict[int, dict] = {}
    for update in updates:
        event_id = update["id"]
        existing = deduped.get(event_id)
        if existing is None:
            deduped[event_id] = {"id": event_id, "changes": dict(update["changes"])}
        else:
            existing["changes"].update(update["changes"])
    ordered_updates = list(deduped.values())
    affected: set[int] = set()
    updated_events: list[dict] = []
    failed: list[dict] = []
    with conn:
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        for update in ordered_updates:
            event_id = update["id"]
            row = conn.execute("SELECT game_id FROM events WHERE id = ?", (event_id,)).fetchone()
            if row is None or row["game_id"] != game_id:
                continue
            affected.update(affected_event_ids(conn, event_id))
        before = events_by_ids(conn, game_id, sorted(affected))
        for update in ordered_updates:
            event_id = update["id"]
            changes = update["changes"]
            row = conn.execute("SELECT game_id FROM events WHERE id = ?", (event_id,)).fetchone()
            if row is None or row["game_id"] != game_id:
                failed.append({"id": event_id, "detail": f"event {event_id} not found"})
                continue
            try:
                conn.execute("SAVEPOINT batch_event")
                updated = update_event(conn, event_id, changes, thresholds=thresholds, commit=False)
                conn.execute("RELEASE SAVEPOINT batch_event")
            except (Invalid, NotFound) as exc:
                conn.execute("ROLLBACK TO SAVEPOINT batch_event")
                conn.execute("RELEASE SAVEPOINT batch_event")
                failed.append({"id": event_id, "detail": str(exc)})
                continue
            updated_events.append(updated)
            affected.update(affected_event_ids(conn, event_id))
        after = events_by_ids(conn, game_id, sorted(affected))
    return updated_events, failed, before, after


def delete_manual_event(conn: sqlite3.Connection, event_id: int) -> None:
    row = conn.execute("SELECT source, type FROM events WHERE id = ?", (event_id,)).fetchone()
    if row is None:
        raise NotFound(f"event {event_id} not found")
    if row["source"] != "manual":
        raise Invalid("only manual events can be deleted")
    with conn:
        if row["type"] in ("shot", "free_throw"):
            conn.execute(
                """
                UPDATE events
                SET status = 'rejected', decided_at = datetime('now')
                WHERE related_event_id = ? AND source = 'auto' AND status IN ('pending', 'confirmed')
                """,
                (event_id,),
            )
        conn.execute("DELETE FROM events WHERE id = ?", (event_id,))


def review_queue(conn: sqlite3.Connection, game_id: int) -> list[dict]:
    def importance(event: dict) -> int:
        if event["type"] == "shot":
            return event["payload"]["points"]
        if event["type"] == "free_throw":
            return 1
        return 0

    pending = list_events(conn, game_id, status="pending")
    return sorted(pending, key=lambda e: (-importance(e), e["start_s"], e["id"]))


def replace_pending_auto_events(
    conn: sqlite3.Connection,
    game_id: int,
    candidates: list[CandidateEvent],
    thresholds: dict[str, float],
    *,
    confirm: bool = False,
) -> dict:
    game = get_game(conn, game_id)
    game_teams = game_team_ids(game)
    int_min, int_max = -(1 << 63), 1 << 63
    getlimit = getattr(conn, "getlimit", None)
    variable_limit = getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER) if getlimit is not None else 999
    query_chunk = max(1, min(500, variable_limit - 2))

    def preload_tracks(ids: set[int]) -> dict[int, tuple[object, object]]:
        found: dict[int, tuple[object, object]] = {}
        ordered = sorted(ids)
        for offset in range(0, len(ordered), query_chunk):
            chunk = ordered[offset : offset + query_chunk]
            placeholders = ",".join("?" * len(chunk))
            for row in conn.execute(f"SELECT id, game_id, team_id FROM tracks WHERE id IN ({placeholders})", chunk):  # nosec B608
                found[row["id"]] = (row["game_id"], row["team_id"])
        return found

    def preload_events(ids: set[int]) -> dict[int, tuple[object, object, object]]:
        found: dict[int, tuple[object, object, object]] = {}
        ordered = sorted(ids)
        for offset in range(0, len(ordered), query_chunk):
            chunk = ordered[offset : offset + query_chunk]
            placeholders = ",".join("?" * len(chunk))
            sql = f"SELECT id, game_id, type, status FROM events WHERE id IN ({placeholders})"  # nosec B608
            for row in conn.execute(sql, chunk):
                found[row["id"]] = (row["game_id"], row["type"], row["status"])
        return found

    preloaded_tracks = preload_tracks(
        {
            candidate.track_id
            for candidate in candidates
            if isinstance(candidate.track_id, int)
            and not isinstance(candidate.track_id, bool)
            and int_min <= candidate.track_id < int_max
        }
    )
    validated: list[tuple[CandidateEvent, dict]] = []
    for candidate in candidates:
        payload = validate_payload(candidate.type, candidate.payload)
        _check_span(candidate.start_s, candidate.end_s)
        confidence = _check_number(candidate.confidence, "confidence")
        if not 0 <= confidence <= 1:
            raise Invalid("confidence must be between 0 and 1")
        if candidate.related_index is not None and candidate.related_event_id is not None:
            raise Invalid("related_index and related_event_id are mutually exclusive")
        if candidate.track_id is not None:
            if (
                isinstance(candidate.track_id, int)
                and not isinstance(candidate.track_id, bool)
                and int_min <= candidate.track_id < int_max
            ):
                track = preloaded_tracks.get(candidate.track_id)
            else:
                row = conn.execute("SELECT * FROM tracks WHERE id = ?", (candidate.track_id,)).fetchone()
                track = None if row is None else (row["game_id"], row["team_id"])
            if track is None or track[0] != game_id:
                raise Invalid(f"track {candidate.track_id} does not belong to game {game_id}")
            if track[1] is not None and track[1] not in game_teams:
                raise Invalid(f"track {candidate.track_id} belongs to a team outside game {game_id}")
        if candidate.team_id is not None and candidate.team_id not in game_teams:
            raise Invalid(f"team {candidate.team_id} does not belong to game {game_id}")
        validated.append((candidate, payload))

    preloaded_events = preload_events(
        {
            candidate.related_event_id
            for candidate in candidates
            if isinstance(candidate.related_event_id, int)
            and not isinstance(candidate.related_event_id, bool)
            and int_min <= candidate.related_event_id < int_max
        }
    )
    for position, (candidate, _) in enumerate(validated):
        idx = candidate.related_index
        if idx is not None:
            if isinstance(idx, bool) or not isinstance(idx, int) or not 0 <= idx < len(validated) or idx == position:
                raise Invalid("invalid related_index")
            if candidate.type not in ("assist", "rebound"):
                raise Invalid("only assist and rebound candidates can reference another event")
            if not _valid_related_parent(candidate.type, validated[idx][0].type):
                raise Invalid("assist/rebound candidates must reference a valid parent event")
        related_id = candidate.related_event_id
        if related_id is not None:
            if isinstance(related_id, bool) or not isinstance(related_id, int):
                raise Invalid("invalid related_event_id")
            if candidate.type not in ("assist", "rebound"):
                raise Invalid("only assist and rebound candidates can reference another event")
            if int_min <= related_id < int_max:
                target = preloaded_events.get(related_id)
            else:
                row = conn.execute("SELECT game_id, type, status FROM events WHERE id = ?", (related_id,)).fetchone()
                target = None if row is None else (row["game_id"], row["type"], row["status"])
            if target is None or target[0] != game_id:
                raise Invalid(f"event {related_id} does not belong to game {game_id}")
            if not _valid_related_parent(candidate.type, target[1]):
                raise Invalid("assist/rebound candidates must reference a valid parent event")
            if target[2] not in ("confirmed", "rejected"):
                raise Invalid(f"event {related_id} is not decided")

    with conn:
        pending_rows = conn.execute(
            """
            SELECT id, type, track_id, start_s FROM events
            WHERE game_id = ? AND source = 'auto' AND status = 'pending' AND reopened_at IS NULL
            """,
            (game_id,),
        ).fetchall()
        pending_by_id = {row["id"]: row for row in pending_rows}
        links_to_repair: list[tuple[int, str, int | None, float]] = []
        if pending_by_id:
            linked_rows = conn.execute(
                """
                SELECT id, type, track_id, start_s, related_event_id FROM events
                WHERE game_id = ? AND related_event_id IS NOT NULL
                  AND (
                    status IN ('confirmed', 'rejected')
                    OR (status = 'pending' AND source = 'auto' AND reopened_at IS NOT NULL)
                  )
                """,
                (game_id,),
            ).fetchall()
            for row in linked_rows:
                old = pending_by_id.get(row["related_event_id"])
                if old is not None:
                    links_to_repair.append((row["id"], old["type"], old["track_id"], old["start_s"]))

        conn.execute(
            "DELETE FROM events WHERE game_id = ? AND source = 'auto' AND status = 'pending' AND reopened_at IS NULL",
            (game_id,),
        )
        ids: list[int] = []
        if validated:
            insert_sql_head = """
                INSERT INTO events
                    (game_id, type, status, source, confidence, detector, detector_version,
                     track_id, player_id, team_id, start_s, end_s, payload_json, related_event_id)
                VALUES """
            insert_row_sql = "(?, ?, 'pending', 'auto', ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?)"
            insert_sql_cache: dict[int, str] = {}
            dumped_payloads: dict[tuple[str, tuple[tuple[str, object], ...]], str] = {}
            insert_params: list[object] = []
            for candidate, payload in validated:
                payload_key = (candidate.type, tuple(payload.items()))
                payload_json = dumped_payloads.get(payload_key)
                if payload_json is None:
                    payload_json = json.dumps(payload)
                    dumped_payloads[payload_key] = payload_json
                insert_params.extend(
                    (
                        game_id,
                        candidate.type,
                        candidate.confidence,
                        candidate.detector,
                        candidate.detector_version,
                        candidate.track_id,
                        candidate.team_id,
                        candidate.start_s,
                        candidate.end_s,
                        payload_json,
                        candidate.related_event_id,
                    )
                )
            chunk_rows = max(1, variable_limit // 11)
            chunk_size = chunk_rows * 11
            for offset in range(0, len(insert_params), chunk_size):
                insert_chunk = insert_params[offset : offset + chunk_size]
                rows_in_chunk = len(insert_chunk) // 11
                insert_sql = insert_sql_cache.get(rows_in_chunk)
                if insert_sql is None:
                    insert_sql = insert_sql_head + ",".join([insert_row_sql] * rows_in_chunk) + " RETURNING id"
                    insert_sql_cache[rows_in_chunk] = insert_sql
                returned_ids = [row["id"] for row in conn.execute(insert_sql, insert_chunk).fetchall()]
                assert len(returned_ids) == rows_in_chunk
                # RETURNING row order is unspecified; AUTOINCREMENT rowids increase in VALUES order.
                returned_ids.sort()
                ids.extend(returned_ids)
        assert len(ids) == len(validated)
        has_triggers = bool(
            conn.execute(
                "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type = 'trigger') "
                "OR EXISTS(SELECT 1 FROM sqlite_temp_master WHERE type = 'trigger')"
            ).fetchone()[0]
        )

        related_updates: list[tuple[int | None, int]] = [
            (ids[candidate.related_index], ids[position])
            for position, (candidate, _) in enumerate(validated)
            if candidate.related_index is not None
        ]
        inserted_index: dict[tuple[str, int | None], dict[float, int]] = {}
        for position, (candidate, _) in enumerate(validated):
            times = inserted_index.setdefault((candidate.type, candidate.track_id), {})
            previous = times.get(candidate.start_s)
            new_id = ids[position]
            if previous is None or new_id < previous:
                times[candidate.start_s] = new_id
        indexed_inserted = {bucket: _time_index(times) for bucket, times in inserted_index.items()}
        for decided_id, old_type, old_track_id, old_start_s in links_to_repair:
            index = indexed_inserted.get((old_type, old_track_id))
            match = _nearest_time_match(index, old_start_s) if index is not None else None
            new_related = match[1] if match is not None else None
            related_updates.append((new_related, decided_id))
        if related_updates:
            if has_triggers or sqlite3.sqlite_version_info < (3, 33, 0):
                conn.executemany(
                    "UPDATE events SET related_event_id = ? WHERE id = ?",
                    related_updates,
                )
            else:
                related_chunk = max(1, min(500, (variable_limit - 2) // 2))
                for offset in range(0, len(related_updates), related_chunk):
                    related_batch = related_updates[offset : offset + related_chunk]
                    placeholders = ",".join(["(?, ?)"] * len(related_batch))
                    conn.execute(
                        f"WITH upd(value, id) AS (VALUES {placeholders}) "  # nosec B608
                        "UPDATE events SET related_event_id = upd.value FROM upd WHERE events.id = upd.id",
                        [param for pair in related_batch for param in pair],
                    )

        candidate_track_ids = list({candidate.track_id for candidate, _ in validated if candidate.track_id is not None})
        track_team_by_id: dict[int, int | None] = {}
        for offset in range(0, len(candidate_track_ids), query_chunk):
            chunk = candidate_track_ids[offset : offset + query_chunk]
            placeholders = ",".join("?" * len(chunk))
            for row in conn.execute(
                f"SELECT id, team_id FROM tracks WHERE game_id = ? AND id IN ({placeholders})",  # nosec B608
                (game_id, *chunk),
            ):
                track_team_by_id[row["id"]] = row["team_id"]
        segments: dict[int, list[tuple[float, float, int | None]]] = {}
        if candidate_track_ids:
            segment_rows: list[sqlite3.Row] = []
            for offset in range(0, len(candidate_track_ids), query_chunk):
                chunk = candidate_track_ids[offset : offset + query_chunk]
                placeholders = ",".join("?" * len(chunk))
                segment_rows.extend(
                    conn.execute(
                        f"""
                        SELECT ts.id, ts.track_id, ts.start_s, ts.end_s, ts.player_id
                        FROM track_segments ts
                        JOIN tracks t ON t.id = ts.track_id
                        WHERE t.game_id = ? AND ts.track_id IN ({placeholders})
                        ORDER BY ts.id
                        """,  # nosec B608
                        (game_id, *chunk),
                    ).fetchall()
                )
            if len(candidate_track_ids) > query_chunk:
                segment_rows.sort(key=lambda row: row[0])
            for segment in segment_rows:
                segments.setdefault(segment["track_id"], []).append(
                    (segment["start_s"], segment["end_s"], segment["player_id"])
                )
        segment_context: dict[str, object] = {"segments": segments}
        segment_index = _build_segment_index(segments)
        if segment_index:
            segment_context["_segment_index"] = segment_index
        resolved_players: list[int | None] = []
        for candidate, _ in validated:
            if candidate.track_id is not None:
                resolved_players.append(_resolve_segment(segment_context, candidate.track_id, candidate.start_s))
            else:
                resolved_players.append(None)

        related_ids = list(
            {candidate.related_event_id for candidate, _ in validated if candidate.related_event_id is not None}
        )
        related_statuses: dict[int, str] = {}
        if not has_triggers:
            for offset in range(0, len(related_ids), query_chunk):
                chunk = related_ids[offset : offset + query_chunk]
                placeholders = ",".join("?" * len(chunk))
                for row in conn.execute(f"SELECT id, status FROM events WHERE id IN ({placeholders})", chunk):  # nosec B608
                    related_statuses[row["id"]] = row["status"]

        counts = {"confirmed": 0, "pending": 0}
        statuses: list[str] = ["pending"] * len(validated)
        confirmed_ids: list[int] = []
        for relational in (False, True):
            for position, (candidate, _) in enumerate(validated):
                has_relation = candidate.related_index is not None or candidate.related_event_id is not None
                if has_relation != relational:
                    continue
                player_id = resolved_players[position]
                if player_id is not None:
                    resolvable = True
                else:
                    team_id = candidate.team_id
                    if candidate.track_id is not None:
                        track_team = track_team_by_id.get(candidate.track_id)
                        if track_team is not None:
                            team_id = track_team
                    resolvable = team_id is not None
                threshold = thresholds.get(candidate.type, DEFAULT_THRESHOLD)
                confirmed = confirm and candidate.confidence >= threshold and resolvable
                if relational:
                    if candidate.related_index is not None:
                        target_confirmed = statuses[candidate.related_index] == "confirmed"
                    else:
                        related_id = candidate.related_event_id
                        if has_triggers and related_id is not None:
                            target = conn.execute("SELECT status FROM events WHERE id = ?", (related_id,)).fetchone()
                            target_confirmed = target is not None and target["status"] == "confirmed"
                        else:
                            target_confirmed = (
                                related_id is not None and related_statuses.get(related_id) == "confirmed"
                            )
                    confirmed = confirmed and target_confirmed
                status = "confirmed" if confirmed else "pending"
                statuses[position] = status
                counts[status] += 1
                if confirmed:
                    if has_triggers:
                        conn.execute(
                            "UPDATE events SET status = 'confirmed', decided_at = datetime('now') WHERE id = ?",
                            (ids[position],),
                        )
                    else:
                        confirmed_ids.append(ids[position])
        for offset in range(0, len(confirmed_ids), query_chunk):
            chunk = confirmed_ids[offset : offset + query_chunk]
            placeholders = ",".join("?" * len(chunk))
            conn.execute(
                f"UPDATE events SET status = 'confirmed', decided_at = datetime('now') WHERE id IN ({placeholders})",  # nosec B608
                chunk,
            )
    return counts
