import sqlite3

import pytest

from hoopstats import calibration, games, rosters, tracks
from hoopstats.db import open_db
from hoopstats.errors import Invalid, NotFound
from hoopstats.pipeline import tracking

SQUARE = [
    {"u": 100, "v": 500, "x": 0, "y": 0},
    {"u": 900, "v": 500, "x": 28, "y": 0},
    {"u": 900, "v": 100, "x": 28, "y": 15},
    {"u": 100, "v": 100, "x": 0, "y": 15},
]


def _game(conn):
    h = rosters.create_team(conn, "H")
    a = rosters.create_team(conn, "A")
    return h, a, games.create_game(conn, "G", h["id"], a["id"])


def test_split_copies_player_and_rejects_bad_cut(conn):
    h, a, g = _game(conn)
    p = rosters.add_player(conn, h["id"], "Ana", "23")
    t = tracks.create_track(conn, g["id"], "player", 0, 600)
    seg = t["segments"][0]
    assert seg["player_id"] is None and seg["start_s"] == 0 and seg["end_s"] == 600
    tracks.assign_segment_player(conn, seg["id"], p["id"])
    left, right = tracks.split_segment(conn, seg["id"], 300)
    assert (left["start_s"], left["end_s"], left["player_id"]) == (0, 300, p["id"])
    assert (right["start_s"], right["end_s"], right["player_id"]) == (300, 600, p["id"])
    assert len(tracks.list_tracks(conn, g["id"])[0]["segments"]) == 2


def test_assign_rules_and_boundary_resolution(conn):
    h, a, g = _game(conn)
    p = rosters.add_player(conn, h["id"], "Ana", "23")
    track = tracks.create_track(conn, g["id"], "player", 0, 600)
    left, right = tracks.split_segment(conn, track["segments"][0]["id"], 300)
    tracks.assign_segment_player(conn, left["id"], p["id"])
    assert tracks.resolve_segment_player(conn, track["id"], 0) == p["id"]
    assert tracks.resolve_segment_player(conn, track["id"], 299.9) == p["id"]
    assert tracks.resolve_segment_player(conn, track["id"], 300) is None
    assert tracks.resolve_segment_player(conn, track["id"], 999) is None
    with pytest.raises(Invalid):
        tracks.create_track(conn, g["id"], "player", 10, 10)
    with pytest.raises(Invalid):
        tracks.create_track(conn, g["id"], "coach", 0, 10)
    with pytest.raises(Invalid):
        tracks.create_track(conn, g["id"], "player", 0, 10, team_id=999)
    with pytest.raises(NotFound):
        tracks.get_segment(conn, 999)


def test_identity_api(client, settings):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    p = client.post(f"/api/teams/{h['id']}/players", json={"name": "Ana", "number": "23"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    conn = open_db(settings.data_dir)
    tracks.create_track(conn, g["id"], "player", 0, 600)
    conn.close()
    seg_id = client.get(f"/api/games/{g['id']}/tracks").json()[0]["segments"][0]["id"]
    r = client.put(f"/api/segments/{seg_id}", json={"player_id": p["id"]})
    assert r.status_code == 200 and r.json()["player_id"] == p["id"]
    other = client.post("/api/teams", json={"name": "Other"}).json()
    p3 = client.post(f"/api/teams/{other['id']}/players", json={"name": "Cy", "number": "1"}).json()
    assert client.put(f"/api/segments/{seg_id}", json={"player_id": p3["id"]}).status_code == 422
    split = client.post(f"/api/segments/{seg_id}/split", json={"at_s": 300}).json()
    assert [(s["start_s"], s["end_s"], s["player_id"]) for s in split["segments"]] == [
        (0, 300, p["id"]),
        (300, 600, p["id"]),
    ]
    assert client.put("/api/segments/999", json={"player_id": p["id"]}).status_code == 404


def test_list_tracks_loads_segments_in_bulk(conn):
    h, a, g = _game(conn)
    created = [tracks.create_track(conn, g["id"], "player", 0, 60) for _ in range(6)]
    for track in created:
        tracks.split_segment(conn, track["segments"][0]["id"], 30)
    statements = []
    conn.set_trace_callback(statements.append)
    try:
        listed = tracks.list_tracks(conn, g["id"])
    finally:
        conn.set_trace_callback(None)
    assert len(listed) == 6 and all(len(track["segments"]) == 2 for track in listed)
    assert [segment["start_s"] for segment in listed[0]["segments"]] == [0, 30]
    assert len(statements) <= 4, statements


def test_track_rejects_non_finite_bounds(conn):
    h, a, g = _game(conn)
    for start_s, end_s in (
        (float("nan"), 10),
        (0, float("nan")),
        (float("inf"), 10),
        (0, float("inf")),
        (float("-inf"), 10),
        (0, float("-inf")),
    ):
        with pytest.raises(Invalid):
            tracks.create_track(conn, g["id"], "player", start_s, end_s)
    assert tracks.list_tracks(conn, g["id"]) == []


def test_identity_page_filters_paginates_and_caps_reads(conn):
    h, a, g = _game(conn)
    p1 = tracks.create_track(conn, g["id"], "player", 0, 60)
    ball = tracks.create_track(conn, g["id"], "ball", 0, 60)
    p2 = tracks.create_track(conn, g["id"], "player", 10, 70)
    tracks.split_segment(conn, p1["segments"][0]["id"], 30)
    with conn:
        for at_s in (5, 1, 2, 3):
            conn.execute(
                "INSERT INTO jersey_reads (track_id, number, confidence, at_s) VALUES (?, ?, ?, ?)",
                (p1["id"], "23", 0.9, at_s),
            )
        conn.execute(
            "INSERT INTO jersey_reads (track_id, number, confidence, at_s) VALUES (?, ?, ?, ?)",
            (p2["id"], "11", 0.8, 4),
        )
        conn.execute(
            "INSERT INTO jersey_reads (track_id, number, confidence, at_s) VALUES (?, ?, ?, ?)",
            (ball["id"], "99", 0.1, 0),
        )
    statements = []
    conn.set_trace_callback(statements.append)
    try:
        page = tracks.list_identity_page(conn, g["id"], 0, 1)
    finally:
        conn.set_trace_callback(None)
    assert page["total"] == 2 and page["offset"] == 0 and page["limit"] == 1
    assert [t["id"] for t in page["tracks"]] == [p1["id"]]
    assert [s["start_s"] for s in page["tracks"][0]["segments"]] == [0, 30]
    assert [(r["number"], r["at_s"]) for r in page["reads"]] == [("23", 1), ("23", 2), ("23", 3)]
    assert len(statements) <= 6, statements
    second = tracks.list_identity_page(conn, g["id"], 1, 1)
    assert [t["id"] for t in second["tracks"]] == [p2["id"]]
    assert [(r["track_id"], r["number"]) for r in second["reads"]] == [(p2["id"], "11")]
    beyond = tracks.list_identity_page(conn, g["id"], 2, 1)
    assert beyond["total"] == 2 and beyond["tracks"] == [] and beyond["reads"] == []


def test_identity_page_reads_parity_with_reference_across_pages(conn):
    h, a, g = _game(conn)
    track_ids = []
    with conn:
        for _ in range(205):
            track_id = conn.execute(
                "INSERT INTO tracks (game_id, kind) VALUES (?, 'player')",
                (g["id"],),
            ).lastrowid
            track_ids.append(track_id)
            conn.execute(
                "INSERT INTO track_segments (track_id, start_s, end_s) VALUES (?, 0, 60)",
                (track_id,),
            )
        ball_id = conn.execute(
            "INSERT INTO tracks (game_id, kind) VALUES (?, 'ball')",
            (g["id"],),
        ).lastrowid
        rows = [(ball_id, "99", 0.1, 0.0)]
        for at_s in (1.0, 1.0, 1.0, 1.0, 1.0, 1.0):
            rows.append((track_ids[0], "23", 0.9, at_s))
        for j, at_s in enumerate((3.0, 1.0, 2.0, 1.0)):
            rows.append((track_ids[1], str(10 + j), 0.8, at_s))
        rows.extend([(track_ids[2], "7", 0.7, 2.0), (track_ids[2], "8", 0.6, 2.0)])
        for at_s in (4.0, 0.5, 1.5):
            rows.append((track_ids[4], "5", 0.5, at_s))
        for i, track_id in enumerate(track_ids[5:], start=5):
            for j in range(i % 4):
                at_s = ((i * 5 + j * 7) % 5) * 0.5
                rows.append((track_id, str((i + j) % 100), 0.5 + (j % 2) * 0.1, at_s))
        conn.executemany(
            "INSERT INTO jersey_reads (track_id, number, confidence, at_s) VALUES (?, ?, ?, ?)",
            rows,
        )

    def reference_reads(ids):
        if not ids:
            return []
        placeholders = ",".join("?" * len(ids))
        read_rows = conn.execute(
            f"""
            SELECT id, track_id, number, confidence, at_s
            FROM (
                SELECT r.id, r.track_id, r.number, r.confidence, r.at_s,
                       ROW_NUMBER() OVER (PARTITION BY r.track_id ORDER BY r.at_s, r.id) AS rn
                FROM jersey_reads r
                WHERE r.track_id IN ({placeholders})
            )
            WHERE rn <= 3
            ORDER BY track_id, at_s, id
            """,
            ids,
        ).fetchall()
        return [
            {
                "id": read["id"],
                "track_id": read["track_id"],
                "number": read["number"],
                "confidence": read["confidence"],
                "at_s": read["at_s"],
            }
            for read in read_rows
        ]

    for offset, limit in ((0, 1), (0, 50), (37, 50), (0, 200), (5, 200), (204, 200), (205, 50)):
        page = tracks.list_identity_page(conn, g["id"], offset, limit)
        ids = [t["id"] for t in page["tracks"]]
        assert page["total"] == 205 and page["offset"] == offset and page["limit"] == limit
        assert ids == track_ids[offset : offset + limit]
        assert page["reads"] == reference_reads(ids)

    ties = tracks.list_identity_page(conn, g["id"], 0, 2)["reads"]
    track0_ids = [
        row["id"] for row in conn.execute("SELECT id FROM jersey_reads WHERE track_id = ? ORDER BY id", (track_ids[0],))
    ]
    track1_ids = [
        row["id"] for row in conn.execute("SELECT id FROM jersey_reads WHERE track_id = ? ORDER BY id", (track_ids[1],))
    ]
    assert [(r["track_id"], r["at_s"], r["id"]) for r in ties] == [
        (track_ids[0], 1.0, track0_ids[0]),
        (track_ids[0], 1.0, track0_ids[1]),
        (track_ids[0], 1.0, track0_ids[2]),
        (track_ids[1], 1.0, track1_ids[1]),
        (track_ids[1], 1.0, track1_ids[3]),
        (track_ids[1], 2.0, track1_ids[2]),
    ]


def test_identity_page_reads_query_uses_composite_index(conn):
    h, a, g = _game(conn)
    t1 = tracks.create_track(conn, g["id"], "player", 0, 60)
    t2 = tracks.create_track(conn, g["id"], "player", 1, 61)
    with conn:
        conn.executemany(
            "INSERT INTO jersey_reads (track_id, number, confidence, at_s) VALUES (?, '23', 0.9, ?)",
            [(t1["id"], 1.0), (t1["id"], 2.0), (t1["id"], 3.0), (t2["id"], 4.0)],
        )
    statements = []
    conn.set_trace_callback(statements.append)
    try:
        tracks.list_identity_page(conn, g["id"], 0, 50)
    finally:
        conn.set_trace_callback(None)
    reads_sql = next(statement for statement in statements if "FROM jersey_reads" in statement)
    assert "UNION ALL" not in reads_sql
    plan = [row["detail"] for row in conn.execute("EXPLAIN QUERY PLAN " + reads_sql)]
    assert any("SEARCH jersey_reads USING INDEX idx_jersey_reads_track_at" in detail for detail in plan), plan
    assert not any("SCAN jersey_reads" in detail for detail in plan), plan


def test_identity_page_orders_by_calls_then_screen_time(conn):
    h, a, g = _game(conn)
    short = tracks.create_track(conn, g["id"], "player", 0, 10)
    busy = tracks.create_track(conn, g["id"], "player", 0, 20)
    long = tracks.create_track(conn, g["id"], "player", 0, 60)
    with conn:
        for track_id, at_s in ((busy["id"], 1), (busy["id"], 2), (short["id"], 3)):
            conn.execute(
                "INSERT INTO events (game_id, type, status, source, track_id, start_s, payload_json) "
                "VALUES (?, 'shot', 'pending', 'auto', ?, ?, '{}')",
                (g["id"], track_id, at_s),
            )
    page = tracks.list_identity_page(conn, g["id"])
    assert [t["id"] for t in page["tracks"]] == [busy["id"], short["id"], long["id"]]
    assert [(t["event_count"], t["duration_s"]) for t in page["tracks"]] == [(2, 20.0), (1, 10.0), (0, 60.0)]


def test_identity_page_called_only_filters_tracks(conn):
    h, a, g = _game(conn)
    called = tracks.create_track(conn, g["id"], "player", 0, 20)
    tracks.create_track(conn, g["id"], "player", 0, 60)
    with conn:
        conn.execute(
            "INSERT INTO events (game_id, type, status, source, track_id, start_s, payload_json) "
            "VALUES (?, 'shot', 'pending', 'auto', ?, 1.0, '{}')",
            (g["id"], called["id"]),
        )
    page = tracks.list_identity_page(conn, g["id"], 0, 50, called_only=True)
    assert page["total"] == 1 and [t["id"] for t in page["tracks"]] == [called["id"]]
    assert page["tracks"][0]["event_count"] == 1
    assert tracks.list_identity_page(conn, g["id"], 0, 50, called_only=False)["total"] == 2
    with pytest.raises(Invalid):
        tracks.list_identity_page(conn, g["id"], called_only=1)  # type: ignore[arg-type]


def test_identity_page_suggests_unique_roster_player_without_assigning(conn):
    h, a, g = _game(conn)
    ana = rosters.add_player(conn, h["id"], "Ana", "23")
    rosters.add_player(conn, a["id"], "Bea", "11")
    rosters.add_player(conn, h["id"], "Dee", "7")
    eve = rosters.add_player(conn, a["id"], "Eve", "7")
    unique = tracks.create_track(conn, g["id"], "player", 0, 10, team_id=a["id"])
    team_resolved = tracks.create_track(conn, g["id"], "player", 0, 10, team_id=a["id"])
    ambiguous = tracks.create_track(conn, g["id"], "player", 0, 10)
    low = tracks.create_track(conn, g["id"], "player", 0, 10)
    conflict = tracks.create_track(conn, g["id"], "player", 0, 10)
    one_read = tracks.create_track(conn, g["id"], "player", 0, 10)
    split = tracks.create_track(conn, g["id"], "player", 0, 10)
    rows = [
        (unique["id"], "23", 0.7, 1),
        (unique["id"], "23", 0.8, 2),
        (team_resolved["id"], "7", 0.9, 1),
        (team_resolved["id"], "7", 0.8, 2),
        (ambiguous["id"], "7", 0.9, 1),
        (ambiguous["id"], "7", 0.9, 2),
        (low["id"], "23", 0.55, 1),
        (low["id"], "23", 0.55, 2),
        (conflict["id"], "23", 0.9, 1),
        (conflict["id"], "24", 0.5, 2),
        (one_read["id"], "23", 0.9, 1),
        (split["id"], "23", 0.9, 1),
        (split["id"], "23", 0.9, 2),
        (split["id"], "24", 0.1, 3),
        (split["id"], "25", 0.1, 4),
    ]
    with conn:
        conn.executemany("INSERT INTO jersey_reads (track_id, number, confidence, at_s) VALUES (?, ?, ?, ?)", rows)
    page = tracks.list_identity_page(conn, g["id"], 0, 50)
    by_id = {t["id"]: t for t in page["tracks"]}
    assert (
        by_id[unique["id"]]["suggested_player_id"],
        by_id[unique["id"]]["suggested_number"],
    ) == (ana["id"], "23")
    assert by_id[unique["id"]]["suggested_confidence"] == pytest.approx(0.75)
    assert by_id[team_resolved["id"]]["suggested_player_id"] == eve["id"]
    for track in (ambiguous, low, conflict, one_read, split):
        assert by_id[track["id"]]["suggested_player_id"] is None
        assert by_id[track["id"]]["suggested_number"] is None
        assert by_id[track["id"]]["suggested_confidence"] is None
    assert all(segment["player_id"] is None for track in page["tracks"] for segment in track["segments"])


def test_identity_page_suppresses_suggestion_for_assigned_track(conn):
    h, _a, g = _game(conn)
    ana = rosters.add_player(conn, h["id"], "Ana", "23")
    track = tracks.create_track(conn, g["id"], "player", 0, 10, team_id=h["id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], ana["id"])
    with conn:
        conn.executemany(
            "INSERT INTO jersey_reads (track_id, number, confidence, at_s) VALUES (?, ?, ?, ?)",
            [(track["id"], "23", 0.9, 1), (track["id"], "23", 0.9, 2)],
        )
    page = tracks.list_identity_page(conn, g["id"], 0, 50)
    row = next(t for t in page["tracks"] if t["id"] == track["id"])
    assert row["suggested_player_id"] is None
    assert row["suggested_number"] is None
    assert row["suggested_confidence"] is None


def test_identity_page_on_court_fields_and_filter(conn, settings):
    h, a, g = _game(conn)
    calibration.set_game_calibration(conn, g["id"], points=SQUARE)
    inside = tracks.create_track(conn, g["id"], "player", 0, 10, team_id=h["id"])
    off = tracks.create_track(conn, g["id"], "player", 0, 10, team_id=h["id"])
    mixed = tracks.create_track(conn, g["id"], "player", 0, 10, team_id=h["id"])

    def tracked(db_track_id, boxes):
        return tracking.TrackedTrack(
            kind="player",
            boxes=boxes,
            color_samples=[],
            crops=[],
            team_id=h["id"],
            db_track_id=db_track_id,
        )

    result = tracking.TrackingResult(
        fps=10.0,
        width=1000,
        height=600,
        frames=10,
        tracks=[
            tracked(inside["id"], [(0.0, 400, 200, 500, 400), (1.0, 410, 200, 510, 410)]),
            tracked(off["id"], [(0.0, 400, 300, 500, 560)]),
            tracked(
                mixed["id"],
                [
                    (0.0, 400, 200, 500, 400),
                    (1.0, 400, 300, 500, 560),
                    (2.0, 400, 300, 500, 560),
                    (3.0, 400, 300, 500, 560),
                ],
            ),
        ],
    )
    tracking.write_artifact(settings, g["id"], result)
    page = tracks.list_identity_page(conn, g["id"], 0, 50, settings=settings)
    by_id = {t["id"]: t for t in page["tracks"]}
    assert by_id[inside["id"]]["on_court"] is True
    assert by_id[inside["id"]]["on_court_ratio"] == pytest.approx(1.0)
    assert by_id[off["id"]]["on_court"] is False
    assert by_id[off["id"]]["on_court_ratio"] == pytest.approx(0.0)
    assert by_id[mixed["id"]]["on_court"] is False
    assert by_id[mixed["id"]]["on_court_ratio"] == pytest.approx(0.25)
    filtered = tracks.list_identity_page(conn, g["id"], 0, 50, on_court_only=True, settings=settings)
    assert filtered["total"] == 1 and [t["id"] for t in filtered["tracks"]] == [inside["id"]]
    unfiltered = tracks.list_identity_page(conn, g["id"], 0, 50, on_court_only=True)
    assert unfiltered["total"] == 3
    assert all(t["on_court"] is None and t["on_court_ratio"] is None for t in unfiltered["tracks"])
    with pytest.raises(Invalid):
        tracks.list_identity_page(conn, g["id"], on_court_only=1)  # type: ignore[arg-type]


def test_identity_page_api_on_court_filter(client, settings):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    conn = open_db(settings.data_dir)
    calibration.set_game_calibration(conn, g["id"], points=SQUARE)
    inside = tracks.create_track(conn, g["id"], "player", 0, 10)
    off = tracks.create_track(conn, g["id"], "player", 0, 10)
    tracking.write_artifact(
        settings,
        g["id"],
        tracking.TrackingResult(
            fps=10.0,
            width=1000,
            height=600,
            frames=2,
            tracks=[
                tracking.TrackedTrack("player", [(0.0, 400, 200, 500, 400)], [], [], db_track_id=inside["id"]),
                tracking.TrackedTrack("player", [(0.0, 400, 300, 500, 560)], [], [], db_track_id=off["id"]),
            ],
        ),
    )
    conn.close()
    data = client.get(f"/api/games/{g['id']}/identity").json()
    assert [(t["id"], t["on_court"]) for t in data["tracks"]] == [(inside["id"], True), (off["id"], False)]
    filtered = client.get(f"/api/games/{g['id']}/identity?on_court_only=true")
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1 and filtered.json()["tracks"][0]["id"] == inside["id"]


def test_identity_page_rejects_bad_params_and_missing_game(conn):
    h, a, g = _game(conn)
    for offset, limit in ((-1, 50), (0, 0), (0, -5), (0, 201), (True, 50), (0, False)):
        with pytest.raises(Invalid):
            tracks.list_identity_page(conn, g["id"], offset, limit)
    with pytest.raises(NotFound):
        tracks.list_identity_page(conn, 999, 0, 50)


def test_identity_page_api_and_single_track(client, settings):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    conn = open_db(settings.data_dir)
    t1 = tracks.create_track(conn, g["id"], "player", 0, 60)
    tracks.create_track(conn, g["id"], "referee", 0, 30)
    t2 = tracks.create_track(conn, g["id"], "player", 5, 65)
    conn.close()
    r = client.get(f"/api/games/{g['id']}/identity?offset=0&limit=1")
    assert r.status_code == 200
    data = r.json()
    assert data["total"] == 2 and data["offset"] == 0 and data["limit"] == 1
    assert [t["id"] for t in data["tracks"]] == [t1["id"]]
    assert data["reads"] == []
    r = client.get(f"/api/games/{g['id']}/identity?offset=1&limit=5")
    assert [t["id"] for t in r.json()["tracks"]] == [t2["id"]]
    called = client.get(f"/api/games/{g['id']}/identity?called_only=true").json()
    assert called["total"] == 0 and called["tracks"] == []
    empty_game = client.post(
        "/api/games", json={"title": "Empty", "home_team_id": h["id"], "away_team_id": a["id"]}
    ).json()
    empty = client.get(f"/api/games/{empty_game['id']}/identity").json()
    assert empty == {"tracks": [], "reads": [], "total": 0, "offset": 0, "limit": 50}
    assert client.get("/api/games/999/identity").status_code == 404
    single = client.get(f"/api/tracks/{t1['id']}")
    assert single.status_code == 200 and single.json()["segments"][0]["id"] == t1["segments"][0]["id"]
    assert client.get("/api/tracks/999").status_code == 404


def _traced(conn, call):
    statements = []
    conn.set_trace_callback(statements.append)
    try:
        result = call()
    finally:
        conn.set_trace_callback(None)
    return result, statements


def _data_statements(statements):
    markers = {"BEGIN", "COMMIT", "ROLLBACK", "SAVEPOINT", "RELEASE"}
    return [statement for statement in statements if statement.split()[0].upper() not in markers]


def test_track_mutations_use_returning_few_statements(conn):
    h, a, g = _game(conn)
    p = rosters.add_player(conn, h["id"], "Ana", "23")
    seg_track = tracks.create_track(conn, g["id"], "player", 0, 600)
    seg = seg_track["segments"][0]["id"]
    assigned, statements = _traced(conn, lambda: tracks.assign_segment_player(conn, seg, p["id"]))
    assert assigned == tracks.get_segment(conn, seg)
    assert len(_data_statements(statements)) <= 2, statements

    split_track = tracks.create_track(conn, g["id"], "player", 0, 600)
    split_seg = split_track["segments"][0]["id"]
    parts, statements = _traced(conn, lambda: tracks.split_segment(conn, split_seg, 300))
    assert parts == [tracks.get_segment(conn, split_seg), tracks.get_segment(conn, parts[1]["id"])]
    assert len(_data_statements(statements)) <= 3, statements

    assigned_track = tracks.create_track(conn, g["id"], "player", 0, 600)
    updated, statements = _traced(conn, lambda: tracks.assign_track_player(conn, assigned_track["id"], p["id"]))
    assert updated == tracks.get_track(conn, assigned_track["id"])
    assert len(_data_statements(statements)) <= 3, statements

    team_track = tracks.create_track(conn, g["id"], "player", 0, 600)
    changed, statements = _traced(conn, lambda: tracks.set_track_team(conn, team_track["id"], a["id"]))
    assert changed == tracks.get_track(conn, team_track["id"])
    assert len(_data_statements(statements)) <= 3, statements


def test_assign_track_player_returns_segments_sorted_by_time_and_id(conn):
    h, a, g = _game(conn)
    p = rosters.add_player(conn, h["id"], "Ana", "23")
    track = tracks.create_track(conn, g["id"], "player", 0, 60)
    first = track["segments"][0]["id"]
    with conn:
        conn.execute("UPDATE track_segments SET start_s = 30, end_s = 60 WHERE id = ?", (first,))
        cur = conn.execute(
            "INSERT INTO track_segments (track_id, start_s, end_s) VALUES (?, 0, 30)",
            (track["id"],),
        )
    second = cur.lastrowid
    assert second > first
    updated = tracks.assign_track_player(conn, track["id"], p["id"])
    assert [(s["start_s"], s["end_s"], s["id"]) for s in updated["segments"]] == [
        (0, 30, second),
        (30, 60, first),
    ]
    assert all(s["player_id"] == p["id"] for s in updated["segments"])
    assert updated == tracks.get_track(conn, track["id"])


def test_track_mutation_error_parity(conn):
    h, a, g = _game(conn)
    p = rosters.add_player(conn, h["id"], "Ana", "23")
    other = rosters.create_team(conn, "Other")
    p3 = rosters.add_player(conn, other["id"], "Cy", "1")
    ball = tracks.create_track(conn, g["id"], "ball", 0, 100)
    player = tracks.create_track(conn, g["id"], "player", 0, 600)
    seg = player["segments"][0]["id"]

    with pytest.raises(NotFound, match=r"^track 999 not found$"):
        tracks.assign_track_player(conn, 999, p["id"])
    with pytest.raises(Invalid, match="only player tracks"):
        tracks.assign_track_player(conn, ball["id"], p["id"])
    with pytest.raises(NotFound, match=r"^player 999 not found$"):
        tracks.assign_track_player(conn, player["id"], 999)
    with pytest.raises(Invalid, match="does not belong to either team"):
        tracks.assign_track_player(conn, player["id"], p3["id"])

    with pytest.raises(NotFound, match=r"^segment 999 not found$"):
        tracks.assign_segment_player(conn, 999, p["id"])
    with pytest.raises(Invalid, match="only player tracks"):
        tracks.assign_segment_player(conn, ball["segments"][0]["id"], p["id"])
    with pytest.raises(NotFound, match=r"^player 999 not found$"):
        tracks.assign_segment_player(conn, seg, 999)
    with pytest.raises(Invalid, match="does not belong to either team"):
        tracks.assign_segment_player(conn, seg, p3["id"])

    with pytest.raises(NotFound, match=r"^track 999 not found$"):
        tracks.set_track_team(conn, 999, a["id"])
    with pytest.raises(Invalid, match=f"^team {other['id']} does not belong to game {g['id']}$"):
        tracks.set_track_team(conn, player["id"], other["id"])
    cleared = tracks.set_track_team(conn, player["id"], None)
    assert cleared["team_id"] is None and cleared == tracks.get_track(conn, player["id"])


def test_split_segment_rejects_bad_cut_times_without_changes(conn):
    h, a, g = _game(conn)
    track = tracks.create_track(conn, g["id"], "player", 0, 600)
    seg = track["segments"][0]["id"]
    for bad in (True, False, float("nan"), float("inf"), float("-inf"), 0, 600, -5, 700, "300"):
        with pytest.raises(Invalid):
            tracks.split_segment(conn, seg, bad)
    assert tracks.list_tracks(conn, g["id"]) == [track]


def test_track_mutations_keep_validation_order_for_missing_game(conn):
    h, a, g = _game(conn)
    p = rosters.add_player(conn, h["id"], "Ana", "23")
    conn.commit()
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO tracks (game_id, kind, team_id) VALUES (?, 'player', ?)",
                (999, h["id"]),
            )
            orphan_track = cur.lastrowid
            cur = conn.execute(
                "INSERT INTO track_segments (track_id, start_s, end_s) VALUES (?, 0, 60)",
                (orphan_track,),
            )
            orphan_seg = cur.lastrowid
    finally:
        conn.execute("PRAGMA foreign_keys=ON")

    with pytest.raises(NotFound, match=r"^game 999 not found$"):
        tracks.set_track_team(conn, orphan_track, h["id"])
    cleared = tracks.set_track_team(conn, orphan_track, None)
    assert cleared["team_id"] is None
    with pytest.raises(NotFound, match=r"^player 999 not found$"):
        tracks.assign_track_player(conn, orphan_track, 999)
    with pytest.raises(NotFound, match=r"^player 999 not found$"):
        tracks.assign_segment_player(conn, orphan_seg, 999)
    with pytest.raises(NotFound, match=r"^game 999 not found$"):
        tracks.assign_track_player(conn, orphan_track, p["id"])
    with pytest.raises(NotFound, match=r"^game 999 not found$"):
        tracks.assign_segment_player(conn, orphan_seg, p["id"])


def test_identity_page_uses_track_game_kind_index(conn):
    h, a, g = _game(conn)
    for _ in range(10):
        tracks.create_track(conn, g["id"], "ball", 0, 60)
    for _ in range(2):
        tracks.create_track(conn, g["id"], "player", 0, 60)
    page = tracks.list_identity_page(conn, g["id"], 0, 50)
    assert page["total"] == 2 and [t["kind"] for t in page["tracks"]] == ["player", "player"]
    plan = [
        row["detail"]
        for row in conn.execute(
            "EXPLAIN QUERY PLAN SELECT * FROM tracks WHERE game_id = ? AND kind = 'player' ORDER BY id LIMIT 50 OFFSET 0",
            (g["id"],),
        )
    ]
    assert any("idx_tracks_game_kind" in detail for detail in plan), plan


def test_assign_track_player_rolls_back_when_track_update_fails(conn):
    h, a, g = _game(conn)
    p = rosters.add_player(conn, h["id"], "Ana", "23")
    track = tracks.create_track(conn, g["id"], "player", 0, 600)
    seg = track["segments"][0]["id"]
    conn.execute("CREATE TEMP TRIGGER fail_track_update BEFORE UPDATE ON tracks BEGIN SELECT RAISE(ABORT, 'boom'); END")
    try:
        with pytest.raises(sqlite3.IntegrityError, match="boom"):
            tracks.assign_track_player(conn, track["id"], p["id"])
    finally:
        conn.execute("DROP TRIGGER fail_track_update")
    assert tracks.get_track(conn, track["id"]) == track
    assert tracks.get_segment(conn, seg)["player_id"] is None
