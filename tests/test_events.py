import pytest

from hoopstats import events, games, rosters, tracks
from hoopstats.errors import Invalid, NotFound
from tests.helpers import linear_period_at, make_candidate
from tests.helpers import setup_game as _setup


def test_manual_event_rules(conn):
    g, p1, p2 = _setup(conn)
    e = events.create_manual_event(
        conn, g["id"], "shot", 10.0, {"made": True, "points": 3, "x": 5.0, "y": 6.0}, player_id=p1["id"]
    )
    assert (e["status"], e["source"], e["team_id"], e["payload"]["points"]) == ("confirmed", "manual", p1["team_id"], 3)
    assert e["confidence"] is None and e["detector"] is None
    team_ev = events.create_manual_event(conn, g["id"], "turnover", 20, {}, team_id=p2["team_id"])
    assert team_ev["player_id"] is None and team_ev["team_id"] == p2["team_id"]
    assert events.create_manual_event(conn, g["id"], "free_throw", 30, {"made": False}, player_id=p2["id"])["id"]

    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "shot", 10, {"made": True, "points": 2})
    with pytest.raises(Invalid):
        events.create_manual_event(
            conn, g["id"], "shot", 10, {"made": True, "points": 2}, player_id=p1["id"], team_id=p2["team_id"]
        )
    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "shot", 10, {"made": True, "points": 4}, player_id=p1["id"])
    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "shot", 10, {"made": True, "points": 2, "z": 1}, player_id=p1["id"])
    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "rebound", 10, {"off": True}, player_id=p1["id"])
    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "dunk", 10, {}, player_id=p1["id"])
    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "rebound", -1, {}, player_id=p1["id"])
    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "rebound", 10, {}, player_id=p1["id"], end_s=10)
    t3 = rosters.create_team(conn, "Other")
    p3 = rosters.add_player(conn, t3["id"], "Cy", "1")
    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "rebound", 10, {}, player_id=p3["id"])
    with pytest.raises(Invalid):
        events.create_manual_event(conn, g["id"], "rebound", 10, {}, team_id=t3["id"])
    with pytest.raises(NotFound):
        events.create_manual_event(conn, 999, "rebound", 10, {}, team_id=p2["team_id"])


def test_auto_thresholds_replacement_and_preservation(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    tid = track["id"]
    th = {"shot": 0.85, "assist": 0.8}
    manual = events.create_manual_event(conn, g["id"], "rebound", 99, {}, player_id=p2["id"])

    counts = events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            make_candidate(track_id=tid, confidence=0.9, start_s=10),
            make_candidate(track_id=tid, confidence=0.84, start_s=20),
        ],
        th,
        confirm=True,
    )
    assert counts == {"confirmed": 1, "pending": 1}
    first = [e for e in events.list_events(conn, g["id"]) if e["start_s"] == 10][0]
    assert (first["status"], first["source"], first["player_id"], first["team_id"]) == (
        "confirmed",
        "auto",
        None,
        p1["team_id"],
    )
    assert first["confidence"] == 0.9 and first["detector"] == "test" and first["detector_version"] == "1"

    counts = events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            make_candidate(track_id=tid, confidence=0.85, start_s=30),
            make_candidate(type="rebound", payload={}, track_id=tid, confidence=0.85, start_s=40),
            make_candidate(type="assist", payload={}, track_id=tid, confidence=0.1, start_s=50),
        ],
        th,
        confirm=True,
    )
    assert counts == {"confirmed": 2, "pending": 1}
    got = sorted((e["start_s"], e["status"], e["source"]) for e in events.list_events(conn, g["id"]))
    assert got == [
        (10.0, "confirmed", "auto"),
        (30.0, "confirmed", "auto"),
        (40.0, "confirmed", "auto"),
        (50.0, "pending", "auto"),
        (99.0, "confirmed", "manual"),
    ]
    assert events.get_event(conn, manual["id"])["status"] == "confirmed"

    with pytest.raises(Invalid):
        events.replace_pending_auto_events(
            conn,
            g["id"],
            [
                make_candidate(track_id=tid, confidence=0.1, start_s=60),
                make_candidate(track_id=tid, payload={"made": True, "points": 7}, start_s=61),
            ],
            th,
            confirm=True,
        )
    assert events.list_events(conn, g["id"], status="pending")[0]["start_s"] == 50.0


def test_auto_confirm_can_be_disabled(conn):
    g, p1, _p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    counts = events.replace_pending_auto_events(
        conn,
        g["id"],
        [make_candidate(track_id=track["id"], confidence=0.99, start_s=10)],
        {"shot": 0.85},
    )
    assert counts == {"confirmed": 0, "pending": 1}
    row = events.list_events(conn, g["id"])[0]
    assert row["status"] == "pending" and row["decided_at"] is None


def test_auto_needs_resolvable_player_or_team(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600)
    counts = events.replace_pending_auto_events(
        conn, g["id"], [make_candidate(track_id=track["id"], confidence=0.99)], {"shot": 0.85}, confirm=True
    )
    assert counts == {"confirmed": 0, "pending": 1}


def test_event_context_loads_only_event_referenced_tracks(conn):
    g, p1, p2 = _setup(conn)
    used = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    for i in range(20):
        other = tracks.create_track(conn, g["id"], "player", i * 10, i * 10 + 5, team_id=p2["team_id"])
        tracks.split_segment(conn, other["segments"][0]["id"], i * 10 + 2)
    events.replace_pending_auto_events(
        conn, g["id"], [make_candidate(track_id=used["id"], confidence=0.2)], {"shot": 0.85}, confirm=True
    )
    context = events._event_context(conn, g["id"])
    assert set(context["tracks"]) == {used["id"]}
    assert set(context["segments"]) == {used["id"]}
    assert len(context["segments"][used["id"]]) == 1


def test_auto_player_follows_segment(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    events.replace_pending_auto_events(
        conn, g["id"], [make_candidate(track_id=track["id"], confidence=0.9, start_s=10)], {"shot": 0.85}, confirm=True
    )
    e = events.list_events(conn, g["id"])[0]
    assert (e["player_id"], e["team_id"]) == (None, p1["team_id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], p1["id"])
    assert events.get_event(conn, e["id"])["player_id"] == p1["id"]


def test_manual_event_rejects_non_finite_payload(conn):
    g, p1, p2 = _setup(conn)
    for bad in (
        {"made": True, "points": 2, "x": float("nan")},
        {"made": True, "points": 2, "y": float("nan")},
        {"made": True, "points": 2, "x": float("inf")},
        {"made": True, "points": 2, "y": float("-inf")},
    ):
        with pytest.raises(Invalid):
            events.create_manual_event(conn, g["id"], "shot", 10, bad, player_id=p1["id"])
    assert events.list_events(conn, g["id"]) == []
    valid = events.create_manual_event(
        conn, g["id"], "shot", 10, {"made": True, "points": 2, "x": 1.0, "y": 2.0}, player_id=p1["id"]
    )
    assert valid["payload"]["x"] == 1.0


def test_list_events_preloads_related_rows(conn):
    g, p1, p2 = _setup(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=p1["team_id"])
    for i in range(6):
        events.create_manual_event(conn, g["id"], "rebound", 10 + i, {}, player_id=p1["id"])
    statements: list[str] = []
    conn.set_trace_callback(statements.append)
    try:
        got = events.list_events(conn, g["id"])
    finally:
        conn.set_trace_callback(None)
    assert len(got) == 6
    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert len(selects) <= 5, selects
    auto = events.CandidateEvent(
        type="shot",
        start_s=10,
        confidence=0.9,
        detector="test",
        detector_version="1",
        payload={"made": True, "points": 2},
        track_id=track["id"],
    )
    events.replace_pending_auto_events(conn, g["id"], [auto], {"shot": 0.85}, confirm=True)
    shot = events.list_events(conn, g["id"], type="shot")[0]
    assert shot["team_id"] == p1["team_id"]


def test_list_events_period_lookup_matches_linear_reference(conn):
    g, p1, _ = _setup(conn)
    periods = [{"label": f"P{i}", "start_s": i * 2.0, "end_s": i * 2.0 + 1.0} for i in range(500)]
    games.set_periods(conn, g["id"], periods)
    starts = [((i * 37) % 1021) * 0.98 for i in range(1000)]
    with conn:
        conn.executemany(
            "INSERT INTO events (game_id, type, status, source, player_id, start_s, payload_json) "
            "VALUES (?, 'rebound', 'confirmed', 'manual', ?, ?, '{}')",
            [(g["id"], p1["id"], start) for start in starts],
        )
    listed = events.list_events(conn, g["id"])
    assert [event["start_s"] for event in listed] == sorted(starts)
    assert [event["period"] for event in listed] == [linear_period_at(periods, event["start_s"]) for event in listed]
