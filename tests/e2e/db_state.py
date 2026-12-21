"""Flip the seeded game's processing row to simulate a running/done analysis job in e2e tests."""

import sqlite3
import sys

db = sys.argv[1]
mode = sys.argv[2]
conn = sqlite3.connect(db)
if mode == "running":
    conn.execute(
        "INSERT OR REPLACE INTO processing (game_id, kind, stage, status, progress, error, updated_at) "
        "VALUES (1, 'full', 'tracking', 'running', 0.4, NULL, datetime('now'))"
    )
    conn.execute("UPDATE games SET status = 'processing' WHERE id = 1")
elif mode == "done":
    conn.execute(
        "INSERT OR REPLACE INTO processing (game_id, kind, stage, status, progress, error, updated_at) "
        "VALUES (1, 'full', 'done', 'done', 1.0, NULL, datetime('now'))"
    )
    conn.execute("UPDATE games SET status = 'ready' WHERE id = 1")
else:
    conn.execute("DELETE FROM processing WHERE game_id = 1")
    conn.execute("UPDATE games SET status = 'ready' WHERE id = 1")
conn.commit()
conn.close()
