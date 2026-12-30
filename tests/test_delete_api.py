def _setup(client):
    h = client.post("/api/teams", json={"name": "H"}).json()
    a = client.post("/api/teams", json={"name": "A"}).json()
    p = client.post(f"/api/teams/{h['id']}/players", json={"name": "Ana", "number": "23"}).json()
    g = client.post("/api/games", json={"title": "G", "home_team_id": h["id"], "away_team_id": a["id"]}).json()
    return h, a, p, g


def test_delete_game_removes_row_video_and_files(client, settings):
    _, _, _, g = _setup(client)
    assert client.post(f"/api/games/{g['id']}/video", files={"file": ("g.mp4", b"abc", "video/mp4")}).status_code == 200
    game_dir = settings.data_dir / "games" / str(g["id"])
    assert (game_dir / "source.mp4").is_file()
    assert client.delete(f"/api/games/{g['id']}").status_code == 204
    assert client.get(f"/api/games/{g['id']}").status_code == 404
    assert not game_dir.exists()
    assert client.delete(f"/api/games/{g['id']}").status_code == 404


def test_delete_team_rules_and_player(client):
    h, a, p, g = _setup(client)
    assert client.delete(f"/api/teams/{h['id']}").status_code == 409
    extra = client.post("/api/teams", json={"name": "Extra"}).json()
    assert client.delete(f"/api/teams/{extra['id']}").status_code == 204
    assert client.delete(f"/api/teams/{extra['id']}").status_code == 404
    assert client.delete(f"/api/players/{p['id']}").status_code == 204
    assert client.delete(f"/api/players/{p['id']}").status_code == 404
    teams = {t["id"]: t for t in client.get("/api/teams").json()}
    assert teams[h["id"]]["players"] == []


def test_delete_event_rules(client, settings):
    from hoopstats import events, tracks
    from hoopstats.db import open_db
    from tests.helpers import make_candidate

    h, a, p, g = _setup(client)
    manual = client.post(
        f"/api/games/{g['id']}/events", json={"type": "rebound", "start_s": 5, "player_id": p["id"], "payload": {}}
    ).json()
    assert client.delete(f"/api/events/{manual['id']}").status_code == 204
    assert client.delete(f"/api/events/{manual['id']}").status_code == 404
    conn = open_db(settings.data_dir)
    track = tracks.create_track(conn, g["id"], "player", 0, 600, team_id=h["id"])
    events.replace_pending_auto_events(
        conn, g["id"], [make_candidate(track_id=track["id"], confidence=0.1, start_s=10)], {"shot": 0.85}, confirm=True
    )
    conn.close()
    auto = client.get(f"/api/games/{g['id']}/review").json()[0]
    assert client.delete(f"/api/events/{auto['id']}").status_code == 422
    assert client.delete("/api/events/9999").status_code == 404
