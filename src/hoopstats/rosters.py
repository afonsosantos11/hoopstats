import re
import sqlite3

from hoopstats.errors import Conflict, Invalid, NotFound

NUMBER_RE = re.compile(r"\d{1,2}")


def _clean_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        raise Invalid("name must not be empty")
    return cleaned


def _clean_number(number: str) -> str:
    if not NUMBER_RE.fullmatch(number):
        raise Invalid("number must be 1 or 2 digits")
    return number


def _player_dict(row: sqlite3.Row) -> dict:
    return {"id": row["id"], "team_id": row["team_id"], "name": row["name"], "number": row["number"]}


def _team_players(conn: sqlite3.Connection, team_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id, team_id, name, number FROM players WHERE team_id = ? ORDER BY id",
        (team_id,),
    ).fetchall()
    return [_player_dict(row) for row in rows]


def create_team(conn: sqlite3.Connection, name: str) -> dict:
    name = _clean_name(name)
    try:
        with conn:
            cur = conn.execute("INSERT INTO teams (name) VALUES (?)", (name,))
    except sqlite3.IntegrityError as exc:
        raise Conflict(f"team {name!r} already exists") from exc
    return {"id": cur.lastrowid, "name": name, "players": []}


def update_team(conn: sqlite3.Connection, team_id: int, name: str) -> dict:
    if conn.execute("SELECT 1 FROM teams WHERE id = ?", (team_id,)).fetchone() is None:
        raise NotFound(f"team {team_id} not found")
    name = _clean_name(name)
    try:
        with conn:
            conn.execute("UPDATE teams SET name = ? WHERE id = ?", (name, team_id))
    except sqlite3.IntegrityError as exc:
        raise Conflict(f"team {name!r} already exists") from exc
    return get_team(conn, team_id)


def get_team(conn: sqlite3.Connection, team_id: int) -> dict:
    row = conn.execute("SELECT id, name FROM teams WHERE id = ?", (team_id,)).fetchone()
    if row is None:
        raise NotFound(f"team {team_id} not found")
    return {"id": row["id"], "name": row["name"], "players": _team_players(conn, team_id)}


def get_teams(conn: sqlite3.Connection, team_ids: tuple[int, int]) -> dict[int, dict]:
    rows = conn.execute(
        "SELECT id, name FROM teams WHERE id IN (?, ?)",
        team_ids,
    ).fetchall()
    by_id = {row["id"]: row for row in rows}
    for team_id in team_ids:
        if team_id not in by_id:
            raise NotFound(f"team {team_id} not found")
    player_rows = conn.execute(
        "SELECT id, team_id, name, number FROM players WHERE team_id IN (?, ?) ORDER BY id",
        team_ids,
    ).fetchall()
    players: dict[int, list[dict]] = {}
    for row in player_rows:
        players.setdefault(row["team_id"], []).append(_player_dict(row))
    return {
        team_id: {"id": by_id[team_id]["id"], "name": by_id[team_id]["name"], "players": players.get(team_id, [])}
        for team_id in team_ids
    }


def list_teams(conn: sqlite3.Connection) -> list[dict]:
    teams = conn.execute("SELECT id, name FROM teams ORDER BY id").fetchall()
    rows = conn.execute("SELECT id, team_id, name, number FROM players ORDER BY id").fetchall()
    players: dict[int, list[dict]] = {}
    for row in rows:
        players.setdefault(row["team_id"], []).append(_player_dict(row))
    return [{"id": team["id"], "name": team["name"], "players": players.get(team["id"], [])} for team in teams]


def add_player(conn: sqlite3.Connection, team_id: int, name: str, number: str) -> dict:
    if conn.execute("SELECT 1 FROM teams WHERE id = ?", (team_id,)).fetchone() is None:
        raise NotFound(f"team {team_id} not found")
    name = _clean_name(name)
    number = _clean_number(number)
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO players (team_id, name, number) VALUES (?, ?, ?)",
                (team_id, name, number),
            )
    except sqlite3.IntegrityError as exc:
        raise Conflict(f"number {number} already taken on team {team_id}") from exc
    return {"id": cur.lastrowid, "team_id": team_id, "name": name, "number": number}


def update_player(
    conn: sqlite3.Connection,
    player_id: int,
    *,
    name: str | None = None,
    number: str | None = None,
) -> dict:
    row = conn.execute("SELECT id, team_id, name, number FROM players WHERE id = ?", (player_id,)).fetchone()
    if row is None:
        raise NotFound(f"player {player_id} not found")
    if name is not None:
        name = _clean_name(name)
    if number is not None:
        number = _clean_number(number)
    if name is None and number is None:
        return _player_dict(row)
    try:
        with conn:
            conn.execute(
                "UPDATE players SET name = ?, number = ? WHERE id = ?",
                (row["name"] if name is None else name, row["number"] if number is None else number, player_id),
            )
    except sqlite3.IntegrityError as exc:
        raise Conflict(f"number {number} already taken on team {row['team_id']}") from exc
    return {
        "id": player_id,
        "team_id": row["team_id"],
        "name": row["name"] if name is None else name,
        "number": row["number"] if number is None else number,
    }


def delete_team(conn: sqlite3.Connection, team_id: int) -> None:
    if conn.execute("SELECT 1 FROM teams WHERE id = ?", (team_id,)).fetchone() is None:
        raise NotFound(f"team {team_id} not found")
    used = conn.execute(
        "SELECT 1 FROM games WHERE home_team_id = ? OR away_team_id = ? LIMIT 1", (team_id, team_id)
    ).fetchone()
    if used is not None:
        raise Conflict(f"team {team_id} is used by a game")
    with conn:
        conn.execute("DELETE FROM teams WHERE id = ?", (team_id,))


def delete_player(conn: sqlite3.Connection, player_id: int) -> None:
    if conn.execute("SELECT 1 FROM players WHERE id = ?", (player_id,)).fetchone() is None:
        raise NotFound(f"player {player_id} not found")
    with conn:
        conn.execute("DELETE FROM players WHERE id = ?", (player_id,))
