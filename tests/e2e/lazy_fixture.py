"""Create/remove a temporary large-roster game fixture for lazy Identity select e2e checks."""

import json
import sqlite3
import sys

db, mode = sys.argv[1], sys.argv[2]
conn = sqlite3.connect(db)


def cleanup(ids: dict) -> None:
    game = ids["game"]
    conn.execute("DELETE FROM events WHERE game_id = ?", (game,))
    conn.execute("DELETE FROM processing WHERE game_id = ?", (game,))
    conn.execute(
        "DELETE FROM track_segments WHERE track_id IN (SELECT id FROM tracks WHERE game_id = ?)",
        (game,),
    )
    conn.execute("DELETE FROM tracks WHERE game_id = ?", (game,))
    conn.execute("DELETE FROM games WHERE id = ?", (game,))
    for team_id in ids["teams"]:
        conn.execute("DELETE FROM players WHERE team_id = ?", (team_id,))
        conn.execute("DELETE FROM teams WHERE id = ?", (team_id,))
    conn.commit()


def create() -> dict:
    home = conn.execute("INSERT INTO teams (name) VALUES ('Lazy Options Home')").lastrowid
    away = conn.execute("INSERT INTO teams (name) VALUES ('Lazy Options Away')").lastrowid
    players = [home, away]
    for team_id, label in ((home, "Lazy Home"), (away, "Lazy Away")):
        for number in range(1, 31):
            players.append(
                conn.execute(
                    "INSERT INTO players (team_id, name, number) VALUES (?, ?, ?)",
                    (team_id, f"{label} {number}", str(number)),
                ).lastrowid
            )
    player_ids = players[2:]
    game = conn.execute(
        "INSERT INTO games (title, home_team_id, away_team_id, court_standard) VALUES (?, ?, ?, 'FIBA')",
        ("Lazy Options Fixture", home, away),
    ).lastrowid
    tracks = []
    segments = []
    unknown_segment = None
    for ti in range(12):
        track_id = conn.execute(
            "INSERT INTO tracks (game_id, kind, team_id) VALUES (?, 'player', ?)",
            (game, home if ti % 2 == 0 else away),
        ).lastrowid
        tracks.append(track_id)
        for si in range(5):
            player_id = None
            if ti == 0:
                player_id = player_ids[0]
            elif ti == 1 and si == 0:
                player_id = player_ids[30]
            elif ti == 11 and si == 4:
                player_id = 10**9
            seg_id = conn.execute(
                "INSERT INTO track_segments (track_id, start_s, end_s, player_id) VALUES (?, ?, ?, ?)",
                (track_id, si * 20.0, si * 20.0 + 10.0, player_id),
            ).lastrowid
            segments.append(seg_id)
            if player_id == 10**9:
                unknown_segment = seg_id
    conn.commit()
    return {
        "game": game,
        "teams": [home, away],
        "playerIds": player_ids,
        "trackIds": tracks,
        "segmentIds": segments,
        "unknownSegment": unknown_segment,
    }


if mode == "create":
    print(json.dumps(create()))
elif mode == "delete":
    cleanup(json.loads(sys.argv[3]))
else:
    raise SystemExit(f"unknown mode {mode}")
conn.close()
