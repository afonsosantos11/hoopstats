import pytest

from hoopstats import events, games, rosters, tracks
from hoopstats.errors import Invalid
from hoopstats.events import CandidateEvent
from hoopstats.stats import STAT_FIELDS, game_export_json, game_review_state, game_stats


def _setup(conn):
    h = rosters.create_team(conn, "Home")
    a = rosters.create_team(conn, "Away")
    g = games.create_game(conn, "G", h["id"], a["id"])
    p1 = rosters.add_player(conn, h["id"], "Ana", "23")
    p2 = rosters.add_player(conn, a["id"], "Bea", "11")
    return g, p1, p2


def test_box_score_team_totals_and_shots(conn):
    g, p1, p2 = _setup(conn)
    rosters.add_player(conn, p1["team_id"], "Cid", "5")

    def mk(*args, **kwargs):
        return events.create_manual_event(conn, g["id"], *args, **kwargs)

    mk("shot", 10, {"made": True, "points": 3, "x": 5, "y": 6}, player_id=p1["id"])
    mk("shot", 20, {"made": False, "points": 2}, player_id=p1["id"])
    mk("shot", 30, {"made": True, "points": 2, "x": 7, "y": 6}, player_id=p2["id"])
    mk("free_throw", 40, {"made": True}, player_id=p1["id"])
    mk("free_throw", 45, {"made": False}, player_id=p1["id"])
    mk("rebound", 50, {}, player_id=p1["id"])
    mk("assist", 55, {}, player_id=p1["id"])
    mk("steal", 56, {}, player_id=p2["id"])
    mk("block", 57, {}, player_id=p1["id"])
    mk("turnover", 58, {}, team_id=p1["team_id"])
    mk("foul", 59, {}, player_id=p2["id"])

    t = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    tracks.assign_segment_player(conn, t["segments"][0]["id"], p1["id"])
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            CandidateEvent(
                type="shot",
                start_s=61,
                confidence=0.1,
                detector="d",
                detector_version="1",
                payload={"made": True, "points": 3},
                track_id=t["id"],
            )
        ],
        {"shot": 0.85},
    )
    pending = events.list_events(conn, g["id"], status="pending")[0]
    events.update_event(conn, pending["id"], {"status": "rejected"})
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            CandidateEvent(
                type="rebound",
                start_s=70,
                confidence=0.1,
                detector="d",
                detector_version="1",
                payload={},
                track_id=t["id"],
            )
        ],
        {"shot": 0.85},
    )

    stats = game_stats(conn, g["id"])
    rows = {r["number"]: r for r in stats["players"]}
    assert [r["number"] for r in stats["players"]] == ["23", "5", "11"]
    zero = {k: 0 for k in STAT_FIELDS}
    assert {k: rows["23"][k] for k in STAT_FIELDS} == {
        **zero,
        "pts": 4,
        "fgm": 1,
        "fga": 2,
        "tpm": 1,
        "tpa": 1,
        "ftm": 1,
        "fta": 2,
        "reb": 1,
        "ast": 1,
        "blk": 1,
    }
    assert {k: rows["5"][k] for k in STAT_FIELDS} == zero
    assert {k: rows["11"][k] for k in STAT_FIELDS} == {**zero, "pts": 2, "fgm": 1, "fga": 1, "stl": 1, "pf": 1}
    home, away = stats["teams"]["home"], stats["teams"]["away"]
    assert {k: home[k] for k in STAT_FIELDS} == {
        **zero,
        "pts": 4,
        "fgm": 1,
        "fga": 2,
        "tpm": 1,
        "tpa": 1,
        "ftm": 1,
        "fta": 2,
        "reb": 1,
        "ast": 1,
        "blk": 1,
        "tov": 1,
    }
    assert {k: away[k] for k in STAT_FIELDS} == {**zero, "pts": 2, "fgm": 1, "fga": 1, "stl": 1, "pf": 1}
    assert [(s["points"], s["made"], s["x"]) for s in stats["shots"]] == [(3, True, 5.0), (2, True, 7.0)]
    assert stats["pending_count"] == 1


def _traced_game_stats(conn, game_id):
    statements = []
    conn.set_trace_callback(statements.append)
    try:
        result = game_stats(conn, game_id)
    finally:
        conn.set_trace_callback(None)
    return result, [" ".join(s.split()).upper() for s in statements]


def _unresolved_auto(conn, game, team_id):
    track = tracks.create_track(conn, game["id"], "player", 0, 600, team_id=team_id)
    payload = {"made": True, "points": 3}
    events.replace_pending_auto_events(
        conn,
        game["id"],
        [
            CandidateEvent(
                type="shot",
                start_s=20,
                confidence=0.9,
                detector="d",
                detector_version="1",
                payload=payload,
                track_id=track["id"],
            )
        ],
        {"shot": 0.85},
    )


def test_game_stats_batches_game_and_roster_reads(conn):
    g, p1, p2 = _setup(conn)
    stats, statements = _traced_game_stats(conn, g["id"])
    assert len(statements) == 6
    assert sum("FROM GAMES" in s for s in statements) == 1
    assert sum("FROM TEAMS" in s for s in statements) == 1
    players_reads = [s for s in statements if "FROM PLAYERS" in s]
    assert len(players_reads) == 1 and "NAME, NUMBER" in players_reads[0]
    assert stats == game_export_json(conn, g["id"])["stats"]
    assert stats["pending_count"] == 0 and len(stats["players"]) == 2


def test_review_state_single_pass_trace(conn):
    g, p1, p2 = _setup(conn)
    events.create_manual_event(
        conn, g["id"], "shot", 10, {"made": True, "points": 3, "x": 5, "y": 6}, player_id=p1["id"]
    )
    statements: list[str] = []
    conn.set_trace_callback(statements.append)
    try:
        result = game_review_state(conn, g["id"])
    finally:
        conn.set_trace_callback(None)
    statements = [" ".join(s.split()).upper() for s in statements]
    assert len(statements) == 6
    assert sum("FROM EVENTS" in s for s in statements) == 1
    assert sum("FROM GAMES" in s for s in statements) == 1
    assert sum("FROM TEAMS" in s for s in statements) == 1
    assert not any("COUNT(*)" in s and "PENDING" in s for s in statements), statements
    assert result == {
        "stats": game_stats(conn, g["id"]),
        "events": events.list_events(conn, g["id"]),
    }


def test_game_stats_manual_shot_parity(conn):
    g, p1, p2 = _setup(conn)
    events.create_manual_event(
        conn, g["id"], "shot", 10, {"made": True, "points": 3, "x": 5, "y": 6}, player_id=p1["id"]
    )
    stats, statements = _traced_game_stats(conn, g["id"])
    assert len(statements) == 7
    assert stats == game_export_json(conn, g["id"])["stats"]
    assert stats["teams"]["home"]["pts"] == 3 and stats["pending_count"] == 0
    assert [(s["points"], s["made"], s["x"]) for s in stats["shots"]] == [(3, True, 5.0)]
    ana = [r for r in stats["players"] if r["player_id"] == p1["id"]][0]
    assert ana["pts"] == 3 and ana["fgm"] == 1 and ana["fga"] == 1


def test_game_stats_unresolved_auto_parity(conn):
    g, p1, p2 = _setup(conn)
    _unresolved_auto(conn, g, p1["team_id"])
    stats, statements = _traced_game_stats(conn, g["id"])
    assert len(statements) == 8
    assert stats == game_export_json(conn, g["id"])["stats"]
    assert stats["teams"]["home"]["pts"] == 3 and stats["teams"]["away"]["pts"] == 0
    assert stats["pending_count"] == 0 and stats["shots"] == []
    assert all(r["pts"] == 0 for r in stats["players"])


def test_game_stats_mixed_parity(conn):
    g, p1, p2 = _setup(conn)
    events.create_manual_event(conn, g["id"], "shot", 10, {"made": True, "points": 2}, player_id=p1["id"])
    _unresolved_auto(conn, g, p2["team_id"])
    stats, statements = _traced_game_stats(conn, g["id"])
    assert len(statements) == 9
    assert stats == game_export_json(conn, g["id"])["stats"]
    assert stats["teams"]["home"]["pts"] == 2 and stats["teams"]["away"]["pts"] == 3


def test_minutes_union(conn):
    g, p1, p2 = _setup(conn)
    t1 = tracks.create_track(conn, g["id"], "player", 0, 100, team_id=p1["team_id"])
    t2 = tracks.create_track(conn, g["id"], "player", 50, 150, team_id=p1["team_id"])
    tracks.assign_segment_player(conn, t1["segments"][0]["id"], p1["id"])
    tracks.assign_segment_player(conn, t2["segments"][0]["id"], p1["id"])
    stats = game_stats(conn, g["id"])
    by_id = {r["player_id"]: r for r in stats["players"]}
    assert by_id[p1["id"]]["minutes"] == pytest.approx(150 / 60)
    assert by_id[p2["id"]]["minutes"] == 0


def test_auto_event_moves_from_team_to_player(conn):
    g, p1, p2 = _setup(conn)
    t = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            CandidateEvent(
                type="shot",
                start_s=10,
                confidence=0.9,
                detector="d",
                detector_version="1",
                payload={"made": True, "points": 3},
                track_id=t["id"],
            )
        ],
        {"shot": 0.85},
    )
    s1 = game_stats(conn, g["id"])
    ana = [r for r in s1["players"] if r["player_id"] == p1["id"]][0]
    assert ana["pts"] == 0 and s1["teams"]["home"]["pts"] == 3
    tracks.assign_segment_player(conn, t["segments"][0]["id"], p1["id"])
    s2 = game_stats(conn, g["id"])
    ana = [r for r in s2["players"] if r["player_id"] == p1["id"]][0]
    assert ana["pts"] == 3 and s2["teams"]["home"]["pts"] == 3 and s2["shots"] == []


def test_pending_excluded_and_counted(conn):
    g, p1, p2 = _setup(conn)
    t = tracks.create_track(conn, g["id"], "player", 0, 600)
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            CandidateEvent(
                type="shot",
                start_s=10,
                confidence=0.2,
                detector="d",
                detector_version="1",
                payload={"made": True, "points": 2, "x": 1, "y": 2},
                track_id=t["id"],
            )
        ],
        {"shot": 0.85},
    )
    s = game_stats(conn, g["id"])
    assert s["pending_count"] == 1 and s["shots"] == [] and all(r["pts"] == 0 for r in s["players"])
    assert s["teams"]["home"]["pts"] == 0 and s["teams"]["away"]["pts"] == 0


def test_stats_api(client):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    p = client.post(f"/api/teams/{h['id']}/players", json={"name": "Ana", "number": "23"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    client.post(
        f"/api/games/{g['id']}/events",
        json={"type": "shot", "start_s": 10, "player_id": p["id"], "payload": {"made": True, "points": 3}},
    )
    r = client.get(f"/api/games/{g['id']}/stats")
    assert r.status_code == 200 and r.json()["teams"]["home"]["pts"] == 3
    assert client.get("/api/games/999/stats").status_code == 404
    review = client.get(f"/api/games/{g['id']}/review-state")
    assert review.status_code == 200
    assert review.json() == {
        "stats": r.json(),
        "events": client.get(f"/api/games/{g['id']}/events").json(),
    }
    export = client.get(f"/api/games/{g['id']}/export.json").json()
    assert export["stats"] == review.json()["stats"] and export["events"] == review.json()["events"]
    assert client.get("/api/games/999/review-state").status_code == 404


def test_rejected_other_team_identity_does_not_drop_events(conn):
    g, p1, p2 = _setup(conn)
    other = rosters.create_team(conn, "Other")
    p3 = rosters.add_player(conn, other["id"], "Cy", "1")
    t = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    with pytest.raises(Invalid):
        tracks.assign_segment_player(conn, t["segments"][0]["id"], p3["id"])
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            CandidateEvent(
                type="shot",
                start_s=10,
                confidence=0.9,
                detector="d",
                detector_version="1",
                payload={"made": True, "points": 3},
                track_id=t["id"],
            )
        ],
        {"shot": 0.85},
    )
    s1 = game_stats(conn, g["id"])
    assert s1["teams"]["home"]["pts"] == 3
    tracks.assign_segment_player(conn, t["segments"][0]["id"], p1["id"])
    s2 = game_stats(conn, g["id"])
    ana = [r for r in s2["players"] if r["player_id"] == p1["id"]][0]
    assert ana["pts"] == 3 and s2["teams"]["home"]["pts"] == 3


def test_auto_event_team_follows_track_team_correction(conn):
    g, p1, p2 = _setup(conn)
    t = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            CandidateEvent(
                type="shot",
                start_s=10,
                confidence=0.9,
                detector="d",
                detector_version="1",
                payload={"made": True, "points": 3},
                track_id=t["id"],
                team_id=p1["team_id"],
            )
        ],
        {"shot": 0.85},
    )
    e = events.list_events(conn, g["id"])[0]
    assert e["status"] == "confirmed" and e["team_id"] == p1["team_id"]
    s1 = game_stats(conn, g["id"])
    assert s1["teams"]["home"]["pts"] == 3 and s1["teams"]["away"]["pts"] == 0

    tracks.set_track_team(conn, t["id"], p2["team_id"])
    resolved = events.get_event(conn, e["id"])
    assert resolved["team_id"] == p2["team_id"]
    s2 = game_stats(conn, g["id"])
    assert s2["teams"]["home"]["pts"] == 0 and s2["teams"]["away"]["pts"] == 3
    assert events.update_event(conn, e["id"], {"payload": {"made": True, "points": 2}})["team_id"] == p2["team_id"]

    # A resolved player still wins over the track team; clearing the track falls back to stored team.
    tracks.assign_segment_player(conn, t["segments"][0]["id"], p1["id"])
    tracks.set_track_team(conn, t["id"], p2["team_id"])
    with_player = events.get_event(conn, e["id"])
    assert (with_player["player_id"], with_player["team_id"]) == (p1["id"], p1["team_id"])


def test_auto_event_team_falls_back_to_stored_when_track_team_cleared(conn):
    g, p1, p2 = _setup(conn)
    t = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            CandidateEvent(
                type="shot",
                start_s=10,
                confidence=0.9,
                detector="d",
                detector_version="1",
                payload={"made": True, "points": 2},
                track_id=t["id"],
                team_id=p1["team_id"],
            )
        ],
        {"shot": 0.85},
    )
    e = events.list_events(conn, g["id"])[0]
    tracks.set_track_team(conn, t["id"], p2["team_id"])
    assert events.get_event(conn, e["id"])["team_id"] == p2["team_id"]
    tracks.set_track_team(conn, t["id"], None)
    assert events.get_event(conn, e["id"])["team_id"] == p1["team_id"]


def test_event_team_override_survives_track_team_changes(conn):
    g, p1, p2 = _setup(conn)
    t = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=p1["team_id"])
    events.replace_pending_auto_events(
        conn,
        g["id"],
        [
            CandidateEvent(
                type="shot",
                start_s=10,
                confidence=0.9,
                detector="d",
                detector_version="1",
                payload={"made": True, "points": 3},
                track_id=t["id"],
                team_id=p1["team_id"],
            ),
            CandidateEvent(
                type="shot",
                start_s=20,
                confidence=0.9,
                detector="d",
                detector_version="1",
                payload={"made": True, "points": 2},
                track_id=t["id"],
                team_id=p1["team_id"],
            ),
        ],
        {"shot": 0.85},
    )
    first, second = events.list_events(conn, g["id"])
    fixed = events.update_event(conn, first["id"], {"team_id": p2["team_id"]})
    assert fixed["team_id"] == p2["team_id"]
    assert events.get_event(conn, second["id"])["team_id"] == p1["team_id"]
    tracks.set_track_team(conn, t["id"], p2["team_id"])
    assert events.get_event(conn, first["id"])["team_id"] == p2["team_id"]
    assert events.get_event(conn, second["id"])["team_id"] == p2["team_id"]
    tracks.set_track_team(conn, t["id"], p1["team_id"])
    assert events.get_event(conn, first["id"])["team_id"] == p2["team_id"]
    assert events.get_event(conn, second["id"])["team_id"] == p1["team_id"]
