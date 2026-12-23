def _team(client, name):
    r = client.post("/api/teams", json={"name": name})
    assert r.status_code == 201
    return r.json()


def _game(client):
    home = _team(client, "Harbor City")
    away = _team(client, "Northside")
    r = client.post(
        "/api/games",
        json={"title": "Harbor City vs Northside", "home_team_id": home["id"], "away_team_id": away["id"]},
    )
    assert r.status_code == 201
    return r.json()


def test_index_serves_ui(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "HoopStats" in r.text
    assert r.text.index("/ui/lib.js") < r.text.index("/ui/app-state.js") < r.text.index("/ui/app.js")
    for path in (
        "/ui/lib.js",
        "/ui/app-state.js",
        "/ui/app-views.js",
        "/ui/app-core.js",
        "/ui/app-actions.js",
        "/ui/app.js",
        "/ui/app.css",
        "/ui/fonts.css",
    ):
        assert client.get(path).status_code == 200


def test_config_exposes_thresholds(client):
    r = client.get("/api/config")
    assert r.status_code == 200
    assert r.json() == {"thresholds": {"shot": 0.85, "assist": 0.8, "rebound": 0.8}}


def test_video_endpoint_404_before_upload(client):
    game = _game(client)
    r = client.get(f"/api/games/{game['id']}/video")
    assert r.status_code == 404


def test_video_endpoint_streams_file_and_range(client):
    game = _game(client)
    payload = b"\x00\x00\x00\x18ftypmp42" + b"0" * 64
    r = client.post(f"/api/games/{game['id']}/video", files={"file": ("game.mp4", payload, "video/mp4")})
    assert r.status_code == 200
    r = client.get(f"/api/games/{game['id']}/video")
    assert r.status_code == 200
    assert r.headers["content-type"] == "video/mp4"
    assert r.content == payload
    r = client.get(f"/api/games/{game['id']}/video", headers={"Range": "bytes=0-7"})
    assert r.status_code == 206
    assert r.content == payload[:8]
