from hoopstats import events, tracks
from hoopstats.db import open_db
from hoopstats.events import CandidateEvent


def test_events_api_roundtrip(client, settings):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    p = client.post(f"/api/teams/{h['id']}/players", json={"name": "Ana", "number": "23"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    gid = g["id"]
    r = client.post(
        f"/api/games/{gid}/events",
        json={"type": "shot", "start_s": 10, "player_id": p["id"], "payload": {"made": True, "points": 3}},
    )
    assert r.status_code == 201 and r.json()["player_id"] == p["id"]
    ev = r.json()
    assert client.get(f"/api/games/{gid}/events", params={"type": "shot"}).json()[0]["id"] == ev["id"]
    assert client.get(f"/api/games/{gid}/events", params={"status": "pending"}).json() == []
    manual = client.post(
        f"/api/games/{gid}/events",
        json={"type": "rebound", "start_s": 12, "team_id": h["id"], "payload": {}},
    )
    assert manual.status_code == 201
    assert [e["id"] for e in client.get(f"/api/games/{gid}/events", params={"type": "shot"}).json()] == [ev["id"]]
    assert [e["type"] for e in client.get(f"/api/games/{gid}/events", params={"type": "rebound"}).json()] == ["rebound"]
    assert (
        client.post(
            "/api/games/999/events", json={"type": "rebound", "start_s": 1, "team_id": h["id"], "payload": {}}
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/games/{gid}/events", json={"type": "shot", "start_s": 1, "payload": {"made": True, "points": 2}}
        ).status_code
        == 422
    )

    conn = open_db(settings.data_dir)
    track = tracks.create_track(conn, gid, "player", 0, 600)
    events.replace_pending_auto_events(
        conn,
        gid,
        [
            CandidateEvent(
                type="rebound",
                start_s=20,
                confidence=0.1,
                detector="t",
                detector_version="1",
                payload={},
                track_id=track["id"],
            )
        ],
        {"shot": 0.85},
    )
    conn.close()
    q = client.get(f"/api/games/{gid}/review").json()
    assert [(e["type"], e["status"]) for e in q] == [("rebound", "pending")]
    assert client.patch(f"/api/events/{q[0]['id']}", json={"status": "confirmed"}).status_code == 422
    done = client.patch(f"/api/events/{q[0]['id']}", json={"status": "confirmed", "player_id": p["id"]})
    assert done.status_code == 200 and done.json()["status"] == "confirmed" and done.json()["player_id"] == p["id"]
    assert client.get(f"/api/games/{gid}/review").json() == []
    assert client.patch(f"/api/events/{q[0]['id']}", json={"status": "rejected"}).json()["status"] == "rejected"
    undone = client.patch(f"/api/events/{q[0]['id']}", json={"status": "pending"})
    assert undone.status_code == 200
    assert undone.json()["status"] == "pending" and undone.json()["decided_at"] is None
    assert [e["id"] for e in client.get(f"/api/games/{gid}/review").json()] == [q[0]["id"]]
    manual = client.post(
        f"/api/games/{gid}/events", json={"type": "rebound", "start_s": 5, "player_id": p["id"], "payload": {}}
    ).json()
    assert client.patch(f"/api/events/{manual['id']}", json={"status": "pending"}).status_code == 422
    assert client.patch("/api/events/9999", json={"status": "rejected"}).status_code == 404


def test_events_api_rejects_non_finite_values_and_stays_healthy(client, settings):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    p = client.post(f"/api/teams/{h['id']}/players", json={"name": "Ana", "number": "23"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    gid = g["id"]
    for token in ("NaN", "Infinity", "-Infinity"):
        body = (
            f'{{"type": "shot", "start_s": 10, "player_id": {p["id"]}, '
            f'"payload": {{"made": true, "points": 2, "x": {token}}}}}'
        )
        r = client.post(f"/api/games/{gid}/events", content=body, headers={"content-type": "application/json"})
        assert r.status_code == 422
        assert client.get(f"/api/games/{gid}/events").status_code == 200
        assert client.get(f"/api/games/{gid}/events").json() == []
        assert client.get(f"/api/games/{gid}/stats").status_code == 200
    ok = client.post(
        f"/api/games/{gid}/events",
        json={"type": "shot", "start_s": 10, "player_id": p["id"], "payload": {"made": True, "points": 2, "x": 1.0}},
    )
    assert ok.status_code == 201
    assert len(client.get(f"/api/games/{gid}/events").json()) == 1
    manual = ok.json()
    bad_clear = client.patch(f"/api/events/{manual['id']}", json={"player_id": None, "team_id": None})
    assert bad_clear.status_code == 422
    row = client.get(f"/api/games/{gid}/events").json()[0]
    assert (row["player_id"], row["team_id"], row["status"]) == (p["id"], h["id"], "confirmed")
