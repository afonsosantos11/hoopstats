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


def test_ui_serves_review_batch_and_multi_step_undo_bundle(client):
    views = client.get("/ui/app-views.js").text
    actions = client.get("/ui/app-actions.js").text
    app = client.get("/ui/app.js").text
    css = client.get("/ui/app.css").text
    assert 'data-act="toggle-batch"' in views
    assert 'data-act="batch-confirm"' in views
    assert 'data-act="batch-reject"' in views
    assert 'data-act="undo-last"' in views
    assert "function decideBatch" in actions and "function undoLast" in actions
    assert "function undoEvent" in actions
    assert "act: 'undo-step'" in actions
    assert "function toggleBatch" in client.get("/ui/app-state.js").text
    assert "key === 'z' || key === 'Z'" in app and "undoLast()" in app
    assert "act === 'undo-step'" in app
    assert "key === 'c' || key === 'C'" in app and "decide('confirm')" in app
    assert "key === 'r' || key === 'R'" in app and "decide('reject')" in app
    assert ".dd-batch" in css and ".dd-qpick" in css


def test_config_exposes_thresholds(client):
    r = client.get("/api/config")
    assert r.status_code == 200
    assert r.json() == {"thresholds": {"shot": 0.85, "free_throw": 0.85, "assist": 0.8, "rebound": 0.8}}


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


def test_fonts_css_uses_single_local_woff2(client):
    css = client.get("/ui/fonts.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    assert "data:font" not in css.text
    assert css.text.count("/ui/inter-regular.woff2") == 1
    font = client.get("/ui/inter-regular.woff2")
    assert font.status_code == 200
    assert font.headers["content-type"] == "font/woff2"
    assert len(font.content) > 500
    assert font.content[:4] == b"wOF2"
