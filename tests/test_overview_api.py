import pytest

from hoopstats import games, rosters


class _IdleWorker:
    def start(self):
        pass

    def stop(self):
        pass

    def notify(self):
        pass


@pytest.fixture
def client(settings):
    from fastapi.testclient import TestClient

    from hoopstats.api.app import create_app

    with TestClient(create_app(settings, worker=_IdleWorker())) as c:
        yield c


def _setup_game(client, title="Game"):
    home = client.post("/api/teams", json={"name": title + " Home"}).json()
    away = client.post("/api/teams", json={"name": title + " Away"}).json()
    g = client.post(
        "/api/games",
        json={"title": title, "home_team_id": home["id"], "away_team_id": away["id"]},
    ).json()
    return g["id"]


def _add_event(conn, game_id, status, typ="shot"):
    conn.execute(
        "INSERT INTO events (game_id, type, status, source, start_s, payload_json) "
        "VALUES (?, ?, ?, 'manual', 1.0, '{\"made\": true, \"points\": 2}')",
        (game_id, typ, status),
    )


def _set_processing(conn, game_id, *, status, stage=None, progress=0.0, error=None, kind="full"):
    conn.execute(
        "INSERT OR REPLACE INTO processing (game_id, kind, stage, status, progress, error, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, datetime('now'))",
        (game_id, kind, stage, status, progress, error),
    )


def test_games_overview_matches_stats_and_analysis(client, conn):
    states = [
        (None, None, None, 0.0, None),
        ("full", "queued", None, 0.0, None),
        ("full", "running", "tracking", 0.4, None),
        ("full", "done", "done", 1.0, None),
        ("full", "failed", "detect", 0.7, "boom"),
        ("redetect", "failed", "detecting", 0.3, "no track data"),
    ]
    ids = []
    for i, (kind, status, stage, progress, error) in enumerate(states):
        gid = _setup_game(client, f"Game {i}")
        ids.append(gid)
        with conn:
            for _ in range(i + 1):
                _add_event(conn, gid, "pending")
            for _ in range(3):
                _add_event(conn, gid, "confirmed")
            if status is not None:
                _set_processing(conn, gid, status=status, stage=stage, progress=progress, error=error, kind=kind)

    overview = client.get("/api/games/overview")
    assert overview.status_code == 200
    body = overview.json()
    assert body["games"] == client.get("/api/games").json()
    assert set(body["summaries"]) == {str(gid) for gid in ids}

    for i, (gid, (kind, status, stage, progress, error)) in enumerate(zip(ids, states, strict=True)):
        summary = body["summaries"][str(gid)]
        stats = client.get(f"/api/games/{gid}/stats").json()
        analysis = client.get(f"/api/games/{gid}/analysis").json()
        assert summary == {
            "pending": stats["pending_count"],
            "status": analysis["status"],
            "stage": analysis["stage"],
            "progress": analysis["progress"],
            "kind": analysis["kind"],
            "error": analysis["error"],
        }
        assert summary["pending"] == i + 1
        assert summary["status"] == (status or "idle")
        assert summary["stage"] == stage
        assert summary["progress"] == progress
        assert summary["kind"] == kind
        assert summary["error"] == error
        assert client.get(f"/api/games/{gid}").status_code == 200
    assert any(body["summaries"][str(gid)]["kind"] == "redetect" for gid in ids)


def test_games_overview_has_no_state_leak_and_handles_empty(client, conn):
    empty = client.get("/api/games/overview").json()
    assert empty == {"games": [], "summaries": {}}

    first = _setup_game(client, "First")
    second = _setup_game(client, "Second")
    with conn:
        _add_event(conn, first, "pending")
        _set_processing(conn, first, status="running", stage="identity", progress=0.25)
    before = client.get("/api/games/overview").json()
    assert before["summaries"][str(first)]["status"] == "running"
    assert before["summaries"][str(second)] == {
        "pending": 0,
        "status": "idle",
        "stage": None,
        "progress": 0,
        "kind": None,
        "error": None,
    }
    assert str(first) in before["summaries"] and str(second) in before["summaries"]

    with conn:
        _set_processing(conn, first, status="done", stage="done", progress=1.0)
        conn.execute("UPDATE processing SET error = 'old' WHERE game_id = ?", (first,))
    after = client.get("/api/games/overview").json()
    assert after["summaries"][str(second)] == {
        "pending": 0,
        "status": "idle",
        "stage": None,
        "progress": 0,
        "kind": None,
        "error": None,
    }
    assert after["summaries"][str(first)]["error"] == "old"

    client.delete(f"/api/games/{first}")
    remaining = client.get("/api/games/overview").json()
    assert set(remaining["summaries"]) == {str(second)}
    assert [g["id"] for g in remaining["games"]] == [second]

    failed = client.get(f"/api/games/{second}/analysis").json()
    assert failed["status"] == "idle" and failed["error"] is None


def test_pending_overview_query_uses_partial_covering_index(conn):
    plan = [
        row["detail"]
        for row in conn.execute(
            "EXPLAIN QUERY PLAN SELECT game_id, COUNT(*) AS count FROM events WHERE status = 'pending' GROUP BY game_id"
        )
    ]
    assert any("USING COVERING INDEX idx_events_pending_game" in detail for detail in plan)
    assert not any("SCAN events" in detail or "TEMP B-TREE" in detail for detail in plan)


def test_list_games_overview_counts_only_pending_events_per_game(conn):
    specs = {1: ["pending", "pending", "confirmed", "rejected"], 2: ["confirmed", "rejected"], 3: ["pending"]}
    game_ids = []
    with conn:
        for i, statuses in specs.items():
            home = rosters.create_team(conn, f"Home {i}")
            away = rosters.create_team(conn, f"Away {i}")
            game = games.create_game(conn, f"G {i}", home["id"], away["id"])
            game_ids.append(game["id"])
            for status in statuses:
                _add_event(conn, game["id"], status)
    overview = games.list_games_overview(conn)
    assert [overview["summaries"][gid]["pending"] for gid in game_ids] == [2, 0, 1]


def test_list_games_overview_uses_constant_number_of_queries(conn):
    ids = []
    with conn:
        for i in range(12):
            home = rosters.create_team(conn, f"Home {i}")
            away = rosters.create_team(conn, f"Away {i}")
            g = games.create_game(conn, f"G {i}", home["id"], away["id"])
            ids.append(g["id"])
            _add_event(conn, g["id"], "pending")
            if i % 2:
                _set_processing(conn, g["id"], status="queued")

    queries = []
    conn.set_trace_callback(queries.append)
    try:
        overview = games.list_games_overview(conn)
    finally:
        conn.set_trace_callback(None)
    assert len(queries) <= 3
    assert len(overview["games"]) == 12
    assert all(overview["summaries"][gid]["pending"] == 1 for gid in ids)
    assert overview["summaries"][ids[0]]["kind"] is None
    assert overview["summaries"][ids[1]]["kind"] == "full"
