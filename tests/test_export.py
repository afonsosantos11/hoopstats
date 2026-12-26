import csv
import io

from hoopstats import events, games, rosters, tracks
from hoopstats.events import CandidateEvent
from hoopstats.stats import EXPORT_COLUMNS, export_filename, game_export_json


def test_export_unknown_game_returns_404(client):
    assert client.get("/api/games/999/export.csv").status_code == 404
    assert client.get("/api/games/999/export.json").status_code == 404


def test_csv_export_box_score_totals_and_quoting(client, conn):
    home = rosters.create_team(conn, "Harbor City")
    away = rosters.create_team(conn, "Northside")
    game = games.create_game(conn, "Harbor City vs Northside — Film", home["id"], away["id"])
    ana = rosters.add_player(conn, home["id"], "Ana Ferreira", "23")
    silva = rosters.add_player(conn, home["id"], "Silva, Eva", "34")
    rosters.add_player(conn, home["id"], "Cy Mendes", "25")
    bea = rosters.add_player(conn, away["id"], "Bea Lima", "11")

    def manual(type_, start_s, payload, **kwargs):
        return events.create_manual_event(conn, game["id"], type_, start_s, payload, **kwargs)

    manual("shot", 10, {"made": True, "points": 3}, player_id=ana["id"])
    manual("shot", 20, {"made": False, "points": 2}, player_id=ana["id"])
    manual("free_throw", 30, {"made": True}, player_id=ana["id"])
    manual("free_throw", 40, {"made": False}, player_id=ana["id"])
    manual("rebound", 50, {}, player_id=ana["id"])
    manual("assist", 55, {}, player_id=ana["id"])
    manual("block", 57, {}, player_id=ana["id"])
    manual("foul", 59, {}, player_id=ana["id"])
    manual("shot", 60, {"made": True, "points": 2}, player_id=silva["id"])
    manual("free_throw", 65, {"made": False}, player_id=bea["id"])
    manual("steal", 70, {}, player_id=bea["id"])
    manual("turnover", 75, {}, player_id=bea["id"])
    manual("turnover", 80, {}, team_id=home["id"])

    for start, end in ((0, 100), (50, 150)):
        track = tracks.create_track(conn, game["id"], "player", start, end, team_id=home["id"])
        tracks.assign_segment_player(conn, track["segments"][0]["id"], ana["id"])

    # Pending and rejected events must not leak into the box score.
    auto_track = tracks.create_track(conn, game["id"], "player", 200, 300, team_id=home["id"])
    events.replace_pending_auto_events(
        conn,
        game["id"],
        [
            CandidateEvent(
                type="shot",
                start_s=210,
                confidence=0.1,
                detector="test",
                detector_version="1",
                payload={"made": True, "points": 3},
                track_id=auto_track["id"],
            )
        ],
        {"shot": 0.85},
    )
    rejected = manual("shot", 90, {"made": True, "points": 3}, player_id=ana["id"])
    events.update_event(conn, rejected["id"], {"status": "rejected"})

    r = client.get(f"/api/games/{game['id']}/export.csv")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert r.headers["content-disposition"] == 'attachment; filename="harbor-city-vs-northside-film.csv"'
    assert '"Silva, Eva"' in r.text

    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0] == list(EXPORT_COLUMNS)
    assert len(rows) == 7
    assert rows[1] == [
        "Harbor City",
        "Ana Ferreira",
        "23",
        "2:30",
        "4",
        "1",
        "2",
        "50",
        "1",
        "1",
        "100",
        "1",
        "2",
        "50",
        "1",
        "1",
        "0",
        "1",
        "0",
        "1",
    ]
    assert rows[2] == [
        "Harbor City",
        "Silva, Eva",
        "34",
        "0:00",
        "2",
        "1",
        "1",
        "100",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
    ]
    assert rows[3] == [
        "Harbor City",
        "Cy Mendes",
        "25",
        "0:00",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
    ]
    assert rows[4] == [
        "Harbor City",
        "Total",
        "",
        "",
        "6",
        "2",
        "3",
        "67",
        "1",
        "1",
        "100",
        "1",
        "2",
        "50",
        "1",
        "1",
        "0",
        "1",
        "1",
        "1",
    ]
    assert rows[5] == [
        "Northside",
        "Bea Lima",
        "11",
        "0:00",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "1",
        "0",
        "0",
        "0",
        "1",
        "0",
        "1",
        "0",
    ]
    assert rows[6] == [
        "Northside",
        "Total",
        "",
        "",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "0",
        "1",
        "0",
        "0",
        "0",
        "1",
        "0",
        "1",
        "0",
    ]


def test_json_export_shape_effective_events_and_confirmed_stats(client, conn):
    home = rosters.create_team(conn, "Harbor City")
    away = rosters.create_team(conn, "Northside")
    game = games.create_game(conn, "Café, Game!", home["id"], away["id"])
    ana = rosters.add_player(conn, home["id"], "Ana Ferreira", "23")
    rosters.add_player(conn, away["id"], "Bea Lima", "11")
    games.set_periods(conn, game["id"], [{"label": "Q1", "start_s": 0, "end_s": 600}])

    events.create_manual_event(conn, game["id"], "shot", 10, {"made": True, "points": 2}, player_id=ana["id"])
    rejected = events.create_manual_event(
        conn, game["id"], "shot", 20, {"made": True, "points": 3}, player_id=ana["id"]
    )
    events.update_event(conn, rejected["id"], {"status": "rejected"})
    track = tracks.create_track(conn, game["id"], "player", 0, 600, team_id=home["id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], ana["id"])
    events.replace_pending_auto_events(
        conn,
        game["id"],
        [
            CandidateEvent(
                type="rebound",
                start_s=300,
                confidence=0.1,
                detector="test",
                detector_version="1",
                payload={},
                track_id=track["id"],
            )
        ],
        {"rebound": 0.8},
    )

    r = client.get(f"/api/games/{game['id']}/export.json")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    assert r.headers["content-disposition"] == 'attachment; filename="cafe-game.json"'
    assert "Café".encode() in r.content

    data = r.json()
    assert set(data) == {"game", "teams", "stats", "events", "periods"}
    assert data["game"]["id"] == game["id"] and data["game"]["title"] == "Café, Game!"
    assert data["periods"] == [{"label": "Q1", "start_s": 0.0, "end_s": 600.0}]
    assert [p["name"] for p in data["teams"]["home"]["players"]] == ["Ana Ferreira"]
    assert [p["name"] for p in data["teams"]["away"]["players"]] == ["Bea Lima"]
    assert data["stats"] == client.get(f"/api/games/{game['id']}/stats").json()
    assert data["stats"]["teams"]["home"]["pts"] == 2
    assert data["stats"]["players"][0]["pts"] == 2

    by_status = {e["status"]: e for e in data["events"]}
    assert set(by_status) == {"confirmed", "rejected", "pending"}
    assert by_status["pending"]["player_id"] == ana["id"]
    assert by_status["pending"]["period"] == "Q1"


def test_json_export_reads_game_once(conn):
    home = rosters.create_team(conn, "Harbor City")
    away = rosters.create_team(conn, "Northside")
    game = games.create_game(conn, "Game", home["id"], away["id"])
    ana = rosters.add_player(conn, home["id"], "Ana", "23")
    events.create_manual_event(conn, game["id"], "shot", 10, {"made": True, "points": 2}, player_id=ana["id"])
    track = tracks.create_track(conn, game["id"], "player", 0, 600, team_id=home["id"])
    tracks.assign_segment_player(conn, track["segments"][0]["id"], ana["id"])
    events.replace_pending_auto_events(
        conn,
        game["id"],
        [
            CandidateEvent(
                type="rebound",
                start_s=300,
                confidence=0.1,
                detector="test",
                detector_version="1",
                payload={},
                track_id=track["id"],
            )
        ],
        {"rebound": 0.8},
    )
    statements = []
    conn.set_trace_callback(statements.append)
    try:
        exported = game_export_json(conn, game["id"])
    finally:
        conn.set_trace_callback(None)
    assert exported["game"]["id"] == game["id"]
    assert [e["status"] for e in exported["events"]] == ["confirmed", "pending"]
    assert len(statements) == 9
    assert len([sql for sql in statements if "FROM games WHERE id =" in sql]) == 1


def test_export_filename_slug_falls_back_for_symbols_only_title(conn):
    home = rosters.create_team(conn, "H")
    away = rosters.create_team(conn, "A")
    game = games.create_game(conn, "!!!", home["id"], away["id"])
    assert export_filename(game, "csv") == f"game-{game['id']}.csv"
