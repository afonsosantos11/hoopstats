"""Add a large account (30 teams, 1061 players, 500 games) to an existing e2e database."""

import sqlite3
import sys

(db,) = sys.argv[1:]
conn = sqlite3.connect(db)
conn.execute("PRAGMA busy_timeout = 5000")
with conn:
    team_ids = []
    for i in range(1, 31):
        cur = conn.execute("INSERT INTO teams (name) VALUES (?)", (f"Big Team {i:02d}",))
        team_ids.append(cur.lastrowid)
    counts = [36] * 11 + [35] * 19
    player_rows = []
    global_no = 0
    for team_id, count in zip(team_ids, counts, strict=True):
        for n in range(1, count + 1):
            global_no += 1
            player_rows.append((team_id, f"Big Player {global_no:04d}", str(n)))
    conn.executemany("INSERT INTO players (team_id, name, number) VALUES (?, ?, ?)", player_rows)
    games = []
    for i in range(1, 501):
        home = team_ids[(i * 3) % 30]
        away = team_ids[(i * 3 + 7) % 30]
        if home == away:
            away = team_ids[(team_ids.index(home) + 1) % 30]
        created = f"2026-01-01 00:{i // 60:02d}:{i % 60:02d}"
        games.append((f"Big Game {i:03d}", home, away, "FIBA" if i % 2 else "NBA", "created", "{}", "[]", created))
    conn.executemany(
        "INSERT INTO games (title, home_team_id, away_team_id, court_standard, status, capabilities_json, periods_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        games,
    )
conn.close()
