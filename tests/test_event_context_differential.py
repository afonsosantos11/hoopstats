import json
import random

import pytest

from hoopstats import events, games, rosters, stats, tracks
from tests.helpers import setup_game


def _old_list(conn, game_id, context, status=None, type_=None):
    sql = "SELECT * FROM events WHERE game_id = ?"
    params: list[object] = [game_id]
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if type_ is not None:
        sql += " AND type = ?"
        params.append(type_)
    sql += " ORDER BY start_s, id"
    rows = conn.execute(sql, params).fetchall()
    return [events.effective_event(conn, row, context) for row in rows]


def _seed_random_game(conn, seed):
    rng = random.Random(seed)
    with conn:
        conn.executemany("INSERT INTO teams (id, name) VALUES (?, ?)", [(1, "H"), (2, "A"), (3, "X")])
        conn.executemany(
            "INSERT INTO players (id, team_id, name, number) VALUES (?, ?, ?, ?)",
            [(1, 1, "P1", "1"), (2, 1, "P2", "2"), (3, 2, "P3", "3"), (4, 2, "P4", "4"), (5, 3, "P5", "5")],
        )
        conn.executemany(
            "INSERT INTO games (id, title, home_team_id, away_team_id, status, periods_json) VALUES (?, ?, ?, ?, ?, ?)",
            [
                (
                    1,
                    "G",
                    1,
                    2,
                    "ready",
                    json.dumps(
                        [{"label": "Q1", "start_s": 0, "end_s": 50}, {"label": "Q2", "start_s": 50, "end_s": 100}]
                    ),
                ),
                (2, "Other", 1, 3, "ready", "[]"),
            ],
        )
        track_rows = [
            (1, 1, "player", 1),
            (2, 1, "player", 2),
            (3, 1, "ball", None),
            (4, 1, "player", None),
            (5, 1, "player", 2),
            (6, 1, "player", 1),
            (7, 2, "player", 1),
            (8, 1, "player", 3),
        ]
        conn.executemany("INSERT INTO tracks (id, game_id, kind, team_id) VALUES (?, ?, ?, ?)", track_rows)
        # Clean track with >8 split segments and gaps/boundaries to exercise the bisect index.
        clean = []
        cursor = 0.0
        for i in range(12):
            width = 5.0 + (i % 3)
            clean.append((1, cursor, cursor + width, (1, 3, None, 5)[i % 4]))
            cursor += width + (2.0 if i % 4 == 0 else 0.0)
        conn.executemany("INSERT INTO track_segments (track_id, start_s, end_s, player_id) VALUES (?, ?, ?, ?)", clean)
        # Malformed/overlapping segments: insertion order is ts.id order, and the earliest id must win.
        malformed = [
            (2, 20.0, 40.0, 1),
            (2, 0.0, 25.0, 3),
            (2, 10.0, 15.0, 2),
            (2, 12.0, 35.0, 4),
            (2, 50.0, 30.0, 1),
            (2, 70.0, 80.0, None),
            (2, 65.0, 75.0, 5),
            (2, 60.0, 60.0, 2),
            (2, 80.0, 90.0, 1),
        ]
        conn.executemany(
            "INSERT INTO track_segments (track_id, start_s, end_s, player_id) VALUES (?, ?, ?, ?)", malformed
        )
        conn.execute("INSERT INTO track_segments (track_id, start_s, end_s, player_id) VALUES (3, 5, 15, 3)")
        conn.execute("INSERT INTO track_segments (track_id, start_s, end_s, player_id) VALUES (3, 15, 25, 4)")
        conn.executemany(
            "INSERT INTO track_segments (track_id, start_s, end_s, player_id) VALUES (?, ?, ?, ?)",
            [(5, 0.0, 60.0, 1), (5, 0.0, 30.0, 2), (5, 30.0, 90.0, 4), (5, 90.0, 10.0, 1)],
        )
        conn.executemany(
            "INSERT INTO track_segments (track_id, start_s, end_s, player_id) VALUES (?, ?, ?, ?)",
            [(6, 0.0, 50.0, 5), (6, 50.0, 100.0, None)],
        )
        conn.execute("INSERT INTO track_segments (track_id, start_s, end_s, player_id) VALUES (7, 0, 100, 1)")

    event_ids = [
        events.create_manual_event(conn, 1, "rebound", 7.5, {}, player_id=1)["id"],
        events.create_manual_event(conn, 1, "turnover", 55.0, {}, team_id=2)["id"],
    ]
    boundary_times = [
        -1.0,
        0.0,
        5.0,
        10.0,
        12.0,
        15.0,
        20.0,
        25.0,
        30.0,
        40.0,
        50.0,
        60.0,
        65.0,
        70.0,
        80.0,
        90.0,
        100.0,
        120.0,
    ]
    rows = []
    for _ in range(55):
        typ = rng.choice(events.EVENT_TYPES)
        if typ == "shot":
            payload = {
                "made": rng.choice([True, False]),
                "points": rng.choice([2, 3]),
                "x": rng.choice([None, 1.5]),
                "y": rng.choice([None, 2.5]),
            }
        elif typ == "free_throw":
            payload = {"made": rng.choice([True, False])}
        else:
            payload = {}
        source = rng.choice(["auto", "auto", "manual"])
        status = rng.choice(["pending", "confirmed", "rejected"])
        track_id = rng.choice([None, 1, 2, 3, 4, 5, 6, 7, 8])
        player_id = rng.choice([None, None, 1, 2, 3, 4, 5])
        team_id = rng.choice([None, 1, 2, 3])
        start_s = rng.choice(boundary_times) if rng.random() < 0.6 else rng.uniform(-5.0, 130.0)
        related_event_id = rng.choice([None, None, *event_ids])
        rows.append(
            (
                1,
                typ,
                status,
                source,
                rng.choice([None, 0.9]),
                rng.choice([None, "d"]),
                rng.choice([None, "1"]),
                track_id,
                player_id,
                team_id,
                start_s,
                None,
                rng.choice([0, 1]),
                json.dumps(payload),
                related_event_id,
                rng.choice([None, "2026-01-01 00:00:00"]),
                rng.choice([None, "2026-01-02 00:00:00"]),
            )
        )
    # Deterministic unresolved auto events on the clean and malformed tracks force the batch branch
    # and exercise the fast index/fallback paths in list_events.
    for i in range(15):
        rows.append(
            (
                1,
                "shot",
                "pending",
                "auto",
                0.2,
                "d",
                "1",
                1,
                None,
                1,
                1.0 + i * 6.5,
                None,
                0,
                json.dumps({"made": True, "points": 2}),
                None,
                None,
                None,
            )
        )
        rows.append(
            (
                1,
                "shot",
                "confirmed",
                "auto",
                0.9,
                "d",
                "1",
                2,
                None,
                2,
                10.0 + i * 5.0,
                None,
                i % 2,
                json.dumps({"made": True, "points": 3}),
                None,
                None,
                None,
            )
        )
    with conn:
        for row in rows:
            cur = conn.execute(
                """
                INSERT INTO events
                    (game_id, type, status, source, confidence, detector, detector_version,
                     track_id, player_id, team_id, start_s, end_s, team_override, payload_json,
                     related_event_id, decided_at, reopened_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                row,
            )
            assert cur.lastrowid is not None
            event_ids.append(cur.lastrowid)
    return event_ids


@pytest.mark.parametrize("seed", range(6))
def test_scoped_list_get_and_stats_match_full_context_attribution(conn, seed):
    game_id = 1
    _seed_random_game(conn, seed)
    full_context = events._event_context(conn, game_id)

    for status in (None, "pending", "confirmed", "rejected"):
        for type_ in (None, *events.EVENT_TYPES):
            expected = _old_list(conn, game_id, full_context, status=status, type_=type_)
            assert events.list_events(conn, game_id, status=status, type=type_) == expected

    for row in conn.execute("SELECT * FROM events WHERE game_id = ?", (game_id,)).fetchall():
        assert events.get_event(conn, row["id"]) == events.effective_event(conn, row, full_context)

    old_pending = _old_list(conn, game_id, full_context, status="pending")

    def importance(event):
        if event["type"] == "shot":
            return event["payload"]["points"]
        if event["type"] == "free_throw":
            return 1
        return 0

    assert events.review_queue(conn, game_id) == sorted(
        old_pending, key=lambda e: (-importance(e), e["start_s"], e["id"])
    )

    game = games.get_game(conn, game_id)
    home = rosters.get_team(conn, game["home_team_id"])
    away = rosters.get_team(conn, game["away_team_id"])
    pending_count = conn.execute(
        "SELECT COUNT(*) FROM events WHERE game_id = ? AND status = 'pending'", (game_id,)
    ).fetchone()[0]
    expected_stats = stats._build_stats(
        conn, game, home, away, _old_list(conn, game_id, full_context, status="confirmed"), pending_count
    )
    assert stats.game_stats(conn, game_id) == expected_stats
    review_state = stats.game_review_state(conn, game_id)
    assert review_state["stats"] == stats.game_stats(conn, game_id)
    assert review_state["events"] == events.list_events(conn, game_id)


def _linear_resolve(segments, t):
    for start_s, end_s, player_id in segments:
        if start_s <= t < end_s:
            return player_id
    return None


def test_segment_index_fast_path_matches_linear_and_falls_back_on_malformed_segments():
    clean = [(i * 10.0, i * 10.0 + 8.0, (i % 3) + 1) for i in range(20)]
    malformed_overlap = [(0.0, 100.0, 1), (10.0, 20.0, 2), (50.0, 60.0, 3), (5.0, 5.0, 4)]
    malformed_unsorted = [(50.0, 60.0, 1), (10.0, 20.0, 2), (-5.0, 0.0, 3)]
    segments = {1: clean, 2: malformed_overlap, 3: malformed_unsorted, 4: [(0.0, 10.0, 7)]}
    index = events._build_segment_index(segments)
    assert set(index) == {1}
    context = {"segments": segments, "_segment_index": index}
    for t in [-1.0, 0.0, 7.999, 8.0, 10.0, 25.0, 199.0, 200.0, float("inf")]:
        for track_id, track_segments in segments.items():
            assert events._resolve_segment(context, track_id, t) == _linear_resolve(track_segments, t)


def test_segment_index_sorts_non_overlapping_out_of_order_segments():
    ordered = [(i * 10.0, i * 10.0 + 8.0, (i % 3) + 1) for i in range(20)]
    reversed_ids = list(reversed(ordered))
    shuffled = ordered[1::2] + ordered[::2]
    overlapping = [(50.0, 70.0, 1), *ordered[:10], (5.0, 15.0, 2)]
    segments = {
        1: ordered,
        2: reversed_ids,
        3: shuffled,
        4: overlapping,
    }
    index = events._build_segment_index(segments)
    assert set(index) == {1, 2, 3}
    assert index[2][0] == [segment[0] for segment in ordered]
    assert index[3][0] == [segment[0] for segment in ordered]
    context = {"segments": segments, "_segment_index": index}
    for t in [-1.0, 0.0, 7.999, 8.0, 10.0, 25.0, 59.5, 199.0, 200.0, float("inf")]:
        for track_id, track_segments in segments.items():
            assert events._resolve_segment(context, track_id, t) == _linear_resolve(track_segments, t)


def test_segment_index_malformed_after_break_keeps_old_fallback_without_raising():
    corrupt_after_overlap = [
        (0.0, 10.0, 1),
        (2.0, 3.0, 2),
        (4.0, 5.0, 3),
        (6.0, 7.0, 4),
        (8.0, 9.0, 5),
        (11.0, 12.0, 6),
        (13.0, 14.0, 7),
        ("bad", 20.0, 8),
    ]
    malformed_after_overlap = [
        (0.0, 10.0, 1),
        (2.0, 3.0, 2),
        (4.0, 5.0, 3),
        (6.0, 7.0, 4),
        (8.0, 9.0, 5),
        (11.0, 12.0, 6),
        (13.0, 14.0, 7),
        (15.0,),
    ]
    segments = {
        1: corrupt_after_overlap,
        2: malformed_after_overlap,
        3: [
            (0.0, 10.0, 1),
            (10.0, 20.0, 2),
            (20.0, 30.0, 3),
            (30.0, 40.0, 4),
            (40.0, 50.0, 5),
            (50.0, 60.0, 6),
            (60.0, 70.0, 7),
            (70.0, 80.0, 8),
        ],
        4: [
            (0.0, 10.0, 1),
            (0.0, 5.0, 2),
            (20.0, 30.0, 3),
            (30.0, 40.0, 4),
            (40.0, 50.0, 5),
            (50.0, 60.0, 6),
            (60.0, 70.0, 7),
            (70.0, 80.0, 8),
        ],
        5: [
            (0.0, 10.0, 1),
            (10.0, 10.0, 2),
            (20.0, 30.0, 3),
            (30.0, 40.0, 4),
            (40.0, 50.0, 5),
            (50.0, 60.0, 6),
            (60.0, 70.0, 7),
            (70.0, 80.0, 8),
        ],
        6: [
            (0.0, 10.0, 1),
            (float("nan"), 20.0, 2),
            (20.0, 30.0, 3),
            (30.0, 40.0, 4),
            (40.0, 50.0, 5),
            (50.0, 60.0, 6),
            (60.0, 70.0, 7),
            (70.0, 80.0, 8),
        ],
        7: [
            (-5.0, 0.0, 1),
            (0.0, 5.0, 2),
            (5.0, 10.0, 3),
            (10.0, 15.0, 4),
            (15.0, 20.0, 5),
            (20.0, 25.0, 6),
            (25.0, 30.0, 7),
            (30.0, 35.0, 8),
        ],
    }
    index = events._build_segment_index(segments)
    # 3 and 7 are valid monotonic; 4-6 fail validation; corrupt rows after an earlier
    # break keep the old behavior (no index, no exception).
    assert set(index) == {3, 7}
    context = {"segments": segments, "_segment_index": index}
    for t in [-2.0, 0.0, 2.5, 9.999, 10.0, 15.0, 34.0, 35.0, float("inf")]:
        for track_id in (3, 4, 5, 6, 7):
            assert events._resolve_segment(context, track_id, t) == _linear_resolve(segments[track_id], t)


def test_scoped_context_only_loads_segments_for_returned_tracks(conn):
    g, p1, p2 = setup_game(conn)
    used = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=p1["team_id"])
    unused = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=p2["team_id"])
    with conn:
        conn.executemany(
            "INSERT INTO track_segments (track_id, start_s, end_s, player_id) VALUES (?, ?, ?, ?)",
            [(unused["id"], float(i), float(i + 1), p2["id"]) for i in range(10)],
        )
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            events.CandidateEvent(
                type="shot",
                start_s=10.0,
                confidence=0.5,
                detector="d",
                detector_version="1",
                payload={"made": True, "points": 2},
                track_id=used["id"],
                team_id=p1["team_id"],
            )
        ],
        {"shot": 0.85},
        confirm=True,
    )
    rows = conn.execute("SELECT * FROM events WHERE game_id = ? AND status = 'pending'", (g["id"],)).fetchall()
    context = events._scoped_event_context(conn, g["id"], rows)
    assert set(context["segments"]) == {used["id"]}
    assert set(context["tracks"]) <= {used["id"]}
    assert unused["id"] not in context["tracks"]
    assert unused["id"] not in context["segments"]


def test_single_event_lookup_matches_full_context_across_attribution_edges(conn):
    g, p1, p2 = setup_game(conn)
    games.set_periods(
        conn, g["id"], [{"label": "Q1", "start_s": 0, "end_s": 50}, {"label": "Q2", "start_s": 50, "end_s": 100}]
    )
    extra_team = rosters.create_team(conn, "X")
    p3 = rosters.add_player(conn, extra_team["id"], "Xavier", "9")
    clean = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=p1["team_id"])
    malformed = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=p1["team_id"])
    empty = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=p1["team_id"])
    other_game = games.create_game(conn, "Other", p1["team_id"], p2["team_id"])
    other_track = tracks.create_track(conn, other_game["id"], "player", 0, 100, team_id=p1["team_id"])
    tracks.assign_segment_player(conn, other_track["segments"][0]["id"], p1["id"])
    with conn:
        conn.execute("DELETE FROM track_segments WHERE track_id = ?", (clean["id"],))
        cursor = 0.0
        clean_segments = []
        for i in range(12):
            width = 5.0 + (i % 3)
            clean_segments.append((clean["id"], cursor, cursor + width, p1["id"] if i % 2 == 0 else p2["id"]))
            cursor += width + (2.0 if i % 4 == 0 else 0.0)
        conn.executemany(
            "INSERT INTO track_segments (track_id, start_s, end_s, player_id) VALUES (?, ?, ?, ?)",
            clean_segments,
        )
        conn.execute("DELETE FROM track_segments WHERE track_id = ?", (malformed["id"],))
        conn.executemany(
            "INSERT INTO track_segments (track_id, start_s, end_s, player_id) VALUES (?, ?, ?, ?)",
            [
                (malformed["id"], 20.0, 25.0, p1["id"]),
                (malformed["id"], 0.0, 30.0, p2["id"]),
                (malformed["id"], 10.0, 35.0, p1["id"]),
                (malformed["id"], 60.0, 70.0, None),
            ],
        )
        conn.execute("DELETE FROM track_segments WHERE track_id = ?", (empty["id"],))

    def insert_event(
        *, track_id=None, start_s=10.0, source="auto", status="pending", player_id=None, team_id=None, team_override=0
    ):
        cur = conn.execute(
            """
            INSERT INTO events
                (game_id, type, status, source, track_id, player_id, team_id, start_s, team_override, payload_json)
            VALUES (?, 'rebound', ?, ?, ?, ?, ?, ?, ?, '{}')
            """,
            (g["id"], status, source, track_id, player_id, team_id, start_s, team_override),
        )
        assert cur.lastrowid is not None
        return cur.lastrowid

    with conn:
        edges = {
            "clean_start": insert_event(track_id=clean["id"], start_s=0.0, team_id=p2["team_id"]),
            "clean_gap": insert_event(track_id=clean["id"], start_s=5.0, team_id=p2["team_id"]),
            "clean_end": insert_event(track_id=clean["id"], start_s=80.0, team_id=p2["team_id"]),
            "clean_last": insert_event(track_id=clean["id"], start_s=77.999, team_id=p1["team_id"]),
            "malformed_earliest": insert_event(track_id=malformed["id"], start_s=22.0, team_id=p2["team_id"]),
            "malformed_middle": insert_event(track_id=malformed["id"], start_s=26.0, team_id=p1["team_id"]),
            "malformed_late": insert_event(track_id=malformed["id"], start_s=32.0, team_id=p2["team_id"]),
            "malformed_none": insert_event(track_id=malformed["id"], start_s=65.0, team_id=p2["team_id"]),
            "malformed_none_override": insert_event(
                track_id=malformed["id"], start_s=65.0, team_id=p2["team_id"], team_override=1
            ),
            "empty_fallback": insert_event(track_id=empty["id"], start_s=10.0, team_id=p2["team_id"]),
            "empty_override": insert_event(track_id=empty["id"], start_s=10.0, team_id=p1["team_id"], team_override=1),
            "other_game_track": insert_event(track_id=other_track["id"], start_s=10.0, team_id=p2["team_id"]),
            "manual_player": insert_event(
                track_id=clean["id"],
                start_s=0.0,
                source="manual",
                status="confirmed",
                player_id=p2["id"],
                team_id=p1["team_id"],
            ),
            "manual_team": insert_event(
                track_id=clean["id"], start_s=0.0, source="manual", status="confirmed", team_id=p2["team_id"]
            ),
            "external_player": insert_event(start_s=0.0, player_id=p3["id"], team_id=p2["team_id"]),
        }
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        with conn:
            edges["missing_track"] = insert_event(track_id=999999, start_s=10.0, team_id=p2["team_id"])
    finally:
        conn.execute("PRAGMA foreign_keys = ON")

    full_context = events._event_context(conn, g["id"])
    for name, event_id in edges.items():
        row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
        expected = events.effective_event(conn, row, full_context)
        assert events.get_event(conn, event_id) == expected, name
    by_id = {event_id: name for name, event_id in edges.items()}
    got = {
        by_id[event_id]: events.get_event(conn, event_id)
        for event_id in (
            edges["clean_start"],
            edges["clean_gap"],
            edges["clean_end"],
            edges["clean_last"],
            edges["malformed_earliest"],
            edges["malformed_middle"],
            edges["malformed_late"],
            edges["malformed_none"],
            edges["malformed_none_override"],
            edges["empty_override"],
            edges["other_game_track"],
            edges["manual_player"],
            edges["manual_team"],
            edges["external_player"],
        )
    }
    assert (got["clean_start"]["player_id"], got["clean_start"]["team_id"]) == (p1["id"], p1["team_id"])
    assert (got["clean_start"]["period"],) == ("Q1",)
    assert (got["clean_gap"]["player_id"], got["clean_gap"]["team_id"]) == (None, p1["team_id"])
    assert (got["clean_end"]["player_id"], got["clean_end"]["team_id"]) == (None, p1["team_id"])
    assert (got["clean_last"]["player_id"], got["clean_last"]["team_id"]) == (
        p2["id"],
        p2["team_id"],
    )
    assert got["malformed_earliest"]["player_id"] == p1["id"]
    assert got["malformed_middle"]["player_id"] == p2["id"]
    assert got["malformed_late"]["player_id"] == p1["id"]
    assert (got["malformed_none"]["player_id"], got["malformed_none"]["team_id"]) == (None, p1["team_id"])
    assert (got["malformed_none_override"]["player_id"], got["malformed_none_override"]["team_id"]) == (
        None,
        p2["team_id"],
    )
    assert (got["empty_override"]["player_id"], got["empty_override"]["team_id"]) == (None, p1["team_id"])
    assert (got["other_game_track"]["player_id"], got["other_game_track"]["team_id"]) == (
        None,
        p2["team_id"],
    )
    assert (got["manual_player"]["player_id"], got["manual_player"]["team_id"]) == (p2["id"], p2["team_id"])
    assert (got["manual_team"]["player_id"], got["manual_team"]["team_id"]) == (None, p2["team_id"])
    assert (got["external_player"]["player_id"], got["external_player"]["team_id"]) == (
        p3["id"],
        p2["team_id"],
    )

    tracks.set_track_team(conn, empty["id"], p2["team_id"])
    assert events.get_event(conn, edges["empty_fallback"])["team_id"] == p2["team_id"]
    assert events.get_event(conn, edges["empty_override"])["team_id"] == p1["team_id"]

    full_context = events._event_context(conn, g["id"])
    for name, event_id in edges.items():
        updated = events.update_event(conn, event_id, {"payload": {}})
        row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
        assert updated == events.effective_event(conn, row, full_context), name

    moved = events.update_event(conn, edges["clean_start"], {"start_s": 8.0})
    assert (moved["player_id"], moved["team_id"], moved["period"]) == (p2["id"], p2["team_id"], "Q1")
    moved_ref = conn.execute("SELECT * FROM events WHERE id = ?", (edges["clean_start"],)).fetchone()
    assert moved == events.effective_event(conn, moved_ref, events._event_context(conn, g["id"]))

    confirmed_id = insert_event(track_id=clean["id"], start_s=8.0, status="confirmed")
    full_context = events._event_context(conn, g["id"])
    assert events.get_event(conn, confirmed_id) == events.effective_event(
        conn, conn.execute("SELECT * FROM events WHERE id = ?", (confirmed_id,)).fetchone(), full_context
    )
    moved_confirmed = events.update_event(conn, confirmed_id, {"start_s": 0.0})
    assert (moved_confirmed["player_id"], moved_confirmed["team_id"]) == (p1["id"], p1["team_id"])
    confirmed_row = conn.execute("SELECT * FROM events WHERE id = ?", (confirmed_id,)).fetchone()
    assert moved_confirmed == events.effective_event(conn, confirmed_row, events._event_context(conn, g["id"]))
