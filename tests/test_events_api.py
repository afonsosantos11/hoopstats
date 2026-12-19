from hoopstats import events, tracks
from hoopstats.db import open_db
from hoopstats.events import CandidateEvent


def test_events_api_roundtrip(client, settings):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    p = client.post(f"/api/teams/{h['id']}/players", json={"name": "Ana", "number": "23"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    gid = g["id"]
    r = client.post(f"/api/games/{gid}/events", json={"type": "shot", "start_s": 10, "player_id": p["id"], "payload": {"made": True, "points": 3}})
    assert r.status_code == 201 and r.json()["player_id"] == p["id"]
    ev = r.json()
    assert client.get(f"/api/games/{gid}/events", params={"type": "shot"}).json()[0]["id"] == ev["id"]
    assert client.get(f"/api/games/{gid}/events", params={"status": "pending"}).json() == []
    assert client.post("/api/games/999/events", json={"type": "rebound", "start_s": 1, "team_id": h["id"], "payload": {}}).status_code == 404
    assert client.post(f"/api/games/{gid}/events", json={"type": "shot", "start_s": 1, "payload": {"made": True, "points": 2}}).status_code == 422

    conn = open_db(settings.data_dir)
    track = tracks.create_track(conn, gid, "player", 0, 600)
    events.replace_pending_auto_events(conn, gid, [CandidateEvent(type="rebound", start_s=20, confidence=0.1, detector="t", detector_version="1", payload={}, track_id=track["id"])], {"shot": 0.85})
    conn.close()
    q = client.get(f"/api/games/{gid}/review").json()
    assert [(e["type"], e["status"]) for e in q] == [("rebound", "pending")]
    assert client.patch(f"/api/events/{q[0]['id']}", json={"status": "confirmed"}).status_code == 422
    done = client.patch(f"/api/events/{q[0]['id']}", json={"status": "confirmed", "player_id": p["id"]})
    assert done.status_code == 200 and done.json()["status"] == "confirmed" and done.json()["player_id"] == p["id"]
    assert client.get(f"/api/games/{gid}/review").json() == []
    assert client.patch(f"/api/events/{q[0]['id']}", json={"status": "rejected"}).json()["status"] == "rejected"
    assert client.patch("/api/events/9999", json={"status": "rejected"}).status_code == 404
