import io

import pytest

from hoopstats import events, games, rosters, tracks
from hoopstats.db import open_db
from hoopstats.pipeline import state

FK_INDEXES = {
    "idx_events_track",
    "idx_events_player",
    "idx_events_team",
    "idx_track_segments_player",
    "idx_tracks_team",
    "idx_games_camera_preset",
    "idx_games_home_team",
    "idx_games_away_team",
}

SET_NULL_LOOKUPS = [
    ("events", "track_id"),
    ("events", "player_id"),
    ("events", "team_id"),
    ("track_segments", "player_id"),
    ("tracks", "team_id"),
    ("games", "camera_preset_id"),
]


def _setup_game(conn, *, video=False):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    p = rosters.add_player(conn, h["id"], "Ana", "23")
    g = games.create_game(conn, "G", h["id"], a["id"])
    if video:
        with conn:
            conn.execute(
                "UPDATE games SET video_path = ?, status = 'uploaded' WHERE id = ?",
                (f"games/{g['id']}/source.mp4", g["id"]),
            )
    return h, a, p, g


def _populate_owned_rows(conn, g, h, p):
    track = tracks.create_track(conn, g["id"], "player", 0, 60, team_id=h["id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], p["id"])
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            events.CandidateEvent(
                type="shot",
                start_s=10,
                confidence=0.9,
                detector="d",
                detector_version="1",
                payload={"made": True, "points": 2},
                track_id=track["id"],
                team_id=h["id"],
            )
        ],
        {"shot": 0.85},
        confirm=True,
    )
    with conn:
        conn.execute(
            "INSERT INTO jersey_reads (track_id, number, confidence, at_s) VALUES (?, '23', 0.9, 1.0)",
            (track["id"],),
        )
        conn.execute(
            "INSERT INTO processing (game_id, kind, stage, status, progress) VALUES (?, 'full', 'done', 'done', 1.0)",
            (g["id"],),
        )
    return track


def _count(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()[0]


def test_fk_child_indexes_exist_and_migrate_populated_db(settings):
    conn = open_db(settings.data_dir)
    h, a, p, g = _setup_game(conn)
    _populate_owned_rows(conn, g, h, p)
    indexes = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert FK_INDEXES <= indexes
    with conn:
        for name in sorted(FK_INDEXES):
            conn.execute(f"DROP INDEX {name}")
    indexes = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert not (FK_INDEXES & indexes)
    conn.close()

    conn = open_db(settings.data_dir)
    indexes = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert FK_INDEXES <= indexes
    assert _count(conn, "SELECT COUNT(*) FROM events") == 1
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()


def test_every_fk_child_column_has_a_leading_index(conn):
    tables = [
        row["name"]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
    ]
    for table in tables:
        leading = set()
        pk_cols = [row["name"] for row in conn.execute(f"PRAGMA table_info({table})") if row["pk"]]
        if len(pk_cols) == 1:
            leading.add(pk_cols[0])
        for index in conn.execute(f"PRAGMA index_list({table})"):
            cols = [row["name"] for row in conn.execute(f"PRAGMA index_info({index['name']})")]
            if cols:
                leading.add(cols[0])
        for fk in conn.execute(f"PRAGMA foreign_key_list({table})"):
            assert fk["from"] in leading, f"{table}.{fk['from']} has no leading index"


@pytest.mark.parametrize(("table", "column"), SET_NULL_LOOKUPS)
def test_fk_set_null_lookup_uses_index_without_scan(conn, table, column):
    plan = [
        row["detail"]
        for row in conn.execute(f"EXPLAIN QUERY PLAN UPDATE {table} SET {column} = NULL WHERE {column} = ?", (1,))
    ]
    assert any(f"SEARCH {table} USING" in detail for detail in plan), plan
    assert not any(f"SCAN {table}" in detail for detail in plan), plan


def test_team_usage_lookup_uses_both_game_team_indexes(conn):
    plan = [
        row["detail"]
        for row in conn.execute(
            "EXPLAIN QUERY PLAN SELECT 1 FROM games WHERE home_team_id = ? OR away_team_id = ? LIMIT 1", (1, 1)
        )
    ]
    assert any("idx_games_home_team" in detail for detail in plan), plan
    assert any("idx_games_away_team" in detail for detail in plan), plan
    assert not any("SCAN games" in detail for detail in plan), plan


def test_delete_player_clears_event_and_segment_references(conn):
    h, a, p, g = _setup_game(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 60, team_id=h["id"])
    segment_id = track["segments"][0]["id"]
    tracks.assign_segment_player(conn, segment_id, p["id"])
    event = events.create_manual_event(conn, g["id"], "rebound", 5, {}, player_id=p["id"])
    with conn:
        conn.execute("UPDATE events SET track_id = ? WHERE id = ?", (track["id"], event["id"]))

    rosters.delete_player(conn, p["id"])

    assert _count(conn, "SELECT COUNT(*) FROM players WHERE id = ?", (p["id"],)) == 0
    assert conn.execute("SELECT player_id FROM track_segments WHERE id = ?", (segment_id,)).fetchone()[0] is None
    assert conn.execute("SELECT player_id FROM events WHERE id = ?", (event["id"],)).fetchone()[0] is None
    assert _count(conn, "SELECT COUNT(*) FROM events WHERE id = ?", (event["id"],)) == 1


def test_delete_team_cascades_players_and_nulls_references(conn):
    h, a, p, g = _setup_game(conn)
    t = rosters.create_team(conn, "T")
    tp = rosters.add_player(conn, t["id"], "Tess", "7")
    track = tracks.create_track(conn, g["id"], "player", 0, 60, team_id=h["id"])
    segment_id = track["segments"][0]["id"]
    with conn:
        conn.execute("UPDATE tracks SET team_id = ? WHERE id = ?", (t["id"], track["id"]))
        conn.execute("UPDATE track_segments SET player_id = ? WHERE id = ?", (tp["id"], segment_id))
        event_id = conn.execute(
            """
            INSERT INTO events
                (game_id, type, status, source, player_id, team_id, start_s, payload_json)
            VALUES (?, 'rebound', 'confirmed', 'manual', ?, ?, 5, '{}')
            """,
            (g["id"], tp["id"], t["id"]),
        ).lastrowid

    rosters.delete_team(conn, t["id"])

    assert _count(conn, "SELECT COUNT(*) FROM teams WHERE id = ?", (t["id"],)) == 0
    assert _count(conn, "SELECT COUNT(*) FROM players WHERE id = ?", (tp["id"],)) == 0
    assert conn.execute("SELECT team_id FROM tracks WHERE id = ?", (track["id"],)).fetchone()[0] is None
    assert conn.execute("SELECT player_id FROM track_segments WHERE id = ?", (segment_id,)).fetchone()[0] is None
    assert conn.execute("SELECT player_id, team_id FROM events WHERE id = ?", (event_id,)).fetchone()[:] == (None, None)
    assert _count(conn, "SELECT COUNT(*) FROM players WHERE id = ?", (p["id"],)) == 1


def test_delete_game_cascades_owned_rows(conn, settings):
    h, a, p, g = _setup_game(conn)
    _populate_owned_rows(conn, g, h, p)
    other = games.create_game(conn, "Other", h["id"], a["id"])

    games.delete_game(conn, settings, g["id"])

    assert _count(conn, "SELECT COUNT(*) FROM games WHERE id = ?", (g["id"],)) == 0
    assert _count(conn, "SELECT COUNT(*) FROM games WHERE id = ?", (other["id"],)) == 1
    for table in ("events", "tracks", "track_segments", "jersey_reads", "processing"):
        assert _count(conn, f"SELECT COUNT(*) FROM {table}") == 0, table


def test_reset_analysis_cleans_auto_rows_and_nulls_manual_track(conn, settings):
    h, a, p, g = _setup_game(conn, video=True)
    track = _populate_owned_rows(conn, g, h, p)
    manual = events.create_manual_event(conn, g["id"], "rebound", 5, {}, player_id=p["id"])
    with conn:
        conn.execute("UPDATE events SET track_id = ? WHERE id = ?", (track["id"], manual["id"]))

    state.reset_analysis(conn, g["id"], settings)

    assert _count(conn, "SELECT COUNT(*) FROM events WHERE source = 'auto'") == 0
    assert _count(conn, "SELECT COUNT(*) FROM events WHERE id = ?", (manual["id"],)) == 1
    assert conn.execute("SELECT track_id FROM events WHERE id = ?", (manual["id"],)).fetchone()[0] is None
    for table in ("tracks", "track_segments", "jersey_reads", "processing"):
        assert _count(conn, f"SELECT COUNT(*) FROM {table}") == 0, table
    assert games.get_game(conn, g["id"])["status"] == "uploaded"


def test_save_video_replaces_and_clears_owned_rows(conn, settings):
    h, a, p, g = _setup_game(conn, video=True)
    _populate_owned_rows(conn, g, h, p)
    other = games.create_game(conn, "Other", h["id"], a["id"])

    updated = games.save_video(conn, settings, g["id"], "new.mp4", io.BytesIO(b"video"))

    assert updated["status"] == "uploaded"
    assert updated["video_path"] == f"games/{g['id']}/source.mp4"
    assert (settings.data_dir / updated["video_path"]).read_bytes() == b"video"
    assert _count(conn, "SELECT COUNT(*) FROM games WHERE id = ?", (other["id"],)) == 1
    for table in ("events", "tracks", "track_segments", "jersey_reads", "processing"):
        assert _count(conn, f"SELECT COUNT(*) FROM {table}") == 0, table
