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
        confirm=True,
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


def test_batch_confirm_reject_and_multi_step_undo_api(client, settings):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    p = client.post(f"/api/teams/{h['id']}/players", json={"name": "Ana", "number": "23"}).json()
    gid = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()["id"]
    conn = open_db(settings.data_dir)
    try:
        track = tracks.create_track(conn, gid, "player", 0, 600, team_id=h["id"])
        tracks.assign_segment_player(conn, track["segments"][0]["id"], p["id"])
        events.replace_pending_auto_events(
            conn,
            gid,
            [
                CandidateEvent("shot", 10, 0.2, "t", "1", {"made": True, "points": 3}, track_id=track["id"]),
                CandidateEvent("shot", 20, 0.2, "t", "1", {"made": True, "points": 2}, track_id=track["id"]),
                CandidateEvent("shot", 30, 0.2, "t", "1", {"made": True, "points": 2}, track_id=track["id"]),
            ],
            {"shot": 0.85},
            confirm=True,
        )
    finally:
        conn.close()
    pending = client.get(f"/api/games/{gid}/events", params={"status": "pending"}).json()
    by_start = {e["start_s"]: e["id"] for e in pending}
    assert set(by_start) == {10, 20, 30}
    headers = {"X-HoopStats-Review-Delta": "1"}

    for start in (10, 30):
        r = client.patch(f"/api/events/{by_start[start]}", json={"status": "confirmed"}, headers=headers)
        assert r.status_code == 200 and r.json()["delta"] == 1
    r = client.patch(f"/api/events/{by_start[20]}", json={"status": "rejected"}, headers=headers)
    assert r.status_code == 200 and r.json()["event"]["status"] == "rejected"
    assert client.get(f"/api/games/{gid}/review").json() == []
    assert client.get(f"/api/games/{gid}/stats").json()["teams"]["home"]["pts"] == 5

    r = client.patch(f"/api/events/{by_start[20]}", json={"status": "pending"}, headers=headers)
    assert r.status_code == 200 and r.json()["event"]["status"] == "pending"
    assert [e["start_s"] for e in client.get(f"/api/games/{gid}/review").json()] == [20]
    assert client.get(f"/api/games/{gid}/stats").json()["teams"]["home"]["pts"] == 5

    for start in (10, 30):
        r = client.patch(f"/api/events/{by_start[start]}", json={"status": "pending"}, headers=headers)
        assert r.status_code == 200 and r.json()["event"]["status"] == "pending"
    restored = client.get(f"/api/games/{gid}/events").json()
    assert all(e["status"] == "pending" and e["decided_at"] is None for e in restored)
    assert sorted(e["start_s"] for e in restored) == [10, 20, 30]
    assert client.get(f"/api/games/{gid}/stats").json()["teams"]["home"]["pts"] == 0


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
        listed = client.get(f"/api/games/{gid}/events")
        assert listed.status_code == 200
        assert listed.json() == []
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
