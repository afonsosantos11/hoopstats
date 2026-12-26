import pytest

from hoopstats import rosters
from hoopstats.errors import Conflict, Invalid, NotFound


def test_team_and_players_roundtrip(conn):
    team = rosters.create_team(conn, "Lakers")
    assert team == {"id": team["id"], "name": "Lakers", "players": []}
    p = rosters.add_player(conn, team["id"], "Ana", "23")
    assert p == {"id": p["id"], "team_id": team["id"], "name": "Ana", "number": "23"}
    assert rosters.list_teams(conn) == [{"id": team["id"], "name": "Lakers", "players": [p]}]
    assert rosters.get_team(conn, team["id"])["players"] == [p]


def test_list_teams_batches_player_lookup(conn):
    expected = []
    for i in range(20):
        team = rosters.create_team(conn, f"Team {i}")
        players = []
        if i != 10:
            for p in range(3):
                players.append(rosters.add_player(conn, team["id"], f"P{i}-{p}", str(p + 1)))
        expected.append({"id": team["id"], "name": f"Team {i}", "players": players})

    statements = []
    conn.set_trace_callback(statements.append)
    try:
        result = rosters.list_teams(conn)
    finally:
        conn.set_trace_callback(None)

    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert len(selects) <= 2
    assert result == expected
    assert result[10]["players"] == []


def test_get_teams_matches_get_team(conn):
    a = rosters.create_team(conn, "A")
    b = rosters.create_team(conn, "B")
    rosters.add_player(conn, a["id"], "A2", "2")
    rosters.add_player(conn, b["id"], "B1", "1")
    p = rosters.add_player(conn, a["id"], "A1", "1")
    got = rosters.get_teams(conn, (b["id"], a["id"]))
    assert list(got) == [b["id"], a["id"]]
    assert got == {b["id"]: rosters.get_team(conn, b["id"]), a["id"]: rosters.get_team(conn, a["id"])}
    assert got[a["id"]]["players"][-1] == p

    with pytest.raises(NotFound, match="team 999 not found"):
        rosters.get_teams(conn, (999, a["id"]))
    with pytest.raises(NotFound, match="team 999 not found"):
        rosters.get_teams(conn, (a["id"], 999))
    with pytest.raises(NotFound, match="team 999 not found"):
        rosters.get_teams(conn, (999, 998))


def test_duplicates_conflict(conn):
    t = rosters.create_team(conn, "A")
    rosters.add_player(conn, t["id"], "P1", "7")
    with pytest.raises(Conflict):
        rosters.create_team(conn, "A")
    with pytest.raises(Conflict):
        rosters.add_player(conn, t["id"], "P2", "7")
    t2 = rosters.create_team(conn, "B")
    assert rosters.add_player(conn, t2["id"], "P3", "7")["team_id"] == t2["id"]


def test_invalid_and_missing(conn):
    t = rosters.create_team(conn, "A")
    for bad in ("", "123", "a1", " 1"):
        with pytest.raises(Invalid):
            rosters.add_player(conn, t["id"], "P", bad)
    with pytest.raises(Invalid):
        rosters.create_team(conn, "   ")
    with pytest.raises(NotFound):
        rosters.add_player(conn, 999, "P", "1")
    with pytest.raises(NotFound):
        rosters.get_team(conn, 999)
    assert rosters.add_player(conn, t["id"], "P", "0")["number"] == "0"


def test_update_player(conn):
    t = rosters.create_team(conn, "A")
    p = rosters.add_player(conn, t["id"], "P", "1")
    rosters.add_player(conn, t["id"], "Q", "2")
    assert rosters.update_player(conn, p["id"], name="P2") == {**p, "name": "P2"}
    assert rosters.update_player(conn, p["id"], number="3")["number"] == "3"
    with pytest.raises(Conflict):
        rosters.update_player(conn, p["id"], number="2")
    with pytest.raises(Invalid):
        rosters.update_player(conn, p["id"], name="")
    with pytest.raises(NotFound):
        rosters.update_player(conn, 999, name="X")


def test_update_team(conn):
    a = rosters.create_team(conn, "A")
    b = rosters.create_team(conn, "B")
    rosters.add_player(conn, a["id"], "Ana", "23")
    renamed = rosters.update_team(conn, a["id"], "  Alpha  ")
    assert renamed["name"] == "Alpha" and [p["name"] for p in renamed["players"]] == ["Ana"]
    with pytest.raises(Conflict):
        rosters.update_team(conn, a["id"], "B")
    with pytest.raises(Invalid):
        rosters.update_team(conn, a["id"], "   ")
    with pytest.raises(NotFound):
        rosters.update_team(conn, 999, "X")
    assert rosters.get_team(conn, b["id"])["name"] == "B"


def test_roster_api(client):
    t = client.post("/api/teams", json={"name": "A"}).json()
    r = client.post(f"/api/teams/{t['id']}/players", json={"name": "P", "number": "9"})
    assert r.status_code == 201
    assert client.post("/api/teams", json={"name": "A"}).status_code == 409
    assert client.get("/api/teams").json()[0]["players"][0]["number"] == "9"
    pid = r.json()["id"]
    assert client.patch(f"/api/players/{pid}", json={"number": "10"}).json()["number"] == "10"
    edited = client.patch(f"/api/players/{pid}", json={"name": "P2", "number": "11"})
    assert edited.status_code == 200 and edited.json()["name"] == "P2" and edited.json()["number"] == "11"
    assert client.post("/api/teams/999/players", json={"name": "P", "number": "1"}).status_code == 404
    assert client.post("/api/teams", json={"name": ""}).status_code == 422


def test_team_rename_api(client):
    a = client.post("/api/teams", json={"name": "A"}).json()
    client.post("/api/teams", json={"name": "B"})
    client.post(f"/api/teams/{a['id']}/players", json={"name": "P", "number": "9"})
    r = client.patch(f"/api/teams/{a['id']}", json={"name": "  Alpha  "})
    assert r.status_code == 200
    assert r.json()["name"] == "Alpha" and len(r.json()["players"]) == 1
    assert client.patch(f"/api/teams/{a['id']}", json={"name": "B"}).status_code == 409
    assert client.patch(f"/api/teams/{a['id']}", json={"name": ""}).status_code == 422
    assert client.patch(f"/api/teams/{a['id']}", json={}).status_code == 422
    assert client.patch("/api/teams/999", json={"name": "X"}).status_code == 404
    assert [t["name"] for t in client.get("/api/teams").json()] == ["Alpha", "B"]


def test_roster_api_patch_edge_cases(client):
    t = client.post("/api/teams", json={"name": "A"}).json()
    p = client.post(f"/api/teams/{t['id']}/players", json={"name": "P", "number": "9"}).json()
    assert client.patch(f"/api/players/{p['id']}", json={"name": None}).status_code == 422
    assert client.patch(f"/api/players/{p['id']}", json={"number": None}).status_code == 422
    r = client.patch(f"/api/players/{p['id']}", json={})
    assert r.status_code == 200 and r.json() == p
    assert client.patch("/api/players/999", json={"name": "X"}).status_code == 404


def test_delete_roster_entries(conn):
    from hoopstats import games

    a = rosters.create_team(conn, "A")
    b = rosters.create_team(conn, "B")
    p = rosters.add_player(conn, a["id"], "Ana", "23")
    rosters.delete_player(conn, p["id"])
    with pytest.raises(NotFound):
        rosters.delete_player(conn, p["id"])
    games.create_game(conn, "G", a["id"], b["id"])
    with pytest.raises(Conflict):
        rosters.delete_team(conn, a["id"])
    c = rosters.create_team(conn, "C")
    rosters.delete_team(conn, c["id"])
    with pytest.raises(NotFound):
        rosters.delete_team(conn, c["id"])
