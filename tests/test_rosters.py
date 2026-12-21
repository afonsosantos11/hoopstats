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


def test_roster_api(client):
    t = client.post("/api/teams", json={"name": "A"}).json()
    r = client.post(f"/api/teams/{t['id']}/players", json={"name": "P", "number": "9"})
    assert r.status_code == 201
    assert client.post("/api/teams", json={"name": "A"}).status_code == 409
    assert client.get("/api/teams").json()[0]["players"][0]["number"] == "9"
    assert client.patch(f"/api/players/{r.json()['id']}", json={"number": "10"}).json()["number"] == "10"
    assert client.post("/api/teams/999/players", json={"name": "P", "number": "1"}).status_code == 404
    assert client.post("/api/teams", json={"name": ""}).status_code == 422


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
