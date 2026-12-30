import pytest

from hoopstats import events, games, tracks
from hoopstats.errors import NotFound
from tests.helpers import make_candidate, setup_game


def _trace(conn, fn):
    statements: list[str] = []
    conn.set_trace_callback(statements.append)
    try:
        result = fn()
    finally:
        conn.set_trace_callback(None)
    return result, statements


def test_empty_filtered_list_returns_empty_without_loading_tracks_or_segments(conn):
    g, p1, p2 = setup_game(conn)
    tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    events.create_manual_event(conn, g["id"], "shot", 10, {"made": True, "points": 2}, player_id=p1["id"])

    for filtered in (
        lambda: events.list_events(conn, g["id"], type="foul"),
        lambda: events.list_events(conn, g["id"], status="pending"),
    ):
        got, statements = _trace(conn, filtered)
        assert got == []
        assert all("track_segments" not in sql and "FROM tracks" not in sql for sql in statements), statements

    with pytest.raises(NotFound):
        events.list_events(conn, 999)


def test_manual_event_without_track_has_scoped_create_get_update_responses(conn):
    g, p1, p2 = setup_game(conn)
    games.set_periods(conn, g["id"], [{"label": "Q1", "start_s": 0, "end_s": 60}])
    tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])

    created = events.create_manual_event(conn, g["id"], "rebound", 10, {}, player_id=p1["id"])
    assert (created["track_id"], created["player_id"], created["team_id"], created["period"]) == (
        None,
        p1["id"],
        p1["team_id"],
        "Q1",
    )

    got, statements = _trace(conn, lambda: events.get_event(conn, created["id"]))
    assert got == created
    assert all("track_segments" not in sql and "FROM tracks" not in sql for sql in statements), statements

    updated, statements = _trace(conn, lambda: events.update_event(conn, created["id"], {"start_s": 20, "payload": {}}))
    assert (updated["start_s"], updated["player_id"], updated["team_id"]) == (20, p1["id"], p1["team_id"])
    assert all("track_segments" not in sql and "FROM tracks" not in sql for sql in statements), statements

    team_only = events.create_manual_event(conn, g["id"], "turnover", 30, {}, team_id=p2["team_id"])
    assert (team_only["track_id"], team_only["player_id"], team_only["team_id"]) == (None, None, p2["team_id"])
    assert events.get_event(conn, team_only["id"]) == team_only


def test_scoped_list_preserves_player_team_segment_and_override_semantics(conn):
    g, p1, p2 = setup_game(conn)
    games.set_periods(
        conn,
        g["id"],
        [{"label": "Q1", "start_s": 0, "end_s": 50}, {"label": "Q2", "start_s": 50, "end_s": 100}],
    )
    track = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=p1["team_id"])
    left, right = tracks.split_segment(conn, track["segments"][0]["id"], 50)
    tracks.assign_segment_player(conn, left["id"], p1["id"])
    tracks.assign_segment_player(conn, right["id"], p2["id"])

    events.replace_pending_auto_events(
        conn,
        g["id"],
        [make_candidate(track_id=track["id"], confidence=0.2, start_s=start) for start in (10, 60, 120, 130)],
        {"shot": 0.85},
        confirm=True,
    )
    manual = events.create_manual_event(conn, g["id"], "shot", 30, {"made": True, "points": 3}, player_id=p2["id"])
    by_start = {e["start_s"]: e for e in events.list_events(conn, g["id"])}
    assert (by_start[10.0]["player_id"], by_start[10.0]["team_id"], by_start[10.0]["period"]) == (
        p1["id"],
        p1["team_id"],
        "Q1",
    )
    assert (by_start[60.0]["player_id"], by_start[60.0]["team_id"], by_start[60.0]["period"]) == (
        p2["id"],
        p2["team_id"],
        "Q2",
    )
    assert (by_start[120.0]["player_id"], by_start[120.0]["team_id"], by_start[120.0]["period"]) == (
        None,
        p1["team_id"],
        None,
    )
    assert (by_start[30.0]["id"], by_start[30.0]["player_id"], by_start[30.0]["team_id"]) == (
        manual["id"],
        p2["id"],
        p2["team_id"],
    )

    overridden = events.update_event(conn, by_start[120.0]["id"], {"team_id": p2["team_id"]})
    assert (overridden["player_id"], overridden["team_id"]) == (None, p2["team_id"])
    tracks.set_track_team(conn, track["id"], p2["team_id"])
    listed = {e["start_s"]: e for e in events.list_events(conn, g["id"])}
    assert (listed[120.0]["team_id"], listed[130.0]["team_id"]) == (p2["team_id"], p2["team_id"])
    tracks.set_track_team(conn, track["id"], p1["team_id"])
    listed = {e["start_s"]: e for e in events.list_events(conn, g["id"])}
    assert (listed[120.0]["team_id"], listed[130.0]["team_id"]) == (p2["team_id"], p1["team_id"])

    listed = events.list_events(conn, g["id"])
    assert listed == [events.get_event(conn, e["id"]) for e in listed]
    pending = events.list_events(conn, g["id"], status="pending")
    assert {e["start_s"] for e in pending} == {10.0, 60.0, 120.0, 130.0}


def test_get_and_update_auto_event_resolve_segment_and_track_fallback(conn):
    g, p1, p2 = setup_game(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=p1["team_id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], p1["id"])
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            make_candidate(track_id=track["id"], confidence=0.2, start_s=10),
            make_candidate(track_id=track["id"], confidence=0.2, start_s=200),
        ],
        {"shot": 0.85},
        confirm=True,
    )
    by_start = {e["start_s"]: e for e in events.list_events(conn, g["id"])}
    auto = by_start[10.0]
    assert (auto["player_id"], auto["team_id"]) == (p1["id"], p1["team_id"])
    assert events.get_event(conn, auto["id"]) == auto

    updated = events.update_event(conn, auto["id"], {"status": "confirmed"})
    assert (updated["status"], updated["player_id"], updated["team_id"]) == ("confirmed", p1["id"], p1["team_id"])

    fallback = by_start[200.0]
    assert (fallback["player_id"], fallback["team_id"]) == (None, p1["team_id"])
    tracks.set_track_team(conn, track["id"], p2["team_id"])
    assert events.get_event(conn, fallback["id"])["team_id"] == p2["team_id"]
    assert events.update_event(conn, fallback["id"], {"status": "rejected"})["team_id"] == p2["team_id"]

    with pytest.raises(NotFound):
        events.get_event(conn, 999)


def test_update_event_keeps_linked_auto_status_logic(conn):
    g, p1, p2 = setup_game(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=p1["team_id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], p1["id"])
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            make_candidate(track_id=track["id"], confidence=0.9, start_s=10),
            events.CandidateEvent(
                type="assist",
                start_s=11,
                confidence=0.9,
                detector="test",
                detector_version="1",
                payload={},
                track_id=track["id"],
                related_index=0,
            ),
        ],
        {"shot": 0.85, "assist": 0.8},
        confirm=True,
    )
    shot, assist = events.list_events(conn, g["id"])
    assert shot["status"] == assist["status"] == "confirmed"
    events.update_event(conn, shot["id"], {"status": "rejected"})
    assert events.get_event(conn, assist["id"])["status"] == "rejected"
    events.update_event(conn, shot["id"], {"status": "pending"})
    assert events.get_event(conn, assist["id"])["status"] == "pending"


def test_unresolved_auto_events_use_one_bulk_segment_query(conn):
    g, p1, p2 = setup_game(conn)
    clean = tracks.create_track(conn, g["id"], "player", 0, 120, team_id=p1["team_id"])
    malformed = tracks.create_track(conn, g["id"], "player", 0, 120, team_id=p2["team_id"])
    with conn:
        conn.execute("DELETE FROM track_segments WHERE track_id = ?", (clean["id"],))
        clean_segments = []
        cursor = 0.0
        for i in range(12):
            end = cursor + 8.0 + (i % 3)
            clean_segments.append((clean["id"], cursor, end, p1["id"] if i % 2 else p2["id"]))
            cursor = end + (1.0 if i % 4 == 0 else 0.0)
        conn.executemany(
            "INSERT INTO track_segments (track_id, start_s, end_s, player_id) VALUES (?, ?, ?, ?)",
            clean_segments,
        )
        conn.execute("DELETE FROM track_segments WHERE track_id = ?", (malformed["id"],))
        conn.executemany(
            "INSERT INTO track_segments (track_id, start_s, end_s, player_id) VALUES (?, ?, ?, ?)",
            [
                (malformed["id"], 20.0, 40.0, p1["id"]),
                (malformed["id"], 0.0, 25.0, p2["id"]),
                (malformed["id"], 10.0, 15.0, p1["id"]),
                (malformed["id"], 12.0, 35.0, p2["id"]),
                (malformed["id"], 50.0, 30.0, p1["id"]),
                (malformed["id"], 70.0, 80.0, None),
                (malformed["id"], 65.0, 75.0, p2["id"]),
                (malformed["id"], 60.0, 60.0, p1["id"]),
                (malformed["id"], 80.0, 90.0, p2["id"]),
            ],
        )
    clean_times = [0.0, 5.0, 10.0, 29.9, 30.0, 50.0, 65.0, 80.0, 99.0, 120.0]
    malformed_times = [0.0, 5.0, 10.0, 12.0, 20.0, 25.0, 30.0, 40.0, 60.0, 70.0]
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [make_candidate(track_id=clean["id"], confidence=0.2, start_s=t) for t in clean_times]
        + [make_candidate(track_id=malformed["id"], confidence=0.2, start_s=t) for t in malformed_times],
        {"shot": 0.85},
        confirm=True,
    )

    rows = conn.execute("SELECT * FROM events WHERE game_id = ? ORDER BY start_s, id", (g["id"],)).fetchall()
    full_context = events._event_context(conn, g["id"])
    expected = [events.effective_event(conn, row, full_context) for row in rows]

    got, statements = _trace(conn, lambda: events.list_events(conn, g["id"]))
    assert got == expected
    assert any(e["player_id"] is not None for e in got) and any(e["player_id"] is None for e in got)
    segment_queries = [sql for sql in statements if "track_segments" in sql]
    assert len(segment_queries) == 1, statements
    assert len(statements) <= 6, statements


def test_single_unresolved_event_queries_only_matching_segment(conn):
    g, p1, p2 = setup_game(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 10000, team_id=p1["team_id"])
    with conn:
        conn.execute("DELETE FROM track_segments WHERE track_id = ?", (track["id"],))
        conn.executemany(
            "INSERT INTO track_segments (track_id, start_s, end_s, player_id) VALUES (?, ?, ?, ?)",
            [
                (track["id"], float(i * 10), float(i * 10 + 8), p1["id"] if i % 2 == 0 else p2["id"])
                for i in range(1000)
            ],
        )
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [make_candidate(track_id=track["id"], confidence=0.2, start_s=9991.0)],
        {"shot": 0.85},
        confirm=True,
    )
    event = events.list_events(conn, g["id"])[0]
    row = conn.execute("SELECT * FROM events WHERE id = ?", (event["id"],)).fetchone()
    expected = events.effective_event(conn, row, events._event_context(conn, g["id"]))
    assert (expected["player_id"], expected["team_id"]) == (p2["id"], p2["team_id"])

    got, statements = _trace(conn, lambda: events.get_event(conn, event["id"]))
    assert got == expected
    segment_queries = [sql for sql in statements if "FROM track_segments" in sql]
    assert len(segment_queries) == 1, statements
    assert "ts.start_s <= 9991.0" in segment_queries[0] and "LIMIT 1" in segment_queries[0]

    listed, statements = _trace(conn, lambda: events.list_events(conn, g["id"]))
    assert listed == [expected]
    segment_queries = [sql for sql in statements if "FROM track_segments" in sql]
    assert len(segment_queries) == 1, statements
    assert "ts.start_s <= 9991.0" in segment_queries[0] and "LIMIT 1" in segment_queries[0]

    full_context = events._event_context(conn, g["id"])
    updated, statements = _trace(
        conn, lambda: events.update_event(conn, event["id"], {"payload": {"made": True, "points": 2}})
    )
    row = conn.execute("SELECT * FROM events WHERE id = ?", (event["id"],)).fetchone()
    assert updated == events.effective_event(conn, row, full_context)
    segment_queries = [sql for sql in statements if "FROM track_segments" in sql]
    assert len(segment_queries) == 1, statements
    assert "ts.start_s <= 9991.0" in segment_queries[0] and "LIMIT 1" in segment_queries[0]
