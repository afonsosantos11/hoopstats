import csv
import io
import re
import sqlite3
import unicodedata

from hoopstats.errors import NotFound
from hoopstats.events import list_events
from hoopstats.games import get_game
from hoopstats.rosters import get_team, get_teams

STAT_FIELDS = ("pts", "fgm", "fga", "tpm", "tpa", "ftm", "fta", "reb", "ast", "stl", "blk", "tov", "pf")
EXPORT_COLUMNS = (
    "Team",
    "Player",
    "Number",
    "MIN",
    "PTS",
    "FGM",
    "FGA",
    "FG%",
    "3PM",
    "3PA",
    "3P%",
    "FTM",
    "FTA",
    "FT%",
    "REB",
    "AST",
    "STL",
    "BLK",
    "TOV",
    "PF",
)

_COUNT_FIELD = {
    "rebound": "reb",
    "assist": "ast",
    "steal": "stl",
    "block": "blk",
    "turnover": "tov",
    "foul": "pf",
}


def _new_stats() -> dict:
    return {field: 0 for field in STAT_FIELDS}


def _apply(stats: dict, event: dict) -> None:
    payload = event["payload"]
    if event["type"] == "shot":
        stats["fga"] += 1
        if payload["points"] == 3:
            stats["tpa"] += 1
        if payload["made"]:
            stats["fgm"] += 1
            stats["pts"] += payload["points"]
            if payload["points"] == 3:
                stats["tpm"] += 1
    elif event["type"] == "free_throw":
        stats["fta"] += 1
        if payload["made"]:
            stats["ftm"] += 1
            stats["pts"] += 1
    elif event["type"] in _COUNT_FIELD:
        stats[_COUNT_FIELD[event["type"]]] += 1


def _minutes(conn: sqlite3.Connection, game_id: int) -> dict[int, float]:
    rows = conn.execute(
        """
        SELECT ts.player_id, ts.start_s, ts.end_s
        FROM track_segments ts
        JOIN tracks t ON t.id = ts.track_id
        WHERE t.game_id = ? AND t.kind = 'player' AND ts.player_id IS NOT NULL
        ORDER BY ts.player_id, ts.start_s, ts.end_s
        """,
        (game_id,),
    ).fetchall()
    intervals: dict[int, list[tuple[float, float]]] = {}
    for row in rows:
        intervals.setdefault(row["player_id"], []).append((row["start_s"], row["end_s"]))
    totals: dict[int, float] = {}
    for player_id, spans in intervals.items():
        total = 0.0
        cur_start, cur_end = spans[0]
        for start, end in spans[1:]:
            if start <= cur_end:
                cur_end = max(cur_end, end)
            else:
                total += cur_end - cur_start
                cur_start, cur_end = start, end
        total += cur_end - cur_start
        totals[player_id] = total / 60.0
    return totals


def _build_stats(
    conn: sqlite3.Connection,
    game: dict,
    home: dict,
    away: dict,
    confirmed_events: list[dict],
    pending_count: int,
) -> dict:
    players: list[dict] = []
    player_by_id: dict[int, dict] = {}
    for team in (home, away):
        for player in sorted(team["players"], key=lambda p: p["id"]):
            row = {
                "player_id": player["id"],
                "name": player["name"],
                "number": player["number"],
                "team_id": player["team_id"],
                "minutes": 0.0,
                **_new_stats(),
            }
            players.append(row)
            player_by_id[player["id"]] = row

    minutes = _minutes(conn, game["id"])
    for player_id, row in player_by_id.items():
        row["minutes"] = minutes.get(player_id, 0.0)

    teams = {
        "home": {"team_id": home["id"], "name": home["name"], **_new_stats()},
        "away": {"team_id": away["id"], "name": away["name"], **_new_stats()},
    }
    team_by_id = {home["id"]: teams["home"], away["id"]: teams["away"]}

    shots = []
    for event in confirmed_events:
        player_row = player_by_id.get(event["player_id"])
        team_id = player_row["team_id"] if player_row is not None else event["team_id"]
        team_row = team_by_id.get(team_id)
        if player_row is not None:
            _apply(player_row, event)
        if team_row is not None:
            _apply(team_row, event)
        if event["type"] == "shot":
            payload = event["payload"]
            if payload.get("x") is not None and payload.get("y") is not None:
                shots.append(
                    {
                        "event_id": event["id"],
                        "player_id": event["player_id"],
                        "team_id": event["team_id"],
                        "made": payload["made"],
                        "points": payload["points"],
                        "x": payload["x"],
                        "y": payload["y"],
                        "start_s": event["start_s"],
                    }
                )

    return {
        "players": players,
        "teams": teams,
        "shots": shots,
        "pending_count": pending_count,
    }


def game_pending_count(conn: sqlite3.Connection, game_id: int) -> dict:
    row = conn.execute(
        """
        SELECT g.id, COUNT(e.id) AS pending_count
        FROM games g
        LEFT JOIN events e ON e.game_id = g.id AND e.status = 'pending'
        WHERE g.id = ?
        GROUP BY g.id
        """,
        (game_id,),
    ).fetchone()
    if row is None:
        raise NotFound(f"game {game_id} not found")
    return {"pending_count": row["pending_count"]}


def game_stats(conn: sqlite3.Connection, game_id: int) -> dict:
    game = get_game(conn, game_id)
    teams = get_teams(conn, (game["home_team_id"], game["away_team_id"]))
    home = teams[game["home_team_id"]]
    away = teams[game["away_team_id"]]
    confirmed = list_events(conn, game_id, status="confirmed", game=game)
    pending_count = conn.execute(
        "SELECT COUNT(*) FROM events WHERE game_id = ? AND status = 'pending'",
        (game_id,),
    ).fetchone()[0]
    return _build_stats(conn, game, home, away, confirmed, pending_count)


def game_review_state(conn: sqlite3.Connection, game_id: int) -> dict:
    game = get_game(conn, game_id)
    teams = get_teams(conn, (game["home_team_id"], game["away_team_id"]))
    home = teams[game["home_team_id"]]
    away = teams[game["away_team_id"]]
    all_events = list_events(conn, game_id, game=game)
    confirmed = [event for event in all_events if event["status"] == "confirmed"]
    pending_count = sum(1 for event in all_events if event["status"] == "pending")
    return {
        "stats": _build_stats(conn, game, home, away, confirmed, pending_count),
        "events": all_events,
    }


def review_stats_delta(
    conn: sqlite3.Connection,
    game_id: int,
    before: list[dict],
    after: list[dict],
) -> dict:
    game = get_game(conn, game_id)
    home_id, away_id = game["home_team_id"], game["away_team_id"]
    player_team = {
        row["id"]: row["team_id"]
        for row in conn.execute("SELECT id, team_id FROM players WHERE team_id IN (?, ?)", (home_id, away_id))
    }
    team_deltas: dict[str, dict[str, int]] = {"home": {}, "away": {}}
    player_deltas: dict[int, dict[str, int]] = {}

    def accumulate(target: dict[str, int], event: dict, sign: int) -> None:
        contribution = _new_stats()
        _apply(contribution, event)
        for field, value in contribution.items():
            if value:
                target[field] = target.get(field, 0) + sign * value

    def shots_for(event: dict) -> dict | None:
        if event["type"] != "shot" or event["status"] != "confirmed":
            return None
        payload = event["payload"]
        if payload.get("x") is None or payload.get("y") is None:
            return None
        return {
            "event_id": event["id"],
            "player_id": event["player_id"],
            "team_id": event["team_id"],
            "made": payload["made"],
            "points": payload["points"],
            "x": payload["x"],
            "y": payload["y"],
            "start_s": event["start_s"],
        }

    shots_remove: list[int] = []
    shots_add: list[dict] = []
    for events, sign in ((before, -1), (after, 1)):
        for event in events:
            if event["status"] == "confirmed":
                team_id = player_team.get(event["player_id"], event["team_id"])
                if team_id == home_id:
                    accumulate(team_deltas["home"], event, sign)
                elif team_id == away_id:
                    accumulate(team_deltas["away"], event, sign)
                if event["player_id"] in player_team:
                    accumulate(player_deltas.setdefault(event["player_id"], {}), event, sign)
                shot = shots_for(event)
                if shot is not None:
                    if sign < 0:
                        shots_remove.append(shot["event_id"])
                    else:
                        shots_add.append(shot)

    pending_count = conn.execute(
        "SELECT COUNT(*) FROM events WHERE game_id = ? AND status = 'pending'",
        (game_id,),
    ).fetchone()[0]
    return {
        "pending_count": pending_count,
        "players": [
            {"player_id": player_id, **{k: v for k, v in delta.items() if v}}
            for player_id, delta in player_deltas.items()
            if any(delta.values())
        ],
        "teams": {side: {k: v for k, v in delta.items() if v} for side, delta in team_deltas.items()},
        "shots": {"remove": shots_remove, "add": shots_add},
    }


def _fmt_minutes(minutes: float) -> str:
    total_s = int((minutes or 0) * 60 + 0.5)
    return f"{total_s // 60}:{total_s % 60:02d}"


def _pct(made: int, attempts: int) -> int:
    return int((made / attempts) * 100 + 0.5) if attempts else 0


def _export_row(team: str, player: str, number: str, minutes: str, row: dict) -> list:
    return [
        team,
        player,
        number,
        minutes,
        row["pts"],
        row["fgm"],
        row["fga"],
        _pct(row["fgm"], row["fga"]),
        row["tpm"],
        row["tpa"],
        _pct(row["tpm"], row["tpa"]),
        row["ftm"],
        row["fta"],
        _pct(row["ftm"], row["fta"]),
        row["reb"],
        row["ast"],
        row["stl"],
        row["blk"],
        row["tov"],
        row["pf"],
    ]


def export_filename(game: dict, ext: str) -> str:
    ascii_title = unicodedata.normalize("NFKD", game["title"]).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_title.lower()).strip("-")
    fallback = f"game-{game['id']}"
    return f"{slug or fallback}.{ext}"


def game_export_csv(conn: sqlite3.Connection, game_id: int) -> str:
    stats = game_stats(conn, game_id)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(EXPORT_COLUMNS)
    for side in ("home", "away"):
        team = stats["teams"][side]
        for player in stats["players"]:
            if player["team_id"] == team["team_id"]:
                writer.writerow(
                    _export_row(team["name"], player["name"], player["number"], _fmt_minutes(player["minutes"]), player)
                )
        writer.writerow(_export_row(team["name"], "Total", "", "", team))
    return out.getvalue()


def game_export_json(conn: sqlite3.Connection, game_id: int) -> dict:
    game = get_game(conn, game_id)
    home = get_team(conn, game["home_team_id"])
    away = get_team(conn, game["away_team_id"])
    all_events = list_events(conn, game_id, game=game)
    confirmed = [event for event in all_events if event["status"] == "confirmed"]
    pending_count = sum(1 for event in all_events if event["status"] == "pending")
    return {
        "game": game,
        "teams": {"home": home, "away": away},
        "stats": _build_stats(conn, game, home, away, confirmed, pending_count),
        "events": all_events,
        "periods": game["periods"],
    }
