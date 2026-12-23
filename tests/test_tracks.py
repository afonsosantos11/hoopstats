import pytest

from hoopstats import games, rosters, tracks
from hoopstats.db import open_db
from hoopstats.errors import Invalid, NotFound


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
    for bad in (0, 600, -5, 700):
        with pytest.raises(Invalid):
            tracks.split_segment(conn, right["id"], bad)


def test_assign_rules_and_boundary_resolution(conn):
    h, a, g = _game(conn)
    p = rosters.add_player(conn, h["id"], "Ana", "23")
    ball = tracks.create_track(conn, g["id"], "ball", 0, 100)
    with pytest.raises(Invalid):
        tracks.assign_segment_player(conn, ball["segments"][0]["id"], p["id"])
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
        tracks.assign_segment_player(conn, left["id"], 999)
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


def test_track_and_segment_reject_other_team_identity(conn):
    h, a, g = _game(conn)
    other = rosters.create_team(conn, "Other")
    p = rosters.add_player(conn, h["id"], "Ana", "23")
    p3 = rosters.add_player(conn, other["id"], "Cy", "1")
    with pytest.raises(Invalid):
        tracks.create_track(conn, g["id"], "player", 0, 10, team_id=other["id"])
    track = tracks.create_track(conn, g["id"], "player", 0, 600)
    seg = track["segments"][0]["id"]
    with pytest.raises(Invalid):
        tracks.assign_segment_player(conn, seg, p3["id"])
    assigned = tracks.assign_segment_player(conn, seg, p["id"])
    assert assigned["player_id"] == p["id"]
